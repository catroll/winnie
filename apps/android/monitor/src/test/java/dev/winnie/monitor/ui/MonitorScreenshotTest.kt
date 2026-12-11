package dev.winnie.monitor.ui

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import dev.winnie.monitor.data.CameraStatus
import dev.winnie.monitor.data.DEFAULT_SERVER_URL
import dev.winnie.monitor.ui.camera.LiveContent
import dev.winnie.monitor.ui.camera.MonitorUiState
import dev.winnie.monitor.ui.login.LoginScreen
import dev.winnie.monitor.ui.login.LoginUiState
import dev.winnie.monitor.ui.theme.WinnieMonitorTheme
import dev.winnie.senses.audio.RoomAudioState
import dev.winnie.senses.audio.ui.CallScreen
import java.io.File
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Renders the monitor layouts at 360×800 dp and writes PNGs under
 * `monitor/build/screenshots/`.
 *
 * There is no emulator on the build machine, so this is the only way to look at
 * what the screen actually looks like — and in particular to confirm the live
 * frame's overlays and the history-less first view still fit. The test asserts
 * nothing about pixels; it is a rendering aid, and the images are gitignored
 * with the rest of `build/`.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w360dp-h800dp-xhdpi")
class MonitorScreenshotTest {

    @get:Rule
    val compose = createComposeRule()

    private fun capture(name: String) {
        compose.waitForIdle()
        val bitmap = compose.onRoot().captureToImage().asAndroidBitmap()
        val dir = File("build/screenshots").apply { mkdirs() }
        File(dir, "$name.png").outputStream().use { stream ->
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, stream)
        }
    }

    @Test
    fun login() {
        compose.setContent {
            WinnieMonitorTheme {
                LoginScreen(
                    ui = LoginUiState(serverUrl = DEFAULT_SERVER_URL),
                    notice = null,
                    onServerUrlChange = {},
                    onRegisterModeChange = {},
                    onUsernameChange = {},
                    onPasswordChange = {},
                    onRememberChange = {},
                    onSubmit = {},
                )
            }
        }
        capture("monitor-login")
    }

    @Test
    fun liveView() {
        val state = MonitorUiState(
            status = CameraStatus(
                ok = true,
                camera = "running",
                people = 2,
                activity = "moving",
                diskFreeBytes = 42L * 1024 * 1024 * 1024,
                minutesSaved = 321,
                lastFrameAt = "2026-12-11T22:30:04",
            ),
            frame = placeholderFrame().asImageBitmap(),
        )
        compose.setContent {
            WinnieMonitorTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    LiveContent(
                        state = state,
                        audioError = null,
                        modifier = Modifier.fillMaxSize(),
                        onToggleMonitoring = {},
                    )
                }
            }
        }
        capture("monitor-live")
    }

    @Test
    fun callScreen() {
        compose.setContent {
            WinnieMonitorTheme {
                CallScreen(
                    state = RoomAudioState(
                        phase = RoomAudioState.Phase.Connected,
                        elapsedSeconds = 65,
                    ),
                    onTalkStart = {},
                    onTalkEnd = {},
                    onToggleMute = {},
                    onEnd = {},
                )
            }
        }
        capture("monitor-call")
    }

    /** A room-like gradient so the frame overlays are readable in the PNG. */
    private fun placeholderFrame(): Bitmap {
        val bitmap = Bitmap.createBitmap(640, 480, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(Color.rgb(32, 38, 45))
        val paint = Paint().apply { color = Color.rgb(74, 88, 102) }
        canvas.drawRect(80f, 220f, 560f, 460f, paint)
        paint.color = Color.rgb(140, 165, 185)
        canvas.drawCircle(320f, 180f, 70f, paint)
        return bitmap
    }
}
