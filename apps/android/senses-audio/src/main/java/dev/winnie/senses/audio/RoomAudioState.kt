package dev.winnie.senses.audio

data class RoomAudioState(
    val phase: Phase = Phase.Idle,
    val talking: Boolean = false,
    val muted: Boolean = false,
    val elapsedSeconds: Long = 0,
    val error: String? = null,
) {
    enum class Phase {
        Idle,
        Connecting,
        Connected,
        Ended,
        Error,
    }
}
