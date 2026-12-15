package com.civilquant.offline.data.repository

import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.data.remote.GcsSyncManager
import com.civilquant.offline.data.remote.HttpResponse
import com.civilquant.offline.data.remote.HttpTransport
import com.civilquant.offline.domain.BoqEngine
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.MixConfig
import com.google.gson.JsonParser
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class CqOfflineRepositoryAndSyncTest {

    private class RecordingTransport(
        private val handler: (method: String, url: String, headers: Map<String, String>, body: ByteArray?) -> HttpResponse,
    ) : HttpTransport {
        data class Call(
            val method: String,
            val url: String,
            val headers: Map<String, String>,
            val bodyBytes: ByteArray?,
        )

        val calls = mutableListOf<Call>()

        override fun request(
            method: String,
            url: String,
            headers: Map<String, String>,
            bodyBytes: ByteArray?,
        ): HttpResponse {
            calls += Call(method, url, headers, bodyBytes)
            return handler(method, url, headers, bodyBytes)
        }
    }

    private fun sampleAllSixMembers(): List<MemberInput> = listOf(
        MemberInput(
            id = "S1",
            memberType = "slab",
            subtype = "two_way",
            qty = 1,
            concreteGrade = "M20",
            steelGrade = "Fe415",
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
            concreteGrade = "M25",
            steelGrade = "Fe500",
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
            concreteGrade = "M25",
            steelGrade = "Fe500",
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
            concreteGrade = "M20",
            steelGrade = "Fe415",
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
            concreteGrade = "M20",
            steelGrade = "Fe415",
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
            concreteGrade = "M25",
            steelGrade = "Fe500",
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
        jobId: String = "job-101",
        requiresWebResignoff: Boolean = false,
    ): String {
        val mix = MixConfig(mode = "nominal_m20", concreteGrade = "M20", steelGrade = "Fe415", wastagePercent = 2.5)
        val members = sampleAllSixMembers()
        val boq = BoqEngine.calculateProjectBoq(members, mix)
        val bundle = CqOfflineBundle(
            schemaVersion = CQOFFLINE_SCHEMA_VERSION,
            jobId = jobId,
            sourceSnapshotSha256 = "a".repeat(64),
            requiresWebResignoff = requiresWebResignoff,
            signedBy = "engineer@example.com",
            signedAt = "2026-12-15T05:00:00+00:00",
            projectMeta = mapOf(
                "project_name" to "Tower A Structural",
                "job_id" to jobId,
                "concrete_grade" to "M20",
                "steel_grade" to "Fe415",
            ),
            mixConfig = CqOfflineMixConfig.fromDomain(mix),
            members = members.map { CqOfflineMember.fromDomain(it) },
            boqSummary = CqOfflineBoqSummary.fromDomain(boq),
        )
        return CqOfflineCodec.encode(bundle)
    }

    @Test
    fun codecUsesExactSnakeCaseKeysMatchingExporterAndRoundTripsAllSixTypes() {
        val rawJson = buildSignedBundleJson()
        val root = JsonParser.parseString(rawJson).asJsonObject

        assertEquals("1.0", root.get("schema_version").asString)
        assertEquals("job-101", root.get("job_id").asString)
        assertEquals("a".repeat(64), root.get("source_snapshot_sha256").asString)
        assertFalse(root.get("requires_web_resignoff").asBoolean)
        assertEquals("engineer@example.com", root.get("signed_by").asString)
        assertTrue(root.has("signed_at"))
        assertTrue(root.has("project_meta"))
        assertTrue(root.has("mix_config"))

        val mixObj = root.getAsJsonObject("mix_config")
        assertEquals("nominal_m20", mixObj.get("mode").asString)
        assertEquals(2.5, mixObj.get("wastage_percent").asDouble, 1e-6)
        assertEquals(20.0, mixObj.get("beam_cover_mm").asDouble, 1e-6)

        val membersArr = root.getAsJsonArray("members")
        assertEquals(6, membersArr.size())
        val firstSlab = membersArr[0].asJsonObject
        assertEquals("SLAB", firstSlab.get("member_type").asString)
        assertEquals(4.0, firstSlab.get("lx_m").asDouble, 1e-6)
        assertEquals(10, firstSlab.get("main_bar_dia_mm").asInt)

        val boqObj = root.getAsJsonObject("boq_summary")
        assertTrue(boqObj.has("materials"))
        assertTrue(boqObj.has("total_net_steel_kg"))
        assertTrue(boqObj.has("total_binding_wire_kg"))
        assertTrue(boqObj.has("bar_summary"))
        assertTrue(boqObj.has("members"))
        assertTrue(boqObj.has("warnings"))

        val decoded = CqOfflineCodec.decode(rawJson)
        assertEquals("job-101", decoded.jobId)
        assertEquals(6, decoded.members.size)
        assertEquals(
            setOf("SLAB", "BEAM", "COLUMN", "FOOTING", "STAIRCASE", "SHEAR_WALL"),
            decoded.members.map { it.memberType }.toSet(),
        )
        assertNotNull(decoded.boqSummary)
        assertTrue(decoded.boqSummary!!.totalNetSteelKg > 0.0)
    }

    @Test
    fun importingSignedBundlePreservesRequiresWebResignoffFalseAndLocalEditsLatchTrue() = runTest {
        val store = InMemoryProjectStore()
        val repo = ProjectRepository(store = store, clockMs = { 1_700_000_000_000L })

        val imported = repo.importCqOfflineBundle(buildSignedBundleJson(jobId = "job-signed", requiresWebResignoff = false))
        assertFalse(imported.requiresWebResignoff)
        val initialSignOff = repo.getSignOffStatus("job-signed")
        assertNotNull(initialSignOff)
        assertFalse(initialSignOff!!.requiresWebResignoff)
        assertEquals("a".repeat(64), initialSignOff.snapshotSha256)

        val members = repo.observeMembers("job-signed").first()
        assertEquals(6, members.size)

        // Edit a member -> must latch requiresWebResignoff = true on both ProjectEntity and SignOffStatusEntity
        val editedSlab = members.first { it.id == "S1" }.copy(thicknessM = 0.175)
        repo.saveMember("job-signed", editedSlab)

        val afterEditProject = repo.getProject("job-signed")!!
        val afterEditSignOff = repo.getSignOffStatus("job-signed")!!
        assertTrue("saveMember must latch requiresWebResignoff=true", afterEditProject.requiresWebResignoff)
        assertTrue("SignOffStatusEntity must latch requiresWebResignoff=true", afterEditSignOff.requiresWebResignoff)
        assertEquals("ANDROID_OFFLINE_EDIT", afterEditSignOff.invalidatedReason)

        val exportedJson = repo.exportCqOfflineBundleJson("job-signed")
        val exported = CqOfflineCodec.decode(exportedJson)
        assertTrue("Exported bundle after edit must carry requires_web_resignoff=true", exported.requiresWebResignoff)

        // Delete & mix config edits also enforce latch even on a fresh signed import
        repo.importCqOfflineBundle(buildSignedBundleJson(jobId = "job-mix", requiresWebResignoff = false))
        assertFalse(repo.getProject("job-mix")!!.requiresWebResignoff)
        repo.updateMixConfig("job-mix", MixConfig(mode = "nominal_m20", wastagePercent = 5.0))
        assertTrue(repo.getProject("job-mix")!!.requiresWebResignoff)
        assertTrue(repo.getSignOffStatus("job-mix")!!.requiresWebResignoff)

        repo.importCqOfflineBundle(buildSignedBundleJson(jobId = "job-del", requiresWebResignoff = false))
        assertFalse(repo.getProject("job-del")!!.requiresWebResignoff)
        repo.deleteMember("job-del", "B1")
        assertTrue(repo.getProject("job-del")!!.requiresWebResignoff)
        assertTrue(repo.getSignOffStatus("job-del")!!.requiresWebResignoff)
    }

    @Test
    fun calculateAndVerifyProjectRunsBaselineBoundsCheckerAcrossAllSixTypesWithoutClearingResignoffLatch() = runTest {
        val store = InMemoryProjectStore()
        val repo = ProjectRepository(store = store)
        repo.importCqOfflineBundle(buildSignedBundleJson(jobId = "job-calc"))

        val cleanResult = repo.calculateAndVerifyProject("job-calc")
        assertTrue("Expected baseline verification to pass: ${cleanResult.report.violations}", cleanResult.report.passed)
        assertTrue(cleanResult.boqResult.netWetM3 > 0.0)
        assertTrue(cleanResult.boqResult.totalNetSteelKg > 0.0)
        assertTrue(repo.getSignOffStatus("job-calc")!!.baselinePassed)

        // Now edit locally -> latch requiresWebResignoff = true, recalculate -> latch MUST remain true
        val slab = repo.getMembers("job-calc").first { it.id == "S1" }
        repo.saveMember("job-calc", slab.copy(lxM = 4.5))
        val afterEditCalc = repo.calculateAndVerifyProject("job-calc")
        assertTrue(afterEditCalc.report.passed)
        assertFalse(afterEditCalc.signoff.isValid)
        assertTrue(repo.getProject("job-calc")!!.requiresWebResignoff)
        assertTrue(repo.getSignOffStatus("job-calc")!!.requiresWebResignoff)
    }

    @Test
    fun gcsSyncManagerValidatesBucketsSanitizesPrefixesAndHandlesPullPushAndErrors() = runTest {
        assertEquals("civilquant-user-01", GcsSyncManager.validateBucketName("  civilquant-user-01 "))
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.validateBucketName("gs://my-bucket") }
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.validateBucketName("bad/bucket") }
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.validateBucketName("bad..bucket") }
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.validateBucketName("192.168.1.1") }
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.validateBucketName("ab") }

        assertEquals("tenant/proj", GcsSyncManager.sanitizePrefix(" /tenant/proj/ "))
        assertEquals("", GcsSyncManager.sanitizePrefix("   "))
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.sanitizePrefix("../escape") }
        assertThrows(IllegalArgumentException::class.java) { GcsSyncManager.sanitizePrefix("a\\b") }

        assertEquals(
            "tenant/proj/job-1/project.cqoffline.json",
            GcsSyncManager.objectPath("tenant/proj", "job-1"),
        )

        val bundleJson = buildSignedBundleJson(jobId = "job-1")
        val transport = RecordingTransport { method, url, _, _ ->
            when {
                method == "GET" && url.contains("alt=media") -> {
                    HttpResponse(statusCode = 200, bodyBytes = bundleJson.toByteArray(Charsets.UTF_8))
                }
                method == "POST" && url.contains("uploadType=media") -> {
                    HttpResponse(statusCode = 200, bodyBytes = """{"name":"ok"}""".toByteArray())
                }
                else -> HttpResponse(statusCode = 404, bodyBytes = """{"error":"not found"}""".toByteArray())
            }
        }
        val gcs = GcsSyncManager(transport)
        val cfg = GcsSyncConfig(bucketName = "civilquant-bucket", prefix = "tenant/proj", accessToken = "test-bearer-token")

        val pullOk = gcs.pullBundle(cfg, "job-1")
        assertTrue(pullOk.success)
        assertEquals(200, pullOk.statusCode)
        assertEquals("gs://civilquant-bucket/tenant/proj/job-1/project.cqoffline.json", pullOk.objectUri)
        assertEquals(bundleJson, pullOk.bundleJson)
        assertTrue(transport.calls[0].url.startsWith("https://storage.googleapis.com/storage/v1/b/civilquant-bucket/o/"))
        assertTrue(transport.calls[0].url.contains("tenant%2Fproj%2Fjob-1%2Fproject.cqoffline.json?alt=media"))
        assertEquals("Bearer test-bearer-token", transport.calls[0].headers["Authorization"])

        val pushOk = gcs.pushBundle(cfg, "job-1", bundleJson)
        assertTrue(pushOk.success)
        assertEquals(200, pushOk.statusCode)
        assertTrue(transport.calls[1].url.startsWith("https://storage.googleapis.com/upload/storage/v1/b/civilquant-bucket/o?uploadType=media&name="))
        assertEquals("Bearer test-bearer-token", transport.calls[1].headers["Authorization"])

        // Error codes (401/403/404) & exceptions must return clean GcsSyncResult without crashing
        val errorGcs = GcsSyncManager(
            RecordingTransport { _, _, _, _ ->
                HttpResponse(statusCode = 403, bodyBytes = """{"error":{"message":"Forbidden"}}""".toByteArray())
            },
        )
        val pull403 = errorGcs.pullBundle(cfg, "job-1")
        assertFalse(pull403.success)
        assertEquals(403, pull403.statusCode)

        val throwingGcs = GcsSyncManager(
            RecordingTransport { _, _, _, _ -> throw RuntimeException("network timeout") },
        )
        val pullEx = throwingGcs.pullBundle(cfg, "job-1")
        assertFalse(pullEx.success)
        assertTrue(pullEx.message.contains("network timeout"))
    }

    @Test
    fun repositoryGcsPullAndPushPersistProjectAndSyncHistory() = runTest {
        val store = InMemoryProjectStore()
        val bundleJson = buildSignedBundleJson(jobId = "job-gcs")
        val transport = RecordingTransport { method, _, _, _ ->
            if (method == "GET") {
                HttpResponse(200, bodyBytes = bundleJson.toByteArray(Charsets.UTF_8))
            } else {
                HttpResponse(200, bodyBytes = """{"name":"uploaded"}""".toByteArray(Charsets.UTF_8))
            }
        }
        val repo = ProjectRepository(store = store, gcsSyncManager = GcsSyncManager(transport))
        repo.saveGcsConfig(bucketName = "cq-sync-bucket", prefix = "site-a")

        val pullResult = repo.pullProjectFromGcs(jobId = "job-gcs", accessToken = "test-token")
        assertTrue(pullResult.success)
        val project = repo.getProject("job-gcs")
        assertNotNull(project)
        assertFalse(project!!.requiresWebResignoff)

        val member = repo.getMembers("job-gcs").first { it.id == "S1" }
        repo.saveMember("job-gcs", member.copy(thicknessM = 0.20))

        val pushResult = repo.pushProjectToGcs(projectId = "job-gcs", accessToken = "test-token")
        assertTrue(pushResult.success)

        val history = repo.getSyncHistory("job-gcs")
        assertEquals(2, history.size)
        assertEquals(setOf("pull", "push"), history.map { it.direction }.toSet())
    }

    @Test
    fun partialAndExplicitNullCqOfflineJsonPreservesKotlinDefaultsWithoutNpe() {
        val partialJson = """
            {
              "schema_version": "1.0",
              "job_id": "job-partial",
              "source_snapshot_sha256": null,
              "signed_by": null,
              "signed_at": null,
              "project_meta": null,
              "mix_config": {
                "concrete_grade": "M25"
              },
              "members": [
                {
                  "id": "F1",
                  "member_type": "FOOTING",
                  "subtype": null,
                  "length_m": 1.5,
                  "breadth_m": 1.5,
                  "edge_depth_m": 0.4
                },
                {
                  "id": "S1",
                  "member_type": "SLAB",
                  "lx_m": 4.0,
                  "ly_m": 5.0,
                  "thickness_m": 0.15
                },
                {
                  "id": "B1",
                  "member_type": "BEAM",
                  "width_m": 0.3,
                  "depth_m": 0.45,
                  "length_m": 5.0
                }
              ],
              "boq_summary": {
                "materials": null,
                "total_net_steel_kg": 120.5,
                "bar_summary": null,
                "members": null,
                "warnings": null
              }
            }
        """.trimIndent()

        val decoded = CqOfflineCodec.decode(partialJson)
        assertEquals("job-partial", decoded.jobId)
        assertEquals("", decoded.sourceSnapshotSha256)
        assertEquals("", decoded.signedBy)
        assertEquals("", decoded.signedAt)
        assertEquals(emptyMap<String, Any?>(), decoded.projectMeta)
        assertEquals("nominal_m20", decoded.mixConfig.mode)
        assertEquals("M25", decoded.mixConfig.concreteGrade)
        assertEquals(20.0, decoded.mixConfig.beamCoverMm, 1e-6)

        val footing = decoded.members[0]
        assertEquals("", footing.subtype)
        assertEquals(1.0, footing.qty, 1e-6)
        assertEquals(0.3, footing.starterFootHookM, 1e-6)

        val slab = decoded.members[1]
        assertEquals(12, slab.chairDiaMm)
        assertEquals(1.0, slab.chairRatePerM2, 1e-6)
        assertEquals(1.0, slab.qty, 1e-6)

        val beam = decoded.members[2]
        assertEquals(2, beam.stirrupLegs)
        assertEquals(1.0, beam.qty, 1e-6)

        val boq = decoded.boqSummary
        assertNotNull(boq)
        assertEquals(emptyList<CqOfflineBarSummary>(), boq!!.barSummary)
        assertEquals(emptyList<CqOfflineMemberResult>(), boq.members)
        assertEquals(emptyList<String>(), boq.warnings)
    }

    @Test
    fun pullProjectFromGcsHandlesMalformedJsonAndJobIdMismatchWithoutCrashing() = runTest {
        val malformedStore = InMemoryProjectStore()
        val malformedRepo = ProjectRepository(
            store = malformedStore,
            gcsSyncManager = GcsSyncManager(
                RecordingTransport { _, _, _, _ ->
                    HttpResponse(200, bodyBytes = "{not-valid-json".toByteArray(Charsets.UTF_8))
                },
            ),
            clockMs = { 1_700_000_000_001L },
        )
        malformedRepo.saveGcsConfig("cq-sync-bucket", "site-a")
        val malformedRes = malformedRepo.pullProjectFromGcs(jobId = "job-expected", accessToken = "test-token")
        assertFalse(malformedRes.success)
        assertTrue(malformedRes.message.isNotBlank())
        val malformedHistory = malformedRepo.getSyncHistory("job-expected")
        assertEquals(1, malformedHistory.size)
        assertEquals("error", malformedHistory[0].status)
        assertEquals("pull", malformedHistory[0].direction)

        val mismatchStore = InMemoryProjectStore()
        val wrongBundleJson = buildSignedBundleJson(jobId = "job-other")
        val mismatchRepo = ProjectRepository(
            store = mismatchStore,
            gcsSyncManager = GcsSyncManager(
                RecordingTransport { _, _, _, _ ->
                    HttpResponse(200, bodyBytes = wrongBundleJson.toByteArray(Charsets.UTF_8))
                },
            ),
            clockMs = { 1_700_000_000_002L },
        )
        mismatchRepo.saveGcsConfig("cq-sync-bucket", "site-a")
        val mismatchRes = mismatchRepo.pullProjectFromGcs(jobId = "job-expected", accessToken = "test-token")
        assertFalse(mismatchRes.success)
        assertTrue(mismatchRes.message.contains("job-other"))
        assertEquals(null, mismatchRepo.getProject("job-expected"))
        assertEquals(null, mismatchRepo.getProject("job-other"))
        val mismatchHistory = mismatchRepo.getSyncHistory("job-expected")
        assertEquals(1, mismatchHistory.size)
        assertEquals("error", mismatchHistory[0].status)
    }
}
