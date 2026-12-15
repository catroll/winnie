package dev.winnie.app.calendar

import android.content.ContentResolver
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.provider.CalendarContract
import dev.winnie.app.AppStrings
import dev.winnie.app.R
import dev.winnie.app.data.PhoneCalendarAssignment
import dev.winnie.app.data.PhoneCalendarEvent
import dev.winnie.app.data.PhoneCalendarOp
import dev.winnie.app.data.PhoneCalendarSyncEvent
import dev.winnie.app.data.PhoneCalendarSyncRequest
import dev.winnie.app.data.WinnieApi
import dev.winnie.app.data.friendlyMessage
import dev.winnie.app.phone.PhonePrefs
import dev.winnie.app.phone.sources.normalizeTimeZone
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** The local calendar this app owns; the server is configured with the name. */
const val MANAGED_CALENDAR_NAME = "WLB 计划"

/** The account a local, unsynchronized calendar must carry. */
private const val MANAGED_ACCOUNT_NAME = "winnie"

/** A fixed indigo so the calendar is recognizable in the phone's calendar app. */
private val MANAGED_CALENDAR_COLOR: Int = 0xFF3F51B5.toInt()

/** The contract's window: eight weeks back, fifty-two weeks forward. */
private const val WINDOW_BACK_DAYS = 56L
private const val WINDOW_FORWARD_DAYS = 364L

private const val DAY_MS = 24L * 60L * 60L * 1000L
private const val HOUR_MS = 60L * 60L * 1000L

/** What [PhoneCalendarSync.ensureCalendar] found or managed to create. */
internal sealed interface CalendarHandle {
    data class Ready(val calendarId: Long, val created: Boolean) : CalendarHandle
    data class Unavailable(val reason: String) : CalendarHandle
}

/** What one on-demand sync did, for the account card and the next retry. */
data class PhoneCalendarSyncOutcome(
    val ok: Boolean = true,
    val linked: Int = 0,
    val created: Int = 0,
    val updated: Int = 0,
    val deleted: Int = 0,
    val skipped: Int = 0,
    val conflicts: Int = 0,
    val warnings: List<String> = emptyList(),
    val message: String = "",
    val errors: List<String> = emptyList(),
)

/**
 * The phone half of the on-demand calendar sync.
 *
 * It exists so the phone needs neither DAVx⁵ nor a CalDAV client and no sync
 * adapter: one foreground call uploads the managed calendar's rows, receives
 * the host's create/update/delete ops and applies them to the same local
 * calendar. Everything protocol-shaped (UIDs, timezones, conflict policy)
 * stays on the host; this class only reads and writes `CalendarContract`.
 *
 * It is deliberately not a sync adapter and schedules nothing. There is no
 * WorkManager call and no repeat interval anywhere in this file: a run starts
 * when the owner presses the button and ends when it returns.
 */
