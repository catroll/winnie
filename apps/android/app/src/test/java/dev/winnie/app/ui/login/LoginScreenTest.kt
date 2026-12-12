package dev.winnie.app.ui.login

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dev.winnie.app.data.DEFAULT_SERVER_URL
import dev.winnie.app.ui.theme.WinnieTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.GraphicsMode

/**
 * Renders the real login composable in a Robolectric Android runtime: there is
 * no emulator on the build machine, so this is the UI smoke test.
 *
 * The screen has one control now — the sign-in button — and the test proves it
 * asks for the tinyauth URL instead of submitting a password.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class LoginScreenTest {

    @get:Rule
    val compose = createComposeRule()

    private val state = mutableStateOf(LoginUiState())
    private var signIns = 0

    private fun render(notice: String? = null) {
        compose.setContent {
            WinnieTheme {
                LoginScreen(
                    ui = state.value,
                    notice = notice,
                    serverUrl = DEFAULT_SERVER_URL,
                    onSignIn = {
                        signIns += 1
                        "https://auth.example/authorize?state=s"
                    },
                )
            }
        }
    }

    @Test
    fun signInButtonStartsTheBrowserFlow() {
        render()

        compose.onNodeWithText("Winnie").assertIsDisplayed()
        compose.onNodeWithText(DEFAULT_SERVER_URL).assertIsDisplayed()
        compose.onNodeWithTag("signIn").performClick()

        assertEquals(1, signIns)
    }

    @Test
    fun anErrorIsShown() {
        state.value = LoginUiState(error = "tinyauth rejected this sign-in")
        render()

        compose.onNodeWithText("tinyauth rejected this sign-in").assertIsDisplayed()
    }
}
