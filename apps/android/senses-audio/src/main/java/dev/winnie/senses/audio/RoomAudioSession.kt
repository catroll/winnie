package dev.winnie.senses.audio

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import org.json.JSONObject

/**
 * One live audio connection: listen-only, or a half-duplex call.
 *
 * The phone plays every frame the server sends and, in a call, uploads the
 * microphone only while [VoiceGate] hears speech.  Nothing is uploaded to mean
 * "silence": an idle talk stream is idle, not 32 KB/s of zeros.
 *
 * While the gate is open the downlink is discarded rather than played.  The
 * camera's speaker and microphone are the same device, so playing the room
 * back into the room would feed the phone's own voice through it.  The gate is
 * what makes one tap a call instead of a button the owner has to hold.
 */
class RoomAudioSession(
    context: Context,
    private val endpoint: AudioEndpoint,
    val mode: AudioMode,
    private val client: OkHttpClient = defaultClient,
) {
    private val appContext = context.applicationContext
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val frames = ArrayBlockingQueue<ByteArray>(Pcm.MAX_QUEUED_FRAMES)
    private val speaking = AtomicBoolean(false)
    private val started = AtomicBoolean(false)
    private val stopped = AtomicBoolean(false)
    private val gate = VoiceGate()
    private val preRoll = ArrayDeque<ByteArray>()

    private val _state = MutableStateFlow(RoomAudioState())
    val state: StateFlow<RoomAudioState> = _state.asStateFlow()

    private var socket: WebSocket? = null
    private var engine: AndroidAudioEngine? = null
    private var playbackJob: Job? = null
    private var captureJob: Job? = null
    private var clockJob: Job? = null

    fun start() {
        if (!started.compareAndSet(false, true)) return
        scope.launch { begin() }
    }

    private suspend fun begin() {
        if (stopped.get()) return
        if (
            mode == AudioMode.CALL &&
            ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.RECORD_AUDIO,
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            fail(appContext.getString(R.string.senses_audio_mic_permission))
            return
        }

        _state.update { it.copy(phase = RoomAudioState.Phase.Connecting, error = null) }
        try {
            val engine = AndroidAudioEngine(appContext, mode) {
                fail(appContext.getString(R.string.senses_audio_focus_lost))
            }
            engine.start()
            this.engine = engine
        } catch (e: Exception) {
            fail(e.message ?: appContext.getString(R.string.senses_audio_start_failed))
            return
        }
        if (stopped.get()) {
            cleanup()
            return
        }

        playbackJob = scope.launch { playFrames() }
        if (mode == AudioMode.CALL) {
            captureJob = scope.launch { captureFrames() }
        }

        if (stopped.get()) {
            cleanup()
            return
        }
        val request = Request.Builder()
            .url(endpoint.webSocketUrl(mode))
            .header("Authorization", "Bearer ${endpoint.token}")
            .build()
        socket = client.newWebSocket(request, listener)
    }

    fun stop() {
        if (!started.get() || stopped.getAndSet(true)) return
        socket?.close(1000, "call ended")
        cleanup()
        _state.update {
            it.copy(
                phase = RoomAudioState.Phase.Ended,
                talking = false,
            )
        }
        speaking.set(false)
    }

    private fun fail(message: String) {
        if (stopped.getAndSet(true)) return
        cleanup()
        speaking.set(false)
        _state.update {
            it.copy(
                phase = RoomAudioState.Phase.Error,
                error = message,
                talking = false,
            )
        }
    }

    private fun cleanup() {
        socket?.cancel()
        socket = null
        captureJob?.cancel()
        captureJob = null
        playbackJob?.cancel()
        playbackJob = null
        clockJob?.cancel()
        clockJob = null
        frames.clear()
        engine?.release()
        engine = null
        scope.cancel()
    }

    private fun playFrames() {
        while (scope.isActive) {
            val frame = frames.poll(250, TimeUnit.MILLISECONDS) ?: continue
            if (speaking.get()) continue
            val engine = engine ?: return
            if (!engine.write(frame)) return
        }
    }

    private suspend fun captureFrames() {
        val buffer = ByteArray(Pcm.FRAME_BYTES)
        while (scope.isActive) {
            val engine = engine ?: return
            val read = engine.read(buffer)
            if (read <= 0) {
                delay(10)
                continue
            }
            val now = System.currentTimeMillis()
            val inSpeech = gate.update(buffer, read, now)
            val wasSpeaking = speaking.getAndSet(inSpeech)
            if (wasSpeaking != inSpeech) {
                _state.update { it.copy(talking = inSpeech) }
            }
            if (!inSpeech) {
                // Keep the frames just before the detected onset; the first
                // syllable often starts below the threshold.
                preRoll.addLast(buffer.copyOf(read))
                while (preRoll.size > PRE_ROLL_FRAMES) preRoll.removeFirst()
                continue
            }
            // The capture job starts before the handshake completes.  A press
            // in that window must wait for the socket, not kill the only
            // microphone loop for the rest of the call.
            val socket = socket ?: run {
                delay(20)
                continue
            }
            if (!wasSpeaking) {
                while (preRoll.isNotEmpty()) {
                    socket.send(preRoll.removeFirst().toByteString())
                }
            }
            // A full send buffer means the network is behind the microphone;
            // dropping a frame is better than buffering older speech.
            socket.send(buffer.copyOf(read).toByteString())
        }
    }

    private val listener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (stopped.get()) {
                webSocket.close(1000, "call ended")
                return
            }
            _state.update { it.copy(phase = RoomAudioState.Phase.Connected) }
            clockJob = scope.launch {
                while (isActive) {
                    delay(1_000)
                    _state.update { it.copy(elapsedSeconds = it.elapsedSeconds + 1) }
                }
            }
        }

        override fun onMessage(webSocket: WebSocket, bytes: okio.ByteString) {
            val frame = bytes.toByteArray()
            if (frame.isEmpty()) return
            if (frames.size >= Pcm.MAX_QUEUED_FRAMES) frames.poll()
            frames.offer(frame)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            val payload = runCatching { JSONObject(text) }.getOrNull() ?: return
            when (payload.optString("type")) {
                "ready" -> _state.update {
                    it.copy(phase = RoomAudioState.Phase.Connected)
                }

                "error" -> fail(
                    payload.optString("message").ifBlank {
                        appContext.getString(R.string.senses_audio_session_failed)
                    },
                )
            }
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            fail(t.message ?: appContext.getString(R.string.senses_audio_connection_failed))
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            if (stopped.get()) return
            fail(appContext.getString(R.string.senses_audio_closed))
        }
    }

    private companion object {
        /** 100 ms of pre-roll before the gate opens. */
        const val PRE_ROLL_FRAMES = 5

        val defaultClient: OkHttpClient = OkHttpClient.Builder()
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .pingInterval(20, TimeUnit.SECONDS)
            .build()
    }
}