class PhoneCalendarSync(
    private val context: Context,
    private val prefs: PhonePrefs,
    private val apiProvider: () -> WinnieApi?,
    private val uidMap: UidMap = UidMap(context),
    private val zone: ZoneId = ZoneId.systemDefault(),
) {

    /**
     * Returns the managed calendar, creating it as a local calendar on first
     * use.
     *
     * A local calendar is a row with [CalendarContract.ACCOUNT_TYPE_LOCAL]:
     * no account, no sync adapter, and its events exist only on this phone.
     * The query parameter `CALLER_IS_SYNCADAPTER` is never set and never
     * appended, because setting it is what makes a provider treat the write as
     * coming from an adapter and demand an account.
     *
     * A provider that refuses is reported, not thrown: the owner can create the
     * calendar by hand and press sync again.
     */
    internal fun ensureCalendar(): CalendarHandle {
        val resolver = context.contentResolver
        return try {
            val existing = findCalendar(resolver)
            if (existing != null) {
                if (existing.accessLevel >= CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR) {
                    CalendarHandle.Ready(existing.id, created = false)
                } else {
                    CalendarHandle.Unavailable(
                        "The calendar \"$MANAGED_CALENDAR_NAME\" exists but this app " +
                            "cannot write to it. Make it writable in the phone's " +
                            "calendar app, then sync again.",
                    )
                }
            } else {
                createCalendar(resolver)
            }
        } catch (e: SecurityException) {
            CalendarHandle.Unavailable(
                "Calendar permission is not granted: " +
                    (e.message ?: "WRITE_CALENDAR is denied"),
            )
        } catch (e: Exception) {
            CalendarHandle.Unavailable(
                "Could not open the local calendar \"$MANAGED_CALENDAR_NAME\": " +
                    (e.message ?: e.javaClass.simpleName) +
                    ". Create a local calendar with that name in the phone's " +
                    "calendar app, then sync again.",
            )
        }
    }

    /**
     * One complete round trip: ensure the calendar, upload the window, apply
     * the ops in order, and persist the uid map.
     *
     * A failed op is collected, not thrown: the remaining ops still run and
     * the next manual sync retries from the server's state.
     */
    suspend fun sync(now: Long = System.currentTimeMillis()): PhoneCalendarSyncOutcome =
        withContext(Dispatchers.IO) {
            val handle = ensureCalendar()
            if (handle is CalendarHandle.Unavailable) {
                return@withContext PhoneCalendarSyncOutcome(
                    ok = false,
                    errors = listOf(handle.reason),
                )
            }
            syncInto((handle as CalendarHandle.Ready).calendarId, now)
        }

    private suspend fun syncInto(
        calendarId: Long,
        now: Long,
    ): PhoneCalendarSyncOutcome {
        val api = apiProvider()
            ?: return PhoneCalendarSyncOutcome(
                ok = false,
                errors = listOf("Not signed in. Sign in again and press sync."),
            )
        val deviceId = prefs.deviceId
            ?: return PhoneCalendarSyncOutcome(
                ok = false,
                errors = listOf(
                    "This phone has not registered with the server yet. " +
                        "Sync phone data once, then try again.",
                ),
            )

        val today = Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
        val sinceDate = today.minusDays(WINDOW_BACK_DAYS)
        val untilDate = today.plusDays(WINDOW_FORWARD_DAYS)
        val sinceMillis = sinceDate.atStartOfDay(zone).toInstant().toEpochMilli()
        val untilMillis = untilDate.plusDays(1).atStartOfDay(zone)
            .toInstant().toEpochMilli()

        // Keep the map in memory for the whole run and write it once: a write
        // per op would leave the file describing a half-applied batch, and a
        // crash there is exactly when the map matters least.
        val uids = uidMap.load().toMutableMap()
        return try {
            val events = readWindow(calendarId, sinceMillis, untilMillis, uids)
            val response = api.calendarSync(
                deviceId,
                PhoneCalendarSyncRequest(
                    calendar = MANAGED_CALENDAR_NAME,
                    since = sinceDate.toString(),
                    until = untilDate.toString(),
                    events = events,
                ),
            )
            val applied = applyCalendarOps(
                ops = response.ops,
                writer = ContentRowWriter(calendarId),
                uids = uids,
            )
            applyCalendarAssignments(response.assignments, uids)
            uidMap.save(uids)
            pruneUids(calendarId)

            val warnings = buildList {
                if (response.guards.deletionsSkipped > 0) {
                    add(
                        AppStrings.get(
                            R.string.calendar_sync_guard_deletions,
                            response.guards.deletionsSkipped,
                        ),
                    )
                }
            }
            PhoneCalendarSyncOutcome(
                ok = response.ok && applied.errors.isEmpty() && response.errors.isEmpty(),
                linked = response.linked,
                created = applied.created,
                updated = applied.updated,
                deleted = applied.deleted,
                skipped = applied.skipped,
                conflicts = response.conflicts.size,
                warnings = warnings,
                message = response.message,
                // Local provider failures first, then the rows the host
                // refused: both are retried by the next manual sync.
                errors = applied.errors + response.errors,
            )
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // The map is not saved here on purpose: a failed round trip did not
            // change any row, so the previous mapping is still the right one.
            PhoneCalendarSyncOutcome(ok = false, errors = listOf(e.friendlyMessage()))
        }
    }

    /**
     * The rows of the managed calendar inside `[since, until)`, plus every
     * repeating row whatever its first occurrence.
     *
     * The extra branch mirrors [dev.winnie.app.phone.sources.CalendarSource]:
     * a weekly class that started before the window still occurs inside it,
     * and omitting it would hide it from the host's expansion. The request
     * still carries only this calendar, so the "complete set of rows" claim in
     * the contract holds for everything the sync owns.
     */
    internal fun readWindow(
        calendarId: Long,
        sinceMillis: Long,
        untilMillis: Long,
        uids: Map<String, String>,
    ): List<PhoneCalendarSyncEvent> {
        val resolver = context.contentResolver
        val projection = arrayOf(
            CalendarContract.Events._ID,
            CalendarContract.Events.TITLE,
            CalendarContract.Events.DESCRIPTION,
            CalendarContract.Events.EVENT_LOCATION,
            CalendarContract.Events.DTSTART,
            CalendarContract.Events.DTEND,
            CalendarContract.Events.ALL_DAY,
            CalendarContract.Events.EVENT_TIMEZONE,
            CalendarContract.Events.RRULE,
        )
        val cursor = resolver.query(
            CalendarContract.Events.CONTENT_URI,
            projection,
            "${CalendarContract.Events.CALENDAR_ID} = ? AND " +
                "${CalendarContract.Events.DELETED} = 0 AND (" +
                "(${CalendarContract.Events.DTSTART} >= ? AND " +
                "${CalendarContract.Events.DTSTART} < ?) OR " +
                "(${CalendarContract.Events.RRULE} IS NOT NULL AND " +
                "${CalendarContract.Events.RRULE} != ''))",
            arrayOf(
                calendarId.toString(),
                sinceMillis.toString(),
                untilMillis.toString(),
            ),
            "${CalendarContract.Events.DTSTART} ASC",
        ) ?: return emptyList()

        return cursor.use { rows ->
            val id = rows.getColumnIndexOrThrow(CalendarContract.Events._ID)
            val title = rows.getColumnIndex(CalendarContract.Events.TITLE)
            val description = rows.getColumnIndex(CalendarContract.Events.DESCRIPTION)
            val location = rows.getColumnIndex(CalendarContract.Events.EVENT_LOCATION)
            val start = rows.getColumnIndex(CalendarContract.Events.DTSTART)
            val end = rows.getColumnIndex(CalendarContract.Events.DTEND)
            val allDay = rows.getColumnIndex(CalendarContract.Events.ALL_DAY)
            val timezone = rows.getColumnIndex(CalendarContract.Events.EVENT_TIMEZONE)
            val rrule = rows.getColumnIndex(CalendarContract.Events.RRULE)

            val items = ArrayList<PhoneCalendarSyncEvent>(rows.count)
            while (rows.moveToNext()) {
                val startsAt = if (start >= 0) rows.getLong(start) else 0L
                // A row without a start cannot be placed on the wire; a broken
                // provider row is better skipped than sent as 1970-01-01.
                if (startsAt <= 0L) continue
                val isAllDay = allDay >= 0 && rows.getInt(allDay) != 0
                val endsAt = if (end >= 0) rows.getLong(end).takeIf { it > 0L } else null
                val eventId = rows.getLong(id).toString()
                items += PhoneCalendarSyncEvent(
                    eventId = eventId,
                    uid = uids[eventId].orEmpty(),
                    title = if (title >= 0) rows.getString(title).orEmpty() else "",
                    description = if (description >= 0) {
                        rows.getString(description).orEmpty()
                    } else {
                        ""
                    },
                    location = if (location >= 0) {
                        rows.getString(location).orEmpty()
                    } else {
                        ""
                    },
                    allDay = isAllDay,
                    startsAt = isoTime(startsAt, isAllDay, zone),
                    endsAt = isoTime(
                        endsAt ?: (startsAt + if (isAllDay) DAY_MS else HOUR_MS),
                        isAllDay,
                        zone,
                    ),
                    // An all-day row's date lives in the phone's local
                    // calendar, so the wire carries that zone: the host
                    // recovers the date from the instant and this zone. A
                    // timed row keeps the zone the provider stored.
                    timezone = if (isAllDay) {
                        zone.id
                    } else {
                        normalizeTimeZone(
                            if (timezone >= 0) rows.getString(timezone).orEmpty() else "",
                        )
                    },
                    recurrence = rruleValue(
                        if (rrule >= 0) rows.getString(rrule) else null,
                    ),
                )
            }
            items
        }
    }

    /**
     * Drops uid mappings whose row is gone from the whole calendar, not only
     * from the sync window. Best effort: a failed read leaves the map alone,
     * which costs nothing because a stale entry is only consulted by id.
     */
    private fun pruneUids(calendarId: Long) {
        val existing = runCatching { managedEventIds(calendarId) }.getOrNull() ?: return
        uidMap.prune(existing)
    }

    private fun managedEventIds(calendarId: Long): Set<String> {
        val cursor = context.contentResolver.query(
            CalendarContract.Events.CONTENT_URI,
            arrayOf(CalendarContract.Events._ID),
            "${CalendarContract.Events.CALENDAR_ID} = ? AND " +
                "${CalendarContract.Events.DELETED} = 0",
            arrayOf(calendarId.toString()),
            null,
        ) ?: return emptySet()
        return cursor.use { rows ->
            val id = rows.getColumnIndexOrThrow(CalendarContract.Events._ID)
            buildSet {
                while (rows.moveToNext()) add(rows.getLong(id).toString())
            }
        }
    }

    private fun findCalendar(resolver: ContentResolver): FoundCalendar? {
        val cursor = resolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(
                CalendarContract.Calendars._ID,
                CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL,
            ),
            "${CalendarContract.Calendars.CALENDAR_DISPLAY_NAME} = ?",
            arrayOf(MANAGED_CALENDAR_NAME),
            "${CalendarContract.Calendars._ID} ASC",
        ) ?: return null
        return cursor.use { rows ->
            if (!rows.moveToFirst()) return@use null
            val id = rows.getLong(rows.getColumnIndexOrThrow(CalendarContract.Calendars._ID))
            val level = rows.getColumnIndex(CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL)
            // A provider that does not expose the column is treated as
            // writable; the insert of an event will report the truth anyway.
            val access = if (level >= 0 && !rows.isNull(level)) {
                rows.getInt(level)
            } else {
                CalendarContract.Calendars.CAL_ACCESS_OWNER
            }
            FoundCalendar(id, access)
        }
    }

    private fun createCalendar(resolver: ContentResolver): CalendarHandle {
        val values = ContentValues().apply {
            put(CalendarContract.Calendars.ACCOUNT_NAME, MANAGED_ACCOUNT_NAME)
            put(
                CalendarContract.Calendars.ACCOUNT_TYPE,
                CalendarContract.ACCOUNT_TYPE_LOCAL,
            )
            put(CalendarContract.Calendars.NAME, MANAGED_CALENDAR_NAME)
            put(
                CalendarContract.Calendars.CALENDAR_DISPLAY_NAME,
                MANAGED_CALENDAR_NAME,
            )
            put(
                CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL,
                CalendarContract.Calendars.CAL_ACCESS_OWNER,
            )
            put(CalendarContract.Calendars.OWNER_ACCOUNT, MANAGED_ACCOUNT_NAME)
            put(CalendarContract.Calendars.VISIBLE, 1)
            // Nothing outside this app may write the calendar behind the sync's
            // back: SYNC_EVENTS=0 keeps a sync adapter off, and there is none.
            put(CalendarContract.Calendars.SYNC_EVENTS, 0)
            put(CalendarContract.Calendars.CALENDAR_COLOR, MANAGED_CALENDAR_COLOR)
            put(CalendarContract.Calendars.CALENDAR_TIME_ZONE, zone.id)
        }
        val uri = resolver.insert(CalendarContract.Calendars.CONTENT_URI, values)
            ?: return CalendarHandle.Unavailable(
                "The calendar provider refused to create the local calendar " +
                    "\"$MANAGED_CALENDAR_NAME\". Create a local calendar with " +
                    "that name in the phone's calendar app, then sync again.",
            )
        return CalendarHandle.Ready(ContentUris.parseId(uri), created = true)
    }

    private data class FoundCalendar(val id: Long, val accessLevel: Int)

    /** The real writer: applies one op to the managed calendar only. */
    private inner class ContentRowWriter(
        private val calendarId: Long,
    ) : CalendarRowWriter {

        private val resolver = context.contentResolver

        override fun insert(event: PhoneCalendarEvent): String? {
            val values = eventValues(event, zone) ?: return null
            values.put(CalendarContract.Events.CALENDAR_ID, calendarId)
            val uri = resolver.insert(
                CalendarContract.Events.CONTENT_URI,
                values,
            ) ?: return null
            return ContentUris.parseId(uri).toString()
        }

        override fun update(eventId: String, event: PhoneCalendarEvent): Boolean {
            val id = eventId.toLongOrNull() ?: return false
            val values = eventValues(event, zone) ?: return false
            val changed = resolver.update(
                ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id),
                values,
                // Restrict to this calendar: an event id from another calendar
                // must not be overwritten by a buggy or hostile response.
                "${CalendarContract.Events.CALENDAR_ID} = ?",
                arrayOf(calendarId.toString()),
            )
            return changed > 0
        }

        override fun delete(eventId: String): Boolean {
            val id = eventId.toLongOrNull() ?: return false
            val removed = resolver.delete(
                ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id),
                "${CalendarContract.Events.CALENDAR_ID} = ?",
                arrayOf(calendarId.toString()),
            )
            return removed > 0
        }
    }
}

