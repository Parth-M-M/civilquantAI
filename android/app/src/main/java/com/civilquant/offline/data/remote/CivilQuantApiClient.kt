package com.civilquant.offline.data.remote

import com.civilquant.offline.data.repository.CqOfflineMixConfig
import com.civilquant.offline.domain.MixConfig
import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonParser
import com.google.gson.annotations.SerializedName
import com.google.gson.reflect.TypeToken
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.net.URLEncoder
import java.util.UUID

data class ApiSession(
    val accessToken: String? = null,
    val csrfToken: String? = null,
    val user: ApiUser? = null,
)

class ApiException(
    val statusCode: Int,
    val detail: String,
    val code: String? = null,
) : RuntimeException("HTTP $statusCode: $detail")

data class UploadFilePart(
    val fileName: String,
    val contentType: String = "application/octet-stream",
    val bytes: ByteArray,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is UploadFilePart) return false
        return fileName == other.fileName &&
            contentType == other.contentType &&
            bytes.contentEquals(other.bytes)
    }

    override fun hashCode(): Int {
        var result = fileName.hashCode()
        result = 31 * result + contentType.hashCode()
        result = 31 * result + bytes.contentHashCode()
        return result
    }
}

data class ApiUser(
    @SerializedName("id") val id: String = "",
    @SerializedName("email") val email: String = "",
    @SerializedName("email_verified") val emailVerified: Boolean = false,
    @SerializedName("has_google_link") val hasGoogleLink: Boolean = false,
    @SerializedName("created_at") val createdAt: String? = null,
)

data class AuthResponse(
    @SerializedName("user") val user: ApiUser = ApiUser(),
    @SerializedName("csrf_token") val csrfToken: String? = null,
    @SerializedName("verify_email_token") val verifyEmailToken: String? = null,
    @SerializedName("token_usage") val tokenUsage: Map<String, Any?>? = null,
)

data class VerifyEmailResponse(
    @SerializedName("verified") val verified: Boolean = false,
    @SerializedName("user") val user: ApiUser = ApiUser(),
)

data class ForgotPasswordResponse(
    @SerializedName("ok") val ok: Boolean = false,
    @SerializedName("message") val message: String = "",
    @SerializedName("reset_token") val resetToken: String? = null,
)

data class ResetPasswordResponse(
    @SerializedName("ok") val ok: Boolean = false,
    @SerializedName("user") val user: ApiUser = ApiUser(),
)

data class VaultSlotDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("user_id") val userId: String = "",
    @SerializedName("priority") val priority: Int = 1,
    @SerializedName("provider") val provider: String = "",
    @SerializedName("model_chain") val modelChain: List<String> = emptyList(),
    @SerializedName("base_url") val baseUrl: String? = null,
    @SerializedName("is_active") val isActive: Boolean = true,
    @SerializedName("has_api_key") val hasApiKey: Boolean = false,
    @SerializedName("masked_key") val maskedKey: String = "",
)

data class ApiKeysListResponse(
    @SerializedName("slots") val slots: List<VaultSlotDto> = emptyList(),
    @SerializedName("providers") val providers: Map<String, Any?> = emptyMap(),
)

data class VaultSlotUpsertResponse(
    @SerializedName("slot") val slot: VaultSlotDto = VaultSlotDto(),
)

data class GcsConfigDto(
    @SerializedName("user_id") val userId: String = "",
    @SerializedName("bucket_name") val bucketName: String = "",
    @SerializedName("prefix") val prefix: String = "",
    @SerializedName("auth_mode") val authMode: String = "service_account",
    @SerializedName("has_credentials") val hasCredentials: Boolean = false,
    @SerializedName("masked_credential") val maskedCredential: String = "",
    @SerializedName("verified_at") val verifiedAt: String? = null,
    @SerializedName("least_privilege_note") val leastPrivilegeNote: String? = null,
    @SerializedName("ok") val ok: Boolean? = null,
)

data class GcsSettingsResponse(
    @SerializedName("config") val config: GcsConfigDto? = null,
    @SerializedName("least_privilege_note") val leastPrivilegeNote: String? = null,
)

