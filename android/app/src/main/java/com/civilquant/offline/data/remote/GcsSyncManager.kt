package com.civilquant.offline.data.remote

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.ProtocolException
import java.net.URL
import java.net.URLEncoder

data class HttpResponse(
    val statusCode: Int,
    val headers: Map<String, List<String>> = emptyMap(),
    val bodyBytes: ByteArray = ByteArray(0),
) {
    val bodyText: String
        get() = bodyBytes.toString(Charsets.UTF_8)

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is HttpResponse) return false
        return statusCode == other.statusCode &&
            headers == other.headers &&
            bodyBytes.contentEquals(other.bodyBytes)
    }

    override fun hashCode(): Int {
        var result = statusCode
        result = 31 * result + headers.hashCode()
        result = 31 * result + bodyBytes.contentHashCode()
        return result
    }
}

interface HttpTransport {
    fun request(
        method: String,
        url: String,
        headers: Map<String, String> = emptyMap(),
        bodyBytes: ByteArray? = null,
    ): HttpResponse
}

/**
 * Standard library HttpURLConnection / HttpsURLConnection transport with timeouts and safe error reading.
 *
 * Android's OkHttp-backed `HttpURLConnection` supports `PATCH` natively; when executed on desktop OpenJDK
 * (where `setRequestMethod("PATCH")` throws `ProtocolException`), this transport falls back to
 * `POST` with `X-HTTP-Method-Override: PATCH`.
 */
class UrlConnectionHttpTransport(
    private val connectTimeoutMs: Int = 15_000,
    private val readTimeoutMs: Int = 30_000,
) : HttpTransport {

    override fun request(
        method: String,
        url: String,
        headers: Map<String, String>,
        bodyBytes: ByteArray?,
    ): HttpResponse {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
            instanceFollowRedirects = false
            useCaches = false
        }

        try {
            val upperMethod = method.uppercase()
            try {
                conn.requestMethod = upperMethod
            } catch (_: ProtocolException) {
                if (upperMethod == "PATCH") {
                    conn.requestMethod = "POST"
                    conn.setRequestProperty("X-HTTP-Method-Override", "PATCH")
                } else {
                    throw ProtocolException("Unsupported HTTP method: $upperMethod")
                }
            }

            for ((key, value) in headers) {
                conn.setRequestProperty(key, value)
            }

            if (bodyBytes != null) {
                conn.doOutput = true
                conn.setFixedLengthStreamingMode(bodyBytes.size)
                conn.outputStream.use { out ->
                    out.write(bodyBytes)
                    out.flush()
                }
            }

            val statusCode = conn.responseCode
            val stream = if (statusCode < 400) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val responseBytes = stream?.use { input ->
                val buffer = ByteArrayOutputStream()
                input.copyTo(buffer)
                buffer.toByteArray()
            } ?: ByteArray(0)

            val filteredHeaders = buildMap<String, List<String>> {
                for ((key, values) in conn.headerFields) {
                    if (key != null && values != null) {
                        put(key, values)
                    }
                }
            }
            return HttpResponse(
                statusCode = statusCode,
                headers = filteredHeaders,
                bodyBytes = responseBytes,
            )
        } finally {
            conn.disconnect()
        }
    }
}

data class GcsSyncConfig(
    val bucketName: String,
    val prefix: String = "",
    val accessToken: String = "",
)

data class GcsSyncResult(
    val success: Boolean,
    val objectUri: String = "",
    val bundleJson: String? = null,
    val statusCode: Int = 0,
    val message: String = "",
)