/** One op target, abstracted so the op loop can be tested without a device. */
internal interface CalendarRowWriter {
    /** Returns the new event id, or null when the provider refused the insert. */
    fun insert(event: PhoneCalendarEvent): String?

    /** False when the row no longer exists; that is not an error. */
    fun update(eventId: String, event: PhoneCalendarEvent): Boolean

    fun delete(eventId: String): Boolean
}

/** The counts one batch of ops produced. */
internal data class OpApplication(
    val created: Int = 0,
    val updated: Int = 0,
    val deleted: Int = 0,
    val skipped: Int = 0,
    val errors: List<String> = emptyList(),
)

/**
 * Applies the server's ops in the order it sent them.
 *
 * A missing row is a skip, not an error: the owner may have deleted the event
 * on the phone between the upload and the answer, and the contract says an
 * update or delete for a missing id is not a failure. A malformed op or a
 * provider error is collected so the rest still run and the card can report
 * exactly which op will be retried by the next manual sync.
 *
 * [uids] is mutated in place: creates record their new id, updates refresh the
 * uid, deletes drop the mapping.
 */
internal fun applyCalendarOps(
    ops: List<PhoneCalendarOp>,
    writer: CalendarRowWriter,
    uids: MutableMap<String, String>,
): OpApplication {
    var created = 0
    var updated = 0
    var deleted = 0
    var skipped = 0
    val errors = mutableListOf<String>()

    for (op in ops) {
        try {
            when (op.op) {
                "create" -> {
                    val event = op.event
                    if (event == null || op.uid.isBlank()) {
                        errors += "create: the op has no event or uid"
                        continue
                    }
                    if (parseEventInstant(event.startsAt) == null) {
                        errors += "create ${op.uid}: the event has no valid start time"
                        continue
                    }
                    val id = writer.insert(event)
                    if (id == null) {
                        errors += "create ${op.uid}: the calendar provider refused it"
                        continue
                    }
                    uids[id] = op.uid
                    created += 1
                }

                "update" -> {
                    val event = op.event
                    if (event == null || op.eventId.isBlank()) {
                        errors += "update: the op has no event_id or event"
                        continue
                    }
                    if (op.eventId.toLongOrNull() == null) {
                        errors += "update ${op.eventId}: not an event id"
                        continue
                    }
                    if (parseEventInstant(event.startsAt) == null) {
                        errors += "update ${op.eventId}: the event has no valid start time"
                        continue
                    }
                    if (writer.update(op.eventId, event)) {
                        if (op.uid.isNotBlank()) uids[op.eventId] = op.uid
                        updated += 1
                    } else {
                        skipped += 1
                    }
                }

                "delete" -> {
                    if (op.eventId.isBlank()) {
                        errors += "delete: the op has no event_id"
                        continue
                    }
                    if (op.eventId.toLongOrNull() == null) {
                        errors += "delete ${op.eventId}: not an event id"
                        continue
                    }
                    if (writer.delete(op.eventId)) deleted += 1 else skipped += 1
                    // Either way the row is not ours any more, so a mapping
                    // left behind would only make the next upload lie.
                    uids.remove(op.eventId)
                }

                else -> errors += "unknown op \"${op.op}\""
            }
        } catch (e: Exception) {
            val target = op.eventId.ifBlank { op.uid }
            errors += "${op.op} $target: ${e.message ?: e.javaClass.simpleName}"
        }
    }
    return OpApplication(created, updated, deleted, skipped, errors)
}