data class JobSummaryDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("user_id") val userId: String = "",
    @SerializedName("status") val status: String = "",
    @SerializedName("active_stage") val activeStage: String = "",
    @SerializedName("verifier_status") val verifierStatus: String = "",
    @SerializedName("baseline_status") val baselineStatus: String = "",
    @SerializedName("created_at") val createdAt: String? = null,
    @SerializedName("expires_at") val expiresAt: String? = null,
)

data class JobsListResponse(
    @SerializedName("jobs") val jobs: List<JobSummaryDto> = emptyList(),
)

data class JobFileDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("source_file") val sourceFile: String = "",
    @SerializedName("mime_type") val mimeType: String = "",
    @SerializedName("sha256") val sha256: String = "",
    @SerializedName("page_count") val pageCount: Int = 0,
    @SerializedName("sheet_role") val sheetRole: String = "",
)

data class PageSummaryDto(
    @SerializedName("source_file") val sourceFile: String = "",
    @SerializedName("page_number") val pageNumber: Int = 1,
    @SerializedName("page_kind") val pageKind: String = "",
    @SerializedName("sheet_role") val sheetRole: String = "",
    @SerializedName("width_px") val widthPx: Int = 0,
    @SerializedName("height_px") val heightPx: Int = 0,
    @SerializedName("dpi") val dpi: Int = 300,
    @SerializedName("warnings") val warnings: List<String> = emptyList(),
)

data class Stage3RowDto(
    @SerializedName("row_id") val rowId: String = "",
    @SerializedName("source_file") val sourceFile: String = "",
    @SerializedName("page_number") val pageNumber: Int = 1,
    @SerializedName("sheet_role") val sheetRole: String = "UNKNOWN",
    @SerializedName("element_type") val elementType: String = "SLAB",
    @SerializedName("mark") val mark: String = "",
    @SerializedName("zone_or_level") val zoneOrLevel: String = "",
    @SerializedName("width") val width: String = "",
    @SerializedName("depth_or_thick") val depthOrThick: String = "",
    @SerializedName("span_or_length") val spanOrLength: String = "",
    @SerializedName("breadth") val breadth: String = "",
    @SerializedName("plan_count") val planCount: String = "1",
    @SerializedName("concrete_grade") val concreteGrade: String = "",
    @SerializedName("steel_grade") val steelGrade: String = "",
    @SerializedName("main_rebar_spec") val mainRebarSpec: String = "",
    @SerializedName("dist_or_sec_rebar_spec") val distOrSecRebarSpec: String = "",
    @SerializedName("stirrup_or_tie_spec") val stirrupOrTieSpec: String = "",
    @SerializedName("source_unit") val sourceUnit: String = "mm",
    @SerializedName("status_flag") val statusFlag: String = "OK",
    @SerializedName("manual_review_status") val manualReviewStatus: String = "PENDING",
    @SerializedName("verifier_status") val verifierStatus: String = "PENDING",
    @SerializedName("confidence") val confidence: Double = 1.0,
    @SerializedName("raw_metadata") val rawMetadata: Map<String, Any?> = emptyMap(),
)

data class AuditEntryDto(
    @SerializedName("audit_id") val auditId: String = "",
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("row_id") val rowId: String = "",
    @SerializedName("field_name") val fieldName: String = "",
    @SerializedName("old_val") val oldVal: String = "",
    @SerializedName("new_val") val newVal: String = "",
    @SerializedName("edited_by") val editedBy: String = "",
    @SerializedName("edited_at") val editedAt: String? = null,
)

data class SignOffDto(
    @SerializedName("signoff_id") val signoffId: String = "",
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("signed_by") val signedBy: String = "",
    @SerializedName("snapshot_sha256") val snapshotSha256: String = "",
    @SerializedName("acknowledged_warnings") val acknowledgedWarnings: List<String> = emptyList(),
    @SerializedName("is_valid") val isValid: Boolean = true,
    @SerializedName("invalidated_reason") val invalidatedReason: String? = null,
    @SerializedName("signed_at") val signedAt: String? = null,
)

