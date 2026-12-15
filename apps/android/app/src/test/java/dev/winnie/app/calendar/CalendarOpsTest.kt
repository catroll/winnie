package dev.winnie.app.calendar

import dev.winnie.app.data.PhoneCalendarAssignment
import dev.winnie.app.data.PhoneCalendarEvent
import dev.winnie.app.data.PhoneCalendarOp
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The op loop is where a server answer turns into local rows, so it is tested
 * without a device: a fake writer records what would have been written and the
 * uid map is a plain mutable map.
 */
class CalendarOpsTest {

    private val event = PhoneCalendarEvent(
        title = "带图图去上课",
        startsAt = "2026-12-15T09:00:00+08:00",
        endsAt = "2026-12-15T10:00:00+08:00",
        timezone = "Asia/Shanghai",
    )

    private class FakeWriter(var existing: Set<String> = emptySet()) : CalendarRowWriter {
        var nextId = 100L
        var refuseInsert = false
        var throwOnUpdate: Exception? = null
        val inserted = mutableListOf<Pair<String, PhoneCalendarEvent>>()
        val updated = mutableListOf<String>()
        val deleted = mutableListOf<String>()

        override fun insert(event: PhoneCalendarEvent): String? {
            if (refuseInsert) return null
            val id = (nextId++).toString()
            inserted += id to event
            return id
        }

        override fun update(eventId: String, event: PhoneCalendarEvent): Boolean {
            throwOnUpdate?.let { throw it }
            updated += eventId
            return eventId in existing
        }

        override fun delete(eventId: String): Boolean {
            deleted += eventId
            val found = eventId in existing
            existing = existing - eventId
            return found
        }
    }

    @Test
    fun appliesCreatesUpdatesAndDeletesInOrderAndRecordsUids() {
        val writer = FakeWriter(existing = setOf("7"))
        val uids = mutableMapOf("7" to "old-uid")

        val applied = applyCalendarOps(
            ops = listOf(
                PhoneCalendarOp(op = "create", uid = "uid-new", event = event),
                PhoneCalendarOp(
                    op = "update",
                    eventId = "7",
                    uid = "uid-7",
                    event = event.copy(title = "renamed"),
                ),
                PhoneCalendarOp(op = "delete", eventId = "8", uid = "uid-8"),
            ),
            writer = writer,
            uids = uids,
        )

        assertEquals(1, applied.created)
        assertEquals(1, applied.updated)
        assertEquals(0, applied.deleted)
        // 8 was already gone: the contract calls that a skip, not a failure.
        assertEquals(1, applied.skipped)
        assertTrue(applied.errors.isEmpty())
        assertEquals(1, writer.inserted.size)
        assertEquals(listOf("7"), writer.updated)
        assertEquals(listOf("8"), writer.deleted)
        assertEquals(mapOf("100" to "uid-new", "7" to "uid-7"), uids)
    }

    @Test
    fun anUpdateForAMissingRowIsNotAnErrorAndKeepsTheOldUid() {
        val writer = FakeWriter(existing = emptySet())
        val uids = mutableMapOf("42" to "old-uid")

        val applied = applyCalendarOps(
            listOf(PhoneCalendarOp(op = "update", eventId = "42", uid = "uid-42", event = event)),
            writer,
            uids,
        )

        assertEquals(0, applied.updated)
        assertEquals(1, applied.skipped)
        assertTrue(applied.errors.isEmpty())
        // The row is gone, so linking a uid to it would be pointless; keeping
        // the previous entry is harmless because the id is never read again.
        assertEquals(mapOf("42" to "old-uid"), uids)
    }

    @Test
    fun aDeleteDropsTheMappingEvenWhenTheRowWasAlreadyGone() {
        val writer = FakeWriter(existing = emptySet())
        val uids = mutableMapOf("41" to "uid-41")

        val applied = applyCalendarOps(
            listOf(PhoneCalendarOp(op = "delete", eventId = "41", uid = "uid-41")),
            writer,
            uids,
        )

        assertEquals(1, applied.skipped)
        assertTrue(uids.isEmpty())
    }

    @Test
    fun aRefusedInsertIsReportedInsteadOfCountedAsCreated() {
        val writer = FakeWriter().apply { refuseInsert = true }
        val uids = mutableMapOf<String, String>()

        val applied = applyCalendarOps(
            listOf(PhoneCalendarOp(op = "create", uid = "uid-new", event = event)),
            writer,
            uids,
        )

        assertEquals(0, applied.created)
        assertEquals(1, applied.errors.size)
        // No row and no uid: the next sync must still see this as a new event.
        assertTrue(uids.isEmpty())
    }

    @Test
    fun anEventWithoutAUsableStartIsRejected() {
        val writer = FakeWriter()

        val applied = applyCalendarOps(
            listOf(
                PhoneCalendarOp(
                    op = "create",
                    uid = "uid-new",
                    event = event.copy(startsAt = "not a time"),
                ),
            ),
            writer,
            mutableMapOf(),
        )

        assertEquals(0, applied.created)
        assertEquals(1, applied.errors.size)
        assertTrue(writer.inserted.isEmpty())
    }

    @Test
    fun malformedOpsAreReportedAndTheRestStillRun() {
        val writer = FakeWriter(existing = setOf("9"))

        val applied = applyCalendarOps(
            ops = listOf(
                PhoneCalendarOp(op = "create", uid = ""),
                PhoneCalendarOp(op = "update", eventId = "x", event = event),
                PhoneCalendarOp(op = "delete", eventId = ""),
                PhoneCalendarOp(op = "rename", eventId = "9"),
                PhoneCalendarOp(op = "delete", eventId = "9"),
            ),
            writer = writer,
            uids = mutableMapOf(),
        )

        assertEquals(4, applied.errors.size)
        assertEquals(1, applied.deleted)
    }

    @Test
    fun aProviderExceptionDoesNotAbortTheRemainingOps() {
        val writer = FakeWriter(existing = setOf("7")).apply {
            throwOnUpdate = SecurityException("WRITE_CALENDAR denied")
        }

        val applied = applyCalendarOps(
            ops = listOf(
                PhoneCalendarOp(op = "update", eventId = "7", event = event),
                PhoneCalendarOp(op = "delete", eventId = "7"),
            ),
            writer = writer,
            uids = mutableMapOf(),
        )

        assertEquals(1, applied.errors.size)
        assertEquals(1, applied.deleted)
    }

    @Test
    fun assignmentsLinkPhoneRowsToServerUids() {
        val uids = mutableMapOf("7" to "old")

        applyCalendarAssignments(
            listOf(
                PhoneCalendarAssignment(eventId = "7", uid = "new"),
                PhoneCalendarAssignment(eventId = "8", uid = "uid-8"),
                PhoneCalendarAssignment(eventId = "", uid = "ignored"),
                PhoneCalendarAssignment(eventId = "9", uid = ""),
            ),
            uids,
        )

        assertEquals(mapOf("7" to "new", "8" to "uid-8"), uids)
    }
}
