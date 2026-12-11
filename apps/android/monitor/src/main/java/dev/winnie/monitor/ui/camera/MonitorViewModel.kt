package dev.winnie.monitor.ui.camera

import android.graphics.BitmapFactory
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.winnie.monitor.data.CameraDay
import dev.winnie.monitor.data.CameraSegment
import dev.winnie.monitor.data.CameraStatus
import dev.winnie.monitor.data.SessionManager
import dev.winnie.monitor.data.UnauthorizedException
import dev.winnie.monitor.data.friendlyMessage
import java.io.File
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class MonitorUiState(
    val status: CameraStatus? = null,
    val days: List<CameraDay> = emptyList(),
    val day: String? = null,
    val segments: List<CameraSegment> = emptyList(),
    val loadingDays: Boolean = true,
    val loadingSegments: Boolean = false,
    val frame: ImageBitmap? = null,
    val frameError: String? = null,
    val clipBusy: Boolean = false,
    /** A downloaded clip, ready for the player, and the minute it belongs to. */
    val playing: File? = null,
    val playingSegment: CameraSegment? = null,
    val monitoringBusy: Boolean = false,
    val error: String? = null,
)

/**
 * State for the monitor screen.
 *
 * Live view polls one JPEG at a time; the loop is started and stopped by the
 * screen's lifecycle so putting the phone down stops both the decoding and the
 * network traffic.
 */