data class JobDetailResponse(
    @SerializedName("job") val job: JobSummaryDto = JobSummaryDto(),
    @SerializedName("files") val files: List<JobFileDto> = emptyList(),
    @SerializedName("pages") val pages: List<PageSummaryDto> = emptyList(),
    @SerializedName("rows") val rows: List<Stage3RowDto> = emptyList(),
    @SerializedName("is_code_warnings") val isCodeWarnings: List<String> = emptyList(),
    @SerializedName("signoff") val signoff: SignOffDto? = null,
    @SerializedName("audit_trail") val auditTrail: List<AuditEntryDto> = emptyList(),
    @SerializedName("stage5_unlocked") val stage5Unlocked: Boolean = false,
    @SerializedName("overlay_files") val overlayFiles: List<String> = emptyList(),
    @SerializedName("baseline_report") val baselineReport: Map<String, Any?>? = null,
    @SerializedName("boq_summary") val boqSummary: Map<String, Any?>? = null,
    @SerializedName("advisory_markdown") val advisoryMarkdown: String? = null,
)

data class JobResumeResponse(
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("status") val status: String = "",
    @SerializedName("active_stage") val activeStage: String = "",
    @SerializedName("verifier_status") val verifierStatus: String = "",
    @SerializedName("row_count") val rowCount: Int = 0,
    @SerializedName("flagged_count") val flaggedCount: Int = 0,
    @SerializedName("is_code_warnings") val isCodeWarnings: List<String> = emptyList(),
    @SerializedName("rows") val rows: List<Stage3RowDto> = emptyList(),
    @SerializedName("pages") val pages: List<PageSummaryDto> = emptyList(),
    @SerializedName("resumed_from_checkpoint") val resumedFromCheckpoint: String? = null,
)

data class JobRowsResponse(
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("rows") val rows: List<Stage3RowDto> = emptyList(),
)

data class RowMutationResponse(
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("status") val status: String = "",
    @SerializedName("row_count") val rowCount: Int = 0,
    @SerializedName("audit_count") val auditCount: Int = 0,
    @SerializedName("skipped_row_ids") val skippedRowIds: List<String> = emptyList(),
    @SerializedName("rows") val rows: List<Stage3RowDto> = emptyList(),
)

data class SignOffResponse(
    @SerializedName("status") val status: String = "",
    @SerializedName("signoff") val signoff: SignOffDto = SignOffDto(),
)

data class CalculateResponse(
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("status") val status: String = "",
    @SerializedName("baseline_status") val baselineStatus: String = "",
    @SerializedName("stage5_unlocked") val stage5Unlocked: Boolean = false,
    @SerializedName("signoff_invalidated") val signoffInvalidated: Boolean = false,
    @SerializedName("signoff") val signoff: SignOffDto? = null,
    @SerializedName("baseline_report") val baselineReport: Map<String, Any?>? = null,
    @SerializedName("boq_result") val boqResult: Map<String, Any?>? = null,
    @SerializedName("advisory_report") val advisoryReport: Map<String, Any?>? = null,
    @SerializedName("artifacts") val artifacts: Map<String, String> = emptyMap(),
    @SerializedName("rebar_warnings") val rebarWarnings: List<String> = emptyList(),
)

data class GcsSyncJobResponse(
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("bucket_name") val bucketName: String? = null,
    @SerializedName("prefix") val prefix: String? = null,
    @SerializedName("uploaded_objects") val uploadedObjects: List<String> = emptyList(),
    @SerializedName("count") val count: Int = 0,
    @SerializedName("object_uri") val objectUri: String? = null,
    @SerializedName("requires_web_resignoff") val requiresWebResignoff: Boolean? = null,
    @SerializedName("signoff_invalidated") val signoffInvalidated: Boolean? = null,
    @SerializedName("job_status") val jobStatus: String? = null,
    @SerializedName("bundle") val bundle: Map<String, Any?>? = null,
)

/**
 * REST client for `backend/app/web_api.py` handling cookie auth (`cq_access_token`, `cq_csrf_token`),
 * `X-CSRF-Token` double-submit on mutations, multipart drawing uploads, and typed FastAPI error mapping.
 */