/** Records the uids the server linked to rows this phone created. */
internal fun applyCalendarAssignments(
    assignments: List<PhoneCalendarAssignment>,
    uids: MutableMap<String, String>,
) {
    for (assignment in assignments) {
        if (assignment.eventId.isBlank() || assignment.uid.isBlank()) continue
        uids[assignment.eventId] = assignment.uid
    }
}

/** Parses the wire form (`2026-12-15T09:00:00+08:00` or `...Z`). */
internal fun parseEventInstant(raw: String): Long? {
    if (raw.isBlank()) return null
    return runCatching { OffsetDateTime.parse(raw).toInstant().toEpochMilli() }
        .getOrNull()
}

/**
 * Formats a stored instant for the wire.
 *
 * All-day rows are UTC midnight by contract, so they are written as a `Z`
 * instant; a timed row keeps the phone's offset, which is what makes the
 * server's comparison and a human reading the JSON agree.
 */
internal fun isoTime(millis: Long, allDay: Boolean, zone: ZoneId): String =
    if (allDay) {
        Instant.ofEpochMilli(millis).toString()
    } else {
        // The explicit pattern keeps the seconds in the wire form the contract
        // shows (`09:00:00+08:00`); OffsetDateTime.toString drops a zero
        // seconds field, which is valid ISO but not what the example uses.
        WIRE_TIME.format(OffsetDateTime.ofInstant(Instant.ofEpochMilli(millis), zone))
    }

