package dev.winnie.app.calendar

import android.provider.CalendarContract
import dev.winnie.app.data.PhoneCalendarEvent
import java.time.Instant
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * The field conventions the host relies on: all-day rows are UTC midnight with
 * an exclusive end, a timed row keeps its zone, and RRULE is stored without
 * the property name. These are pure value mappings, so no device is needed.
 */
@RunWith(RobolectricTestRunner::class)
class CalendarEventMappingTest {

    private val zone = ZoneId.of("Asia/Shanghai")

    private fun values(event: PhoneCalendarEvent) =
        eventValues(event, zone) ?: error("the event should have mapped")

    @Test
    fun anAllDayOpIsStoredAtUtcMidnightOfItsLocalDate() {
        // The host sends an all-day row as an instant plus the zone that
        // recovers its date: Shanghai local midnight is 16:00Z the day before.
        val event = PhoneCalendarEvent(
            title = "休息",
            allDay = true,
            startsAt = "2026-12-19T16:00:00+00:00",
            endsAt = "2026-12-20T16:00:00+00:00",
            timezone = "Asia/Shanghai",
        )

        val values = values(event)

        assertEquals(
            Instant.parse("2026-12-20T00:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTSTART),
        )
        assertEquals(
            Instant.parse("2026-12-21T00:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTEND),
        )
        assertEquals(1, values.getAsInteger(CalendarContract.Events.ALL_DAY))
        assertEquals("UTC", values.getAsString(CalendarContract.Events.EVENT_TIMEZONE))
    }

    @Test
    fun anAllDayOpAlreadyAtUtcMidnightKeepsItsDate() {
        val values = values(
            PhoneCalendarEvent(
                title = "休息",
                allDay = true,
                startsAt = "2026-12-20T00:00:00Z",
                endsAt = "2026-12-21T00:00:00Z",
                timezone = "UTC",
            ),
        )

        assertEquals(
            Instant.parse("2026-12-20T00:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTSTART),
        )
        assertEquals(
            Instant.parse("2026-12-21T00:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTEND),
        )
    }

    @Test
    fun anAllDayEventWithoutAnEndBecomesOneFullDay() {
        val event = PhoneCalendarEvent(
            title = "休息",
            allDay = true,
            startsAt = "2026-12-19T16:00:00+00:00",
            endsAt = "",
            timezone = "Asia/Shanghai",
        )

        val values = values(event)
        val start = Instant.parse("2026-12-20T00:00:00Z").toEpochMilli()

        assertEquals(start, values.getAsLong(CalendarContract.Events.DTSTART))
        assertEquals(start + DAY_MS, values.getAsLong(CalendarContract.Events.DTEND))
    }

    @Test
    fun anAllDayEventWithAnUnknownZoneFallsBackToThePhoneZone() {
        val values = values(
            PhoneCalendarEvent(
                title = "休息",
                allDay = true,
                startsAt = "2026-12-19T16:00:00+00:00",
                endsAt = "",
                timezone = "Not/AZone",
            ),
        )

        assertEquals(
            Instant.parse("2026-12-20T00:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTSTART),
        )
    }

    @Test
    fun aTimedEventKeepsItsStartAndZone() {
        val event = PhoneCalendarEvent(
            title = "上课",
            startsAt = "2026-12-15T09:00:00+08:00",
            endsAt = "2026-12-15T10:00:00+08:00",
            timezone = "Asia/Shanghai",
        )

        val values = values(event)

        assertEquals(
            Instant.parse("2026-12-15T01:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTSTART),
        )
        assertEquals(
            Instant.parse("2026-12-15T02:00:00Z").toEpochMilli(),
            values.getAsLong(CalendarContract.Events.DTEND),
        )
        assertEquals(0, values.getAsInteger(CalendarContract.Events.ALL_DAY))
        assertEquals(
            "Asia/Shanghai",
            values.getAsString(CalendarContract.Events.EVENT_TIMEZONE),
        )
    }

    @Test
    fun aBlankZoneFallsBackToThePhoneZone() {
        val values = values(
            PhoneCalendarEvent(
                title = "上课",
                startsAt = "2026-12-15T09:00:00+08:00",
                endsAt = "2026-12-15T10:00:00+08:00",
                timezone = "",
            ),
        )

        assertEquals(
            "Asia/Shanghai",
            values.getAsString(CalendarContract.Events.EVENT_TIMEZONE),
        )
    }

    @Test
    fun aRecurrenceIsStoredWithoutThePropertyName() {
        val values = values(
            PhoneCalendarEvent(
                title = "每周复盘",
                startsAt = "2026-12-15T09:00:00+08:00",
                endsAt = "2026-12-15T10:00:00+08:00",
                recurrence = "RRULE:FREQ=WEEKLY;BYDAY=MO",
            ),
        )

        assertEquals(
            "FREQ=WEEKLY;BYDAY=MO",
            values.getAsString(CalendarContract.Events.RRULE),
        )
    }

    @Test
    fun anEmptyRecurrenceClearsTheColumn() {
        val values = values(
            PhoneCalendarEvent(
                title = "一次性",
                startsAt = "2026-12-15T09:00:00+08:00",
                endsAt = "2026-12-15T10:00:00+08:00",
                recurrence = "",
            ),
        )

        assertTrue(values.containsKey(CalendarContract.Events.RRULE))
        assertNull(values.getAsString(CalendarContract.Events.RRULE))
    }

    @Test
    fun anEventWithoutAUsableStartDoesNotMap() {
        assertNull(
            eventValues(
                PhoneCalendarEvent(title = "broken", startsAt = "", endsAt = ""),
                zone,
            ),
        )
    }

    @Test
    fun parsesBothWireForms() {
        assertEquals(
            Instant.parse("2026-12-15T01:00:00Z").toEpochMilli(),
            parseEventInstant("2026-12-15T09:00:00+08:00"),
        )
        assertEquals(
            Instant.parse("2026-12-15T01:00:00Z").toEpochMilli(),
            parseEventInstant("2026-12-15T01:00:00Z"),
        )
        assertNull(parseEventInstant(""))
        assertNull(parseEventInstant("tomorrow"))
    }

    @Test
    fun allDayInstantsAreFormattedInUtcAndTimedOnesInTheGivenZone() {
        val midnight = Instant.parse("2026-12-20T00:00:00Z").toEpochMilli()

        assertEquals("2026-12-20T00:00:00Z", isoTime(midnight, allDay = true, zone))
        assertEquals(
            "2026-12-20T08:00:00+08:00",
            isoTime(midnight, allDay = false, zone),
        )
    }

    @Test
    fun utcMidnightIsTakenInTheZoneThatRecoversTheAllDayDate() {
        // 16:00Z on the 19th is local midnight on the 20th in Shanghai.
        assertEquals(
            Instant.parse("2026-12-20T00:00:00Z").toEpochMilli(),
            utcMidnightOf(
                Instant.parse("2026-12-19T16:00:00Z").toEpochMilli(),
                ZoneId.of("Asia/Shanghai"),
            ),
        )
        // The same instant is the 19th when UTC is the event's zone.
        assertEquals(
            Instant.parse("2026-12-19T00:00:00Z").toEpochMilli(),
            utcMidnightOf(
                Instant.parse("2026-12-19T16:00:00Z").toEpochMilli(),
                java.time.ZoneOffset.UTC,
            ),
        )
    }

    @Test
    fun rruleValueHandlesPrefixesCaseAndBlanks() {
        assertEquals("FREQ=DAILY", rruleValue("FREQ=DAILY"))
        assertEquals("FREQ=DAILY", rruleValue("RRULE:FREQ=DAILY"))
        assertEquals("FREQ=DAILY", rruleValue("rrule:FREQ=DAILY"))
        assertEquals("", rruleValue(null))
        assertEquals("", rruleValue("   "))
    }

    @Test
    fun theDescriptionAndLocationAreOverwrittenInFull() {
        // A full update is what lets the host remove a value the owner deleted
        // there; a patch-style write would leave it behind.
        val values = values(
            PhoneCalendarEvent(
                title = "t",
                description = "",
                location = "",
                startsAt = "2026-12-15T09:00:00+08:00",
                endsAt = "2026-12-15T10:00:00+08:00",
            ),
        )

        assertEquals("", values.getAsString(CalendarContract.Events.DESCRIPTION))
        assertEquals("", values.getAsString(CalendarContract.Events.EVENT_LOCATION))
        assertFalse(values.containsKey(CalendarContract.Events.CALENDAR_ID))
    }

    private companion object {
        const val DAY_MS = 24L * 60L * 60L * 1000L
    }
}
