package dev.winnie.senses.audio

/**
 * The one format both directions use: 16 kHz mono signed 16-bit PCM.
 *
 * It is what the camera microphone produces, what `parec`/`pacat` carry without
 * a container, and what Android's AudioRecord and AudioTrack accept directly.
 * A 20 ms frame is 640 bytes; the server and the daemon also use that size so
 * latency does not depend on a larger buffer someone chose elsewhere.
 */
internal object Pcm {
    const val SAMPLE_RATE = 16_000
    const val CHANNELS = 1
    const val BYTES_PER_SAMPLE = 2
    const val FRAME_MS = 20
    const val FRAME_BYTES = SAMPLE_RATE * BYTES_PER_SAMPLE * FRAME_MS / 1000

    /** About four seconds of room audio; beyond that it is no longer live. */
    const val MAX_QUEUED_FRAMES = 200
}