private val WIRE_TIME: DateTimeFormatter =
    DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssXXX")

/**
 * The UTC midnight of the local date an all-day instant falls on.
 *
 * The wire form is an instant plus the zone that recovers the date, so an
 * `Asia/Shanghai` all-day start arrives as `16:00Z` on the previous day. The
 * stored form is UTC midnight of that local date, which is how
 * `CalendarContract` represents an all-day row and what
 * [PhoneCommandRunner] writes.
 */
internal fun utcMidnightOf(millis: Long, zone: ZoneId): Long =
    Instant.ofEpochMilli(millis)
        .atZone(zone)
        .toLocalDate()
        .atStartOfDay(ZoneOffset.UTC)
        .toInstant()
        .toEpochMilli()

/** The zone that recovers an all-day row's date; a bad id falls back. */
private fun allDayZone(timezone: String, fallback: ZoneId): ZoneId =
    if (timezone.isBlank()) fallback
    else runCatching { ZoneId.of(timezone) }.getOrDefault(fallback)

private const val RRULE_PREFIX = "RRULE:"

/**
 * The RRULE body, without the property name.
 *
 * `CalendarContract` normally stores `FREQ=...` alone, but a row written by a
 * CalDAV client that stored the whole line must still round-trip; the server
 * writes and expects the body only.
 */
