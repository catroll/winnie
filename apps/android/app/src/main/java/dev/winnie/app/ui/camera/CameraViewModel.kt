package dev.winnie.app.ui.camera

import android.graphics.BitmapFactory
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.winnie.app.data.CameraDay
import dev.winnie.app.data.CameraSegment
import dev.winnie.app.data.CameraStatus
import dev.winnie.app.data.SessionManager
import dev.winnie.app.data.UnauthorizedException
import dev.winnie.app.data.friendlyMessage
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

data class CameraUiState(
    val status: CameraStatus? = null,
    val days: List<CameraDay> = emptyList(),
    val day: String? = null,
    val segments: List<CameraSegment> = emptyList(),
    val loadingDays: Boolean = true,
    val loadingSegments: Boolean = false,
    val frame: ImageBitmap? = null,
    val frameError: String? = null,
    val clipBusy: Boolean = false,
    /** A downloaded clip, ready for the player. */
    val playing: File? = null,
    val error: String? = null,
)

/**
 * State for the camera tab.
 *
 * Live view polls one JPEG at a time; the loop is started and stopped by the
 * screen's lifecycle so switching tabs does not keep the camera image decoding
 * in the background.
 */
class CameraViewModel(
    private val sessions: SessionManager,
    private val clipDir: File,
) : ViewModel() {

    private val _state = MutableStateFlow(CameraUiState())
    val state: StateFlow<CameraUiState> = _state.asStateFlow()

    private var liveJob: Job? = null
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
        viewModelScope.launch {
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
                // Reload the selected day too: coming back to the tab after a
                // recording finished should show the new minute.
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
        _state.update { it.copy(day = day, segments = emptyList()) }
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
        if (liveJob?.isActive == true) return
        liveJob = viewModelScope.launch {
            while (isActive) {
                try {
                    val bytes = sessions.requireApi().cameraSnapshot()
                    val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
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

    fun stopLive() {
        liveJob?.cancel()
        liveJob = null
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
                }
                _state.update { it.copy(clipBusy = false, playing = file) }
            } catch (e: UnauthorizedException) {
                sessions.onUnauthorized()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(clipBusy = false, error = e.friendlyMessage()) }
            }
        }
    }

    fun stopPlayback() {
        _state.update { it.copy(playing = null) }
    }

    fun dismissError() {
        _state.update { it.copy(error = null) }
    }

    override fun onCleared() {
        stopLive()
        super.onCleared()
    }
}