/** Bucket-scoped Google Cloud Storage JSON API v1 sync client for `.cqoffline.json` bundles. */
class GcsSyncManager(
    private val transport: HttpTransport = UrlConnectionHttpTransport(),
) {

    fun validateBucketName(bucket: String): String = Companion.validateBucketName(bucket)

    fun sanitizePrefix(prefix: String?): String = Companion.sanitizePrefix(prefix)

    fun objectPath(prefix: String?, jobId: String, fileName: String = DEFAULT_BUNDLE_FILENAME): String =
        Companion.objectPath(prefix, jobId, fileName)

    suspend fun pullBundle(config: GcsSyncConfig, jobId: String): GcsSyncResult =
        withContext(Dispatchers.IO) {
            try {
                val bucket = validateBucketName(config.bucketName)
                val cleanPrefix = sanitizePrefix(config.prefix)
                val token = config.accessToken.trim()
                if (token.isEmpty()) {
                    return@withContext GcsSyncResult(
                        success = false,
                        statusCode = 401,
                        message = "GCS OAuth access token is required.",
                    )
                }

                val primaryPath = objectPath(cleanPrefix, jobId, DEFAULT_BUNDLE_FILENAME)
                val primaryResp = fetchObject(bucket, primaryPath, token)
                if (primaryResp.statusCode in 200..299) {
                    return@withContext GcsSyncResult(
                        success = true,
                        objectUri = "gs://$bucket/$primaryPath",
                        bundleJson = primaryResp.bodyText,
                        statusCode = primaryResp.statusCode,
                        message = "Downloaded $primaryPath",
                    )
                }

                if (primaryResp.statusCode == 404) {
                    val cleanJobId = sanitizeSegment(jobId, "jobId")
                    val fallbackPath = objectPath(cleanPrefix, jobId, "$cleanJobId.cqoffline.json")
                    val fallbackResp = fetchObject(bucket, fallbackPath, token)
                    if (fallbackResp.statusCode in 200..299) {
                        return@withContext GcsSyncResult(
                            success = true,
                            objectUri = "gs://$bucket/$fallbackPath",
                            bundleJson = fallbackResp.bodyText,
                            statusCode = fallbackResp.statusCode,
                            message = "Downloaded $fallbackPath",
                        )
                    }
                    return@withContext GcsSyncResult(
                        success = false,
                        objectUri = "gs://$bucket/$primaryPath",
                        statusCode = fallbackResp.statusCode,
                        message = formatGcsError(fallbackResp),
                    )
                }

                GcsSyncResult(
                    success = false,
                    objectUri = "gs://$bucket/$primaryPath",
                    statusCode = primaryResp.statusCode,
                    message = formatGcsError(primaryResp),
                )
            } catch (exc: Exception) {
                GcsSyncResult(
                    success = false,
                    message = exc.message ?: "GCS pull failed.",
                )
            }
        }

    suspend fun pushBundle(
        config: GcsSyncConfig,
        jobId: String,
        bundleJson: String,
    ): GcsSyncResult = withContext(Dispatchers.IO) {
        try {
            val bucket = validateBucketName(config.bucketName)
            val cleanPrefix = sanitizePrefix(config.prefix)
            val token = config.accessToken.trim()
            if (token.isEmpty()) {
                return@withContext GcsSyncResult(
                    success = false,
                    statusCode = 401,
                    message = "GCS OAuth access token is required.",
                )
            }

            val targetPath = objectPath(cleanPrefix, jobId, DEFAULT_BUNDLE_FILENAME)
            val encodedName = encodePathComponent(targetPath)
            val url =
                "https://storage.googleapis.com/upload/storage/v1/b/$bucket/o?uploadType=media&name=$encodedName"
            val resp = transport.request(
                method = "POST",
                url = url,
                headers = mapOf(
                    "Authorization" to "Bearer $token",
                    "Content-Type" to "application/json; charset=utf-8",
                ),
                bodyBytes = bundleJson.toByteArray(Charsets.UTF_8),
            )
            if (resp.statusCode in 200..299) {
                GcsSyncResult(
                    success = true,
                    objectUri = "gs://$bucket/$targetPath",
                    bundleJson = bundleJson,
                    statusCode = resp.statusCode,
                    message = "Uploaded $targetPath",
                )
            } else {
                GcsSyncResult(
                    success = false,
                    objectUri = "gs://$bucket/$targetPath",
                    statusCode = resp.statusCode,
                    message = formatGcsError(resp),
                )
            }
        } catch (exc: Exception) {
            GcsSyncResult(
                success = false,
                message = exc.message ?: "GCS push failed.",
            )
        }
    }

    private fun fetchObject(bucket: String, objPath: String, token: String): HttpResponse {
        val encodedObj = encodePathComponent(objPath)
        val url = "https://storage.googleapis.com/storage/v1/b/$bucket/o/$encodedObj?alt=media"
        return transport.request(
            method = "GET",
            url = url,
            headers = mapOf("Authorization" to "Bearer $token"),
        )
    }

    private fun formatGcsError(resp: HttpResponse): String {
        val raw = resp.bodyText.trim()
        return if (raw.isNotEmpty()) {
            "GCS HTTP ${resp.statusCode}: $raw"
        } else {
            "GCS HTTP ${resp.statusCode}"
        }
    }

    companion object {
        private const val DEFAULT_BUNDLE_FILENAME = "project.cqoffline.json"
        private val BUCKET_NAME_RE = Regex("^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$")
        private val IPV4_RE = Regex("""^\d{1,3}(?:\.\d{1,3}){3}$""")

        fun validateBucketName(bucket: String): String {
            val cleaned = bucket.trim()
            require(cleaned.isNotEmpty()) { "GCS bucket name must not be empty." }
            require(
                !cleaned.contains("gs://", ignoreCase = true) &&
                    !cleaned.contains('/') &&
                    !cleaned.contains('\\') &&
                    !cleaned.contains(".."),
            ) {
                "Invalid GCS bucket name: path separators, '..', or 'gs://' are forbidden."
            }
            require(BUCKET_NAME_RE.matches(cleaned)) {
                "Invalid GCS bucket name: must be 3-63 lowercase chars [a-z0-9._-] starting/ending with alphanumeric."
            }
            require(!cleaned.contains(".-") && !cleaned.contains("-.") && !IPV4_RE.matches(cleaned)) {
                "Invalid GCS bucket name format."
            }
            return cleaned
        }

        fun sanitizePrefix(prefix: String?): String {
            if (prefix == null) return ""
            val raw = prefix.trim()
            if (raw.isEmpty()) return ""
            require(
                !raw.contains("gs://", ignoreCase = true) &&
                    !raw.contains('\\') &&
                    !raw.contains('\u0000'),
            ) {
                "Invalid GCS prefix: scheme or backslash characters are forbidden."
            }
            val segments = raw.trim('/').split('/').filter { it.isNotEmpty() }
            for (seg in segments) {
                require(seg != "." && seg != ".." && !seg.contains("..")) {
                    "Invalid GCS prefix: path traversal is forbidden."
                }
            }
            return segments.joinToString("/")
        }

        private fun sanitizeSegment(value: String, label: String): String {
            val cleaned = sanitizePrefix(value)
            require(cleaned.isNotEmpty() && !cleaned.contains('/')) {
                "Invalid $label for GCS path."
            }
            return cleaned
        }

        fun objectPath(
            prefix: String?,
            jobId: String,
            fileName: String = DEFAULT_BUNDLE_FILENAME,
        ): String {
            val cleanPrefix = sanitizePrefix(prefix)
            val cleanJobId = sanitizeSegment(jobId, "jobId")
            val cleanFile = sanitizeSegment(fileName, "fileName")
            return if (cleanPrefix.isEmpty()) {
                "$cleanJobId/$cleanFile"
            } else {
                "$cleanPrefix/$cleanJobId/$cleanFile"
            }
        }

        private fun encodePathComponent(value: String): String =
            URLEncoder.encode(value, Charsets.UTF_8.name()).replace("+", "%20")
    }
}
