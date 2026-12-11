package dev.winnie.monitor

import android.content.Context
import android.content.Intent
import dev.winnie.monitor.data.AppSettings
import dev.winnie.monitor.data.CredentialStore
import dev.winnie.monitor.data.KeystoreSecretBox
import dev.winnie.monitor.data.OidcSignIn
import dev.winnie.monitor.data.OidcStateStore
import dev.winnie.monitor.data.SessionManager
import dev.winnie.monitor.data.TokenStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Manual dependency container. The app has one graph and no annotation
 * processor, so construction lives here instead of behind a DI framework.
 */
class AppContainer(context: Context) {

    private val appContext = context.applicationContext

    val settings = AppSettings(appContext)

    // One Keystore box for every saved secret, so the token and the remembered
    // credentials share one key rather than creating a second Keystore alias.
    private val secretBox = KeystoreSecretBox()
    val tokenStore = TokenStore(appContext, secretBox)
    val credentials = CredentialStore(appContext, secretBox)
    val sessions = SessionManager(tokenStore, settings, credentials)

    /** tinyauth's authorization-code flow; the API redeems the code. */
    val oidc = OidcSignIn(object : OidcStateStore {
        override fun read(): String? = settings.pendingOidcState
        override fun write(value: String?) {
            settings.pendingOidcState = value
        }
    })

    private val _oidcCode = MutableStateFlow<String?>(null)

    /** The code a browser redirect delivered, waiting for the login screen. */
    val oidcCode: StateFlow<String?> = _oidcCode.asStateFlow()

    /** True when [intent] was our OAuth redirect and its code was accepted. */
    fun acceptOidcRedirect(intent: Intent?): Boolean {
        val code = oidc.codeFromRedirect(intent?.data?.toString()) ?: return false
        _oidcCode.value = code
        return true
    }

    fun consumeOidcCode() {
        _oidcCode.value = null
    }
}
