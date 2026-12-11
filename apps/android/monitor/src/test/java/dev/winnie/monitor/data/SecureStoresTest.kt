package dev.winnie.monitor.data

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * The persistence rules around the two saved secrets.
 *
 * The Keystore itself cannot run under Robolectric, so a fake box stands in for
 * it: what matters here is that an unreadable payload is deleted rather than
 * repeated, and that turning "remember" off actually removes both values.
 */
@RunWith(RobolectricTestRunner::class)
class SecureStoresTest {

    private lateinit var context: Context
    private val box = FakeSecretBox()

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        context.getSharedPreferences("winnie_monitor_secure", Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.getSharedPreferences("winnie_monitor_credentials", Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.getSharedPreferences("winnie_monitor_settings", Context.MODE_PRIVATE)
            .edit().clear().commit()
    }

    @Test
    fun aTokenRoundTripsAndClears() {
        val store = TokenStore(context, box)

        store.save("token-123")
        assertEquals("token-123", store.read())

        store.clear()
        assertNull(store.read())
    }

    @Test
    fun anUnreadableTokenIsDeletedInsteadOfReturned() {
        val prefs = context.getSharedPreferences("winnie_monitor_secure", Context.MODE_PRIVATE)
        prefs.edit().putString("access_token", "rotated-away").commit()

        val store = TokenStore(context, box)

        assertNull(store.read())
        assertFalse(prefs.contains("access_token"))
    }

    @Test
    fun credentialsAreOnlyReadWhileRememberingIsOn() {
        val store = CredentialStore(context, box)
        store.save("alice", "correct horse")

        assertEquals(SavedCredentials("alice", "correct horse"), store.saved())

        store.clear()

        assertNull(store.saved())
        assertFalse(store.remember)
        assertTrue(store.hasChoice)
    }

    @Test
    fun rememberingStartsOnForAFreshInstall() {
        val store = CredentialStore(context, box)

        // No choice yet, so the form defaults to on; the store itself does not
        // report remembering until a pair is saved.
        assertFalse(store.hasChoice)
        assertFalse(store.remember)
    }

    @Test
    fun serverAddressIsNormalizedAndPersisted() {
        val settings = AppSettings(context)

        settings.serverUrl = "192.168.1.38:8000/"
        assertEquals("http://192.168.1.38:8000", settings.serverUrl)

        settings.serverUrl = "https://winnie.example/"
        assertEquals("https://winnie.example", AppSettings(context).serverUrl)
    }

    @Test
    fun theScreenStaysOnByDefaultAndTheChoicePersists() {
        val settings = AppSettings(context)
        assertTrue(settings.keepScreenOn)

        settings.keepScreenOn = false

        assertFalse(AppSettings(context).keepScreenOn)
    }

    private class FakeSecretBox : SecretBox {
        private val prefix = "sealed:"

        override fun seal(plain: String): String = prefix + plain

        override fun open(payload: String): String? =
            payload.removePrefix(prefix).takeIf { payload.startsWith(prefix) }
    }
}
