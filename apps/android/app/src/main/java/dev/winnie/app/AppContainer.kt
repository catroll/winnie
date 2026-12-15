package dev.winnie.app

import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import dev.winnie.app.audio.AudioRecorder
import dev.winnie.app.audio.WakePrefs
import dev.winnie.app.audio.WavAudioRecorder
import dev.winnie.app.calendar.PhoneCalendarSync
import dev.winnie.app.data.AppSettings
import dev.winnie.app.data.CredentialStore
import dev.winnie.app.data.EndpointResolver
import dev.winnie.app.data.EndpointWatcher
import dev.winnie.app.data.KeystoreSecretBox
import dev.winnie.app.data.OidcSignIn
import dev.winnie.app.data.OidcStateStore
import dev.winnie.app.data.SessionManager
import dev.winnie.app.data.TokenStore
import dev.winnie.app.data.WinnieApi
import dev.winnie.app.data.issuerFor
import dev.winnie.app.phone.PhoneChangeDetector
import dev.winnie.app.phone.PhonePrefs
import dev.winnie.app.phone.PhoneSyncEngine
import dev.winnie.app.push.PushPrefs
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
     * when the direct name is unreachable. The probe is a plain `/healthz`
     * because it needs no credential and every deployment serves it.
     */
    val endpoints = EndpointResolver(probe = ::probeHealth)

    val sessions = SessionManager(tokenStore, settings, credentials, endpoints)
    val phonePrefs = PhonePrefs(appContext)
    val pushPrefs = PushPrefs(appContext)
    val wakePrefs = WakePrefs(appContext)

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

    private val _voiceRequests = MutableStateFlow<VoiceTurnRequest?>(null)

    /**
     * A wake word was heard and the owner asked for a voice turn.
     *
     * The service and the activity are not guaranteed to be in one process
     * lifetime, so the hand-over is an intent extra that lands here; the signed-in
     * shell consumes it. [VoiceTurnRequest.id] makes repeated wakes distinct:
     * without it two identical requests would be equal and the second would be
     * dropped by the state flow.
     */
    val voiceRequests: StateFlow<VoiceTurnRequest?> = _voiceRequests.asStateFlow()

    private var voiceRequestId = 0L

    fun requestVoiceTurn(preRoll: ByteArray) {
        voiceRequestId += 1
        _voiceRequests.value = VoiceTurnRequest(voiceRequestId, preRoll)
    }

    fun consumeVoiceTurn() {
        _voiceRequests.value = null
    }

    /** The 5-second loop's local change check; sources are cheap to hold. */
    val phoneChangeDetector by lazy { PhoneChangeDetector(appContext, phonePrefs) }

    fun newRecorder(): AudioRecorder = WavAudioRecorder(appContext)

    /**
     * A client for background work. It reads the stored token instead of the
     * live session, because the worker runs without the UI process.
     */
    fun phoneApi(): WinnieApi? {
        val token = tokenStore.read() ?: return null
        return WinnieApi(settings.serverUrl, token)
    }

    fun newPhoneSyncEngine(): PhoneSyncEngine =
        PhoneSyncEngine(appContext, phonePrefs) { phoneApi() }

    /**
     * The on-demand calendar sync. It shares the phone's preferences and the
     * stored-token client with the background engine, but schedules nothing:
     * the account card owns when it runs.
     */
    fun newCalendarSync(): PhoneCalendarSync =
        PhoneCalendarSync(appContext, phonePrefs, apiProvider = { phoneApi() })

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

    /**
     * Probe on a timer and immediately on a network change, so returning to
     * the home network switches back to the direct name within seconds.
     */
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

/** One pending hands-free turn, with the audio captured before the detection. */
data class VoiceTurnRequest(
    val id: Long,
    val preRoll: ByteArray,
)
