package dev.winnie.monitor.data

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The direct-first rule: a request never takes the relay while the home name
 * answers, and the issuer follows the host that answered.
 */
class EndpointsTest {

    @Test
    fun directWinsAndTheRelayIsNotProbed() = runBlocking {
        val probed = mutableListOf<String>()
        val resolver = EndpointResolver(probe = { base ->
            probed += base
            base == DIRECT_BASE_URL
        })

        val endpoint = resolver.resolve()

        assertEquals(DIRECT_BASE_URL, endpoint.baseUrl)
        assertEquals(DIRECT_ISSUER, endpoint.issuer)
        assertEquals(listOf(DIRECT_BASE_URL), probed)
    }

    @Test
    fun fallsBackToTheRelayWhenTheDirectNameDoesNotAnswer() = runBlocking {
        val probed = mutableListOf<String>()
        val resolver = EndpointResolver(probe = { base ->
            probed += base
            base == RELAY_BASE_URL
        })

        val endpoint = resolver.resolve()

        assertEquals(RELAY_BASE_URL, endpoint.baseUrl)
        assertEquals(RELAY_ISSUER, endpoint.issuer)
        assertTrue(endpoint.isRelay)
        assertEquals(listOf(DIRECT_BASE_URL, RELAY_BASE_URL), probed)
    }

    @Test
    fun bothDownKeepsTheDirectNameForTheErrorMessage() = runBlocking {
        val resolver = EndpointResolver(probe = { false })

        val endpoint = resolver.resolve()

        assertEquals(DIRECT_BASE_URL, endpoint.baseUrl)
    }

    @Test
    fun theAnswerIsCachedForTheProcess() = runBlocking {
        var calls = 0
        val resolver = EndpointResolver(probe = {
            calls += 1
            false
        })

        resolver.resolve()
        resolver.resolve()

        assertEquals(2, calls) // one direct and one relay probe, not four
    }

    @Test
    fun invalidateForcesAFreshProbe() = runBlocking {
        var directReachable = true
        val resolver = EndpointResolver(probe = { base ->
            if (base == DIRECT_BASE_URL) directReachable else true
        })

        assertEquals(DIRECT_BASE_URL, resolver.resolve().baseUrl)

        directReachable = false
        resolver.invalidate()

        assertEquals(RELAY_BASE_URL, resolver.resolve().baseUrl)
    }

    @Test
    fun refreshKeepsTheRelayWhileTheDirectNameStaysDown() = runBlocking {
        var directReachable = false
        val resolver = EndpointResolver(probe = { base ->
            if (base == DIRECT_BASE_URL) directReachable else true
        })

        val relay = resolver.resolve()
        assertEquals(RELAY_BASE_URL, relay.baseUrl)
        assertEquals(RELAY_BASE_URL, resolver.refresh(relay).baseUrl)

        directReachable = true
        assertEquals(DIRECT_BASE_URL, resolver.refresh(relay).baseUrl)
    }

    @Test
    fun refreshFallsBackToTheRelayWhenTheDirectNameStopsAnswering() = runBlocking {
        var directReachable = true
        val resolver = EndpointResolver(probe = { base ->
            if (base == DIRECT_BASE_URL) directReachable else true
        })

        assertEquals(DIRECT_BASE_URL, resolver.resolve().baseUrl)

        directReachable = false
        assertEquals(RELAY_BASE_URL, resolver.refresh(resolver.cached()).baseUrl)
    }

    @Test
    fun refreshKeepsTheCurrentEndpointWhenBothAreDown() = runBlocking {
        val resolver = EndpointResolver(probe = { false })
        val relay = Endpoint(RELAY_BASE_URL, RELAY_ISSUER)

        assertEquals(relay, resolver.refresh(relay))
    }

    @Test
    fun theIssuerFollowsTheBaseUrl() {
        assertEquals(DIRECT_ISSUER, issuerFor(DIRECT_BASE_URL))
        assertEquals(RELAY_ISSUER, issuerFor("$RELAY_BASE_URL/"))
        assertEquals(DIRECT_ISSUER, issuerFor("https://example.test"))
    }
}
