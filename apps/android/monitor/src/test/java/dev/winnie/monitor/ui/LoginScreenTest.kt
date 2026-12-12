package dev.winnie.monitor.ui

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dev.winnie.monitor.data.DEFAULT_SERVER_URL
import dev.winnie.monitor.ui.login.LoginScreen
import dev.winnie.monitor.ui.login.LoginUiState
import dev.winnie.monitor.ui.theme.WinnieMonitorTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.GraphicsMode

/**
 * The monitor login is one button now: it must ask for the tinyauth URL, not
 * collect a password.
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
            WinnieMonitorTheme {
                LoginScreen(
                    ui = state.value,
                    notice = notice,
                    serverUrl = "https://eqr.hosts.d3v.cn",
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

        compose.onNodeWithText("Ciwo Monitor").assertIsDisplayed()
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
