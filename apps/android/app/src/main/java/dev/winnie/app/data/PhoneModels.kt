package dev.winnie.app.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject

/**
 * Wire models for `/api/v1/phone`.
 *
 * The upload kinds mirror the server's per-kind item models exactly; the
 * server rejects unknown fields, so a rename here fails at the edge rather
 * than being silently ignored. Times are ISO-8601 strings with an offset.
 */

@Serializable
data class PhoneCalendarItem(
    @SerialName("external_id") val externalId: String,
    @SerialName("calendar_id") val calendarId: String = "",
    @SerialName("calendar_name") val calendarName: String = "",
    val title: String = "",
    val description: String = "",
    val location: String = "",
    @SerialName("starts_at") val startsAt: String? = null,
    @SerialName("ends_at") val endsAt: String? = null,
    @SerialName("all_day") val allDay: Boolean = false,
    val timezone: String = "",
    val recurrence: String = "",
    val exdate: String = "",
    val organizer: String = "",
    val status: String = "",
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class PhoneCallItem(
    @SerialName("external_id") val externalId: String,
    val number: String = "",
    @SerialName("cached_name") val cachedName: String = "",
    val direction: String = "unknown",
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("duration_seconds") val durationSeconds: Int = 0,
    @SerialName("sim_account") val simAccount: String = "",
    @SerialName("is_new") val isNew: Boolean = false,
)

@Serializable
data class PhoneMessageItem(
    @SerialName("external_id") val externalId: String,
    @SerialName("thread_id") val threadId: String = "",
    val address: String = "",
    val direction: String = "inbox",
    val body: String = "",
    val subject: String = "",
    @SerialName("received_at") val receivedAt: String? = null,
    @SerialName("is_read") val isRead: Boolean = true,
    val kind: String = "sms",
)

@Serializable
data class PhoneContactBirthday(
    val month: Int,
    val day: Int,
    // Null when the provider stored `--MM-DD`: the owner never entered a year.
    val year: Int? = null,
    val type: String = "birthday",
)

@Serializable
data class PhoneContactItem(
    @SerialName("external_id") val externalId: String,
    @SerialName("display_name") val displayName: String = "",
    val numbers: List<String> = emptyList(),
    val emails: List<String> = emptyList(),
    val organization: String = "",
    val starred: Boolean = false,
    val birthdays: List<PhoneContactBirthday> = emptyList(),
)

@Serializable
data class PhoneNotificationItem(
    @SerialName("external_id") val externalId: String,
    @SerialName("package_name") val packageName: String = "",
    @SerialName("app_label") val appLabel: String = "",
    val title: String = "",
    val text: String = "",
    val category: String = "",
    @SerialName("posted_at") val postedAt: String? = null,
    @SerialName("is_ongoing") val isOngoing: Boolean = false,
    @SerialName("is_clearable") val isClearable: Boolean = true,
)

@Serializable
data class PhoneLocationItem(
    @SerialName("external_id") val externalId: String,
    val latitude: Double,
    val longitude: Double,
    @SerialName("accuracy_m") val accuracyM: Double? = null,
    @SerialName("altitude_m") val altitudeM: Double? = null,
    @SerialName("speed_mps") val speedMps: Double? = null,
    val provider: String = "",
    @SerialName("captured_at") val capturedAt: String? = null,
)

@Serializable
data class PhoneAppItem(
    @SerialName("external_id") val externalId: String,
    val label: String = "",
    @SerialName("package_name") val packageName: String = "",
    @SerialName("version_name") val versionName: String = "",
    @SerialName("version_code") val versionCode: Long = 0,
    @SerialName("is_system") val isSystem: Boolean = false,
    @SerialName("is_enabled") val isEnabled: Boolean = true,
    @SerialName("installed_at") val installedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

/**
 * One sync batch. `items` is a JSON array because the server validates the
 * item shape per `kind`; the client encodes each source's typed items into it
 * with their own serializer.
 */
@Serializable
data class PhoneSyncRequest(
    val kind: String,
    val mode: String = "incremental",
    val cursor: String = "",
    val items: JsonArray = JsonArray(emptyList()),
    val deleted: List<String> = emptyList(),
    // A full snapshot may cover only a window (calendar). The server then
    // diffs deletions inside that window and leaves older rows alone.
    val since: String? = null,
    val until: String? = null,
    val device: PhoneDeviceSnapshot? = null,
)

@Serializable
data class PhoneDeviceSnapshot(
    val name: String = "",
    val manufacturer: String = "",
    val model: String = "",
    @SerialName("os_version") val osVersion: String = "",
    @SerialName("app_version") val appVersion: String = "",
    val timezone: String = "",
    val scopes: List<String> = emptyList(),
    val info: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class PhoneDevicePayload(
    @SerialName("device_key") val deviceKey: String,
    val name: String = "",
    val platform: String = "android",
    val manufacturer: String = "",
    val model: String = "",
    @SerialName("os_version") val osVersion: String = "",
    @SerialName("app_version") val appVersion: String = "",
    val timezone: String = "",
    val scopes: List<String> = emptyList(),
    val info: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class PhoneSyncState(
    val kind: String,
    val cursor: String = "",
    @SerialName("last_sync_at") val lastSyncAt: String? = null,
    @SerialName("full_sync_at") val fullSyncAt: String? = null,
    @SerialName("last_error") val lastError: String = "",
    @SerialName("accepted_total") val acceptedTotal: Int = 0,
)

@Serializable
data class PhoneDevice(
    val id: String,
    @SerialName("device_key") val deviceKey: String = "",
    val name: String = "",
    val platform: String = "android",
    val manufacturer: String = "",
    val model: String = "",
    @SerialName("os_version") val osVersion: String = "",
    @SerialName("app_version") val appVersion: String = "",
    val timezone: String = "",
    val scopes: List<String> = emptyList(),
    val info: JsonObject = JsonObject(emptyMap()),
    val revoked: Boolean = false,
    @SerialName("last_seen_at") val lastSeenAt: String? = null,
    @SerialName("last_sync_at") val lastSyncAt: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    val states: List<PhoneSyncState> = emptyList(),
)

@Serializable
data class PhoneSyncResult(
    val kind: String,
    val accepted: Int = 0,
    val deleted: Int = 0,
    val cursor: String = "",
    @SerialName("server_time") val serverTime: String = "",
    @SerialName("interval_minutes") val intervalMinutes: Int = 30,
)

@Serializable
data class PhoneKindCount(
    val kind: String,
    val count: Int = 0,
)

@Serializable
data class PhoneDeviceStatus(
    val device: PhoneDevice,
    val counts: List<PhoneKindCount> = emptyList(),
)

@Serializable
data class PhoneSummary(
    val devices: List<PhoneDeviceStatus> = emptyList(),
    val counts: List<PhoneKindCount> = emptyList(),
    @SerialName("last_sync_at") val lastSyncAt: String? = null,
    @SerialName("stale_minutes") val staleMinutes: Int? = null,
    @SerialName("pending_commands") val pendingCommands: Int = 0,
)

@Serializable
data class PhoneCommand(
    val id: String,
    @SerialName("device_id") val deviceId: String = "",
    val kind: String = "",
    val payload: JsonObject = JsonObject(emptyMap()),
    val summary: String = "",
    val status: String = "",
    val result: String = "",
    val error: String = "",
    @SerialName("expires_at") val expiresAt: String? = null,
    @SerialName("approved_at") val approvedAt: String? = null,
    @SerialName("completed_at") val completedAt: String? = null,
    @SerialName("created_at") val createdAt: String = "",
)

@Serializable
data class PhoneCommandResult(
    val status: String,
    val result: String = "",
    val error: String = "",
)

@Serializable
data class PhoneDeviceIds(
    val kind: String = "",
    @SerialName("external_ids") val externalIds: List<String> = emptyList(),
)

// -- on-demand calendar / contacts sync ---------------------------------
//
// This is a different protocol from the `kind` batches above: the request
// carries the complete window of the managed calendar, and the response
// carries whole events the phone must insert or overwrite. The request model
// deliberately has no default values, so `Json`'s `encodeDefaults = false`
// cannot drop empty description/location/recurrence fields: the server
// expects the full field set on every row.

/** One row of the managed calendar, as the sync request sends it. */
@Serializable
data class PhoneCalendarSyncEvent(
    @SerialName("event_id") val eventId: String,
    val uid: String,
    val title: String,
    val description: String,
    val location: String,
    @SerialName("all_day") val allDay: Boolean,
    @SerialName("starts_at") val startsAt: String,
    @SerialName("ends_at") val endsAt: String,
    val timezone: String,
    val recurrence: String,
)

/** The full field set of one event inside an op; it carries no local id. */
@Serializable
data class PhoneCalendarEvent(
    val title: String = "",
    val description: String = "",
    val location: String = "",
    @SerialName("all_day") val allDay: Boolean = false,
    @SerialName("starts_at") val startsAt: String = "",
    @SerialName("ends_at") val endsAt: String = "",
    val timezone: String = "",
    val recurrence: String = "",
)

/** One instruction from the server, applied in the order it was received. */
@Serializable
data class PhoneCalendarOp(
    val op: String = "",
    val uid: String = "",
    @SerialName("event_id") val eventId: String = "",
    val event: PhoneCalendarEvent? = null,
)

/** A phone row the server linked to a remote UID on this run. */
@Serializable
data class PhoneCalendarAssignment(
    @SerialName("event_id") val eventId: String = "",
    val uid: String = "",
)

/** Informational: the phone's edit won and was pushed to Radicale. */
@Serializable
data class PhoneCalendarConflict(
    val uid: String = "",
    val reason: String = "",
    val fields: List<String> = emptyList(),
)

@Serializable
data class PhoneCalendarGuards(
    @SerialName("deletions_skipped") val deletionsSkipped: Int = 0,
    val window: List<String> = emptyList(),
)

@Serializable
data class PhoneCalendarSyncRequest(
    val calendar: String,
    val since: String,
    val until: String,
    val events: List<PhoneCalendarSyncEvent>,
)

@Serializable
data class PhoneCalendarSyncResponse(
    val ok: Boolean = false,
    val linked: Int = 0,
    val ops: List<PhoneCalendarOp> = emptyList(),
    val assignments: List<PhoneCalendarAssignment> = emptyList(),
    val conflicts: List<PhoneCalendarConflict> = emptyList(),
    @SerialName("deleted_remote") val deletedRemote: Int = 0,
    val guards: PhoneCalendarGuards = PhoneCalendarGuards(),
    val errors: List<String> = emptyList(),
    val message: String = "",
)

/**
 * The address-book answer (`ContactsSyncOut` on the host).
 *
 * It reports only counts and errors: the contact sync is one-way, so there is
 * no linked count and no message, and the phone's system address book is never
 * written.
 */
@Serializable
data class PhoneContactsSyncResponse(
    val created: Int = 0,
    val updated: Int = 0,
    val deleted: Int = 0,
    val skipped: Int = 0,
    val guards: PhoneContactsGuards = PhoneContactsGuards(),
    val errors: List<String> = emptyList(),
)

@Serializable
data class PhoneContactsGuards(
    val blocked: Boolean = false,
    val reasons: List<String> = emptyList(),
    @SerialName("skipped_deletions") val skippedDeletions: List<String> = emptyList(),
)
