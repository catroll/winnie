package dev.winnie.monitor.data

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MonitorApiTest {

    private lateinit var server: HttpServer
    private val received = mutableListOf<ReceivedRequest>()
    private var respond: (ReceivedRequest) -> StubResponse = {
        StubResponse(200, "{}".toByteArray(), "application/json")
    }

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
    fun loginSendsCredentialsAndParsesTheToken() = runBlocking {
        respond = {
            StubResponse(
                200,
                """
                {
                  "access_token": "token-123",
                  "token_type": "bearer",
                  "expires_at": "2026-12-31T00:00:00Z",
                  "user": {
                    "id": "u1",
                    "username": "alice",
                    "display_name": null,
                    "created_at": "2026-10-31T00:00:00"
                  }
                }
                """.trimIndent().toByteArray(),
                "application/json",
            )
        }

        val token = api().login("alice", "secret")

        assertEquals("token-123", token.accessToken)
        assertEquals("alice", token.user.username)
        val request = received.single()
        assertEquals("POST", request.method)
        assertEquals("/api/v1/auth/login", request.path)
        assertTrue(request.body.contains("\"username\":\"alice\""))
        assertTrue(request.body.contains("\"password\":\"secret\""))
    }

    @Test
    fun cameraStatusCarriesTheBearerTokenAndParsesCameraFields() = runBlocking {
        respond = {
            StubResponse(
                200,
                """
                {
                  "ok": true,
                  "camera": "running",
                  "people": 2,
                  "activity": "moving",
                  "resolution": "2560x1440",
                  "target_fps": 3.0,
                  "detect_error": null,
                  "disk_free_bytes": 1073741824,
                  "minutes_saved": 42,
                  "last_frame_at": "2026-12-07T20:41:54"
                }
                """.trimIndent().toByteArray(),
                "application/json",
            )
        }

        val status = api(token = "abc").cameraStatus()

        assertEquals("running", status.camera)
        assertEquals(2, status.people)
        assertEquals("moving", status.activity)
        assertEquals(1_073_741_824L, status.diskFreeBytes)
        assertEquals("2026-12-07T20:41:54", status.lastFrameAt)
        assertEquals("/api/v1/senses/status", received.single().path)
        assertEquals("Bearer abc", received.single().headers["Authorization"])
    }

    @Test
    fun pauseAndResumeArePosts() = runBlocking {
        respond = {
            StubResponse(
                200,
                """{"ok":true,"camera":"paused"}""".toByteArray(),
                "application/json",
            )
        }

        api(token = "abc").cameraPause()
        api(token = "abc").cameraResume()

        assertEquals("POST", received[0].method)
        assertEquals("/api/v1/senses/pause", received[0].path)
        assertEquals("POST", received[1].method)
        assertEquals("/api/v1/senses/resume", received[1].path)
    }

    @Test
    fun daysAndSegmentsKeepTheDetectorFields() = runBlocking {
        respond = { request ->
            when {
                request.path.endsWith("/days") -> StubResponse(
                    200,
                    """
                    {"days":[{"date":"2026-12-07","segments":321,"bytes":1234,"static":41}]}
                    """.trimIndent().toByteArray(),
                    "application/json",
                )

                else -> StubResponse(
                    200,
                    """
                    {"segments":[{
                      "file":"data/camera/2026-12-07/2041.mkv",
                      "start":"2026-12-07T20:41:00",
                      "frames":18,
                      "bytes":91234,
                      "max_score":0.87,
                      "people":2,
                      "complete":true,
                      "static":false
                    }]}
                    """.trimIndent().toByteArray(),
                    "application/json",
                )
            }
        }

        val days = api(token = "abc").cameraDays().days
        val segments = api(token = "abc").cameraSegments("2026-12-07").segments

        assertEquals(321, days.single().segments)
        assertEquals(41, days.single().static)
        val segment = segments.single()
        assertEquals("2026-12-07T20:41:00", segment.start)
        assertEquals(2, segment.people)
        assertEquals(0.87, segment.maxScore!!, 0.0001)
        assertEquals("/api/v1/senses/segments", received[1].path)
        assertTrue(received[1].query.contains("date=2026-12-07"))
        assertTrue(received[1].query.contains("limit=2000"))
    }

    @Test
    fun snapshotReturnsRawBytesAndDoesNotDecodeThemAsJson() = runBlocking {
        val jpeg = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0x00)
        respond = {
            StubResponse(200, jpeg, "image/jpeg")
        }

        val bytes = api(token = "abc").cameraSnapshot()

        assertArrayEquals(jpeg, bytes)
        assertEquals("/api/v1/senses/snapshot", received.single().path)
    }

    @Test
    fun clipQueryEncodesTheDateAndTheName() = runBlocking {
        respond = {
            StubResponse(200, byteArrayOf(0, 0, 0, 0x18), "video/mp4")
        }

        api(token = "abc").cameraClip("2026-12-07", "2041 take.mkv")

        val request = received.single()
        assertEquals("/api/v1/senses/clip", request.path)
        assertTrue(request.query.contains("date=2026-12-07"))
        assertTrue(request.query.contains("name=2041%20take.mkv"))
    }

    @Test
    fun unauthorizedKeepsTheServerDetail() {
        respond = {
            StubResponse(
                401,
                """{"detail":"Not authenticated"}""".toByteArray(),
                "application/json",
            )
        }

        val error = assertThrows(UnauthorizedException::class.java) {
            runBlocking { api().me() }
        }
        assertEquals("Not authenticated", error.message)
    }

    @Test
    fun logoutPostsToTheAuthRoute() = runBlocking {
        respond = { StubResponse(204, ByteArray(0), "application/json") }

        api(token = "abc").logout()

        assertEquals("POST", received.single().method)
        assertEquals("/api/v1/auth/logout", received.single().path)
    }

    private fun api(token: String? = null): MonitorApi =
        MonitorApi("http://127.0.0.1:${server.address.port}", token)

    private fun handle(exchange: HttpExchange) {
        val body = exchange.requestBody.readBytes().toString(Charsets.ISO_8859_1)
        val request = ReceivedRequest(
            method = exchange.requestMethod,
            path = exchange.requestURI.path,
            query = exchange.requestURI.rawQuery.orEmpty(),
            headers = exchange.requestHeaders.entries.associate {
                it.key to it.value.joinToString(",")
            },
            body = body,
        )
        received += request
        val response = respond(request)
        exchange.responseHeaders.add("Content-Type", response.contentType)
        val length = if (response.body.isEmpty()) -1L else response.body.size.toLong()
        exchange.sendResponseHeaders(response.status, length)
        exchange.responseBody.use { if (response.body.isNotEmpty()) it.write(response.body) }
    }

    private data class ReceivedRequest(
        val method: String,
        val path: String,
        val query: String,
        val headers: Map<String, String>,
        val body: String,
    )

    private data class StubResponse(
        val status: Int,
        val body: ByteArray,
        val contentType: String,
    )
}
