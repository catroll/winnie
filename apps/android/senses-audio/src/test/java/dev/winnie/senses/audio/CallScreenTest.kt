package dev.winnie.senses.audio

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dev.winnie.senses.audio.ui.CallScreen
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class CallScreenTest {

    @get:Rule
    val compose = createComposeRule()

    private var muted = 0
    private var ended = 0

    private fun render(state: RoomAudioState) {
        compose.setContent {
            CallScreen(
                state = state,
                onTalkStart = {},
                onTalkEnd = {},
                onToggleMute = { muted++ },
                onEnd = { ended++ },
            )
        }
    }

    @Test
    fun aConnectedCallShowsTheHoldButton() {
        render(RoomAudioState(phase = RoomAudioState.Phase.Connected, elapsedSeconds = 65))

        compose.onNodeWithText("Connected to the room").assertIsDisplayed()
        compose.onNodeWithText("Hold to talk").assertIsDisplayed()
        compose.onNodeWithText("01:05").assertIsDisplayed()
        compose.onNodeWithTag("callTalk").assertIsDisplayed()
    }

    @Test
    fun anErrorShowsTheReasonAndStillLetsTheOwnerHangUp() {
        render(
            RoomAudioState(
                phase = RoomAudioState.Phase.Error,
                error = "monitoring is off",
            ),
        )

        compose.onNodeWithText("monitoring is off").assertIsDisplayed()
        compose.onNodeWithText("End call").performClick()
        assertEquals(1, ended)
    }

    @Test
    fun muteAndHangUpCallBack() {
        render(RoomAudioState(phase = RoomAudioState.Phase.Connected))

        compose.onNodeWithText("Mute room").performClick()
        assertEquals(1, muted)
        compose.onNodeWithText("End call").performClick()
        assertEquals(1, ended)
    }
}
