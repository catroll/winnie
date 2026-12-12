package dev.winnie.monitor

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import dev.winnie.monitor.ui.MonitorRoot
import dev.winnie.monitor.ui.theme.WinnieMonitorTheme

class MainActivity : ComponentActivity() {

    private lateinit var container: AppContainer

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        container = (application as MonitorApplication).container
        // A redirect from the tinyauth sign-in starts the process or reuses it.
        container.acceptOidcRedirect(intent)
        setContent {
            WinnieMonitorTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    MonitorRoot(container)
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        container.startEndpointWatch()
    }

    override fun onStop() {
        container.stopEndpointWatch()
        super.onStop()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        container.acceptOidcRedirect(intent)
    }
}
