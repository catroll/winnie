package dev.winnie.monitor.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class OidcSignInTest {

    private class MemoryStore(var value: String? = null) : OidcStateStore {
        override fun read(): String? = value
        override fun write(newValue: String?) {
            value = newValue
        }
    }

    private fun signIn(store: OidcStateStore) =
        OidcSignIn(store, issuer = "https://auth.example", clientId = "client-1")

    @Test
    fun authorizationUrlCarriesTheRegisteredRedirectAndAFreshState() {
        val store = MemoryStore()
        val url = signIn(store).authorizationUrl()

        assertTrue(url.startsWith("https://auth.example/authorize?"))
        assertTrue(url.contains("client_id=client-1"))
        assertTrue(url.contains("redirect_uri=dev.winnie.monitor%3A%2Foauth"))
        assertTrue(url.contains("scope=openid+profile"))
        val state = store.value
        assertTrue(state != null && state.isNotBlank())
        assertTrue(url.contains("state=$state"))
    }

    @Test
    fun twoSignInsUseDifferentStates() {
        val store = MemoryStore()
        val signIn = signIn(store)
        signIn.authorizationUrl()
        val first = store.value
        signIn.authorizationUrl()
        assertTrue(first != store.value)
    }

    @Test
    fun matchingRedirectYieldsTheCodeAndConsumesTheState() {
        val store = MemoryStore()
        val signIn = signIn(store)
        signIn.authorizationUrl()
        val state = store.value!!

        val code = signIn.codeFromRedirect("dev.winnie.monitor:/oauth?code=code-1&state=$state")

        assertEquals("code-1", code)
        assertNull(store.value)
        assertNull(signIn.codeFromRedirect("dev.winnie.monitor:/oauth?code=code-1&state=$state"))
    }

    @Test
    fun redirectWithAnotherStateIsRejected() {
        val store = MemoryStore()
        val signIn = signIn(store)
        signIn.authorizationUrl()

        val state = store.value!!
        assertNull(signIn.codeFromRedirect("dev.winnie.app:/oauth?code=code-1&state=not-$state"))
        assertEquals(state, store.value)
    }

    @Test
    fun redirectWithoutAPendingRequestIsRejected() {
        assertNull(
            signIn(MemoryStore()).codeFromRedirect("dev.winnie.app:/oauth?code=code-1&state=abc"),
        )
    }

    @Test
    fun foreignUrisAndMissingCodesAreRejected() {
        val store = MemoryStore()
        val signIn = signIn(store)
        signIn.authorizationUrl()
        val state = store.value!!

        assertNull(signIn.codeFromRedirect("https://evil.example/oauth?code=code-1&state=$state"))
        assertNull(signIn.codeFromRedirect("dev.winnie.monitor:/other?code=code-1&state=$state"))
        assertNull(signIn.codeFromRedirect("dev.winnie.monitor:/oauth?state=$state"))
        assertNull(signIn.codeFromRedirect(null))
    }
}
