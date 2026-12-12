package dev.winnie.monitor.data

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Keeps the deployment choice honest while the app is open.
 *
 * The direct name is preferred, so while the relay is in use this probes the
 * direct name on an interval and switches back the moment it answers. A
 * network change calls [kick] to probe immediately instead of waiting for the
 * next tick. When the direct name is in use and stops answering, the next
 * probe falls through to the relay, so leaving the home network does not leave
 * the app pointed at an address it cannot reach.
 */
class EndpointWatcher(
    private val resolver: EndpointResolver,
    private val scope: CoroutineScope,
    private val onEndpoint: suspend (Endpoint) -> Unit,
    private val intervalMillis: Long = 30_000,
) {
    private var job: Job? = null
    private var current: Endpoint? = null

    fun start() {
        if (job?.isActive == true) return
        current = resolver.cached()
        job = scope.launch {
            while (isActive) {
                check()
                delay(intervalMillis)
            }
        }
    }

    fun stop() {
        job?.cancel()
        job = null
    }

    /** Probe now, for a connectivity callback. */
    fun kick() {
        scope.launch { check() }
    }

    private suspend fun check() {
        val endpoint = resolver.refresh(current)
        if (endpoint != current) {
            current = endpoint
            onEndpoint(endpoint)
        }
    }
}
