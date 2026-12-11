package dev.winnie.senses.audio

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dev.winnie.senses.audio.ui.CallBar
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class CallBarTest {

    @get:Rule
    val compose = createComposeRule()

    private var toggles = 0

    private fun render(state: RoomAudioState, active: Boolean) {
        compose.setContent {
            CallBar(state = state, active = active, onToggle = { toggles++ })
        }
    }

    @Test
    fun theInactiveBarInvitesOneTap() {
        render(RoomAudioState(), active = false)

        compose.onNodeWithText("Call").assertIsDisplayed()
        compose.onNodeWithText("Tap to talk hands-free").assertIsDisplayed()
        compose.onNodeWithTag("callToggle").performClick()
        assertEquals(1, toggles)
    }

    @Test
    fun anActiveCallShowsItsStatusAndEndsWithTheSameButton() {
        render(
            RoomAudioState(
                phase = RoomAudioState.Phase.Connected,
                elapsedSeconds = 65,
            ),
            active = true,
        )

        compose.onNodeWithText("End call").assertIsDisplayed()
        compose.onNodeWithText("Connected to the room").assertIsDisplayed()
        compose.onNodeWithText("01:05").assertIsDisplayed()
        compose.onNodeWithTag("callToggle").performClick()
        assertEquals(1, toggles)
    }

    @Test
    fun handsFreeSpeechIsVisible() {
        render(
            RoomAudioState(
                phase = RoomAudioState.Phase.Connected,
                talking = true,
            ),
            active = true,
        )
        compose.onNodeWithText("Talking…").assertIsDisplayed()
    }

    @Test
    fun anErrorIsNotHidden() {
        render(
            RoomAudioState(
                phase = RoomAudioState.Phase.Error,
                error = "monitoring is off",
            ),
            active = true,
        )
        compose.onNodeWithText("The call failed").assertIsDisplayed()
        compose.onNodeWithText("monitoring is off").assertIsDisplayed()
    }
}
