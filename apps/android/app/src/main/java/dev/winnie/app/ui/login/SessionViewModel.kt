package dev.winnie.app.ui.login

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.winnie.app.data.OidcSignIn
import dev.winnie.app.data.SessionManager
import dev.winnie.app.data.SessionState
import dev.winnie.app.data.friendlyMessage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class LoginUiState(
    val submitting: Boolean = false,
    val error: String? = null,
)

class SessionViewModel(
    private val sessions: SessionManager,
    private val oidc: OidcSignIn,
    oidcCodes: StateFlow<String?>,
    private val consumeOidcCode: () -> Unit,
    private val issuer: () -> String,
) : ViewModel() {

    val sessionState: StateFlow<SessionState> = sessions.state

    private val _ui = MutableStateFlow(LoginUiState())
    val ui: StateFlow<LoginUiState> = _ui.asStateFlow()

    init {
        viewModelScope.launch { sessions.restore() }
        viewModelScope.launch {
            oidcCodes.collect { code ->
                if (code == null) return@collect
                consumeOidcCode()
                completeOidc(code)
            }
        }
    }

    /** The URL to open for a tinyauth sign-in, or null when it cannot be built. */
    fun startOidc(): String? = runCatching { oidc.authorizationUrl(issuer()) }.getOrNull()

    /**
     * The browser returned a code. Its exchange is one short request, and a
     * failure lands in the same error slot the button shows.
     */
    private fun completeOidc(code: String) {
        if (_ui.value.submitting) return
        _ui.update { it.copy(submitting = true, error = null) }
        viewModelScope.launch {
            val result = sessions.loginWithOidc(code)
            _ui.update {
                it.copy(submitting = false, error = result.exceptionOrNull()?.friendlyMessage())
            }
        }
    }

    fun signOut() {
        viewModelScope.launch { sessions.logout() }
    }
}