class MonitorViewModel(
    private val sessions: SessionManager,
    private val clipDir: File,
) : ViewModel() {

    private val _state = MutableStateFlow(MonitorUiState())
    val state: StateFlow<MonitorUiState> = _state.asStateFlow()

    private var liveJob: Job? = null
    private var statusJob: Job? = null
    private var segmentsJob: Job? = null
    private var clipJob: Job? = null
    private var daysJob: Job? = null

    init {
        refresh()
    }

    fun refresh() {
        loadStatus()
        loadDays()
    }

    private fun loadStatus() {
        viewModelScope.launch { fetchStatus() }
    }

    /** Read the daemon state once; the live loop repeats it on a timer. */
    private suspend fun fetchStatus() {
        try {
            val status = sessions.requireApi().cameraStatus()
            _state.update { it.copy(status = status, error = null) }
        } catch (e: UnauthorizedException) {
            sessions.onUnauthorized()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(error = e.friendlyMessage()) }
        }
    }

    /**
     * Turn monitoring off or on.
     *
     * Off means the daemon releases the camera: nothing is recorded and nobody
     * can watch, which is what the owner expects from a privacy switch. The
     * device takes a moment to settle, so the state is read again afterwards
     * instead of trusting the transitional reply.
     */
    fun toggleMonitoring() {
        val turningOff = _state.value.status?.camera != "paused"
        viewModelScope.launch {
            _state.update { it.copy(monitoringBusy = true, error = null) }
            try {
                val status = if (turningOff) {
                    sessions.requireApi().cameraPause()
                } else {
                    sessions.requireApi().cameraResume()
                }
                _state.update {
                    it.copy(
                        status = status,
                        monitoringBusy = false,
                        frame = if (turningOff) null else it.frame,
                        frameError = null,
                    )
                }
                if (turningOff) stopLive() else startLive()
                delay(1_500)
                fetchStatus()
            } catch (e: UnauthorizedException) {
                sessions.onUnauthorized()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(monitoringBusy = false, error = e.friendlyMessage()) }
            }
        }
    }

    private fun loadDays() {
        daysJob?.cancel()
        daysJob = viewModelScope.launch {
            _state.update { it.copy(loadingDays = true) }
            try {
                val days = sessions.requireApi().cameraDays().days
                val selected = _state.value.day?.takeIf { day -> days.any { it.date == day } }
                    ?: days.firstOrNull()?.date
                _state.update { it.copy(days = days, day = selected, loadingDays = false) }
                // Reload the selected day too: coming back after a recording
                // finished should show the new minute.
                if (selected != null) {
                    loadSegments(selected)
                }
            } catch (e: UnauthorizedException) {
                sessions.onUnauthorized()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loadingDays = false, error = e.friendlyMessage()) }
            }
        }
    }

    fun selectDay(day: String) {
        if (_state.value.day == day) return
        // The player is still holding the previous day's file; showing it under
        // a new day's chip would mislabel the recording.
        _state.update {
            it.copy(day = day, segments = emptyList(), playing = null, playingSegment = null)
        }
        loadSegments(day)
    }

    private fun loadSegments(day: String) {
        segmentsJob?.cancel()
        segmentsJob = viewModelScope.launch {
            _state.update { it.copy(loadingSegments = true) }
            try {
                val segments = sessions.requireApi().cameraSegments(day).segments
                _state.update {
                    it.copy(segments = segments, loadingSegments = false, error = null)
                }
            } catch (e: UnauthorizedException) {
                sessions.onUnauthorized()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loadingSegments = false, error = e.friendlyMessage()) }
            }
        }
    }

    fun startLive() {
        if (liveJob?.isActive != true) {
            liveJob = viewModelScope.launch {
                while (isActive) {
                    if (_state.value.status?.camera == "paused") {
                        delay(500)
                        continue
                    }
                    try {
                        val bytes = sessions.requireApi().cameraSnapshot()
                        // A 2K JPEG decoded on the main thread would stutter the
                        // very picture it is updating.
                        val bitmap = withContext(Dispatchers.Default) {
                            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                        }
                        if (bitmap != null) {
                            _state.update {
                                it.copy(frame = bitmap.asImageBitmap(), frameError = null)
                            }
                        }
                    } catch (e: UnauthorizedException) {
                        sessions.onUnauthorized()
                        return@launch
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        _state.update { it.copy(frameError = e.friendlyMessage()) }
                    }
                    delay(500)
                }
            }
        }
        if (statusJob?.isActive != true) {
            statusJob = viewModelScope.launch {
                while (isActive) {
                    fetchStatus()
                    delay(2_000)
                }
            }
        }
    }

    fun stopLive() {
        liveJob?.cancel()
        liveJob = null
        statusJob?.cancel()
        statusJob = null
    }

    /**
     * Fetch one clip and hand the player a local file.
     *
     * A minute is well under a megabyte, so downloading it is simpler and more
     * reliable than giving the player a remote URL with an Authorization header,
     * which `VideoView` supports unevenly across ROMs.
     */
    fun play(segment: CameraSegment) {
        val day = _state.value.day ?: return
        val name = segment.file.substringAfterLast('/')
        clipJob?.cancel()
        clipJob = viewModelScope.launch {
            _state.update { it.copy(clipBusy = true, error = null) }
            try {
                val bytes = sessions.requireApi().cameraClip(day, name)
                val file = withContext(Dispatchers.IO) {
                    clipDir.mkdirs()
                    File(clipDir, "$day-${name.removeSuffix(".mkv")}.mp4")
                        .apply { writeBytes(bytes) }
                        .also { pruneClipCache(it) }
                }
                _state.update {
                    it.copy(clipBusy = false, playing = file, playingSegment = segment)
                }
            } catch (e: UnauthorizedException) {
                sessions.onUnauthorized()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(clipBusy = false, error = e.friendlyMessage()) }
            }
        }
    }

    /**
     * A wall tablet can be left on the history screen for hours, so the cache
     * must not grow with every minute played. Keep the newest dozen files.
     */
    private fun pruneClipCache(current: File) {
        val files = clipDir.listFiles { file -> file.isFile && file.extension == "mp4" }
            .orEmpty()
            .sortedByDescending { it.lastModified() }
        files.drop(MAX_CACHED_CLIPS).forEach { old ->
            if (old != current) old.delete()
        }
    }

    fun stopPlayback() {
        _state.update { it.copy(playing = null, playingSegment = null) }
    }

    fun dismissError() {
        _state.update { it.copy(error = null) }
    }

    override fun onCleared() {
        stopLive()
    }

    private companion object {
        const val MAX_CACHED_CLIPS = 12
    }
}
