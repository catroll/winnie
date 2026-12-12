package dev.winnie.monitor.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.winnie.monitor.AppContainer
import dev.winnie.monitor.data.SessionState
import dev.winnie.monitor.ui.camera.MonitorHome
import dev.winnie.monitor.ui.login.LoginScreen
import dev.winnie.monitor.ui.login.SessionViewModel

@Composable
fun MonitorRoot(container: AppContainer) {
    val sessionViewModel: SessionViewModel = viewModel(
        factory = viewModelFactory {
            initializer {
                SessionViewModel(
                    sessions = container.sessions,
                    oidc = container.oidc,
                    oidcCodes = container.oidcCode,
                    consumeOidcCode = container::consumeOidcCode,
                    issuer = container::currentIssuer,
                )
            }
        },
    )
    val sessionState by sessionViewModel.sessionState.collectAsStateWithLifecycle()
    val loginUi by sessionViewModel.ui.collectAsStateWithLifecycle()

    when (val state = sessionState) {
        SessionState.Restoring -> LoadingScreen()

        is SessionState.LoggedOut -> {
            LoginScreen(
                ui = loginUi,
                notice = state.message,
                serverUrl = state.serverUrl,
                onSignIn = sessionViewModel::startOidc,
            )
        }

        is SessionState.LoggedIn -> MonitorHome(
            container = container,
            onSignOut = sessionViewModel::signOut,
        )
    }
}

@Composable
private fun LoadingScreen() {
    Box(
        modifier = Modifier.fillMaxSize(),
        contentAlignment = Alignment.Center,
    ) {
        CircularProgressIndicator()
    }
}
