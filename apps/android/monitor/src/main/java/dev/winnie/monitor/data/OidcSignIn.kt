package dev.winnie.monitor.data

import java.net.URI
import java.net.URLDecoder
import java.security.SecureRandom

/** Where the in-flight OIDC `state` is kept across a process restart. */
interface OidcStateStore {
    fun read(): String?
    fun write(value: String?)
}

/**
 * tinyauth's authorization-code flow for this client.
 *
 * The app carries only a one-time code: the exchange runs on the Winnie API,
 * which holds the OIDC client secret. tinyauth has no public clients, so a
 * secret in the APK would be the only alternative and is not acceptable.
 *
 * No Android types here, so the URL building and state check run as JVM tests.
 */
class OidcSignIn(
    private val states: OidcStateStore,
    private val issuer: String = DEFAULT_ISSUER,
    private val clientId: String = DEFAULT_CLIENT_ID,
) {
    private val random = SecureRandom()

    /** The `/authorize` URL, with a fresh state remembered for the redirect. */
    fun authorizationUrl(issuer: String = this.issuer): String {
        val state = ByteArray(16).also(random::nextBytes)
            .joinToString("") { "%02x".format(it) }
        states.write(state)
        return buildString {
            append(issuer.trimEnd('/')).append("/authorize")
            append("?response_type=code")
            append("&client_id=").append(encode(clientId))
            append("&redirect_uri=").append(encode(REDIRECT_URI))
            append("&scope=").append(encode("openid profile"))
            append("&state=").append(state)
        }
    }

    /**
     * The code from a redirect, or null when the URI is not ours, carries no
     * code, or its state is not the one this device started.
     *
     * The state is single-use: a redirect that matches clears it, so a replayed
     * intent cannot start a second exchange.
     */
    fun codeFromRedirect(raw: String?): String? {
        val uri = runCatching { URI(raw ?: return null) }.getOrNull() ?: return null
        if (!SCHEME.equals(uri.scheme, ignoreCase = true) || uri.path != PATH) return null
        val expected = states.read() ?: return null
        val params = parseQuery(uri.rawQuery ?: return null)
        if (params["state"] != expected) return null
        states.write(null)
        return params["code"]?.takeIf { it.isNotBlank() }
    }

    companion object {
        const val SCHEME = "dev.winnie.monitor"
        const val PATH = "/oauth"
        const val REDIRECT_URI = "$SCHEME:/oauth"

        /** The deployment's identity provider; the server URL is separate. */
        const val DEFAULT_ISSUER = "https://auth.eqr.hosts.d3v.cn"

        /** Public OIDC client id; the matching secret lives on the server only. */
        const val DEFAULT_CLIENT_ID = "33f156e2-0c4a-44b7-b87e-05a00dfcd4bd"

        private fun encode(value: String): String =
            java.net.URLEncoder.encode(value, "UTF-8")

        private fun parseQuery(raw: String): Map<String, String> =
            raw.split('&').mapNotNull { part ->
                val index = part.indexOf('=')
                if (index <= 0) return@mapNotNull null
                val name = URLDecoder.decode(part.substring(0, index), "UTF-8")
                val value = URLDecoder.decode(part.substring(index + 1), "UTF-8")
                name to value
            }.toMap()
    }
}
