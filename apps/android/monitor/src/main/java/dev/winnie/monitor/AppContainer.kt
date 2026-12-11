package dev.winnie.monitor

import android.content.Context
import dev.winnie.monitor.data.AppSettings
import dev.winnie.monitor.data.CredentialStore
import dev.winnie.monitor.data.KeystoreSecretBox
import dev.winnie.monitor.data.SessionManager
import dev.winnie.monitor.data.TokenStore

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
}
