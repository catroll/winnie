package dev.winnie.senses.audio

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import androidx.core.content.ContextCompat

/**
 * The phone end of the call: one AudioTrack for the room, one AudioRecord for
 * the microphone, and the audio-mode/focus bookkeeping around them.
 *
 * Focus is requested for the whole session.  Losing it is not a silent duck:
 * the call is over, because continuing to hold the microphone while another
 * app believes it has audio is the one thing a call must not do.
 */
@Suppress("DEPRECATION") // speakerphone and the in-call mode are the API-26 route
internal class AndroidAudioEngine(
    context: Context,
    private val mode: AudioMode,
    private val onFocusLost: () -> Unit,
) {
    private val appContext = context.applicationContext
    private val audioManager =
        context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val previousMode = audioManager.mode
    private val previousSpeaker = audioManager.isSpeakerphoneOn

    private var focusRequest: AudioFocusRequest? = null
    private var track: AudioTrack? = null
    private var record: AudioRecord? = null
    private var echoCanceller: AcousticEchoCanceler? = null
    private var started = false
    private var routed = false

    private val attributes: AudioAttributes = AudioAttributes.Builder()
        .setUsage(
            if (mode == AudioMode.CALL) {
                AudioAttributes.USAGE_VOICE_COMMUNICATION
            } else {
                AudioAttributes.USAGE_MEDIA
            },
        )
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()

    @Synchronized
    fun start() {
        if (started) return
        if (
            mode == AudioMode.CALL &&
            ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.RECORD_AUDIO,
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            throw SecurityException("RECORD_AUDIO is not granted")
        }
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes)
            .setWillPauseWhenDucked(false)
            .setOnAudioFocusChangeListener { change ->
                if (
                    change == AudioManager.AUDIOFOCUS_LOSS ||
                    change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                ) {
                    onFocusLost()
                }
            }
            .build()
        if (audioManager.requestAudioFocus(request) !=
            AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        ) {
            throw IllegalStateException("the microphone is in use by another app")
        }
        focusRequest = request

        if (mode == AudioMode.CALL) {
            @Suppress("DEPRECATION")
            audioManager.mode = AudioManager.MODE_IN_COMMUNICATION
            @Suppress("DEPRECATION")
            audioManager.isSpeakerphoneOn = true
            routed = true
        }

        val track = AudioTrack.Builder()
            .setAudioAttributes(attributes)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(Pcm.SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(
                maxOf(
                    AudioTrack.getMinBufferSize(
                        Pcm.SAMPLE_RATE,
                        AudioFormat.CHANNEL_OUT_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                    ),
                    Pcm.FRAME_BYTES * 8,
                ),
            )
            .build()
        if (track.state != AudioTrack.STATE_INITIALIZED) {
            track.release()
            release()
            throw IllegalStateException("the speaker is not available")
        }
        try {
            track.play()
        } catch (e: Exception) {
            track.release()
            release()
            throw e
        }
        this.track = track

        if (mode == AudioMode.CALL) {
            val record = AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                Pcm.SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(
                    AudioRecord.getMinBufferSize(
                        Pcm.SAMPLE_RATE,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                    ),
                    Pcm.FRAME_BYTES * 8,
                ),
            )
            if (record.state != AudioRecord.STATE_INITIALIZED) {
                record.release()
                release()
                throw IllegalStateException("the microphone is not available")
            }
            if (AcousticEchoCanceler.isAvailable()) {
                echoCanceller = AcousticEchoCanceler.create(record.audioSessionId)
                    ?.apply { enabled = true }
            }
            try {
                record.startRecording()
            } catch (e: Exception) {
                echoCanceller?.release()
                echoCanceller = null
                record.release()
                release()
                throw e
            }
            this.record = record
        }
        started = true
    }

    @Synchronized
    fun write(frame: ByteArray): Boolean {
        val track = track ?: return false
        return track.write(frame, 0, frame.size, AudioTrack.WRITE_BLOCKING) >= 0
    }

    @Synchronized
    fun read(buffer: ByteArray): Int {
        val record = record ?: return 0
        return record.read(buffer, 0, buffer.size)
    }

    @Synchronized
    fun release() {
        record?.let {
            runCatching { it.stop() }
            it.release()
        }
        record = null
        echoCanceller?.release()
        echoCanceller = null
        track?.let {
            runCatching { it.stop() }
            it.release()
        }
        track = null
        releaseFocus()
        if (routed) {
            @Suppress("DEPRECATION")
            audioManager.mode = previousMode
            @Suppress("DEPRECATION")
            audioManager.isSpeakerphoneOn = previousSpeaker
            routed = false
        }
        started = false
    }

    private fun releaseFocus() {
        focusRequest?.let { audioManager.abandonAudioFocusRequest(it) }
        focusRequest = null
    }
}
