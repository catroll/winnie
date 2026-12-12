package dev.winnie.monitor.data

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * The two deployments this app can talk to.
 *
 * [DIRECT_BASE_URL] is the home name: it answers on the LAN and, when the
 * carrier lets the traffic through, over the public IPv6 address. [RELAY_BASE_URL]
 * is the public IPv4 entry that survives the upstream filter. The app probes the
 * direct name first and only falls back to the relay, so a request never takes
 * the relay while the direct path answers.
 */
const val DIRECT_BASE_URL = "https://eqr.hosts.d3v.cn"
const val RELAY_BASE_URL = "https://winnie.markjour.com"
const val DIRECT_ISSUER = "https://auth.eqr.hosts.d3v.cn"
const val RELAY_ISSUER = "https://auth.markjour.com"

/** One reachable deployment: where the API lives and where its issuer lives. */
data class Endpoint(val baseUrl: String, val issuer: String) {
    val isRelay: Boolean get() = baseUrl == RELAY_BASE_URL
}

/**
 * The issuer that belongs to [baseUrl]. tinyauth builds its redirects from its
 * own APP_URL, so the pair has to stay consistent with the host that answered.
 */
fun issuerFor(baseUrl: String): String =
    if (normalizeServerUrl(baseUrl) == RELAY_BASE_URL) RELAY_ISSUER else DIRECT_ISSUER

/**
 * Picks the deployment once per process.
 *
 * [probe] is injected so the ordering rule is testable without a network: the
 * direct name wins when it answers, the relay is the fallback, and when both
 * fail the direct name is returned so the caller reports the error against the
 * address the owner recognises.
 */
class EndpointResolver(
    private val direct: String = DIRECT_BASE_URL,
    private val relay: String = RELAY_BASE_URL,
    private val probe: suspend (String) -> Boolean,
) {
    @Volatile
    private var cached: Endpoint? = null

    private val lock = Mutex()

    suspend fun resolve(): Endpoint {
        cached?.let { return it }
        return lock.withLock {
            cached ?: pick(fallback = null).also { cached = it }
        }
    }

    /**
     * Re-probe and update the cache. [current] is the deployment in use: when
     * it is the relay and the direct name is still down, keep the relay instead
     * of treating "both down" as a reason to drop it.
     */
    suspend fun refresh(current: Endpoint? = null): Endpoint = lock.withLock {
        pick(fallback = current).also { cached = it }
    }

    /** The endpoint chosen most recently, or null before the first probe. */
    fun cached(): Endpoint? = cached

    private suspend fun pick(fallback: Endpoint?): Endpoint {
        if (probe(direct)) return Endpoint(direct, DIRECT_ISSUER)
        if (fallback?.isRelay == true) return fallback
        if (probe(relay)) return Endpoint(relay, RELAY_ISSUER)
        return fallback ?: Endpoint(direct, DIRECT_ISSUER)
    }

    /** Forget the answer so the next [resolve] probes again. */
    fun invalidate() {
        cached = null
    }
}