class CivilQuantApiClient(
    baseUrl: String,
    private val transport: HttpTransport = UrlConnectionHttpTransport(),
) {
    @Volatile
    private var normalizedBaseUrl: String = baseUrl.trim().trimEnd('/')
    private val gson: Gson = GsonBuilder().create()
    private val mapType = object : TypeToken<Map<String, Any?>>() {}.type

    fun currentBaseUrl(): String = normalizedBaseUrl

    fun setBaseUrl(baseUrl: String) {
        val cleaned = baseUrl.trim().trimEnd('/')
        require(cleaned.startsWith("http://") || cleaned.startsWith("https://")) {
            "Server URL must start with http:// or https://"
        }
        normalizedBaseUrl = cleaned
    }

    private var accessToken: String? = null
    private var csrfToken: String? = null
    private var currentUser: ApiUser? = null

    @Synchronized
    fun currentSession(): ApiSession = ApiSession(accessToken, csrfToken, currentUser)

    @Synchronized
    fun restoreSession(session: ApiSession) {
        accessToken = session.accessToken?.takeIf { it.isNotBlank() }
        csrfToken = session.csrfToken?.takeIf { it.isNotBlank() }
        currentUser = session.user
    }

    @Synchronized
    fun clearSession() {
        accessToken = null
        csrfToken = null
        currentUser = null
    }

    // ------------------------------------------------------------------
    // Auth Endpoints
    // ------------------------------------------------------------------
    suspend fun signup(email: String, password: String): AuthResponse =
        requestJson(
            method = "POST",
            path = "/api/auth/signup",
            body = mapOf("email" to email, "password" to password),
            clazz = AuthResponse::class.java,
        )

    suspend fun login(email: String, password: String): AuthResponse {
        val resp = requestJson(
            method = "POST",
            path = "/api/auth/login",
            body = mapOf("email" to email, "password" to password),
            clazz = AuthResponse::class.java,
        )
        synchronized(this) {
            currentUser = resp.user
            if (!resp.csrfToken.isNullOrBlank()) {
                csrfToken = resp.csrfToken
            }
        }
        return resp
    }

    suspend fun verifyEmail(token: String): VerifyEmailResponse =
        requestJson(
            method = "POST",
            path = "/api/auth/verify-email",
            body = mapOf("token" to token),
            clazz = VerifyEmailResponse::class.java,
        )

    suspend fun forgotPassword(email: String): ForgotPasswordResponse =
        requestJson(
            method = "POST",
            path = "/api/auth/forgot-password",
            body = mapOf("email" to email),
            clazz = ForgotPasswordResponse::class.java,
        )

    suspend fun resetPassword(token: String, newPassword: String): ResetPasswordResponse =
        requestJson(
            method = "POST",
            path = "/api/auth/reset-password",
            body = mapOf("token" to token, "new_password" to newPassword),
            clazz = ResetPasswordResponse::class.java,
        )

    suspend fun loginWithGoogle(idToken: String): AuthResponse {
        val resp = requestJson(
            method = "POST",
            path = "/api/auth/google",
            body = mapOf("id_token" to idToken),
            clazz = AuthResponse::class.java,
        )
        synchronized(this) {
            currentUser = resp.user
            if (!resp.csrfToken.isNullOrBlank()) {
                csrfToken = resp.csrfToken
            }
        }
        return resp
    }

    suspend fun logout() {
        try {
            requestJsonMap("POST", "/api/auth/logout", emptyMap<String, Any?>())
        } catch (exc: ApiException) {
            if (exc.statusCode != 401) throw exc
        } finally {
            clearSession()
        }
    }

    suspend fun me(): AuthResponse {
        val resp = requestJson("GET", "/api/auth/me", null, AuthResponse::class.java)
        synchronized(this) {
            currentUser = resp.user
            if (!resp.csrfToken.isNullOrBlank()) {
                csrfToken = resp.csrfToken
            }
        }
        return resp
    }

    suspend fun deleteAccount(): Boolean {
        val res = requestJsonMap("DELETE", "/api/auth/account", null)
        val deleted = res["deleted"] == true || res["ok"] == true
        if (deleted) {
            clearSession()
        }
        return deleted
    }

    // ------------------------------------------------------------------
    // Settings Endpoints (BYOK Vault & GCS)
    // ------------------------------------------------------------------
    suspend fun listApiKeys(): ApiKeysListResponse =
        requestJson("GET", "/api/settings/api-keys", null, ApiKeysListResponse::class.java)

    suspend fun upsertApiKey(
        provider: String,
        apiKey: String? = null,
        slotId: String? = null,
        priority: Int = 1,
        modelChain: List<String> = emptyList(),
        baseUrl: String? = null,
        isActive: Boolean = true,
    ): VaultSlotUpsertResponse {
        val payload = buildMap<String, Any?> {
            if (!slotId.isNullOrBlank()) put("slot_id", slotId)
            put("provider", provider)
            if (apiKey != null) put("api_key", apiKey)
            put("priority", priority)
            put("model_chain", modelChain)
            if (baseUrl != null) put("base_url", baseUrl)
            put("is_active", isActive)
        }
        return requestJson("POST", "/api/settings/api-keys", payload, VaultSlotUpsertResponse::class.java)
    }

    suspend fun testApiKey(slotId: String): Map<String, Any?> =
        requestJsonMap("POST", "/api/settings/api-keys/test", mapOf("slot_id" to slotId))

    suspend fun deleteApiKey(slotId: String): Boolean {
        val encoded = encodePathSegment(slotId)
        val res = requestJsonMap("DELETE", "/api/settings/api-keys/$encoded", null)
        return res["deleted"] == true || res["ok"] == true
    }

    suspend fun getGcsSettings(): GcsSettingsResponse =
        requestJson("GET", "/api/settings/gcs", null, GcsSettingsResponse::class.java)

    suspend fun saveGcsSettings(
        bucketName: String,
        prefix: String = "",
        authMode: String = "service_account",
        serviceAccountJson: String? = null,
        oauthRefreshToken: String? = null,
    ): GcsSettingsResponse {
        val payload = buildMap<String, Any?> {
            put("bucket_name", bucketName)
            put("prefix", prefix)
            put("auth_mode", authMode)
            if (serviceAccountJson != null) put("service_account_json", serviceAccountJson)
            if (oauthRefreshToken != null) put("oauth_refresh_token", oauthRefreshToken)
        }
        return requestJson("POST", "/api/settings/gcs", payload, GcsSettingsResponse::class.java)
    }

    suspend fun testGcsConnection(): GcsConfigDto =
        requestJson("POST", "/api/settings/gcs/test", emptyMap<String, Any?>(), GcsConfigDto::class.java)

    // ------------------------------------------------------------------
    // Jobs & Stage 3-5 Endpoints
    // ------------------------------------------------------------------
    suspend fun listJobs(): JobsListResponse =
        requestJson("GET", "/api/jobs", null, JobsListResponse::class.java)

    suspend fun uploadJob(
        files: List<UploadFilePart>,
        autoRun: Boolean = true,
        sheetRoles: List<String>? = null,
    ): JobDetailResponse {
        if (files.isEmpty()) {
            throw ApiException(400, "At least one drawing file must be uploaded.", "EMPTY_PACKET")
        }
        val validated = files.map { part ->
            val safeName = validateUploadPartName(part.fileName)
            part.copy(fileName = safeName)
        }

        val boundary = "----CivilQuantBoundary${UUID.randomUUID().toString().replace("-", "")}"
        val out = ByteArrayOutputStream()
        for (part in validated) {
            out.write("--$boundary\r\n".toByteArray(Charsets.UTF_8))
            out.write(
                """Content-Disposition: form-data; name="files"; filename="${part.fileName}""""
                    .toByteArray(Charsets.UTF_8),
            )
            out.write("\r\n".toByteArray(Charsets.UTF_8))
            out.write("Content-Type: ${part.contentType}\r\n\r\n".toByteArray(Charsets.UTF_8))
            out.write(part.bytes)
            out.write("\r\n".toByteArray(Charsets.UTF_8))
        }

        writeFormField(out, boundary, "auto_run", autoRun.toString())
        if (sheetRoles != null) {
            writeFormField(out, boundary, "sheet_roles", gson.toJson(sheetRoles))
        }
        out.write("--$boundary--\r\n".toByteArray(Charsets.UTF_8))

        val resp = executeRequest(
            method = "POST",
            path = "/api/jobs",
            contentType = "multipart/form-data; boundary=$boundary",
            bodyBytes = out.toByteArray(),
        )
        return gson.fromJson(resp.bodyText, JobDetailResponse::class.java)
    }

    suspend fun getJobDetail(jobId: String): JobDetailResponse =
        requestJson("GET", "/api/jobs/${encodePathSegment(jobId)}", null, JobDetailResponse::class.java)

    suspend fun deleteJob(jobId: String): Boolean {
        val res = requestJsonMap("DELETE", "/api/jobs/${encodePathSegment(jobId)}", null)
        return res["deleted"] == true || res["ok"] == true
    }

    suspend fun resumeJob(jobId: String): JobResumeResponse =
        requestJson(
            "POST",
            "/api/jobs/${encodePathSegment(jobId)}/resume",
            emptyMap<String, Any?>(),
            JobResumeResponse::class.java,
        )

    suspend fun getRowCropPng(
        jobId: String,
        rowId: String,
        zoom: Int = 100,
        padPx: Int = 48,
    ): ByteArray = executeRequest(
        method = "GET",
        path = "/api/jobs/${encodePathSegment(jobId)}/crops/${encodePathSegment(rowId)}?zoom=$zoom&pad_px=$padPx",
        contentType = null,
        bodyBytes = null,
    ).bodyBytes

    suspend fun fetchPageImageBytes(
        jobId: String,
        sourceFile: String? = null,
        pageNumber: Int = 1,
    ): ByteArray {
        val query = buildString {
            append("page_number=").append(pageNumber)
            if (!sourceFile.isNullOrBlank()) {
                append("&source_file=").append(encodePathSegment(sourceFile))
            }
        }
        return executeRequest(
            method = "GET",
            path = "/api/jobs/${encodePathSegment(jobId)}/pages/image?$query",
            contentType = null,
            bodyBytes = null,
        ).bodyBytes
    }

    suspend fun getJobRows(jobId: String): JobRowsResponse =
        requestJson("GET", "/api/jobs/${encodePathSegment(jobId)}/rows", null, JobRowsResponse::class.java)

    suspend fun createJobRow(jobId: String, row: Map<String, Any?>): RowMutationResponse =
        requestJson(
            "POST",
            "/api/jobs/${encodePathSegment(jobId)}/rows",
            mapOf("row" to row),
            RowMutationResponse::class.java,
        )

    suspend fun patchJobRow(
        jobId: String,
        rowId: String,
        updates: Map<String, Any?>,
    ): RowMutationResponse = requestJson(
        "PATCH",
        "/api/jobs/${encodePathSegment(jobId)}/rows/${encodePathSegment(rowId)}",
        mapOf("updates" to updates),
        RowMutationResponse::class.java,
    )

    suspend fun patchJobRowAiAction(
        jobId: String,
        rowId: String,
        fieldName: String,
        action: String,
    ): RowMutationResponse = requestJson(
        "PATCH",
        "/api/jobs/${encodePathSegment(jobId)}/rows/${encodePathSegment(rowId)}",
        mapOf("ai_patch_action" to action, "field_name" to fieldName),
        RowMutationResponse::class.java,
    )

    suspend fun splitJobRow(
        jobId: String,
        rowId: String,
        splitSpecs: List<Map<String, Any?>>,
    ): RowMutationResponse = requestJson(
        "POST",
        "/api/jobs/${encodePathSegment(jobId)}/rows/${encodePathSegment(rowId)}/split",
        mapOf("split_specs" to splitSpecs),
        RowMutationResponse::class.java,
    )

    suspend fun excludeJobRow(
        jobId: String,
        rowId: String,
        reason: String,
    ): RowMutationResponse = requestJson(
        "POST",
        "/api/jobs/${encodePathSegment(jobId)}/rows/${encodePathSegment(rowId)}/exclude",
        mapOf("reason" to reason),
        RowMutationResponse::class.java,
    )

    suspend fun approveJobRow(
        jobId: String,
        rowId: String,
        acknowledgeReviewFlag: Boolean = false,
    ): RowMutationResponse = requestJson(
        "POST",
        "/api/jobs/${encodePathSegment(jobId)}/rows/${encodePathSegment(rowId)}/approve",
        mapOf("acknowledge_review_flag" to acknowledgeReviewFlag),
        RowMutationResponse::class.java,
    )

    suspend fun bulkApproveJobRows(jobId: String): RowMutationResponse = requestJson(
        "POST",
        "/api/jobs/${encodePathSegment(jobId)}/bulk-approve",
        emptyMap<String, Any?>(),
        RowMutationResponse::class.java,
    )

    suspend fun signOffJob(
        jobId: String,
        acknowledgedWarnings: List<String> = emptyList(),
        allowReviewAck: Boolean = false,
    ): SignOffResponse = requestJson(
        "POST",
        "/api/jobs/${encodePathSegment(jobId)}/signoff",
        mapOf(
            "acknowledged_warnings" to acknowledgedWarnings,
            "allow_review_ack" to allowReviewAck,
        ),
        SignOffResponse::class.java,
    )

    suspend fun calculateJob(
        jobId: String,
        mixConfig: MixConfig? = null,
        projectName: String? = null,
    ): CalculateResponse {
        val payload = buildMap<String, Any?> {
            if (mixConfig != null) put("mix_config", CqOfflineMixConfig.fromDomain(mixConfig))
            if (!projectName.isNullOrBlank()) put("project_name", projectName)
        }
        return requestJson(
            "POST",
            "/api/jobs/${encodePathSegment(jobId)}/calculate",
            payload,
            CalculateResponse::class.java,
        )
    }

    suspend fun syncJobGcs(jobId: String, action: String = "push"): GcsSyncJobResponse =
        requestJson(
            "POST",
            "/api/jobs/${encodePathSegment(jobId)}/sync-gcs",
            mapOf("action" to action),
            GcsSyncJobResponse::class.java,
        )

    suspend fun exportArtifact(jobId: String, artifact: String): ByteArray {
        val cleaned = artifact.trim().trimStart('/')
        if (cleaned.isEmpty() || cleaned.contains("..") || cleaned.contains('\\')) {
            throw ApiException(400, "Unsafe export artifact path: $artifact", "PATH_TRAVERSAL")
        }
        val encodedArtifact = cleaned.split('/').joinToString("/") { encodePathSegment(it) }
        return executeRequest(
            method = "GET",
            path = "/api/jobs/${encodePathSegment(jobId)}/export/$encodedArtifact",
            contentType = null,
            bodyBytes = null,
        ).bodyBytes
    }

    // ------------------------------------------------------------------
    // Internal HTTP & Cookie/CSRF Plumbing
    // ------------------------------------------------------------------
    private suspend fun <T> requestJson(
        method: String,
        path: String,
        body: Any?,
        clazz: Class<T>,
    ): T {
        val bytes = body?.let { gson.toJson(it).toByteArray(Charsets.UTF_8) }
        val resp = executeRequest(
            method = method,
            path = path,
            contentType = if (bytes != null) "application/json; charset=utf-8" else null,
            bodyBytes = bytes,
        )
        return gson.fromJson(resp.bodyText, clazz)
    }

    private suspend fun requestJsonMap(
        method: String,
        path: String,
        body: Any?,
    ): Map<String, Any?> {
        val bytes = body?.let { gson.toJson(it).toByteArray(Charsets.UTF_8) }
        val resp = executeRequest(
            method = method,
            path = path,
            contentType = if (bytes != null) "application/json; charset=utf-8" else null,
            bodyBytes = bytes,
        )
        if (resp.bodyBytes.isEmpty()) return emptyMap()
        return gson.fromJson<Map<String, Any?>>(resp.bodyText, mapType) ?: emptyMap()
    }

    private suspend fun executeRequest(
        method: String,
        path: String,
        contentType: String?,
        bodyBytes: ByteArray?,
    ): HttpResponse = withContext(Dispatchers.IO) {
        val upperMethod = method.uppercase()
        val headers = mutableMapOf<String, String>()
        headers["Accept"] = "application/json"
        if (contentType != null) {
            headers["Content-Type"] = contentType
        }

        val cookieHeader: String?
        val csrfHeader: String?
        synchronized(this@CivilQuantApiClient) {
            val cookieParts = mutableListOf<String>()
            accessToken?.let { cookieParts += "$ACCESS_COOKIE_NAME=$it" }
            csrfToken?.let { cookieParts += "$CSRF_COOKIE_NAME=$it" }
            cookieHeader = cookieParts.takeIf { it.isNotEmpty() }?.joinToString("; ")
            csrfHeader = if (upperMethod in MUTATING_METHODS) csrfToken else null
        }

        if (cookieHeader != null) {
            headers["Cookie"] = cookieHeader
        }
        if (csrfHeader != null) {
            headers["X-CSRF-Token"] = csrfHeader
        }

        val url = "$normalizedBaseUrl$path"
        val response = transport.request(upperMethod, url, headers, bodyBytes)
        parseSetCookies(response.headers)

        if (response.statusCode >= 400) {
            throw parseApiException(response)
        }
        response
    }

    @Synchronized
    private fun parseSetCookies(headers: Map<String, List<String>>) {
        for ((key, values) in headers) {
            if (!key.equals("set-cookie", ignoreCase = true)) continue
            for (headerValue in values) {
                val segments = headerValue.split(';').map { it.trim() }
                val firstPair = segments.firstOrNull() ?: continue
                val eqIdx = firstPair.indexOf('=')
                if (eqIdx <= 0) continue
                val cookieName = firstPair.substring(0, eqIdx).trim()
                val cookieValue = firstPair.substring(eqIdx + 1).trim()
                val isCleared = cookieValue.isEmpty() ||
                    segments.any { it.equals("Max-Age=0", ignoreCase = true) }

                when (cookieName) {
                    ACCESS_COOKIE_NAME -> accessToken = if (isCleared) null else cookieValue
                    CSRF_COOKIE_NAME -> csrfToken = if (isCleared) null else cookieValue
                }
            }
        }
    }

    private fun parseApiException(response: HttpResponse): ApiException {
        val rawText = response.bodyText.trim()
        var detail = "HTTP ${response.statusCode}"
        var code: String? = null
        if (rawText.isNotEmpty()) {
            try {
                val elem = JsonParser.parseString(rawText)
                if (elem.isJsonObject) {
                    val obj = elem.asJsonObject
                    val detailElem = obj.get("detail")
                    detail = when {
                        detailElem == null || detailElem.isJsonNull -> rawText
                        detailElem.isJsonPrimitive -> detailElem.asString
                        else -> detailElem.toString()
                    }
                    code = obj.get("code")?.takeIf { it.isJsonPrimitive }?.asString
                } else {
                    detail = rawText
                }
            } catch (_: Exception) {
                detail = rawText
            }
        }
        return ApiException(response.statusCode, detail, code)
    }

    private fun validateUploadPartName(rawName: String): String {
        val trimmed = rawName.trim()
        if (
            trimmed.isEmpty() ||
            trimmed.contains("..") ||
            trimmed.contains('/') ||
            trimmed.contains('\\') ||
            trimmed.contains('"') ||
            trimmed.contains('\r') ||
            trimmed.contains('\n') ||
            trimmed.contains('\u0000')
        ) {
            throw ApiException(400, "Unsafe upload filename: '$rawName'", "PATH_TRAVERSAL")
        }
        val dotIdx = trimmed.lastIndexOf('.')
        val ext = if (dotIdx >= 0) trimmed.substring(dotIdx).lowercase() else ""
        if (ext == ".dwg") {
            throw ApiException(
                400,
                "Native .dwg file '$trimmed' is not supported. Please export your drawing to .dxf and re-upload.",
                "UNSUPPORTED_DWG",
            )
        }
        if (ext !in ALLOWED_UPLOAD_EXTS) {
            throw ApiException(
                400,
                "Unsupported file type '$ext' for '$trimmed'. Allowed: PDF, DXF, PNG/JPG/TIFF/BMP/WEBP.",
                "UNSUPPORTED_FILE",
            )
        }
        return trimmed
    }

    private fun writeFormField(
        out: ByteArrayOutputStream,
        boundary: String,
        name: String,
        value: String,
    ) {
        out.write("--$boundary\r\n".toByteArray(Charsets.UTF_8))
        out.write("""Content-Disposition: form-data; name="$name"""".toByteArray(Charsets.UTF_8))
        out.write("\r\n\r\n".toByteArray(Charsets.UTF_8))
        out.write(value.toByteArray(Charsets.UTF_8))
        out.write("\r\n".toByteArray(Charsets.UTF_8))
    }

    private fun encodePathSegment(segment: String): String =
        URLEncoder.encode(segment, Charsets.UTF_8.name()).replace("+", "%20")

    companion object {
        const val ACCESS_COOKIE_NAME = "cq_access_token"
        const val CSRF_COOKIE_NAME = "cq_csrf_token"
        private val MUTATING_METHODS = setOf("POST", "PATCH", "DELETE", "PUT")
        private val ALLOWED_UPLOAD_EXTS = setOf(
            ".pdf",
            ".dxf",
            ".png",
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
            ".bmp",
            ".webp",
        )
    }
}