internal fun rruleValue(raw: String?): String {
    val trimmed = raw?.trim().orEmpty()
    if (trimmed.isEmpty()) return ""
    return if (
        trimmed.regionMatches(
            thisOffset = 0,
            other = RRULE_PREFIX,
            otherOffset = 0,
            length = RRULE_PREFIX.length,
            ignoreCase = true,
        )
    ) {
        trimmed.substring(RRULE_PREFIX.length).trim()
    } else {
        trimmed
    }
}

/**
 * The `Events` values for one full event write.
 *
 * Both insert and update use this: an op carries the full field set, and a
 * patch would keep a stale description or location that the host has already
 * replaced. Returns null when the start cannot be parsed.
 */
internal fun eventValues(event: PhoneCalendarEvent, zone: ZoneId): ContentValues? {
    val start = parseEventInstant(event.startsAt) ?: return null
    val rawEnd = parseEventInstant(event.endsAt)
    val allDay = event.allDay
    val eventZone = allDayZone(event.timezone, zone)
    // An all-day op arrives as an instant plus the zone that recovers its date
    // (`Asia/Shanghai` local midnight is `16:00Z` the day before), so the date
    // is taken in that zone and stored at UTC midnight, the form
    // `CalendarContract` expects.
    val startValue = if (allDay) utcMidnightOf(start, eventZone) else start
    val endValue = when {
        allDay -> maxOf(
            utcMidnightOf(rawEnd ?: (start + DAY_MS), eventZone),
            // DTEND is exclusive and an event must have a positive length: an
            // empty range becomes one full day, exactly as PhoneCommandRunner
            // creates it.
            startValue + DAY_MS,
        )

        rawEnd != null && rawEnd > start -> rawEnd

        else -> start + HOUR_MS
    }
    return ContentValues().apply {
        put(CalendarContract.Events.TITLE, event.title)
        put(CalendarContract.Events.DESCRIPTION, event.description)
        put(CalendarContract.Events.EVENT_LOCATION, event.location)
        put(CalendarContract.Events.DTSTART, startValue)
        put(CalendarContract.Events.DTEND, endValue)
        put(CalendarContract.Events.ALL_DAY, if (allDay) 1 else 0)
        put(
            CalendarContract.Events.EVENT_TIMEZONE,
            if (allDay) "UTC" else event.timezone.ifBlank { zone.id },
        )
        val rule = rruleValue(event.recurrence)
        // A full update must be able to clear a rule: writing "" would leave a
        // value a provider may reject, null is "no recurrence".
        if (rule.isEmpty()) {
            putNull(CalendarContract.Events.RRULE)
        } else {
            put(CalendarContract.Events.RRULE, rule)
        }
    }
}
