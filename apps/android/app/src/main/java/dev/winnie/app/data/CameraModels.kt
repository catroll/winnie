package dev.winnie.app.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Wire models for `/api/v1/senses`, the room camera.
 *
 * The daemon states are plain words (`running`, `paused`, `away`, `still`,
 * `moving`); the screen translates them instead of the server, so the console
 * and the phone can word them differently.
 */

@Serializable
data class CameraStatus(
    val ok: Boolean = false,
    val camera: String = "",
    val people: Int = 0,
    val activity: String = "away",
    val resolution: String? = null,
    @SerialName("target_fps") val targetFps: Double? = null,
    @SerialName("detect_error") val detectError: String? = null,
    @SerialName("disk_free_bytes") val diskFreeBytes: Long? = null,
    @SerialName("minutes_saved") val minutesSaved: Int? = null,
    /** Wall clock of the newest delivered frame, local time without an offset. */
    @SerialName("last_frame_at") val lastFrameAt: String? = null,
)

@Serializable
data class CameraDay(
    val date: String,
    val segments: Int = 0,
    val bytes: Long = 0,
    val static: Int = 0,
)

@Serializable
data class CameraDayList(val days: List<CameraDay> = emptyList())

/** One recorded wall-clock minute; [start] is local time without an offset. */
@Serializable
data class CameraSegment(
    val file: String,
    val start: String,
    val frames: Int = 0,
    val bytes: Long = 0,
    @SerialName("max_score") val maxScore: Double? = null,
    /** Most people the detector saw in the minute; 0 on pre-detection entries. */
    val people: Int = 0,
    val complete: Boolean = true,
    val static: Boolean = false,
)

@Serializable
data class CameraSegmentList(val segments: List<CameraSegment> = emptyList())
