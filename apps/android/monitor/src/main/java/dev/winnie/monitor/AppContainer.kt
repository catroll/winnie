package dev.winnie.monitor

import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import dev.winnie.monitor.data.AppSettings
import dev.winnie.monitor.data.CredentialStore
import dev.winnie.monitor.data.EndpointResolver
import dev.winnie.monitor.data.EndpointWatcher
import dev.winnie.monitor.data.KeystoreSecretBox
import dev.winnie.monitor.data.OidcSignIn
import dev.winnie.monitor.data.OidcStateStore
import dev.winnie.monitor.data.SessionManager
import dev.winnie.monitor.data.TokenStore
import dev.winnie.monitor.data.issuerFor
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request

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

    /**
     * The direct deployment wins whenever it answers; the relay is only used
     * when the direct name is unreachable. `/healthz` needs no credential and
     * every deployment serves it.
     */
    val endpoints = EndpointResolver(probe = ::probeHealth)

    val sessions = SessionManager(tokenStore, settings, credentials, endpoints)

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

    private val probeClient = OkHttpClient.Builder()
        .connectTimeout(1_500, TimeUnit.MILLISECONDS)
        .readTimeout(1_500, TimeUnit.MILLISECONDS)
        .callTimeout(2_500, TimeUnit.MILLISECONDS)
        .build()

    private suspend fun probeHealth(base: String): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            val request = Request.Builder().url("$base/healthz").get().build()
            probeClient.newCall(request).execute().use { it.code == 200 }
        }.getOrDefault(false)
    }

    /** The issuer that belongs to the deployment currently in use. */
    fun currentIssuer(): String = issuerFor(settings.serverUrl)

    private val watchScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val endpointWatcher = EndpointWatcher(
        resolver = endpoints,
        scope = watchScope,
        onEndpoint = { sessions.adopt(it) },
    )
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    /** Probe on a timer and on a network change while the app is visible. */
    fun startEndpointWatch() {
        endpointWatcher.start()
        if (networkCallback != null) return
        val manager = appContext.getSystemService(ConnectivityManager::class.java) ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                endpointWatcher.kick()
            }
        }
        runCatching { manager.registerDefaultNetworkCallback(callback) }
            .onSuccess { networkCallback = callback }
    }

    fun stopEndpointWatch() {
        endpointWatcher.stop()
        networkCallback?.let { callback ->
            runCatching {
                appContext.getSystemService(ConnectivityManager::class.java)
                    ?.unregisterNetworkCallback(callback)
            }
        }
        networkCallback = null
    }
}
