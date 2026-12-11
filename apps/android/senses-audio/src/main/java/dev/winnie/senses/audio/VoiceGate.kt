package dev.winnie.senses.audio

import kotlin.math.sqrt

/**
 * Hands-free speech gate for the phone's microphone.
 *
 * The call button is a toggle, not a hold: while it is on, this gate decides
 * which frames are speech. A frame at or above [threshold] opens the gate and
 * keeps it open for [hangoverMs] of quiet; only then does the phone stop
 * uploading and start playing the room again.
 *
 * The values are deliberately simple and local. A far-field camera microphone
 * would need a real VAD, but the phone is close to the speaker's mouth, and a
 * fixed RMS gate with a hangover is enough to keep the room from hearing the
 * phone's room playback.
 */
internal class VoiceGate(
    private val threshold: Double = DEFAULT_THRESHOLD,
    private val hangoverMs: Long = DEFAULT_HANGOVER_MS,
) {
    private var lastVoiceAt = Long.MIN_VALUE

    /** True while the frame belongs to speech or the speech hangover. */
    fun update(pcm: ByteArray, length: Int, nowMs: Long): Boolean {
        if (length < 2) return false
        if (rms(pcm, length) >= threshold) lastVoiceAt = nowMs
        return lastVoiceAt != Long.MIN_VALUE && nowMs - lastVoiceAt <= hangoverMs
    }

    fun reset() {
        lastVoiceAt = Long.MIN_VALUE
    }

    private fun rms(pcm: ByteArray, length: Int): Double {
        var sum = 0.0
        var index = 0
        var samples = 0
        while (index + 1 < length) {
            val sample = (
                (pcm[index].toInt() and 0xFF) or
                    (pcm[index + 1].toInt() shl 8)
                ).toShort()
            sum += sample.toDouble() * sample
            samples += 1
            index += 2
        }
        if (samples == 0) return 0.0
        return sqrt(sum / samples)
    }

    companion object {
        /** About -30 dBFS: above room noise, below normal speech. */
        const val DEFAULT_THRESHOLD = 700.0

        /** The room's speaker tail is over before the phone resumes playing. */
        const val DEFAULT_HANGOVER_MS = 500L
    }
}
