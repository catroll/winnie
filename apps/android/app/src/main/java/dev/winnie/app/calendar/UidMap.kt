package dev.winnie.app.calendar

import android.content.Context
import androidx.core.content.edit
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/**
 * The local identity map of the managed calendar: `event_id -> uid`.
 *
 * The server stores the UID on the Radicale resource, but the phone's row is
 * keyed by the provider's `_ID`, which changes when the owner deletes and
 * recreates an event. Keeping the mapping on the phone is what lets the next
 * sync say "this row is UID X" instead of "a new event with this content":
 * without it every phone edit would look like a new event and the host would
 * either duplicate it or match it by content signature.
 *
 * The map is one JSON object in `SharedPreferences`, not a database: it holds
 * one short string per event in the managed calendar, and it is read once per
 * manual sync. It is never written in the background.
 */
class UidMap(context: Context) {

    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun load(): Map<String, String> = decode(prefs.getString(KEY_ENTRIES, null))

    fun save(entries: Map<String, String>) {
        prefs.edit { putString(KEY_ENTRIES, encode(entries)) }
    }

    /** Stores one mapping; a blank id or uid is ignored rather than stored. */
    @Synchronized
    fun put(eventId: String, uid: String) {
        if (eventId.isBlank() || uid.isBlank()) return
        save(load() + (eventId to uid))
    }

    /** The uid of one row, or null when the row has never been linked. */
    fun uidOf(eventId: String): String? = load()[eventId]

    @Synchronized
    fun remove(eventId: String) {
        val current = load()
        if (eventId !in current) return
        save(current - eventId)
    }

    /**
     * Drops entries whose event row no longer exists.
     *
     * [existingEventIds] must be the ids of the whole managed calendar, not
     * only the sync window: an event that moved outside the window still
     * exists, and forgetting its UID would make it look new on the next sync.
     * Returns how many mappings were dropped.
     */
    @Synchronized
    fun prune(existingEventIds: Set<String>): Int {
        val current = load()
        val kept = current.filterKeys { it in existingEventIds }
        val removed = current.size - kept.size
        if (removed > 0) save(kept)
        return removed
    }

    internal companion object {
        const val PREFS_NAME = "winnie_calendar"
        const val KEY_ENTRIES = "uid_map"

        private val json = Json { ignoreUnknownKeys = true }

        internal fun encode(entries: Map<String, String>): String =
            json.encodeToString(entries)

        /**
         * A corrupt file is treated as empty instead of failing the sync: the
         * server matches rows by content signature when the uid is unknown, so
         * losing the map costs one relink, not the whole run.
         */
        internal fun decode(raw: String?): Map<String, String> {
            if (raw.isNullOrBlank()) return emptyMap()
            return runCatching { json.decodeFromString<Map<String, String>>(raw) }
                .getOrDefault(emptyMap())
        }
    }
}
