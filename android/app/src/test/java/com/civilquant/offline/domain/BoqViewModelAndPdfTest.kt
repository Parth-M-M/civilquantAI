package com.civilquant.offline.domain

import com.civilquant.offline.data.remote.ApiSession
import com.civilquant.offline.data.remote.CivilQuantApiClient
import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.data.remote.GcsSyncManager
import com.civilquant.offline.data.remote.HttpResponse
import com.civilquant.offline.data.remote.HttpTransport
import com.civilquant.offline.data.remote.UploadFilePart
import com.civilquant.offline.data.repository.CQOFFLINE_SCHEMA_VERSION
import com.civilquant.offline.data.repository.CqOfflineBoqSummary
import com.civilquant.offline.data.repository.CqOfflineBundle
import com.civilquant.offline.data.repository.CqOfflineCodec
import com.civilquant.offline.data.repository.CqOfflineMember
import com.civilquant.offline.data.repository.CqOfflineMixConfig
import com.civilquant.offline.data.repository.InMemoryProjectStore
import com.civilquant.offline.data.repository.ProjectRepository
import com.civilquant.offline.export.AndroidPdfDocumentBackend
import com.civilquant.offline.export.BoqPdfExporter
import com.civilquant.offline.export.BoqPdfReportModel
import com.civilquant.offline.export.PdfCanvasBackend
import com.civilquant.offline.ui.GCS_AUTH_MODE_OAUTH_REFRESH
import com.civilquant.offline.ui.GCS_AUTH_MODE_SERVICE_ACCOUNT
import com.civilquant.offline.ui.SHEET_ROLES
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

