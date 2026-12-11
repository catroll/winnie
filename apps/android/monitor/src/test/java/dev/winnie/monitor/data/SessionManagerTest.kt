package dev.winnie.monitor.data

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import dev.winnie.monitor.AppStrings
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class SessionManagerTest {

    private lateinit var server: HttpServer
    private lateinit var context: Context
    private val box = FakeSecretBox()
    private val requests = mutableListOf<String>()
    private var meStatus = 200
    private var loginStatus = 200
    private var meBody =
        """{"id":"u1","username":"alice","display_name":null,"created_at":"2026-01-01T00:00:00"}"""

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        AppStrings.init(context)
        listOf(
            "winnie_monitor_secure",
            "winnie_monitor_credentials",
            "winnie_monitor_settings",
        ).forEach { name ->
            context.getSharedPreferences(name, Context.MODE_PRIVATE).edit().clear().commit()
        }

        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { exchange -> handle(exchange) }
        server.executor = Executors.newCachedThreadPool()
        server.start()
    }

    @After
    fun tearDown() {
        server.stop(0)
    }

    @Test
    fun loginStoresTheTokenAndRememberedCredentials() = runBlocking {
        val manager = manager()

        val result = manager.login(url(), "alice", "correct horse", remember = true)

        assertTrue(result.isSuccess)
        val state = manager.state.value as SessionState.LoggedIn
        assertEquals("alice", state.session.user.username)
        assertEquals("token-123", TokenStore(context, box).read())
        assertEquals(SavedCredentials("alice", "correct horse"), CredentialStore(context, box).saved())
        assertEquals("/api/v1/auth/login", requests.single())
    }

    @Test
    fun aFailedLoginDoesNotReplaceTheSavedTokenOrPassword() = runBlocking {
        val manager = manager()
        manager.login(url(), "alice", "old password", remember = true)
        val before = TokenStore(context, box).read()

        loginStatus = 401
        val failure = manager.login(url(), "alice", "wrong password", remember = true)

        assertTrue(failure.isFailure)
        assertEquals(before, TokenStore(context, box).read())
        assertEquals(
            SavedCredentials("alice", "old password"),
            CredentialStore(context, box).saved(),
        )
    }

    @Test
    fun restoreUsesTheStoredToken() = runBlocking {
        TokenStore(context, box).save("token-123")
        val manager = manager()

        manager.restore()

        val state = manager.state.value as SessionState.LoggedIn
        assertEquals("alice", state.session.user.username)
        assertTrue(requests.contains("/api/v1/auth/me"))
    }

    @Test
    fun anExpiredTokenIsClearedOnRestore() = runBlocking {
        TokenStore(context, box).save("expired")
        meStatus = 401
        meBody = """{"detail":"Not authenticated"}"""
        val manager = manager()

        manager.restore()

        val state = manager.state.value as SessionState.LoggedOut
        assertTrue(state.message!!.contains("expired"))
        assertNull(TokenStore(context, box).read())
    }

    @Test
    fun logoutClearsTheSessionButKeepsRememberedCredentials() = runBlocking {
        val manager = manager()
        manager.login(url(), "alice", "correct horse", remember = true)

        manager.logout()

        assertTrue(manager.state.value is SessionState.LoggedOut)
        assertNull(TokenStore(context, box).read())
        assertEquals(
            SavedCredentials("alice", "correct horse"),
            CredentialStore(context, box).saved(),
        )
    }

    private fun manager(): SessionManager {
        val settings = AppSettings(context)
        settings.serverUrl = url()
        return SessionManager(
            TokenStore(context, box),
            settings,
            CredentialStore(context, box),
        )
    }

    private fun url(): String = "http://127.0.0.1:${server.address.port}"

    private fun handle(exchange: HttpExchange) {
        requests += exchange.requestURI.path
        val (status, body) = when (exchange.requestURI.path) {
            "/api/v1/auth/login" ->
                loginStatus to if (loginStatus == 200) {
                    """
                    {
                      "access_token": "token-123",
                      "token_type": "bearer",
                      "expires_at": "2026-12-31T00:00:00Z",
                      "user": {"id":"u1","username":"alice","display_name":null,
                               "created_at":"2026-01-01T00:00:00"}
                    }
                    """.trimIndent()
                } else {
                    """{"detail":"invalid username or password"}"""
                }

            "/api/v1/auth/me" ->
                meStatus to if (meStatus == 200) meBody else """{"detail":"Not authenticated"}"""

            "/api/v1/auth/logout" -> 204 to ""
            else -> 404 to """{"detail":"not found"}"""
        }
        val bytes = body.toByteArray()
        exchange.responseHeaders.add("Content-Type", "application/json")
        exchange.sendResponseHeaders(status, if (bytes.isEmpty()) -1L else bytes.size.toLong())
        exchange.responseBody.use { if (bytes.isNotEmpty()) it.write(bytes) }
    }

    private class FakeSecretBox : SecretBox {
        override fun seal(plain: String): String = "sealed:$plain"
        override fun open(payload: String): String? =
            payload.removePrefix("sealed:").takeIf { payload.startsWith("sealed:") }
    }
}
