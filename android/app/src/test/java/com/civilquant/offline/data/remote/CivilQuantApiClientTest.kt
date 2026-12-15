package com.civilquant.offline.data.remote

import com.civilquant.offline.domain.MixConfig
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class CivilQuantApiClientTest {

    private class MockTransport(
        private val responder: (method: String, url: String, headers: Map<String, String>, body: ByteArray?) -> HttpResponse,
    ) : HttpTransport {
        data class RecordedRequest(
            val method: String,
            val url: String,
            val headers: Map<String, String>,
            val bodyBytes: ByteArray?,
        ) {
            val bodyText: String get() = bodyBytes?.toString(Charsets.UTF_8) ?: ""
        }

        val requests = mutableListOf<RecordedRequest>()

        override fun request(
            method: String,
            url: String,
            headers: Map<String, String>,
            bodyBytes: ByteArray?,
        ): HttpResponse {
            requests += RecordedRequest(method, url, headers, bodyBytes)
            return responder(method, url, headers, bodyBytes)
        }
    }

    @Test
    fun authCookiesAndCsrfHeaderAreTrackedCaseInsensitivelyAndClearedOnLogout() = runTest {
        val transport = MockTransport { method, url, headers, _ ->
            when {
                url.endsWith("/api/auth/signup") -> HttpResponse(
                    201,
                    bodyBytes = """{"user":{"id":"u1","email":"eng@example.com","email_verified":false,"has_google_link":false}}""".toByteArray(),
                )
                url.endsWith("/api/auth/login") -> HttpResponse(
                    200,
                    headers = mapOf(
                        "set-cookie" to listOf(
                            "cq_access_token=jwt-test-token; Path=/; HttpOnly; SameSite=Lax",
                            "cq_csrf_token=csrf-test-123; Path=/; SameSite=Lax",
                        ),
                    ),
                    bodyBytes = """{"user":{"id":"u1","email":"eng@example.com","email_verified":true,"has_google_link":false},"csrf_token":"csrf-test-123"}""".toByteArray(),
                )
                url.endsWith("/api/auth/me") -> {
                    assertTrue(headers["Cookie"]?.contains("cq_access_token=jwt-test-token") == true)
                    assertTrue(headers["Cookie"]?.contains("cq_csrf_token=csrf-test-123") == true)
                    assertNull(headers["X-CSRF-Token"])
                    HttpResponse(
                        200,
                        bodyBytes = """{"user":{"id":"u1","email":"eng@example.com","email_verified":true,"has_google_link":false},"csrf_token":"csrf-test-123"}""".toByteArray(),
                    )
                }
                url.endsWith("/api/auth/logout") && method == "POST" -> {
                    assertEquals("csrf-test-123", headers["X-CSRF-Token"])
                    assertTrue(headers["Cookie"]?.contains("cq_access_token=jwt-test-token") == true)
                    HttpResponse(
                        200,
                        headers = mapOf(
                            "Set-Cookie" to listOf(
                                "cq_access_token=; Path=/; Max-Age=0",
                                "cq_csrf_token=; Path=/; Max-Age=0",
                            ),
                        ),
                        bodyBytes = """{"ok":true}""".toByteArray(),
                    )
                }
                else -> HttpResponse(404, bodyBytes = """{"detail":"Not found"}""".toByteArray())
            }
        }

        val client = CivilQuantApiClient(baseUrl = "https://api.civilquant.example/", transport = transport)

        val signup = client.signup("eng@example.com", "StrongPass!123")
        assertEquals("eng@example.com", signup.user.email)

        val login = client.login("eng@example.com", "StrongPass!123")
        assertEquals("csrf-test-123", login.csrfToken)
        assertEquals("jwt-test-token", client.currentSession().accessToken)
        assertEquals("csrf-test-123", client.currentSession().csrfToken)

        val me = client.me()
        assertEquals("u1", me.user.id)

        client.logout()
        assertNull(client.currentSession().accessToken)
        assertNull(client.currentSession().csrfToken)
    }

    @Test
    fun multipartJobUploadEncodesPartsAndRejectsDwgAndPathTraversalBeforeTransport() = runTest {
        val transport = MockTransport { method, url, headers, body ->
            if (method == "POST" && url.endsWith("/api/jobs")) {
                assertEquals("csrf-xyz", headers["X-CSRF-Token"])
                val ct = headers["Content-Type"] ?: ""
                assertTrue(ct.startsWith("multipart/form-data; boundary="))
                val bodyText = body?.toString(Charsets.UTF_8) ?: ""
                assertTrue(bodyText.contains("""name="files"; filename="slab_plan.dxf""""))
                assertTrue(bodyText.contains("""name="auto_run""""))
                assertTrue(bodyText.contains("""name="sheet_roles""""))
                assertTrue(bodyText.contains("FRAMING_PLAN"))
                HttpResponse(
                    201,
                    bodyBytes = """{"job":{"id":"job-99","user_id":"u1","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"},"files":[],"pages":[],"rows":[],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":false,"overlay_files":[]}""".toByteArray(),
                )
            } else {
                HttpResponse(404)
            }
        }

        val client = CivilQuantApiClient(baseUrl = "https://api.civilquant.example", transport = transport)
        client.restoreSession(ApiSession(accessToken = "tok", csrfToken = "csrf-xyz"))

        val dwgEx = assertThrows(ApiException::class.java) {
            kotlinx.coroutines.runBlocking {
                client.uploadJob(
                    listOf(UploadFilePart("drawing.DWG", "application/acad", byteArrayOf(1, 2, 3))),
                )
            }
        }
        assertEquals(400, dwgEx.statusCode)
        assertTrue(dwgEx.detail.contains(".dwg", ignoreCase = true))
        assertEquals(0, transport.requests.size)

        val traversalEx = assertThrows(ApiException::class.java) {
            kotlinx.coroutines.runBlocking {
                client.uploadJob(
                    listOf(UploadFilePart("../secret.dxf", "application/dxf", byteArrayOf(1, 2, 3))),
                )
            }
        }
        assertEquals(400, traversalEx.statusCode)
        assertEquals(0, transport.requests.size)

        val jobDetail = client.uploadJob(
            files = listOf(UploadFilePart("slab_plan.dxf", "application/dxf", "0\nEOF\n".toByteArray())),
            autoRun = true,
            sheetRoles = listOf("FRAMING_PLAN"),
        )
        assertEquals("job-99", jobDetail.job.id)
        assertEquals(1, transport.requests.size)
    }

    @Test
    fun settingsStage3To5AndBinaryArtifactEndpointsSendCsrfAndParseResponses() = runTest {
        val seenMutations = mutableListOf<Pair<String, String>>()
        val samplePng = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47)
        val sampleCqJson = """{"schema_version":"1.0","job_id":"job-1"}""".toByteArray()

        val transport = MockTransport { method, url, headers, body ->
            if (method in setOf("POST", "PATCH", "DELETE")) {
                assertEquals("csrf-1", headers["X-CSRF-Token"])
                assertTrue(headers["Cookie"]?.contains("cq_access_token=acc-1") == true)
                seenMutations += method to url
            }
            when {
                url.endsWith("/api/settings/api-keys") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"slots":[{"id":"slot-1","user_id":"u1","priority":1,"provider":"gemini","model_chain":["gemini-2.5-flash"],"is_active":true,"has_api_key":true,"masked_key":"test••••1234"}],"providers":{}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"slot":{"id":"slot-1","user_id":"u1","priority":1,"provider":"gemini","model_chain":["gemini-2.5-flash"],"is_active":true,"has_api_key":true,"masked_key":"test••••1234"}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys/test") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"provider":"gemini","latency_ms":42}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys/slot-1") && method == "DELETE" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"deleted":true,"slot_id":"slot-1"}""".toByteArray(),
                )
                url.endsWith("/api/settings/gcs") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"config":{"user_id":"u1","bucket_name":"b1","prefix":"p1","auth_mode":"service_account","has_credentials":true,"masked_credential":"sa•••"},"least_privilege_note":"Grant objectUser"}""".toByteArray(),
                )
                url.endsWith("/api/settings/gcs") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"config":{"user_id":"u1","bucket_name":"b1","prefix":"p1","auth_mode":"service_account","has_credentials":true,"masked_credential":"sa•••"}}""".toByteArray(),
                )
                url.endsWith("/api/settings/gcs/test") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"bucket_name":"b1","prefix":"p1","auth_mode":"service_account","has_credentials":true,"masked_credential":"sa•••"}""".toByteArray(),
                )
                url.endsWith("/api/jobs") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"jobs":[{"id":"job-1","user_id":"u1","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"}]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-1","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"},"files":[],"pages":[],"rows":[],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":true,"overlay_files":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/resume") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","row_count":1,"flagged_count":0,"is_code_warnings":[],"rows":[],"pages":[]}""".toByteArray(),
                )
                url.contains("/api/jobs/job-1/crops/r1") && method == "GET" -> HttpResponse(200, bodyBytes = samplePng)
                url.endsWith("/api/jobs/job-1/rows") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1"}]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/rows") && method == "POST" -> HttpResponse(
                    201,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":2,"audit_count":1,"rows":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/rows/r1") && method == "PATCH" -> {
                    val text = body?.toString(Charsets.UTF_8) ?: ""
                    assertTrue(text.contains("updates") || text.contains("ai_patch_action"))
                    HttpResponse(
                        200,
                        bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":2,"rows":[]}""".toByteArray(),
                    )
                }
                url.endsWith("/api/jobs/job-1/rows/r1/split") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":2,"audit_count":3,"rows":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/rows/r1/exclude") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":4,"rows":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/rows/r1/approve") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":5,"rows":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/bulk-approve") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":6,"skipped_row_ids":[],"rows":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/signoff") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"status":"SIGNED_OFF","signoff":{"signoff_id":"so-1","job_id":"job-1","signed_by":"eng@example.com","snapshot_sha256":"abc","is_valid":true}}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/calculate") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"artifacts":{"cqoffline_json":"job-1.cqoffline.json"},"rebar_warnings":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/sync-gcs") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","bucket_name":"b1","prefix":"p1/job-1","uploaded_objects":["gs://b1/p1/job-1/project.cqoffline.json"],"count":1}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/export/cqoffline_json") && method == "GET" -> HttpResponse(200, bodyBytes = sampleCqJson)
                url.endsWith("/api/jobs/job-1") && method == "DELETE" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"deleted":true,"job_id":"job-1"}""".toByteArray(),
                )
                url.endsWith("/api/auth/account") && method == "DELETE" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"deleted":true}""".toByteArray(),
                )
                else -> HttpResponse(404, bodyBytes = """{"detail":"Unmatched $method $url"}""".toByteArray())
            }
        }

        val client = CivilQuantApiClient("https://api.civilquant.example", transport)
        client.restoreSession(ApiSession(accessToken = "acc-1", csrfToken = "csrf-1"))

        assertEquals(1, client.listApiKeys().slots.size)
        assertEquals("slot-1", client.upsertApiKey("gemini", "dummy-test-key", modelChain = listOf("gemini-2.5-flash")).slot.id)
        assertTrue(client.testApiKey("slot-1")["ok"] == true)
        assertTrue(client.deleteApiKey("slot-1"))

        assertNotNull(client.getGcsSettings().config)
        assertEquals("b1", client.saveGcsSettings("b1", "p1", serviceAccountJson = """{"type":"dummy"}""").config?.bucketName)
        assertTrue(client.testGcsConnection().ok == true)

        assertEquals(1, client.listJobs().jobs.size)
        assertTrue(client.getJobDetail("job-1").stage5Unlocked)
        assertEquals("AWAITING_MANUAL_VERIFICATION", client.resumeJob("job-1").status)
        assertArrayEquals(samplePng, client.getRowCropPng("job-1", "r1"))
        assertEquals(1, client.getJobRows("job-1").rows.size)
        assertEquals(2, client.createJobRow("job-1", mapOf("element_type" to "BEAM", "mark" to "B2")).rowCount)
        assertEquals(2, client.patchJobRow("job-1", "r1", mapOf("width" to "300mm")).auditCount)
        assertEquals(2, client.patchJobRowAiAction("job-1", "r1", "width", "accept").auditCount)
        assertEquals(2, client.splitJobRow("job-1", "r1", listOf(mapOf("span_or_length" to "2.5m"))).rowCount)
        assertEquals(4, client.excludeJobRow("job-1", "r1", "Duplicate").auditCount)
        assertEquals(5, client.approveJobRow("job-1", "r1", acknowledgeReviewFlag = true).auditCount)
        assertEquals(6, client.bulkApproveJobRows("job-1").auditCount)
        assertEquals("SIGNED_OFF", client.signOffJob("job-1", listOf("WARN_1")).status)
        assertTrue(client.calculateJob("job-1", MixConfig(), "Tower A").stage5Unlocked)
        assertEquals(1, client.syncJobGcs("job-1", "push").count)
        assertArrayEquals(sampleCqJson, client.exportArtifact("job-1", "cqoffline_json"))
        assertTrue(client.deleteJob("job-1"))
        assertTrue(client.deleteAccount())
        assertNull(client.currentSession().accessToken)
        assertTrue(seenMutations.size >= 15)
    }

    @Test
    fun httpErrorsMapToTypedApiExceptionWithFastApiDetail() = runTest {
        val codes = listOf(400, 401, 403, 404, 409, 413, 429)
        for (code in codes) {
            val transport = MockTransport { _, _, _, _ ->
                HttpResponse(code, bodyBytes = """{"detail":"Error message $code"}""".toByteArray())
            }
            val client = CivilQuantApiClient("https://api.civilquant.example", transport)
            val ex = assertThrows(ApiException::class.java) {
                kotlinx.coroutines.runBlocking { client.listJobs() }
            }
            assertEquals(code, ex.statusCode)
            assertEquals("Error message $code", ex.detail)
        }
    }

    @Test
    fun authExtraEndpointsPageImageHeaderInjectionValidationAndLogoutCleanup() = runTest {
        val samplePagePng = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A)
        val transport = MockTransport { method, url, headers, body ->
            when {
                url.endsWith("/api/auth/verify-email") && method == "POST" -> {
                    assertTrue(body?.toString(Charsets.UTF_8)?.contains("tok-email") == true)
                    HttpResponse(
                        200,
                        bodyBytes = """{"verified":true,"user":{"id":"u1","email":"eng@example.com","email_verified":true,"has_google_link":false}}""".toByteArray(),
                    )
                }
                url.endsWith("/api/auth/forgot-password") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"message":"Reset token generated.","reset_token":"reset-1"}""".toByteArray(),
                )
                url.endsWith("/api/auth/reset-password") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"user":{"id":"u1","email":"eng@example.com","email_verified":true,"has_google_link":false}}""".toByteArray(),
                )
                url.endsWith("/api/auth/google") && method == "POST" -> HttpResponse(
                    200,
                    headers = mapOf(
                        "Set-Cookie" to listOf(
                            "cq_access_token=google-jwt; Path=/; HttpOnly",
                            "cq_csrf_token=google-csrf; Path=/",
                        ),
                    ),
                    bodyBytes = """{"user":{"id":"u1","email":"eng@example.com","email_verified":true,"has_google_link":true},"csrf_token":"google-csrf"}""".toByteArray(),
                )
                url.contains("/api/jobs/job-1/pages/image") && method == "GET" -> {
                    assertTrue(url.contains("source_file=plan%201.pdf"))
                    assertTrue(url.contains("page_number=2"))
                    assertTrue(headers["Cookie"]?.contains("cq_access_token=google-jwt") == true)
                    HttpResponse(200, bodyBytes = samplePagePng)
                }
                url.endsWith("/api/auth/logout") && method == "POST" -> HttpResponse(
                    401,
                    bodyBytes = """{"detail":"Token expired"}""".toByteArray(),
                )
                else -> HttpResponse(404, bodyBytes = """{"detail":"Unexpected $method $url"}""".toByteArray())
            }
        }

        val client = CivilQuantApiClient("https://api.civilquant.example", transport)

        val verified = client.verifyEmail("tok-email")
        assertTrue(verified.verified)
        assertTrue(verified.user.emailVerified)

        val forgot = client.forgotPassword("eng@example.com")
        assertTrue(forgot.ok)
        assertEquals("reset-1", forgot.resetToken)

        val reset = client.resetPassword("reset-1", "NewStrongPass!99")
        assertTrue(reset.ok)

        val google = client.loginWithGoogle("google-id-token")
        assertTrue(google.user.hasGoogleLink)
        assertEquals("google-jwt", client.currentSession().accessToken)
        assertEquals("google-csrf", client.currentSession().csrfToken)

        val pageBytes = client.fetchPageImageBytes("job-1", sourceFile = "plan 1.pdf", pageNumber = 2)
        assertArrayEquals(samplePagePng, pageBytes)

        // Header-injection filenames containing ", \r, or \n must be rejected pre-flight
        for (badName in listOf("""bad"name.dxf""", "bad\rname.dxf", "bad\nname.dxf")) {
            val ex = assertThrows(ApiException::class.java) {
                kotlinx.coroutines.runBlocking {
                    client.uploadJob(listOf(UploadFilePart(badName, "application/dxf", byteArrayOf(1))))
                }
            }
            assertEquals(400, ex.statusCode)
        }

        // logout() receiving 401 must still clear local session in finally
        client.logout()
        assertNull(client.currentSession().accessToken)
        assertNull(client.currentSession().csrfToken)
    }
}
