package dev.winnie.app.ui.account

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.winnie.app.AppContainer
import dev.winnie.app.AppStrings
import dev.winnie.app.R
import dev.winnie.app.calendar.PhoneCalendarSyncOutcome
import dev.winnie.app.data.PhoneContactsSyncResponse
import dev.winnie.app.data.friendlyMessage
import dev.winnie.app.phone.PhoneScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** What the calendar card shows: whether a run is in flight, and its report. */
data class CalendarSyncUi(
    val running: Boolean = false,
    val result: String = "",
)

/**
 * Runs the one-button calendar and contacts sync.
 *
 * The order is the contract's: upload the two snapshots first (the contacts
 * one is what the host's address-book writer reads), then the calendar round
 * trip, then the contacts writer. Nothing here schedules work: the coroutine
 * lives in [viewModelScope], so closing the screen cancels it, which is the
 * "foreground only" requirement expressed as code.
 *
 * The card is only usable while the Calendar and Contacts scopes are on. That
 * is the existing opt-in for what leaves the phone; this action adds no new
 * consent of its own, and a disabled scope is reported instead of uploaded.
 */
class CalendarSyncViewModel(private val container: AppContainer) : ViewModel() {

    private val _ui = MutableStateFlow(CalendarSyncUi())
    val ui: StateFlow<CalendarSyncUi> = _ui.asStateFlow()

    fun syncNow() {
        if (_ui.value.running) return
        _ui.update { it.copy(running = true, result = "") }
        viewModelScope.launch {
            val result = withContext(Dispatchers.IO) { runSync() }
            _ui.update { it.copy(running = false, result = result) }
        }
    }

    private suspend fun runSync(): String {
        val prefs = container.phonePrefs
        val scopes = setOf(PhoneScope.CALENDAR, PhoneScope.CONTACTS)
        if (!prefs.masterEnabled || scopes.any { !prefs.isEnabled(it) }) {
            return AppStrings.get(R.string.calendar_sync_enable_scopes)
        }

        val upload = container.newPhoneSyncEngine().syncScopesNow(scopes)
        if (upload.unauthorized) {
            return AppStrings.get(R.string.phone_message_session_expired)
        }

        val lines = mutableListOf<String>()
        if (upload.errors.isNotEmpty()) {
            lines += AppStrings.get(
                R.string.calendar_sync_upload_failed,
                upload.errors.joinToString("; "),
            )
        }

        val calendar = container.newCalendarSync().sync()
        lines += calendarReport(calendar)

        if (PhoneScope.CONTACTS !in upload.uploadedScopes) {
            lines += AppStrings.get(R.string.calendar_sync_contacts_skipped)
        } else {
            lines += syncContacts()
        }
        return lines.joinToString("\n")
    }

    /**
     * The address-book writer runs only after this run's contact snapshot
     * upload succeeded. Calling it with a stale or missing snapshot would let
     * the host's deletion guards act on data the owner never sent.
     */
    private suspend fun syncContacts(): String {
        val deviceId = container.phonePrefs.deviceId
        val api = container.phoneApi()
        if (deviceId == null || api == null) {
            return AppStrings.get(
                R.string.calendar_sync_contacts_failed,
                AppStrings.get(R.string.phone_message_not_synced),
            )
        }
        return try {
            contactsReport(api.contactsSync(deviceId))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            AppStrings.get(R.string.calendar_sync_contacts_failed, e.friendlyMessage())
        }
    }

    private fun contactsReport(response: PhoneContactsSyncResponse): String {
        val lines = mutableListOf(
            AppStrings.get(
                R.string.calendar_sync_contacts_result,
                response.created,
                response.updated,
                response.deleted,
                response.skipped,
            ),
        )
        if (response.guards.skippedDeletions.isNotEmpty()) {
            lines += AppStrings.get(
                R.string.calendar_sync_guard_deletions,
                response.guards.skippedDeletions.size,
            )
        }
        if (response.errors.isNotEmpty()) {
            lines += AppStrings.get(
                R.string.calendar_sync_errors,
                response.errors.joinToString("; "),
            )
        }
        return lines.joinToString("\n")
    }

    private fun calendarReport(outcome: PhoneCalendarSyncOutcome): String {
        val changed = outcome.created + outcome.updated + outcome.deleted
        // A run that never got as far as an op (no calendar, no session, a
        // transport failure) has nothing to report but why.
        if (outcome.linked == 0 && changed == 0 && outcome.errors.isNotEmpty()) {
            return AppStrings.get(
                R.string.calendar_sync_calendar_failed,
                outcome.errors.joinToString("; "),
            )
        }
        val lines = mutableListOf(
            AppStrings.get(
                R.string.calendar_sync_calendar_result,
                outcome.linked,
                outcome.created,
                outcome.updated,
                outcome.deleted,
                outcome.skipped,
            ),
        )
        if (outcome.conflicts > 0) {
            lines += AppStrings.get(R.string.calendar_sync_conflicts, outcome.conflicts)
        }
        if (outcome.warnings.isNotEmpty()) {
            lines += AppStrings.get(
                R.string.calendar_sync_warnings,
                outcome.warnings.joinToString("; "),
            )
        }
        if (outcome.message.isNotBlank()) {
            lines += AppStrings.get(R.string.calendar_sync_server_message, outcome.message)
        }
        if (outcome.errors.isNotEmpty()) {
            lines += AppStrings.get(
                R.string.calendar_sync_errors,
                outcome.errors.joinToString("; "),
            )
        }
        return lines.joinToString("\n")
    }
}
