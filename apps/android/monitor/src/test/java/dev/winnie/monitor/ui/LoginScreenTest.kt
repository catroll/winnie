package dev.winnie.monitor.ui

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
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
 * Renders the real login composable in a Robolectric Android runtime. There is
 * no emulator on the build machine, so this is the UI smoke test: it catches a
 * broken theme, an unreadable layout resource or a Compose wiring mistake that
 * a successful APK build would not.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class LoginScreenTest {

    @get:Rule
    val compose = createComposeRule()

    private val state = mutableStateOf(LoginUiState(serverUrl = DEFAULT_SERVER_URL))
    private var submissions = 0

    private fun render() {
        compose.setContent {
            WinnieMonitorTheme {
                LoginScreen(
                    ui = state.value,
                    notice = null,
                    onServerUrlChange = { state.value = state.value.copy(serverUrl = it) },
                    onRegisterModeChange = {
                        state.value = state.value.copy(registerMode = it)
                    },
                    onUsernameChange = { state.value = state.value.copy(username = it) },
                    onPasswordChange = { state.value = state.value.copy(password = it) },
                    onRememberChange = { state.value = state.value.copy(remember = it) },
                    onSubmit = { submissions++ },
                )
            }
        }
    }

    @Test
    fun showsTheFormAndSubmitsWhatWasTyped() {
        render()

        compose.onNodeWithText("Winnie Monitor").assertIsDisplayed()
        compose.onNodeWithText("Sign in").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("remember").assertIsOn()

        compose.onNodeWithTag("username").performScrollTo().performTextInput("alice")
        compose.onNodeWithTag("password").performScrollTo().performTextInput("correct horse")
        compose.onNodeWithTag("submit").performScrollTo().performClick()

        assertEquals("alice", state.value.username)
        assertEquals("correct horse", state.value.password)
        assertEquals(1, submissions)
    }

    @Test
    fun registrationModeChangesTheButton() {
        render()

        compose.onNodeWithText("Create the first account")
            .performScrollTo()
            .performClick()

        compose.onNodeWithText("Create account").assertExists()
        compose.onNodeWithText("I already have an account").assertExists()
    }

    @Test
    fun theEyeIconRevealsAndHidesThePassword() {
        state.value = state.value.copy(password = "correct horse")
        render()

        compose.onNodeWithContentDescription("Show password").assertExists()
        compose.onNodeWithTag("passwordToggle").performClick()
        compose.onNodeWithContentDescription("Hide password").assertExists()
        compose.onNodeWithTag("password").assertTextContains("correct horse")
    }
}