@OptIn(ExperimentalCoroutinesApi::class)
class BoqViewModelAndPdfTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private val testDispatcher = UnconfinedTestDispatcher()

    private class RecordingTransport(
        private val responder: (method: String, url: String, headers: Map<String, String>, body: ByteArray?) -> HttpResponse,
    ) : HttpTransport {
        data class RequestRecord(
            val method: String,
            val url: String,
            val headers: Map<String, String>,
            val bodyBytes: ByteArray?,
        )

        val requests = mutableListOf<RequestRecord>()

        override fun request(
            method: String,
            url: String,
            headers: Map<String, String>,
            bodyBytes: ByteArray?,
        ): HttpResponse {
            requests += RequestRecord(method, url, headers, bodyBytes)
            return responder(method, url, headers, bodyBytes)
        }
    }

    private class FakePdfBackend(
        private val onWrite: ((BoqPdfReportModel) -> Unit)? = null,
    ) : PdfCanvasBackend {
        val writtenModels = mutableListOf<BoqPdfReportModel>()
        override fun writeA4Pdf(model: BoqPdfReportModel, outputFile: File): File {
            onWrite?.invoke(model)
            writtenModels += model
            outputFile.parentFile?.mkdirs()
            outputFile.writeText("%PDF-1.4\n% ${model.projectName} (${model.jobId})\n%%EOF\n")
            return outputFile
        }
    }

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun sampleSixMembers(): List<MemberInput> = listOf(
        MemberInput(
            id = "S1",
            memberType = "slab",
            subtype = "two_way",
            qty = 1,
            lxM = 4.0,
            lyM = 5.0,
            thicknessM = 0.15,
            mainBarDiaMm = 10,
            mainSpacingM = 0.15,
            distBarDiaMm = 8,
            distSpacingM = 0.20,
        ),
        MemberInput(
            id = "B1",
            memberType = "beam",
            qty = 1,
            widthM = 0.30,
            depthM = 0.45,
            lengthM = 5.0,
            slabThicknessM = 0.12,
            topBarCount = 2,
            topBarDiaMm = 16,
            bottomBarCount = 3,
            bottomBarDiaMm = 16,
            stirrupLegs = 2,
            stirrupDiaMm = 8,
            stirrupSpacingM = 0.15,
        ),
        MemberInput(
            id = "C1",
            memberType = "column",
            qty = 2,
            widthM = 0.30,
            depthM = 0.45,
            heightM = 3.2,
            primaryBarCount = 6,
            primaryBarDiaMm = 16,
            secondaryBarCount = 2,
            secondaryBarDiaMm = 12,
            includeLap = true,
            tieDiaMm = 8,
            tieConfSpacingM = 0.10,
            tieUnconfSpacingM = 0.20,
        ),
        MemberInput(
            id = "F1",
            memberType = "footing",
            subtype = "isolated",
            qty = 1,
            lengthM = 1.8,
            breadthM = 1.8,
            edgeDepthM = 0.35,
            totalDepthM = 0.50,
            colWidthM = 0.30,
            colDepthM = 0.45,
            barXDiaMm = 12,
            barXSpacingM = 0.15,
            barYDiaMm = 12,
            barYSpacingM = 0.15,
            starterCount = 6,
            starterDiaMm = 16,
        ),
        MemberInput(
            id = "ST1",
            memberType = "staircase",
            qty = 1,
            widthM = 1.2,
            waistThicknessM = 0.15,
            runM = 3.0,
            riseM = 1.5,
            treadM = 0.25,
            riserM = 0.15,
            numSteps = 10,
            landingLengthM = 1.2,
            numLandings = 1,
            mainBarDiaMm = 12,
            mainSpacingM = 0.15,
            distBarDiaMm = 8,
            distSpacingM = 0.20,
            landingBarDiaMm = 10,
            landingSpacingM = 0.15,
        ),
        MemberInput(
            id = "SW1",
            memberType = "shear_wall",
            qty = 1,
            lengthM = 3.0,
            heightM = 3.2,
            thicknessM = 0.25,
            vertBarDiaMm = 12,
            vertSpacingM = 0.15,
            horizBarDiaMm = 10,
            horizSpacingM = 0.20,
            boundaryZoneLengthM = 0.45,
            boundaryBarCount = 6,
            boundaryBarDiaMm = 16,
            boundaryTieDiaMm = 8,
            boundaryTieSpacingM = 0.10,
        ),
    )

    private fun buildSignedBundleJson(
        jobId: String = "job-301",
        projectName: String = "Skyline Tower",
        requiresWebResignoff: Boolean = false,
        members: List<MemberInput> = sampleSixMembers(),
    ): String {
        val mix = MixConfig(mode = "nominal_m20", concreteGrade = "M20", steelGrade = "Fe415", wastagePercent = 2.0)
        val boq = BoqEngine.calculateProjectBoq(members, mix)
        val bundle = CqOfflineBundle(
            schemaVersion = CQOFFLINE_SCHEMA_VERSION,
            jobId = jobId,
            sourceSnapshotSha256 = "f".repeat(64),
            requiresWebResignoff = requiresWebResignoff,
            signedBy = "chief@civilquant.test",
            signedAt = "2026-12-15T10:00:00+00:00",
            projectMeta = mapOf("project_name" to projectName, "job_id" to jobId),
            mixConfig = CqOfflineMixConfig.fromDomain(mix),
            members = members.map { CqOfflineMember.fromDomain(it) },
            boqSummary = CqOfflineBoqSummary.fromDomain(boq),
        )
        return CqOfflineCodec.encode(bundle)
    }

    @Test
    fun offlineSixTypeCrudResignoffLatchAndStage4CPdfGating() = runTest {
        val store = InMemoryProjectStore()
        val gcsTransport = RecordingTransport { _, _, _, _ -> HttpResponse(404) }
        val gcsManager = GcsSyncManager(gcsTransport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", gcsTransport)
        val repo = ProjectRepository(store, gcsManager, apiClient)
        val fakeBackend = FakePdfBackend()
        val exporter = BoqPdfExporter(fakeBackend)

        val vm = BoqViewModel(
            repository = repo,
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = exporter,
            ioDispatcher = testDispatcher,
        )

        // 1. Create offline project and save all 6 structural member types
        vm.createProject("Field Block B").join()
        assertEquals(AppMode.OFFLINE, vm.uiState.value.appMode)
        assertNotNull(vm.uiState.value.activeProject)

        for (member in sampleSixMembers()) {
            vm.saveMember(member).join()
        }
        val activeAfterSaves = vm.uiState.value.activeProject!!
        assertEquals(6, activeAfterSaves.members.size)
        assertTrue(activeAfterSaves.requiresWebResignoff)
        assertNotNull(vm.uiState.value.calculationResult)

        // 2. Delete member and update mix config -> still latched requiresWebResignoff
        vm.deleteMember("SW1").join()
        assertEquals(5, vm.uiState.value.activeProject!!.members.size)
        vm.updateMixConfig(MixConfig(mode = "nominal_m25", concreteGrade = "M25", steelGrade = "Fe500", fineAggRatio = 1.0, coarseAggRatio = 2.0)).join()
        assertTrue(vm.uiState.value.activeProject!!.requiresWebResignoff)
        assertEquals("M25", vm.uiState.value.activeProject!!.mixConfig.concreteGrade)

        // 3. Stage 4C bounds violation (under-reinforced beam with zero steel) locks exportPdf
        vm.saveMember(
            MemberInput(
                id = "B_BAD",
                memberType = "beam",
                qty = 1,
                widthM = 0.30,
                depthM = 0.50,
                lengthM = 4.0,
            ),
        ).join()
        val badCalc = vm.uiState.value.calculationResult!!
        assertFalse(badCalc.report.passed)
        assertFalse(badCalc.report.stage5Unlocked)

        val blockedPdf = tempFolder.newFile("blocked.pdf")
        val blockedResult = vm.exportPdf(blockedPdf)
        assertTrue(blockedResult.isFailure)
        assertEquals(0, fakeBackend.writtenModels.size)
        assertNotNull(vm.uiState.value.errorMessage)

        // 4. Import signed bundle (requiresWebResignoff = false) -> Stage 4C passes & Stage 5 unlocked -> exportPdf succeeds
        vm.importBundleJson(buildSignedBundleJson()).join()
        val signedState = vm.uiState.value
        assertFalse(signedState.activeProject!!.requiresWebResignoff)
        assertTrue(signedState.calculationResult!!.report.passed)
        assertTrue(signedState.calculationResult!!.report.stage5Unlocked)

        val validPdf = File(tempFolder.root, "out/tower_boq.pdf")
        val exportResult = vm.exportPdf(validPdf)
        assertTrue(exportResult.isSuccess)
        assertTrue(validPdf.exists())
        assertEquals(1, fakeBackend.writtenModels.size)

        val model = fakeBackend.writtenModels.single()
        assertEquals("Skyline Tower", model.projectName)
        assertEquals("job-301", model.jobId)
        assertFalse(model.requiresWebResignoff)
        assertTrue(model.baselinePassed)
        assertEquals("M20", model.concreteGrade)
        assertEquals("Fe415", model.steelGrade)
        assertTrue(model.materialRows.any { it.first.contains("Gross Concrete", ignoreCase = true) && it.second.contains("brass") })
        assertTrue(model.materialRows.any { it.first.contains("Cement", ignoreCase = true) && it.second.contains("bags") })
        assertTrue(model.materialRows.any { it.first.contains("Sand", ignoreCase = true) && it.second.contains("m3") })
        assertTrue(model.materialRows.any { it.first.contains("20mm", ignoreCase = true) })
        assertTrue(model.materialRows.any { it.first.contains("10mm", ignoreCase = true) })
        assertTrue(model.materialRows.any { it.first.contains("Steel", ignoreCase = true) })
        assertTrue(model.materialRows.any { it.first.contains("Binding Wire", ignoreCase = true) })
        assertTrue(model.barSummaryRows.isNotEmpty())
        assertEquals(6, model.memberRows.size)

        // 5. Editing an imported signed bundle flips requiresWebResignoff = true and locks exportPdf again
        vm.saveMember(sampleSixMembers().first().copy(qty = 2)).join()
        assertTrue(vm.uiState.value.activeProject!!.requiresWebResignoff)
        assertFalse(vm.uiState.value.calculationResult!!.report.stage5Unlocked)
        val exportedJson = vm.exportBundleJson()
        assertTrue(CqOfflineCodec.decode(exportedJson).requiresWebResignoff)
        assertTrue(vm.exportPdf(File(tempFolder.root, "resignoff_locked.pdf")).isFailure)
    }

    @Test
    fun offlineGcsPullAndPushUpdatesStateAndSyncHistory() = runTest {
        val bundleJson = buildSignedBundleJson(jobId = "job-gcs-7", projectName = "GCS Bridge")
        var pushedPayload: String? = null
        val gcsTransport = RecordingTransport { method, url, headers, body ->
            assertEquals("Bearer gcs-oauth-token", headers["Authorization"])
            when {
                method == "GET" && url.contains("job-gcs-7") ->
                    HttpResponse(200, bodyBytes = bundleJson.toByteArray(Charsets.UTF_8))
                method == "POST" && url.contains("upload/storage/v1/b/civil-bucket/o") -> {
                    pushedPayload = body?.toString(Charsets.UTF_8)
                    HttpResponse(200, bodyBytes = """{"name":"site/job-gcs-7/project.cqoffline.json"}""".toByteArray())
                }
                else -> HttpResponse(404)
            }
        }
        val gcsManager = GcsSyncManager(gcsTransport)
        val repo = ProjectRepository(InMemoryProjectStore(), gcsManager)
        val vm = BoqViewModel(
            repository = repo,
            gcsSyncManager = gcsManager,
            apiClient = CivilQuantApiClient("https://api.civilquant.test", gcsTransport),
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        val cfg = GcsSyncConfig(bucketName = "civil-bucket", prefix = "site", accessToken = "gcs-oauth-token")
        vm.pullFromGcs(cfg, "job-gcs-7").join()

        assertNull(vm.uiState.value.errorMessage)
        assertEquals("GCS Bridge", vm.uiState.value.activeProject?.name)
        assertEquals("civil-bucket", vm.uiState.value.gcsConfig?.bucketName)
        assertEquals(1, vm.uiState.value.syncHistory.size)

        vm.pushToGcs(cfg).join()
        assertNull(vm.uiState.value.errorMessage)
        assertNotNull(pushedPayload)
        assertEquals("job-gcs-7", CqOfflineCodec.decode(pushedPayload!!).jobId)
        assertEquals(2, vm.uiState.value.syncHistory.size)
    }

    @Test
    fun onlineWebParityFlowCoversAuthVaultUploadStage3To5AndSaveToOffline() = runTest {
        val samplePng = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A)
        val offlineExportBundle = buildSignedBundleJson(jobId = "job-web-9", projectName = "Web Parity Plaza")
        var calcShouldConflict = false

        val transport = RecordingTransport { method, url, headers, body ->
            when {
                url.endsWith("/api/auth/login") && method == "POST" -> HttpResponse(
                    200,
                    headers = mapOf(
                        "Set-Cookie" to listOf(
                            "cq_access_token=jwt-web-1; Path=/; HttpOnly",
                            "cq_csrf_token=csrf-web-1; Path=/",
                        ),
                    ),
                    bodyBytes = """{"user":{"id":"u9","email":"web@civilquant.test","email_verified":true,"has_google_link":false},"csrf_token":"csrf-web-1","token_usage":{"total_tokens":1200}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"slot":{"id":"slot-g1","user_id":"u9","priority":1,"provider":"gemini","model_chain":["gemini-2.5-flash"],"is_active":true,"has_api_key":true,"masked_key":"AIza••••9999"}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"slots":[{"id":"slot-g1","user_id":"u9","priority":1,"provider":"gemini","model_chain":["gemini-2.5-flash"],"is_active":true,"has_api_key":true,"masked_key":"AIza••••9999"}],"providers":{}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys/test") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"ok":true,"provider":"gemini","latency_ms":35}""".toByteArray(),
                )
                url.endsWith("/api/jobs") && method == "POST" -> {
                    assertEquals("csrf-web-1", headers["X-CSRF-Token"])
                    val bodyStr = body?.toString(Charsets.UTF_8) ?: ""
                    assertTrue(bodyStr.contains("plan_a.dxf"))
                    HttpResponse(
                        201,
                        bodyBytes = """{"job":{"id":"job-web-9","user_id":"u9","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"},"files":[],"pages":[{"source_file":"plan_a.dxf","page_number":1,"page_kind":"VECTOR","sheet_role":"FRAMING_PLAN","width_px":1200,"height_px":800,"dpi":300,"warnings":[]}],"rows":[{"row_id":"r1","source_file":"plan_a.dxf","page_number":1,"sheet_role":"FRAMING_PLAN","element_type":"BEAM","mark":"B1","width":"230mm","depth_or_thick":"450mm","span_or_length":"5.0m","plan_count":"1","main_rebar_spec":"2-16mm top, 3-16mm bot","stirrup_or_tie_spec":"8mm @ 150mm","status_flag":"REVIEW_REQUIRED","manual_review_status":"PENDING","verifier_status":"FLAGGED","confidence":0.82,"raw_metadata":{"ai_patch":{"width":"300mm"}}}],"is_code_warnings":["IS_456_MIN_WIDTH"],"audit_trail":[],"stage5_unlocked":false,"overlay_files":[]}""".toByteArray(),
                    )
                }
                url.endsWith("/api/jobs") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"jobs":[{"id":"job-web-9","user_id":"u9","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"}]}""".toByteArray(),
                )
                url.contains("/api/jobs/job-web-9/crops/r1") && method == "GET" -> HttpResponse(200, bodyBytes = samplePng)
                url.contains("/api/jobs/job-web-9/pages/image") && method == "GET" -> HttpResponse(200, bodyBytes = samplePng)
                url.endsWith("/api/jobs/job-web-9/rows/r1") && method == "PATCH" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-web-9","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":1,"rows":[{"row_id":"r1","source_file":"plan_a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","width":"300mm","depth_or_thick":"450mm","span_or_length":"5.0m","plan_count":"1","status_flag":"OK","manual_review_status":"PENDING"}]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-web-9/bulk-approve") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-web-9","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":2,"skipped_row_ids":[],"rows":[{"row_id":"r1","source_file":"plan_a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","width":"300mm","depth_or_thick":"450mm","span_or_length":"5.0m","plan_count":"1","status_flag":"OK","manual_review_status":"APPROVED"}]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-web-9/signoff") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"status":"SIGNED_OFF","signoff":{"signoff_id":"so-9","job_id":"job-web-9","signed_by":"web@civilquant.test","snapshot_sha256":"deadbeef","acknowledged_warnings":["IS_456_MIN_WIDTH"],"is_valid":true}}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-web-9/calculate") && method == "POST" -> {
                    if (calcShouldConflict) {
                        HttpResponse(
                            409,
                            bodyBytes = """{"detail":"Stage 4C bounds check invalidated sign-off: MIN_STEEL_PCT","code":"STAGE4C_CONFLICT"}""".toByteArray(),
                        )
                    } else {
                        HttpResponse(
                            200,
                            bodyBytes = """{"job_id":"job-web-9","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"advisory_report":{"markdown":"## IS-456 Advisory\nAll members verified."},"boq_result":{"total_net_steel_kg":412.5},"artifacts":{"cqoffline_json":"job-web-9.cqoffline.json"},"rebar_warnings":[]}""".toByteArray(),
                        )
                    }
                }
                url.endsWith("/api/jobs/job-web-9/export/cqoffline_json") && method == "GET" ->
                    HttpResponse(200, bodyBytes = offlineExportBundle.toByteArray(Charsets.UTF_8))
                else -> HttpResponse(404, bodyBytes = """{"detail":"Unexpected $method $url"}""".toByteArray())
            }
        }

        val store = InMemoryProjectStore()
        val gcsManager = GcsSyncManager(transport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport)
        val repo = ProjectRepository(store, gcsManager, apiClient)
        val vm = BoqViewModel(
            repository = repo,
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        vm.setAppMode(AppMode.ONLINE)
        vm.setServerUrl("https://server2.civilquant.test")
        assertEquals("https://server2.civilquant.test", vm.uiState.value.serverUrl)

        // Login + BYOK Vault save/test
        vm.login("web@civilquant.test", "StrongPass!99").join()
        assertEquals("web@civilquant.test", vm.uiState.value.authUserEmail)
        assertEquals(1200.0, vm.uiState.value.tokenUsage?.get("total_tokens"))

        vm.saveApiKey(provider = "gemini", apiKey = "dummy-key", modelChain = listOf("gemini-2.5-flash")).join()
        assertEquals(1, vm.uiState.value.apiKeys.size)
        vm.testApiKey("slot-g1").join()
        assertNull(vm.uiState.value.errorMessage)

        // Privacy consent gate for autoRun AI upload
        val validPart = UploadFilePart("plan_a.dxf", "application/dxf", "0\nEOF\n".toByteArray())
        vm.uploadBlueprints(listOf(validPart), autoRun = true, sheetRoles = mapOf("plan_a.dxf" to "FRAMING_PLAN")).join()
        assertNotNull(vm.uiState.value.errorMessage)
        assertTrue(vm.uiState.value.errorMessage!!.contains("Privacy", ignoreCase = true))
        assertNull(vm.uiState.value.activeRemoteJob)

        // .dwg rejection
        vm.setPrivacyAccepted(true)
        vm.uploadBlueprints(
            listOf(UploadFilePart("site.dwg", "application/acad", byteArrayOf(1, 2, 3))),
            autoRun = true,
            sheetRoles = emptyMap(),
        ).join()
        assertTrue(vm.uiState.value.errorMessage!!.contains(".dwg", ignoreCase = true))

        // Valid multipart upload -> Stage 3 rows populated
        vm.uploadBlueprints(listOf(validPart), autoRun = true, sheetRoles = mapOf("plan_a.dxf" to "FRAMING_PLAN")).join()
        assertNull(vm.uiState.value.errorMessage)
        assertEquals("job-web-9", vm.uiState.value.activeRemoteJob?.job?.id)
        assertEquals(1, vm.uiState.value.remoteRows.size)

        // Crop PNG + Page PNG + Accept AI patch + Bulk Approve + Sign-Off
        vm.loadRowCropPng("r1").join()
        assertArrayEquals(samplePng, vm.uiState.value.selectedCropPngBytes)
        vm.loadPageImagePng("plan_a.dxf", 1).join()
        assertArrayEquals(samplePng, vm.uiState.value.selectedPagePngBytes)

        vm.acceptAiPatch("r1", "width").join()
        assertEquals("300mm", vm.uiState.value.remoteRows.single().width)

        vm.bulkApproveRemoteRows().join()
        assertEquals("APPROVED", vm.uiState.value.remoteRows.single().manualReviewStatus)

        vm.signOffRemoteJob(listOf("IS_456_MIN_WIDTH")).join()
        assertEquals(true, vm.uiState.value.activeRemoteJob?.signoff?.isValid)

        // Stage 4 Calculate success
        vm.calculateRemoteJob(MixConfig()).join()
        assertTrue(vm.uiState.value.remoteCalcResult?.stage5Unlocked == true)
        assertTrue(vm.uiState.value.remoteAdvisoryMd?.contains("IS-456 Advisory") == true)

        // Stage 4C 409 Conflict handling
        calcShouldConflict = true
        vm.calculateRemoteJob(MixConfig()).join()
        assertNotNull(vm.uiState.value.stage4CBlockedReason)
        assertTrue(vm.uiState.value.errorMessage!!.contains("Stage 4C"))

        // Save remote .cqoffline.json into Offline Mode Room/InMemory store
        vm.saveRemoteJobToOfflineMode("job-web-9").join()
        assertEquals(1, vm.uiState.value.projects.size)
        assertEquals("Web Parity Plaza", vm.uiState.value.activeProject?.name)
        assertFalse(vm.uiState.value.activeProject!!.requiresWebResignoff)
        assertTrue(vm.uiState.value.calculationResult!!.report.stage5Unlocked)
    }

    @Test
    fun unauthorized401ClearsOnlineSessionWithoutWipingOfflineProjects() = runTest {
        val transport = RecordingTransport { _, url, _, _ ->
            if (url.endsWith("/api/jobs")) {
                HttpResponse(401, bodyBytes = """{"detail":"JWT expired"}""".toByteArray())
            } else {
                HttpResponse(404)
            }
        }
        val store = InMemoryProjectStore()
        val gcsManager = GcsSyncManager(transport)
        val repo = ProjectRepository(store, gcsManager)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport).apply {
            restoreSession(ApiSession(accessToken = "old-jwt", csrfToken = "old-csrf"))
        }
        val vm = BoqViewModel(
            repository = repo,
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        // Create an offline project first
        vm.createProject("Preserved Offline Site").join()
        vm.saveMember(sampleSixMembers().first()).join()
        assertEquals(1, vm.uiState.value.projects.size)

        // Trigger 401 on online endpoint
        vm.setAppMode(AppMode.ONLINE)
        vm.refreshRemoteJobs().join()

        assertNull(apiClient.currentSession().accessToken)
        assertNull(vm.uiState.value.authUserEmail)
        assertTrue(vm.uiState.value.errorMessage!!.contains("401"))
        // Offline project remains intact
        assertEquals(1, vm.uiState.value.projects.size)
        assertEquals("Preserved Offline Site", vm.uiState.value.activeProject?.name)
    }

    @Test
    fun selectRemoteJobAnd409ClearStaleRemoteCalcResult() = runTest {
        var shouldConflict = false
        val transport = RecordingTransport { method, url, _, _ ->
            when {
                url.endsWith("/api/jobs/job-1") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-1","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"},"files":[],"pages":[],"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","manual_review_status":"APPROVED"}],"is_code_warnings":[],"signoff":{"signoff_id":"so-1","job_id":"job-1","signed_by":"eng@test","snapshot_sha256":"abc","is_valid":true},"audit_trail":[],"stage5_unlocked":true,"overlay_files":[],"advisory_markdown":"Job 1 advisory"}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-1/calculate") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"advisory_report":{"markdown":"Job 1 calculated"},"boq_result":{"total_net_steel_kg":200.0}}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-2") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-2","user_id":"u1","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"},"files":[],"pages":[],"rows":[{"row_id":"r2","source_file":"b.dxf","page_number":1,"element_type":"COLUMN","mark":"C1","manual_review_status":"APPROVED"}],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":false,"overlay_files":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-2/calculate") && method == "POST" -> {
                    if (shouldConflict) {
                        HttpResponse(409, bodyBytes = """{"detail":"Stage 4C invalidated signoff"}""".toByteArray())
                    } else {
                        HttpResponse(
                            200,
                            bodyBytes = """{"job_id":"job-2","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"boq_result":{"total_net_steel_kg":350.0}}""".toByteArray(),
                        )
                    }
                }
                else -> HttpResponse(404)
            }
        }
        val gcsManager = GcsSyncManager(transport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport).apply {
            restoreSession(ApiSession(accessToken = "jwt", csrfToken = "csrf"))
        }
        val vm = BoqViewModel(
            repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        vm.selectRemoteJob("job-1").join()
        vm.calculateRemoteJob(MixConfig()).join()
        assertNotNull(vm.uiState.value.remoteCalcResult)
        assertTrue(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)

        // Switching to job-2 must clear stale remoteCalcResult from job-1
        vm.selectRemoteJob("job-2").join()
        assertEquals("job-2", vm.uiState.value.activeRemoteJob?.job?.id)
        assertNull(vm.uiState.value.remoteCalcResult)
        assertNull(vm.uiState.value.remoteAdvisoryMd)

        // Calculate job-2 then trigger 409 -> remoteCalcResult must clear to null
        vm.calculateRemoteJob(MixConfig()).join()
        assertNotNull(vm.uiState.value.remoteCalcResult)
        shouldConflict = true
        vm.calculateRemoteJob(MixConfig()).join()
        assertNull(vm.uiState.value.remoteCalcResult)
        assertFalse(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)
    }

    @Test
    fun stage3MutationAndResumeInvalidateStage5AndClearRemoteCalcResult() = runTest {
        val transport = RecordingTransport { method, url, _, _ ->
            when {
                url.endsWith("/api/jobs/job-10") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-10","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"},"files":[],"pages":[],"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","width":"230mm","manual_review_status":"APPROVED"}],"is_code_warnings":[],"signoff":{"signoff_id":"so-10","job_id":"job-10","signed_by":"eng@test","snapshot_sha256":"abc","is_valid":true},"audit_trail":[],"stage5_unlocked":true,"overlay_files":[],"advisory_markdown":"Approved advisory"}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-10/calculate") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-10","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"signoff":{"signoff_id":"so-10","job_id":"job-10","signed_by":"eng@test","snapshot_sha256":"abc","is_valid":true},"advisory_report":{"markdown":"Calculated advisory"},"boq_result":{"total_net_steel_kg":180.0}}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-10/rows/r1") && method == "PATCH" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-10","status":"AWAITING_MANUAL_VERIFICATION","row_count":1,"audit_count":1,"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","width":"350mm","manual_review_status":"PENDING"}]}""".toByteArray(),
                )
                url.endsWith("/api/jobs/job-10/resume") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-10","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","row_count":1,"flagged_count":0,"is_code_warnings":[],"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1","width":"350mm","manual_review_status":"PENDING"}],"pages":[]}""".toByteArray(),
                )
                else -> HttpResponse(404)
            }
        }
        val gcsManager = GcsSyncManager(transport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport).apply {
            restoreSession(ApiSession(accessToken = "jwt", csrfToken = "csrf"))
        }
        val vm = BoqViewModel(
            repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        vm.selectRemoteJob("job-10").join()
        vm.calculateRemoteJob(MixConfig()).join()
        assertTrue(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)
        assertTrue(vm.uiState.value.activeRemoteJob!!.signoff!!.isValid)
        assertNotNull(vm.uiState.value.remoteCalcResult)

        // Stage 3 edit immediately locks Stage 5 and invalidates signoff
        vm.editRemoteRow("r1", mapOf("width" to "350mm")).join()
        assertFalse(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)
        assertFalse(vm.uiState.value.activeRemoteJob!!.signoff!!.isValid)
        assertEquals("STAGE3_EDITED", vm.uiState.value.activeRemoteJob!!.signoff!!.invalidatedReason)
        assertNull(vm.uiState.value.remoteCalcResult)

        // Re-calculate then resume -> resume must also lock Stage 5, invalidate signoff, and clear remoteCalcResult/advisory
        vm.calculateRemoteJob(MixConfig()).join()
        assertTrue(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)
        assertNotNull(vm.uiState.value.remoteCalcResult)

        vm.resumeRemoteJob("job-10").join()
        assertFalse(vm.uiState.value.activeRemoteJob!!.stage5Unlocked)
        assertFalse(vm.uiState.value.activeRemoteJob!!.signoff!!.isValid)
        assertEquals("STAGE3_EDITED", vm.uiState.value.activeRemoteJob!!.signoff!!.invalidatedReason)
        assertNull(vm.uiState.value.remoteCalcResult)
        assertNull(vm.uiState.value.remoteAdvisoryMd)
        assertNull(vm.uiState.value.stage4CBlockedReason)
    }

    @Test
    fun cancellationExceptionIsRethrownInLaunchActionAndDownloadRemoteExport() = runTest(testDispatcher) {
        val transport = RecordingTransport { method, url, _, _ ->
            when {
                url.endsWith("/api/jobs/job-c") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-c","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"},"files":[],"pages":[],"rows":[],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":true,"overlay_files":[]}""".toByteArray(),
                )
                url.endsWith("/api/jobs") && method == "GET" -> {
                    throw CancellationException("simulated coroutine cancellation")
                }
                url.endsWith("/api/jobs/job-c/export/boq_pdf") && method == "GET" -> {
                    throw CancellationException("simulated download cancellation")
                }
                else -> HttpResponse(404)
            }
        }
        val gcsManager = GcsSyncManager(transport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport).apply {
            restoreSession(ApiSession(accessToken = "jwt", csrfToken = "csrf"))
        }
        val vm = BoqViewModel(
            repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        val selectJob = vm.selectRemoteJob("job-c")
        selectJob.join()
        assertTrue(selectJob.isCompleted)
        assertEquals("job-c", vm.uiState.value.activeRemoteJob?.job?.id)

        val refreshJob = vm.refreshRemoteJobs()
        refreshJob.join()
        assertTrue(refreshJob.isCancelled)
        assertNull(vm.uiState.value.errorMessage)
        assertFalse(vm.uiState.value.isBusy)

        var caughtCancellation: CancellationException? = null
        try {
            vm.downloadRemoteExport("boq_pdf")
        } catch (ce: CancellationException) {
            caughtCancellation = ce
        }
        assertNotNull(caughtCancellation)
        assertNull(vm.uiState.value.errorMessage)
        assertFalse(vm.uiState.value.isBusy)
    }

    @Test
    fun logoutClearsOnlineStateOn500And401ClearsAllOnlineFields() = runTest {
        var failLogout = true
        var failJobsWith401 = false
        val samplePng = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47)
        val transport = RecordingTransport { method, url, _, _ ->
            when {
                url.endsWith("/api/auth/login") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"user":{"id":"u1","email":"eng@test","email_verified":true,"has_google_link":false},"csrf_token":"csrf-1","token_usage":{"total_tokens":50}}""".toByteArray(),
                )
                url.endsWith("/api/settings/api-keys") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"slots":[{"id":"s1","user_id":"u1","priority":1,"provider":"gemini","model_chain":["gemini-2.5-flash"],"is_active":true,"has_api_key":true,"masked_key":"AIza••••1111"}],"providers":{}}""".toByteArray(),
                )
                url.endsWith("/api/settings/gcs") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"config":{"user_id":"u1","bucket_name":"b1","prefix":"p1","auth_mode":"service_account","has_credentials":true,"masked_credential":"sa•••"},"least_privilege_note":"Grant objectUser"}""".toByteArray(),
                )
                url.endsWith("/api/jobs") && method == "GET" -> {
                    if (failJobsWith401) {
                        HttpResponse(401, bodyBytes = """{"detail":"Expired token"}""".toByteArray())
                    } else {
                        HttpResponse(
                            200,
                            bodyBytes = """{"jobs":[{"id":"job-1","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"}]}""".toByteArray(),
                        )
                    }
                }
                url.endsWith("/api/jobs/job-1") && method == "GET" -> HttpResponse(
                    200,
                    bodyBytes = """{"job":{"id":"job-1","user_id":"u1","status":"COMPLETED","active_stage":"EXPORT","verifier_status":"PASSED","baseline_status":"PASSED"},"files":[],"pages":[],"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1"}],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":true,"overlay_files":[],"advisory_markdown":"Adv"}""".toByteArray(),
                )
                url.contains("/api/jobs/job-1/crops/r1") && method == "GET" -> HttpResponse(200, bodyBytes = samplePng)
                url.contains("/api/jobs/job-1/pages/image") && method == "GET" -> HttpResponse(200, bodyBytes = samplePng)
                url.endsWith("/api/jobs/job-1/calculate") && method == "POST" -> HttpResponse(
                    200,
                    bodyBytes = """{"job_id":"job-1","status":"COMPLETED","baseline_status":"PASSED","stage5_unlocked":true,"signoff_invalidated":false,"advisory_report":{"markdown":"Adv"},"boq_result":{"total_net_steel_kg":100.0}}""".toByteArray(),
                )
                url.endsWith("/api/auth/logout") && method == "POST" -> {
                    if (failLogout) HttpResponse(500, bodyBytes = """{"detail":"Server error"}""".toByteArray())
                    else HttpResponse(200, bodyBytes = """{"ok":true}""".toByteArray())
                }
                else -> HttpResponse(404)
            }
        }
        val gcsManager = GcsSyncManager(transport)
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport)
        val vm = BoqViewModel(
            repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = BoqPdfExporter(FakePdfBackend()),
            ioDispatcher = testDispatcher,
        )

        // Create offline project that must never be touched by online logout/401
        vm.createProject("Offline Keep").join()

        suspend fun populateOnlineState() {
            vm.login("eng@test", "Pass!1234").join()
            vm.refreshApiKeys().join()
            vm.refreshRemoteGcsConfig().join()
            vm.refreshRemoteJobs().join()
            vm.selectRemoteJob("job-1").join()
            vm.loadRowCropPng("r1").join()
            vm.loadPageImagePng("a.dxf", 1).join()
            vm.calculateRemoteJob(MixConfig()).join()
        }

        // 1. logout() when HTTP fails 500 still clears all online fields
        populateOnlineState()
        assertEquals(1, vm.uiState.value.apiKeys.size)
        assertNotNull(vm.uiState.value.remoteGcsConfig)
        assertEquals(1, vm.uiState.value.remoteJobs.size)
        assertNotNull(vm.uiState.value.remoteCalcResult)

        vm.logout().join()
        val afterLogout = vm.uiState.value
        assertNull(afterLogout.authUser)
        assertNull(afterLogout.authUserEmail)
        assertTrue(afterLogout.apiKeys.isEmpty())
        assertNull(afterLogout.remoteGcsConfig)
        assertNull(afterLogout.remoteGcsLeastPrivilegeNote)
        assertNull(afterLogout.tokenUsage)
        assertTrue(afterLogout.remoteJobs.isEmpty())
        assertNull(afterLogout.activeRemoteJob)
        assertTrue(afterLogout.remoteRows.isEmpty())
        assertNull(afterLogout.selectedRowId)
        assertNull(afterLogout.selectedCropPngBytes)
        assertNull(afterLogout.selectedPagePngBytes)
        assertNull(afterLogout.remoteCalcResult)
        assertNull(afterLogout.remoteAdvisoryMd)
        assertNull(afterLogout.stage4CBlockedReason)
        assertEquals(1, afterLogout.projects.size)

        // 2. 401 clears ALL online fields while preserving offline projects
        failLogout = false
        populateOnlineState()
        failJobsWith401 = true
        vm.refreshRemoteJobs().join()

        val after401 = vm.uiState.value
        assertNull(after401.authUser)
        assertNull(after401.authUserEmail)
        assertTrue(after401.apiKeys.isEmpty())
        assertNull(after401.remoteGcsConfig)
        assertNull(after401.remoteGcsLeastPrivilegeNote)
        assertNull(after401.tokenUsage)
        assertTrue(after401.remoteJobs.isEmpty())
        assertNull(after401.activeRemoteJob)
        assertTrue(after401.remoteRows.isEmpty())
        assertNull(after401.selectedRowId)
        assertNull(after401.selectedCropPngBytes)
        assertNull(after401.selectedPagePngBytes)
        assertNull(after401.remoteCalcResult)
        assertNull(after401.remoteAdvisoryMd)
        assertNull(after401.stage4CBlockedReason)
        assertEquals(1, after401.projects.size)
        assertEquals("Offline Keep", after401.activeProject?.name)
    }

    @Test
    fun selectRemoteRowIgnoresOutOfOrderStaleCropAndPullFailurePreservesActiveHistory() = runTest {
        val crop1 = byteArrayOf(1, 1, 1)
        val crop2 = byteArrayOf(2, 2, 2)
        val r1Started = CountDownLatch(1)
        val allowR1Finish = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)
        val multiIo = executor.asCoroutineDispatcher()

        try {
            val transport = RecordingTransport { method, url, _, _ ->
                when {
                    url.endsWith("/api/jobs/job-race") && method == "GET" -> HttpResponse(
                        200,
                        bodyBytes = """{"job":{"id":"job-race","user_id":"u1","status":"AWAITING_MANUAL_VERIFICATION","active_stage":"MANUAL_VERIFICATION","verifier_status":"PASSED","baseline_status":"PENDING"},"files":[],"pages":[],"rows":[{"row_id":"r1","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B1"},{"row_id":"r2","source_file":"a.dxf","page_number":1,"element_type":"BEAM","mark":"B2"}],"is_code_warnings":[],"audit_trail":[],"stage5_unlocked":false,"overlay_files":[]}""".toByteArray(),
                    )
                    url.contains("/api/jobs/job-race/crops/r1") && method == "GET" -> {
                        r1Started.countDown()
                        allowR1Finish.await(3, TimeUnit.SECONDS)
                        HttpResponse(200, bodyBytes = crop1)
                    }
                    url.contains("/api/jobs/job-race/crops/r2") && method == "GET" ->
                        HttpResponse(200, bodyBytes = crop2)
                    url.contains("storage.googleapis.com") && url.contains("missing-job") ->
                        HttpResponse(404)
                    url.contains("storage.googleapis.com") && url.contains("upload/storage/v1/b/civil-bucket/o") ->
                        HttpResponse(200, bodyBytes = """{"name":"civil-bucket/active/project.cqoffline.json"}""".toByteArray())
                    else -> HttpResponse(404)
                }
            }
            val gcsManager = GcsSyncManager(transport)
            val apiClient = CivilQuantApiClient("https://api.civilquant.test", transport).apply {
                restoreSession(ApiSession(accessToken = "jwt", csrfToken = "csrf"))
            }
            val vm = BoqViewModel(
                repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
                gcsSyncManager = gcsManager,
                apiClient = apiClient,
                pdfExporter = BoqPdfExporter(FakePdfBackend()),
                ioDispatcher = multiIo,
            )

            // Offline project with existing sync history must keep its history when a different jobId pull fails
            vm.createProject("Active Offline").join()
            val cfg = GcsSyncConfig(bucketName = "civil-bucket", prefix = "p1", accessToken = "tok")
            vm.pushToGcs(cfg).join()
            val historyBeforePullFail = vm.uiState.value.syncHistory
            assertEquals(1, historyBeforePullFail.size)

            vm.pullFromGcs(cfg, "missing-job").join()
            assertNotNull(vm.uiState.value.errorMessage)
            assertEquals(historyBeforePullFail, vm.uiState.value.syncHistory)

            // Out-of-order selectRemoteRow must ignore stale r1 crop when r2 is already selected
            vm.selectRemoteJob("job-race").join()
            val j1 = vm.selectRemoteRow("r1")
            assertTrue(r1Started.await(3, TimeUnit.SECONDS))
            val j2 = vm.selectRemoteRow("r2")
            j2.join()
            assertEquals("r2", vm.uiState.value.selectedRowId)
            assertArrayEquals(crop2, vm.uiState.value.selectedCropPngBytes)
            assertTrue(vm.uiState.value.isBusy)

            allowR1Finish.countDown()
            j1.join()
            assertEquals("r2", vm.uiState.value.selectedRowId)
            assertArrayEquals(crop2, vm.uiState.value.selectedCropPngBytes)
            assertFalse(vm.uiState.value.isBusy)
        } finally {
            multiIo.close()
            executor.shutdownNow()
        }
    }

    @Test
    fun uiContractsAndEmptyMemberPdfPlaceholderMatchBackendSpecs() {
        assertEquals(
            listOf("UNKNOWN", "FRAMING_PLAN", "SCHEDULE", "FOUNDATION_PLAN", "STAIRCASE_DETAIL", "MIXED"),
            SHEET_ROLES,
        )
        assertEquals("service_account", GCS_AUTH_MODE_SERVICE_ACCOUNT)
        assertEquals("oauth_refresh", GCS_AUTH_MODE_OAUTH_REFRESH)

        val mutedCalls = mutableListOf<String>()
        val monoCalls = mutableListOf<String>()
        var advancedY = 0f
        AndroidPdfDocumentBackend.renderMemberRows(
            memberRows = emptyList(),
            ensureSpace = {},
            drawMono = { text, _ -> monoCalls += text },
            drawMuted = { text, _ -> mutedCalls += text },
            advanceY = { dy -> advancedY += dy },
        )
        assertEquals(listOf("No members recorded."), mutedCalls)
        assertTrue(monoCalls.isEmpty())
        assertEquals(14f, advancedY, 0.01f)
    }

    @Test
    fun exportPdfTracksBusyStateViaActiveBusyCount() = runTest {
        val gcsManager = GcsSyncManager(RecordingTransport { _, _, _, _ -> HttpResponse(404) })
        val apiClient = CivilQuantApiClient("https://api.civilquant.test", RecordingTransport { _, _, _, _ -> HttpResponse(404) })
        var busyDuringWrite = false
        lateinit var vm: BoqViewModel
        val exporter = BoqPdfExporter(
            FakePdfBackend {
                busyDuringWrite = vm.uiState.value.isBusy
            },
        )
        vm = BoqViewModel(
            repository = ProjectRepository(InMemoryProjectStore(), gcsManager, apiClient),
            gcsSyncManager = gcsManager,
            apiClient = apiClient,
            pdfExporter = exporter,
            ioDispatcher = testDispatcher,
        )

        vm.importBundleJson(buildSignedBundleJson()).join()
        val outFile = File(tempFolder.root, "busy_track.pdf")
        val res = vm.exportPdf(outFile)
        assertTrue(res.isSuccess)
        assertTrue(busyDuringWrite)
        assertFalse(vm.uiState.value.isBusy)
    }
}
