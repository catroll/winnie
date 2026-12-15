package dev.winnie.app.data

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.encodeToJsonElement
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Wire contract checks for the phone endpoints, against a real HTTP server. */
class PhoneApiTest {

    private lateinit var server: HttpServer
    private val requests = mutableListOf<Captured>()
    private var respond: (Captured) -> String = { "{}" }
    private var status = 200

    @Before
    fun setUp() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { exchange -> handle(exchange) }
        server.executor = Executors.newCachedThreadPool()
        server.start()
    }

    @After
    fun tearDown() {
        server.stop(0)
    }

    @Test
    fun syncPostsTheTypedBatch() = runBlocking {
        status = 200
        respond = {
            """
            {"kind":"message","accepted":1,"deleted":0,"cursor":"11",
             "server_time":"2026-11-01T06:00:00Z","interval_minutes":30}
            """.trimIndent()
        }
        val item = PhoneMessageItem(
            externalId = "11",
            threadId = "3",
            address = "+8613800138000",
            direction = "inbox",
            body = "hello",
            receivedAt = "2026-11-01T05:59:00Z",
            isRead = false,
        )
        val request = PhoneSyncRequest(
            kind = "message",
            mode = "incremental",
            cursor = "10",
            items = JsonArray(
                listOf(WinnieApi.json.encodeToJsonElement(PhoneMessageItem.serializer(), item))
            ),
        )

        val result = api().syncPhone("dev-1", request)

        assertEquals(1, result.accepted)
        assertEquals("11", result.cursor)
        assertEquals(30, result.intervalMinutes)

        val captured = requests.single()
        assertEquals("POST", captured.method)
        assertEquals("/api/v1/phone/devices/dev-1/sync", captured.path)
        assertEquals("Bearer token", captured.authorization)
        assertTrue(captured.body.contains("\"kind\":\"message\""))
        assertTrue(captured.body.contains("\"external_id\":\"11\""))
        assertTrue(captured.body.contains("\"cursor\":\"10\""))
        assertTrue(captured.body.contains("\"is_read\":false"))
    }

    @Test
    fun pendingCommandsParsePayloadAndStatus() = runBlocking {
        respond = {
            """
            [{"id":"c1","device_id":"d1","kind":"sms.send",
              "payload":{"address":"+861", "body":"hi"},
              "summary":"send SMS","status":"dispatched","result":"","error":"",
              "expires_at":null,"approved_at":null,"completed_at":null,
              "created_at":"2026-11-01T05:00:00Z"}]
            """.trimIndent()
        }

        val commands = api().pendingPhoneCommands("d1")

        assertEquals(1, commands.size)
        assertEquals("sms.send", commands[0].kind)
        assertEquals("dispatched", commands[0].status)
        assertEquals("+861", commands[0].payload["address"].toString().trim('"'))
        assertEquals("/api/v1/phone/devices/d1/commands", requests.single().path)
    }

    @Test
    fun reportSendsStatusAndBody() = runBlocking {
        respond = {
            """
            {"id":"c1","device_id":"d1","kind":"sms.send","payload":{},
             "summary":"send SMS","status":"succeeded","result":"ok","error":"",
             "expires_at":null,"approved_at":null,"completed_at":null,
             "created_at":"2026-11-01T05:00:00Z"}
            """.trimIndent()
        }

        val updated = api().reportPhoneCommand(
            "d1",
            "c1",
            PhoneCommandResult(status = "succeeded", result = "ok"),
        )

        assertEquals("succeeded", updated.status)
        assertEquals("/api/v1/phone/devices/d1/commands/c1/result", requests.single().path)
        assertTrue(requests.single().body.contains("\"status\":\"succeeded\""))
    }

    @Test
    fun idsEncodeTheWindow() = runBlocking {
        respond = { """{"kind":"calendar","external_ids":["1","2"]}""" }

        val ids = api().phoneDeviceIds(
            "d1",
            "calendar",
            since = "2026-11-01T00:00:00+08:00",
            until = "2026-12-01T00:00:00+08:00",
        )

        assertEquals(listOf("1", "2"), ids)
        val path = requests.single().path
        assertTrue(path.startsWith("/api/v1/phone/devices/d1/ids?"))
        // A raw + in a query string decodes as a space, so it must be escaped.
        assertTrue(path.contains("since=2026-11-01T00%3A00%3A00%2B08%3A00"))
    }

    @Test
    fun summaryParsesCountsAndStaleness() = runBlocking {
        respond = {
            """
            {"devices":[{"device":{"id":"d1","device_key":"k","name":"Pixel 8",
              "platform":"android","manufacturer":"Google","model":"Pixel 8",
              "os_version":"17","app_version":"0.1.0","timezone":"Asia/Shanghai",
              "scopes":["message"],"info":{},"revoked":false,
              "last_seen_at":null,"last_sync_at":null,"created_at":"",
              "states":[]},"counts":[{"kind":"message","count":7}]}],
             "counts":[{"kind":"message","count":7}],
             "last_sync_at":null,"stale_minutes":12,"pending_commands":2}
            """.trimIndent()
        }

        val summary = api().phoneSummary()

        assertEquals("Pixel 8", summary.devices.single().device.name)
        assertEquals(7, summary.counts.single().count)
        assertEquals(12, summary.staleMinutes)
        assertEquals(2, summary.pendingCommands)
    }

    @Test
    fun wipeUsesDelete() = runBlocking {
        respond = { """{"removed":12}""" }

        api().wipePhoneDevice("d1")

        assertEquals("DELETE", requests.single().method)
        assertEquals("/api/v1/phone/devices/d1/data", requests.single().path)
    }

    @Test
    fun registerPostsTheDeviceProfile() = runBlocking {
        respond = {
            """
            {"id":"d1","device_key":"key-1","name":"Pixel 8","platform":"android",
             "manufacturer":"Google","model":"Pixel 8","os_version":"17",
             "app_version":"0.1.0","timezone":"Asia/Shanghai","scopes":["message"],
             "info":{},"revoked":false,"last_seen_at":null,"last_sync_at":null,
             "created_at":"2026-11-01T05:00:00Z","states":[]}
            """.trimIndent()
        }

        val device = api().registerPhoneDevice(
            PhoneDevicePayload(
                deviceKey = "key-1",
                name = "Pixel 8",
                scopes = listOf("message"),
            )
        )

        assertEquals("d1", device.id)
        assertEquals("/api/v1/phone/devices", requests.single().path)
        assertTrue(requests.single().body.contains("\"device_key\":\"key-1\""))
        assertTrue(requests.single().body.contains("\"scopes\":[\"message\"]"))
    }

    @Test
    fun calendarSyncPostsTheWholeWindowAndParsesOps() = runBlocking {
        respond = {
            """
            {"ok":true,"linked":2,
             "ops":[
               {"op":"create","uid":"uid-new","event":{"title":"带图图去上课",
                "description":"","location":"","all_day":false,
                "starts_at":"2026-12-15T09:00:00+08:00",
                "ends_at":"2026-12-15T10:00:00+08:00",
                "timezone":"Asia/Shanghai","recurrence":""}},
               {"op":"update","event_id":"42","uid":"uid-42","event":{"title":"改名",
                "description":"","location":"","all_day":false,
                "starts_at":"2026-12-15T09:00:00+08:00",
                "ends_at":"2026-12-15T10:00:00+08:00",
                "timezone":"Asia/Shanghai","recurrence":""}},
               {"op":"delete","event_id":"41","uid":"uid-41"}],
             "assignments":[{"event_id":"77","uid":"uid-77"}],
             "conflicts":[{"uid":"uid-42","reason":"phone wins","fields":["title"]}],
             "deleted_remote":1,
             "guards":{"deletions_skipped":0},
             "errors":[],
             "message":""}
            """.trimIndent()
        }
        val request = PhoneCalendarSyncRequest(
            calendar = "WLB 计划",
            since = "2026-10-20",
            until = "2027-12-14",
            events = listOf(
                PhoneCalendarSyncEvent(
                    eventId = "42",
                    uid = "",
                    title = "带图图去上课",
                    description = "",
                    location = "",
                    allDay = false,
                    startsAt = "2026-12-15T09:00:00+08:00",
                    endsAt = "2026-12-15T10:00:00+08:00",
                    timezone = "Asia/Shanghai",
                    recurrence = "",
                ),
            ),
        )

        val result = api().calendarSync("d1", request)

        assertEquals(2, result.linked)
        assertEquals("create", result.ops[0].op)
        assertEquals("带图图去上课", result.ops[0].event?.title)
        assertEquals("42", result.ops[1].eventId)
        assertEquals("41", result.ops[2].eventId)
        assertEquals("uid-77", result.assignments.single().uid)
        assertEquals(1, result.conflicts.size)
        assertEquals(1, result.deletedRemote)
        assertEquals(0, result.guards.deletionsSkipped)
        assertTrue(result.errors.isEmpty())

        val captured = requests.single()
        assertEquals("POST", captured.method)
        assertEquals("/api/v1/phone/devices/d1/calendar-sync", captured.path)
        // Every field is present even when empty: the server sees the full row,
        // and an empty uid is what marks a phone-created event.
        assertTrue(captured.body.contains("\"calendar\":\"WLB 计划\""))
        assertTrue(captured.body.contains("\"event_id\":\"42\""))
        assertTrue(captured.body.contains("\"title\":\"带图图去上课\""))
        assertTrue(captured.body.contains("\"uid\":\"\""))
        assertTrue(captured.body.contains("\"recurrence\":\"\""))
        assertTrue(captured.body.contains("\"all_day\":false"))
    }

    @Test
    fun contactsSyncPostsAnEmptyBodyAndParsesCounts() = runBlocking {
        // The host route's ContactsSyncOut: counts, guards and errors only.
        respond = {
            """
            {"created":3,"updated":1,"deleted":0,"skipped":2,
             "guards":{"blocked":false,"reasons":[],
                       "skipped_deletions":["contact-9"]},
             "errors":[]}
            """.trimIndent()
        }

        val result = api().contactsSync("d1")

        assertEquals(3, result.created)
        assertEquals(1, result.updated)
        assertEquals(2, result.skipped)
        assertEquals(listOf("contact-9"), result.guards.skippedDeletions)
        assertTrue(result.errors.isEmpty())
        val captured = requests.single()
        assertEquals("POST", captured.method)
        assertEquals("/api/v1/phone/devices/d1/contacts-sync", captured.path)
        assertEquals("{}", captured.body)
    }

    @Test
    fun calendarSyncReportsHostSideRowErrors() = runBlocking {
        respond = {
            """
            {"ok":false,"linked":0,"ops":[],"assignments":[],"conflicts":[],
             "deleted_remote":0,"guards":{"deletions_skipped":0},
             "errors":["row 42: the event has no title"],"message":""}
            """.trimIndent()
        }

        val request = PhoneCalendarSyncRequest(
            calendar = "WLB 计划",
            since = "2026-10-20",
            until = "2027-12-14",
            events = emptyList(),
        )

        val result = api().calendarSync("d1", request)

        assertEquals(1, result.errors.size)
        assertFalse(result.ok)
    }

    private fun api() = WinnieApi("http://127.0.0.1:${server.address.port}", "token")

    private fun handle(exchange: HttpExchange) {
        val body = exchange.requestBody.readBytes().toString(Charsets.UTF_8)
        val captured = Captured(
            method = exchange.requestMethod,
            path = exchange.requestURI.toString(),
            body = body,
            authorization = exchange.requestHeaders.getFirst("Authorization").orEmpty(),
        )
        requests += captured
        val payload = respond(captured).toByteArray()
        exchange.responseHeaders.add("Content-Type", "application/json")
        exchange.sendResponseHeaders(status, payload.size.toLong())
        exchange.responseBody.use { it.write(payload) }
    }

    private data class Captured(
        val method: String,
        val path: String,
        val body: String,
        val authorization: String,
    )
}
