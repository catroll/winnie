package dev.winnie.monitor.data

import android.content.Context
import androidx.core.content.edit
import dev.winnie.monitor.BuildConfig

/**
 * Non-secret client settings: the server address and whether the screen stays
 * on while the live view is shown.
 */
class AppSettings(context: Context) {

    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString(KEY_SERVER_URL, null)?.takeIf { it.isNotBlank() }
            ?: DEFAULT_SERVER_URL
        set(value) {
            prefs.edit { putString(KEY_SERVER_URL, normalizeServerUrl(value)) }
        }

    /**
     * The state of the tinyauth sign-in whose browser tab is open, if any.
     * Persisted because Android may kill the process while the browser is in
     * front; a redirect back into a fresh process still has to match it.
     */
    var pendingOidcState: String?
        get() = prefs.getString(KEY_OIDC_STATE, null)?.takeIf { it.isNotBlank() }
        set(value) {
            prefs.edit {
                if (value.isNullOrBlank()) {
                    remove(KEY_OIDC_STATE)
                } else {
                    putString(KEY_OIDC_STATE, value)
                }
            }
        }

    /**
     * Default on: this is a monitor, and a screen that dims after 30 seconds is
     * not watching anything. The owner can turn it off from the overflow menu.
     */
    var keepScreenOn: Boolean
        get() = prefs.getBoolean(KEY_KEEP_SCREEN_ON, true)
        set(value) {
            prefs.edit { putBoolean(KEY_KEEP_SCREEN_ON, value) }
        }

    private companion object {
        const val PREFS_NAME = "winnie_monitor_settings"
        const val KEY_KEEP_SCREEN_ON = "keep_screen_on"
        const val KEY_SERVER_URL = "server_url"
        const val KEY_OIDC_STATE = "pending_oidc_state"
    }
}

/**
 * Baked in at build time from `WINNIE_PUBLIC_URL`. It falls back to `10.0.2.2`,
 * the host loopback address as seen from the Android emulator; the login
 * screen lets the user change it, and the value is persisted.
 */
val DEFAULT_SERVER_URL: String = BuildConfig.DEFAULT_SERVER_URL

fun normalizeServerUrl(raw: String): String {
    val trimmed = raw.trim().trimEnd('/')
    if (trimmed.isBlank()) return DEFAULT_SERVER_URL
    return if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
        trimmed
    } else {
        "http://$trimmed"
    }
}
