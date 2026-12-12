package dev.winnie.monitor.data

import dev.winnie.monitor.AppStrings
import dev.winnie.monitor.R
import dev.winnie.senses.audio.AudioEndpoint
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

data class Session(
    val serverUrl: String,
    val user: User,
)

sealed interface SessionState {
    data object Restoring : SessionState
    data class LoggedOut(
        val serverUrl: String,
        val message: String? = null,
    ) : SessionState

    data class LoggedIn(val session: Session) : SessionState
}

/**
 * Owns the bearer token and the one [MonitorApi] instance used by the signed-in
 * screens. Screens never build URLs or headers themselves.
 */
class SessionManager(
    private val tokenStore: TokenStore,
    private val settings: AppSettings,
    private val credentials: CredentialStore,
    private val endpoints: EndpointResolver = EndpointResolver(probe = { false }),
) {
    private val _state = MutableStateFlow<SessionState>(SessionState.Restoring)
    val state: StateFlow<SessionState> = _state.asStateFlow()

    private val restoreLock = Mutex()
    private var api: MonitorApi? = null
    private var bearerToken: String? = null

    /**
     * The base URL for this attempt. A stored URL that is neither deployment is
     * an explicit choice (a development server); otherwise the resolver picks
     * the direct name when it answers and the relay when it does not.
     */
    private suspend fun baseUrl(): String {
        val configured = normalizeServerUrl(settings.serverUrl)
        val explicit = configured != DIRECT_BASE_URL && configured != RELAY_BASE_URL
        val chosen = if (explicit) configured else endpoints.resolve().baseUrl
        if (chosen != settings.serverUrl) settings.serverUrl = chosen
        return chosen
    }

    suspend fun restore() {
        restoreLock.withLock {
            if (_state.value !is SessionState.Restoring) return
            // Reading the token decrypts it with the Keystore key.
            val token = withContext(Dispatchers.IO) { tokenStore.read() }
            val serverUrl = baseUrl()
            if (token == null) {
                _state.value = SessionState.LoggedOut(serverUrl)
                return
            }
            try {
                val candidate = MonitorApi(serverUrl, token)
                val user = candidate.me()
                api = candidate
                bearerToken = token
                _state.value = SessionState.LoggedIn(Session(serverUrl, user))
            } catch (e: UnauthorizedException) {
                tokenStore.clear()
                _state.value = SessionState.LoggedOut(
                    serverUrl,
                    AppStrings.get(R.string.session_expired),
                )
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // Keep the token: an unreachable server is not an invalid one.
                _state.value = SessionState.LoggedOut(
                    serverUrl,
                    AppStrings.get(R.string.session_restore_failed, e.friendlyMessage()),
                )
            }
        }
    }

    suspend fun login(
        serverUrl: String,
        username: String,
        password: String,
        remember: Boolean = true,
    ): Result<Unit> = authenticate(serverUrl, username, password, register = false, remember = remember)

    suspend fun register(
        serverUrl: String,
        username: String,
        password: String,
        remember: Boolean = true,
    ): Result<Unit> = authenticate(serverUrl, username, password, register = true, remember = remember)

    /**
     * Completes a tinyauth sign-in from the code the browser handed back.
     *
     * There is no password to remember, so any saved credentials are dropped:
     * the identity lives in tinyauth, not in this app's store.
     */
    suspend fun loginWithOidc(code: String): Result<Unit> {
        val normalized = baseUrl()
        val client = MonitorApi(normalized)
        return try {
            val token = client.exchangeOidcCode(code, OidcSignIn.REDIRECT_URI)
            withContext(Dispatchers.IO) {
                tokenStore.save(token.accessToken)
                credentials.clear()
            }
            settings.serverUrl = normalized
            api = MonitorApi(normalized, token.accessToken)
            bearerToken = token.accessToken
            _state.value = SessionState.LoggedIn(Session(normalized, token.user))
            Result.success(Unit)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    private suspend fun authenticate(
        serverUrl: String,
        username: String,
        password: String,
        register: Boolean,
        remember: Boolean,
    ): Result<Unit> {
        val normalized = normalizeServerUrl(serverUrl)
        val client = MonitorApi(normalized)
        return try {
            val token = if (register) {
                client.register(username, password)
            } else {
                client.login(username, password)
            }
            // Saving and remembering both seal with the Keystore key.
            withContext(Dispatchers.IO) {
                tokenStore.save(token.accessToken)
                // Only a successful sign-in is remembered: a typo must not
                // replace the credentials that used to work.
                if (remember) {
                    credentials.save(username, password)
                } else {
                    credentials.clear()
                }
            }
            settings.serverUrl = normalized
            api = MonitorApi(normalized, token.accessToken)
            bearerToken = token.accessToken
            _state.value = SessionState.LoggedIn(Session(normalized, token.user))
            Result.success(Unit)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** The watcher chose a different deployment; rebuild against it. */
    suspend fun adopt(endpoint: Endpoint) {
        if (normalizeServerUrl(settings.serverUrl) == endpoint.baseUrl) return
        settings.serverUrl = endpoint.baseUrl
        when (val state = _state.value) {
            is SessionState.LoggedIn -> {
                val token = bearerToken ?: return
                api = MonitorApi(endpoint.baseUrl, token)
                _state.value = SessionState.LoggedIn(state.session.copy(serverUrl = endpoint.baseUrl))
            }
            is SessionState.LoggedOut -> {
                _state.value = SessionState.LoggedOut(endpoint.baseUrl, state.message)
            }
            SessionState.Restoring -> Unit
        }
    }

    fun requireApi(): MonitorApi =
        api ?: throw IllegalStateException("No signed-in session")

    /** Where the live-audio WebSocket connects, or null when signed out. */
    fun audioEndpoint(): AudioEndpoint? {
        val token = bearerToken ?: return null
        return AudioEndpoint(settings.serverUrl, token)
    }

    suspend fun logout() {
        val client = api
        // Clear local state first: revoking the token must never make the user
        // wait on an unreachable server.
        tokenStore.clear()
        api = null
        bearerToken = null
        _state.value = SessionState.LoggedOut(settings.serverUrl)
        runCatching { client?.logout() }
    }

    /** Called when a request returns 401: the token is no longer valid. */
    fun onUnauthorized() {
        tokenStore.clear()
        api = null
        bearerToken = null
        _state.value = SessionState.LoggedOut(
            settings.serverUrl,
            AppStrings.get(R.string.session_expired),
        )
    }
}
