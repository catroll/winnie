package dev.winnie.senses.audio

enum class AudioMode(val wire: String) {
    /** Hear the room; the phone sends no audio. */
    LISTEN("listen"),

    /** A call: hear the room, and upload the microphone while talking. */
    CALL("call"),
}

/**
 * Where one audio session connects.
 *
 * The bearer token is the same session token as the rest of the API; the
 * WebSocket handshake carries it in the Authorization header, which OkHttp can
 * set even though a browser cannot.
 */
data class AudioEndpoint(
    val serverUrl: String,
    val token: String,
) {
    fun webSocketUrl(mode: AudioMode): String {
        val root = serverUrl.trim().trimEnd('/')
        val ws = when {
            root.startsWith("https://") -> "wss://" + root.removePrefix("https://")
            root.startsWith("http://") -> "ws://" + root.removePrefix("http://")
            else -> root
        }
        return "$ws/api/v1/senses/audio/ws?mode=${mode.wire}"
    }
}
