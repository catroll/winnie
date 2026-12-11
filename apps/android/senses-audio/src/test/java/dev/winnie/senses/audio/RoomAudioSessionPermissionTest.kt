package dev.winnie.senses.audio

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * The one branch that can be proved without a microphone: a call refuses to
 * start when the permission is missing, instead of opening an AudioRecord that
 * the system would silently feed silence.
 */
@RunWith(RobolectricTestRunner::class)
class RoomAudioSessionPermissionTest {

    @Test
    fun aCallWithoutTheMicrophonePermissionFailsWithAReason() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val session = RoomAudioSession(
            context,
            AudioEndpoint("http://127.0.0.1:8000", "token"),
            AudioMode.CALL,
        )
        session.start()

        val state = withTimeout(5_000) {
            session.state.first { it.phase == RoomAudioState.Phase.Error }
        }

        assertTrue(state.error.toString().contains("Microphone permission"))
        session.stop()
    }
}
