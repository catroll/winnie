package dev.winnie.monitor.data

import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

/** Error returned by the Winnie API. */
open class ApiException(
    val statusCode: Int,
    message: String,
) : IOException(message)

class UnauthorizedException(message: String) : ApiException(401, message)

/**
 * The subset of the Winnie API this app needs: a session and the room camera.
 *
 * It deliberately contains no Android types, so URL shapes, headers and JSON
 * decoding can be exercised from a JVM test against a stub server. The
 * assistant client has its own, much larger, client; this one is not a
 * dependency of it and does not grow when chat or meetings change.
 */
class MonitorApi(
    baseUrl: String,
    private val token: String? = null,
    private val client: OkHttpClient = defaultHttpClient,
) {
    private val root = baseUrl.trim().trimEnd('/')

    /** A minute is streamed; a slow link must not turn playback into a timeout. */
    private val binaryClient: OkHttpClient by lazy {
        client.newBuilder()
            .readTimeout(2, TimeUnit.MINUTES)
            .callTimeout(3, TimeUnit.MINUTES)
            .build()
    }

    suspend fun login(username: String, password: String): TokenResponse =
        postJson(
            path = "/api/v1/auth/login",
            body = json.encodeToString(LoginRequest(username, password)),
        )

    suspend fun register(username: String, password: String): TokenResponse =
        postJson(
            path = "/api/v1/auth/register",
            body = json.encodeToString(RegisterRequest(username, password)),
        )

    /** Redeem the one-time code tinyauth returned to this app's redirect. */
    suspend fun exchangeOidcCode(code: String, redirectUri: String): TokenResponse =
        postJson(
            path = "/api/v1/auth/oidc/exchange",
            body = json.encodeToString(OidcExchangeRequest(code, redirectUri)),
        )

    suspend fun me(): User = getJson("/api/v1/auth/me")

    /** Revokes the bearer token server-side; the caller clears local state first. */
    suspend fun logout() {
        execute(request("/api/v1/auth/logout").post(EMPTY_BODY).build())
    }

    // -- room camera -----------------------------------------------------

    suspend fun cameraStatus(): CameraStatus = getJson("/api/v1/senses/status")

    /** Turn monitoring off: the daemon releases the camera and records nothing. */
    suspend fun cameraPause(): CameraStatus =
        postJson("/api/v1/senses/pause", "{}")

    /** Turn monitoring back on and take the camera again. */
    suspend fun cameraResume(): CameraStatus =
        postJson("/api/v1/senses/resume", "{}")

    suspend fun cameraDays(): CameraDayList = getJson("/api/v1/senses/days")

    suspend fun cameraSegments(date: String): CameraSegmentList = getJson(
        "/api/v1/senses/segments?date=${encodeQuery(date)}&limit=2000",
    )

    /**
     * One JPEG of the live stream.
     *
     * The camera runs at 3 fps, so "watching live" is a polled frame rather than
     * an MJPEG or HLS stream: the same authenticated request as every other
     * call, and nothing to clean up when the screen closes.
     */
    suspend fun cameraSnapshot(): ByteArray = getBytes("/api/v1/senses/snapshot")

    /** One stored minute as MP4, the format every Android player accepts. */
    suspend fun cameraClip(date: String, name: String): ByteArray = getBytes(
        "/api/v1/senses/clip?date=${encodeQuery(date)}&name=${encodeQuery(name)}",
    )

    private suspend inline fun <reified T> getJson(path: String): T =
        decode(execute(request(path).get().build()))

    /** A binary body (snapshot, clip); the JSON helpers would corrupt it. */
    private suspend fun getBytes(path: String): ByteArray =
        withContext(Dispatchers.IO) {
            binaryClient.newCall(request(path).get().build()).execute().use { response ->
                if (!response.isSuccessful) {
                    val detail = errorDetail(response.body.string())
                    if (response.code == 401) {
                        throw UnauthorizedException(detail)
                    }
                    throw ApiException(response.code, detail)
                }
                response.body.bytes()
            }
        }

    private suspend inline fun <reified T> postJson(path: String, body: String): T =
        decode(
            execute(
                request(path).post(body.toRequestBody(JSON_MEDIA_TYPE)).build(),
            ),
        )

    private fun request(path: String): Request.Builder =
        Request.Builder()
            .url(root + path)
            .apply { if (token != null) header("Authorization", "Bearer $token") }

    private suspend fun execute(request: Request): String = withContext(Dispatchers.IO) {
        client.newCall(request).execute().use { response ->
            val text = response.body.string()
            if (!response.isSuccessful) {
                val detail = errorDetail(text)
                if (response.code == 401) {
                    throw UnauthorizedException(detail)
                }
                throw ApiException(response.code, detail)
            }
            text
        }
    }

    private inline fun <reified T> decode(text: String): T = json.decodeFromString(text)

    /** Encodes one query value; a `+` from URLEncoder means a literal plus there. */
    private fun encodeQuery(value: String): String =
        URLEncoder.encode(value, "UTF-8").replace("+", "%20")

    private fun errorDetail(body: String): String {
        if (body.isBlank()) return "request failed"
        return runCatching {
            json.parseToJsonElement(body).jsonObject["detail"]?.jsonPrimitive?.content
        }.getOrNull() ?: body.take(300)
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
        private val EMPTY_BODY = ByteArray(0).toRequestBody(null)

        val json: Json = Json {
            ignoreUnknownKeys = true
            explicitNulls = false
        }
    }
}

private val defaultHttpClient: OkHttpClient = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(30, TimeUnit.SECONDS)
    .writeTimeout(30, TimeUnit.SECONDS)
    .build()

@Serializable
private data class LoginRequest(val username: String, val password: String)

@Serializable
private data class OidcExchangeRequest(
    val code: String,
    @kotlinx.serialization.SerialName("redirect_uri") val redirectUri: String,
)

@Serializable
private data class RegisterRequest(val username: String, val password: String)
