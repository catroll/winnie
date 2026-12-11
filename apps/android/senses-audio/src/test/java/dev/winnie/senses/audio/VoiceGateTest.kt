package dev.winnie.senses.audio

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceGateTest {

    private val gate = VoiceGate(threshold = 700.0, hangoverMs = 500)

    private fun frame(amplitude: Int, samples: Int = 320): ByteArray {
        val bytes = ByteArray(samples * 2)
        for (index in 0 until samples) {
            val value = amplitude
            bytes[index * 2] = (value and 0xFF).toByte()
            bytes[index * 2 + 1] = ((value shr 8) and 0xFF).toByte()
        }
        return bytes
    }

    @Test
    fun silenceKeepsTheGateClosed() {
        assertFalse(gate.update(frame(0), 640, nowMs = 1_000))
        assertFalse(gate.update(frame(300), 640, nowMs = 1_020))
    }

    @Test
    fun speechOpensTheGateAndTheHangoverKeepsItOpen() {
        assertTrue(gate.update(frame(1_500), 640, nowMs = 1_000))
        assertTrue(gate.update(frame(0), 640, nowMs = 1_200))
        assertTrue(gate.update(frame(0), 640, nowMs = 1_499))
        assertFalse(gate.update(frame(0), 640, nowMs = 1_501))
    }

    @Test
    fun aQuietVoiceUnderTheThresholdDoesNotOpenIt() {
        assertFalse(gate.update(frame(500), 640, nowMs = 1_000))
    }

    @Test
    fun resetForgetsAnOpenGate() {
        assertTrue(gate.update(frame(2_000), 640, nowMs = 1_000))
        gate.reset()
        assertFalse(gate.update(frame(0), 640, nowMs = 1_100))
    }
}
