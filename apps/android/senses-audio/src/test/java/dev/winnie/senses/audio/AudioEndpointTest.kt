package dev.winnie.senses.audio

import org.junit.Assert.assertEquals
import org.junit.Test

class AudioEndpointTest {

    @Test
    fun httpBecomesWebSocket() {
        val endpoint = AudioEndpoint("http://192.168.1.38:8000", "token")

        assertEquals(
            "ws://192.168.1.38:8000/api/v1/senses/audio/ws?mode=listen",
            endpoint.webSocketUrl(AudioMode.LISTEN),
        )
        assertEquals(
            "ws://192.168.1.38:8000/api/v1/senses/audio/ws?mode=call",
            endpoint.webSocketUrl(AudioMode.CALL),
        )
    }

    @Test
    fun httpsBecomesSecureWebSocketAndTheTrailingSlashIsNormalised() {
        val endpoint = AudioEndpoint("https://winnie.example/", "token")

        assertEquals(
            "wss://winnie.example/api/v1/senses/audio/ws?mode=call",
            endpoint.webSocketUrl(AudioMode.CALL),
        )
    }

    @Test
    fun aFrameIsTwentyMillisecondsOfPcm() {
        assertEquals(16_000, Pcm.SAMPLE_RATE)
        assertEquals(1, Pcm.CHANNELS)
        assertEquals(2, Pcm.BYTES_PER_SAMPLE)
        assertEquals(20, Pcm.FRAME_MS)
        assertEquals(640, Pcm.FRAME_BYTES)
    }
}
