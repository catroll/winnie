package dev.winnie.app.calendar

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * The uid map is the only thing that survives between two manual syncs, so a
 * wrong load would relink or duplicate events on the host. These tests use a
 * real `SharedPreferences` (Robolectric) rather than a device.
 */
@RunWith(RobolectricTestRunner::class)
class UidMapTest {

    private lateinit var context: Context
    private lateinit var map: UidMap

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        context.getSharedPreferences(UidMap.PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .clear()
            .commit()
        map = UidMap(context)
    }

    private fun store() = UidMap(context)

    @Test
    fun savesAndReloadsAMapping() {
        map.save(mapOf("42" to "uid-a", "43" to "uid-b"))

        assertEquals(
            mapOf("42" to "uid-a", "43" to "uid-b"),
            store().load(),
        )
    }

    @Test
    fun putAndRemoveAffectOnlyTheirEntry() {
        map.put("42", "uid-a")
        map.put("43", "uid-b")

        assertEquals("uid-a", store().uidOf("42"))

        map.remove("42")

        assertNull(store().uidOf("42"))
        assertEquals("uid-b", store().uidOf("43"))
    }

    @Test
    fun blankIdsAndUidsAreNotStored() {
        map.put("", "uid-a")
        map.put("42", "")

        assertTrue(store().load().isEmpty())
    }

    @Test
    fun pruningKeepsRowsOutsideTheSyncWindow() {
        map.save(mapOf("1" to "uid-1", "2" to "uid-2", "3" to "uid-3"))

        // 3 still exists but is outside the window: the caller passes the whole
        // calendar's ids, so it must survive.
        val removed = map.prune(setOf("1", "3"))

        assertEquals(1, removed)
        assertEquals(mapOf("1" to "uid-1", "3" to "uid-3"), store().load())
    }

    @Test
    fun pruningAnUnchangedCalendarWritesNothingBack() {
        map.save(mapOf("1" to "uid-1"))

        assertEquals(0, map.prune(setOf("1")))
        assertEquals(mapOf("1" to "uid-1"), store().load())
    }

    @Test
    fun aCorruptFileReadsAsEmptyInsteadOfFailingTheSync() {
        context.getSharedPreferences(UidMap.PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(UidMap.KEY_ENTRIES, "{not json")
            .commit()

        assertTrue(store().load().isEmpty())
        assertEquals(0, store().prune(setOf("1")))
    }
}
