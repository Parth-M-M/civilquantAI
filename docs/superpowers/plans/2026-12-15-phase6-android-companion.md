# CivilQuant Phase 6: Android Offline Companion (`CivilQuant Offline`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the offline-capable `CivilQuant Offline` Android Jetpack Compose application (`Room v5`, `.cqoffline.json` codec + `ProjectRepository`, `GcsSyncManager`, A4 `BoqPdfExporter`, `BoqViewModel`, and Material 3 multi-screen UI) wired directly onto Phase 1's `BoqEngine.kt`, `UnitConversions.kt`, and `BaselineBoundsChecker.kt`.

**Architecture:** `MainActivity` hosts Navigation-Compose screens (`ProjectList`, `Dashboard`, `Review`, `Results`) driven by `BoqViewModel` (`StateFlow`). Local state persists in Room v5 (`CivilQuantDatabase`), while `CqOfflineBundleCodec` (Gson snake_case matching Python `exporter.build_cqoffline_bundle` 1:1) and `GcsSyncManager` push/pull `.cqoffline.json` bundles, flipping `requiresWebResignoff = true` on any offline Android edit and delegating all engineering math to `BoqEngine.calculateProjectBoq` and `BaselineBoundsChecker.runVerifiedCalculationLoop`. All Gradle dependencies use versions verified present in the local `--offline` Gradle cache.

**Tech Stack:** Kotlin `2.0.21`, AGP `8.7.3`, KSP `2.0.21-1.0.28`, Compose BOM `2024.12.01`, Material 3 `1.3.1`, Navigation Compose `2.8.5`, Room `2.6.1`, Coroutines `1.7.3`, Gson `2.10.1`, JUnit `4.13.2`, Android SDK `35` (always run Gradle with `--offline`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- **Phase 1 Parity & Non-Circularity:** `BoqEngine.kt`, `UnitConversions.kt`, `BaselineBoundsChecker.kt`, and `BoqEngineTest.kt` MUST remain behaviorally intact and `BaselineBoundsChecker.kt` MUST NOT import `UnitConversions.kt`, `CqOfflineBundle.kt`, or repository classes.
- **Offline Gradle Cache Discipline:** `android/build.gradle.kts` and `android/app/build.gradle.kts` may reference ONLY dependency coordinates already cached in `C:\Users\parth\.gradle\caches` (`AGP 8.7.3`, `Kotlin 2.0.21`, `KSP 2.0.21-1.0.28`, `Room 2.6.1`, `Compose BOM 2024.12.01`, `Navigation 2.8.5`, `Activity-Compose 1.9.3`, `Lifecycle 2.8.7`, `Core-KTX 1.15.0`, `Coroutines 1.7.3`, `Gson 2.10.1`). Every Gradle check MUST pass with `--offline`.
- **1:1 `.cqoffline.json` Contract (`Spec §5.3.3`):** JSON serialization uses exact snake_case keys matching `backend/app/exporter.py:build_cqoffline_bundle` (`schema_version`, `job_id`, `source_snapshot_sha256`, `requires_web_resignoff`, `signed_by`, `signed_at`, `project_meta`, `mix_config`, `members[]`, `boq_summary`) across all 6 element types (`SLAB`, `BEAM`, `COLUMN`, `FOOTING`, `STAIRCASE`, `SHEAR_WALL`).
- **Offline Edit Re-Sign-Off Policy (`Spec §5.3.3 / §6.2`):** Any local Android add/edit/delete of a project's mix config or members MUST persist `requiresWebResignoff = true` (`requires_web_resignoff: true` in exported/pushed JSON) so re-importing into the Python backend invalidates Stage 3 web sign-off until human re-sign-off.
- **Stage 4C Bounds Gate:** If `BaselineBoundsChecker.runVerifiedCalculationLoop` reports `passed == false` or `stage5Unlocked == false`, local PDF export and GCS bundle push warn/block procurement finalization cleanly in `BoqViewModel` / `ResultsScreen`.

## Review Focus

1. **`.cqoffline.json` Cross-Language Field Parity (`Python -> Kotlin -> Python`):** All `MemberInput` snake_case fields (`chair_rate_per_m2`, `waist_thickness_m`, `boundary_tie_spacing_m`, `edge_depth_m`, `total_depth_m`, `stirrup_legs`, etc.) and `MixConfig` fields must round-trip without dropping fields or coercing `null` into invalid zeros during `Gson` serialization (tested in Task 2).
2. **`requiresWebResignoff = true` Latch Across Edits & Restarts:** Importing a signed web bundle starts with `requiresWebResignoff = false`, whereas editing any member dimension, rebar, qty, or `MixConfig` flips `requiresWebResignoff = true` in persistence, in `BoqUiState`, and inside any newly exported/pushed `.cqoffline.json` (even if restored cleanly back to previous values) (tested in Tasks 1, 2 & 3).
3. **Unit-Safe Dimension Entry in Offline Mode (`ft-in` & `mm/cm/m`):** Entering imperial dimensions (`9"`, `10'-6"`) or metric dimensions (`230mm`, `4.5m`) via `DimensionInputs.kt` helpers converts cleanly via `UnitConversions` into meters for `MemberInput` while retaining explicit formatted unit strings on `RawStage3Row` for `BaselineBoundsChecker` (tested in Tasks 2 & 4).
4. **GCS Sync Path Safety & Offline Failure Isolation:** `GcsSyncManager.kt` must reject malformed/traversal bucket names or prefixes (`..`, `gs://`, `\`), handle network/HTTP 401/403/404 errors without crashing the app, and support `HttpTransport` injection so sync workflows run 100% deterministically in offline JUnit tests (tested in Task 2).
5. **Offline Gradle Compilation + Compose/KSP/Room Integration:** `:app:testDebugUnitTest` AND `:app:assembleDebug` must both build cleanly under `--offline --rerun-tasks` without unresolved dependencies, KSP Room schema errors, or Compose compiler mismatches (verified in Tasks 1 & 4).

---

### Task 1: Gradle Compose/KSP/Room Configuration & Room v5 Schema (`build.gradle.kts`, `Entities.kt`, `ProjectDao.kt`, `CivilQuantDatabase.kt`)

**Files:**
- Modify: `e:\aiapp\android\build.gradle.kts`
- Modify: `e:\aiapp\android\app\build.gradle.kts`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\local\Entities.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\local\ProjectDao.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\local\CivilQuantDatabase.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\data\local\RoomSchemaTest.kt`

**Interfaces:**
- Configures Kotlin `2.0.21` Compose compiler plugin, KSP `2.0.21-1.0.28`, Room `2.6.1`, Compose BOM `2024.12.01`, Material 3, Navigation `2.8.5`, Coroutines `1.7.3`, Gson `2.10.1`.
- Produces Room v5 (`version = 5`, `exportSchema = false`) entities:
  - `ProjectEntity(projectId, jobId, name, sourceSnapshotSha256, requiresWebResignoff, mixConfigJson, projectMetaJson, updatedAtEpochMs)`
  - `MemberEntity(id, projectId, memberType, subtype, qty, concreteGrade, steelGrade, sortOrder, payloadJson)` (FK -> `ProjectEntity.projectId` ON DELETE CASCADE)
  - `SignOffStatusEntity(projectId, signedBy, snapshotSha256, requiresWebResignoff, baselinePassed, invalidatedReason, updatedAtEpochMs)`
  - `GcsSyncConfigEntity(id, bucketName, prefix, accessTokenPlaceholder, updatedAtEpochMs)` (note: tokens stay optional in-memory / session-supplied, zero secrets persisted in git)
  - `SyncHistoryEntity(id, projectId, direction, objectUri, status, message, syncedAtEpochMs)`
- Produces `ProjectDao` & `CivilQuantDatabase` (`MIGRATION_1_2` .. `MIGRATION_4_5` + `buildDatabase(context)` + `DatabaseAnnotations` check).

- [ ] **Step 1: Update Gradle build scripts and verify existing Phase 1 parity tests still pass under `--offline`**
  - Run: `.\gradlew.bat :app:testDebugUnitTest --offline --rerun-tasks` -> `14/14` pass (`BUILD SUCCESSFUL`).
- [ ] **Step 2: Write failing schema/DAO contract test in `RoomSchemaTest.kt`**
  - Verify `CivilQuantDatabase::class.java` `@Database(version = 5)` annotation, entity list matches all 5 tables, `MIGRATION_1_2`..`MIGRATION_4_5` start/end versions form contiguous `1 -> 5` chain, and `ProjectEntity` defaults `requiresWebResignoff = false`.
- [ ] **Step 3: Implement `Entities.kt`, `ProjectDao.kt`, and `CivilQuantDatabase.kt`**
- [ ] **Step 4: Run `.\gradlew.bat :app:testDebugUnitTest :app:compileDebugKotlin --offline`** (proves KSP Room annotation processor generates DAO + DB impls cleanly offline!).
- [ ] **Step 5: Commit** (`feat(phase6): configure Compose/KSP/Room v5 build and offline schema`).

---

### Task 2: `.cqoffline.json` Codec, `GcsSyncManager` & `ProjectRepository` (`CqOfflineBundle.kt`, `GcsSyncManager.kt`, `ProjectRepository.kt`)

**Files:**
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\repository\CqOfflineBundle.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\remote\GcsSyncManager.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\repository\ProjectRepository.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\data\repository\CqOfflineRepositoryAndSyncTest.kt`

**Interfaces:**
- Consumes: `BoqEngine`, `MixConfig`, `MemberInput`, `BoqResult`, `BaselineBoundsChecker`, `RawStage3Row`, `SignOffState`, `VerifiedCalculationResult` from `com.civilquant.offline.domain`; `Entities.kt`, `ProjectDao.kt` from `data.local`.
- Produces in `CqOfflineBundle.kt`:
  - `CqOfflineBundle`, `CqOfflineMixConfig`, `CqOfflineMember`, `CqOfflineBoqSummary`, `CqOfflineMaterialBreakdown`, `CqOfflineBarSummary`, `CqOfflineMemberSummary`, `CqOfflineBbsLine` (exact snake_case `@SerializedName` mapping matching Python `exporter.build_cqoffline_bundle`).
  - `CqOfflineBundleCodec.fromJson(json: String): CqOfflineBundle`, `CqOfflineBundleCodec.toJson(bundle: CqOfflineBundle): String`, `toMixConfig()`, `toMemberInputs()`, `toRawStage3Rows()`, `fromEngineOutputs(...)`.
- Produces in `GcsSyncManager.kt`:
  - `HttpTransport` interface (`request(method, url, headers, bodyBytes): HttpResponse`) & `UrlConnectionHttpTransport` (using `HttpsURLConnection` with `storage.googleapis.com` JSON API v1, rejecting non-HTTPS / invalid buckets / `..` prefixes).
  - `GcsSyncConfig`, `GcsSyncResult`, `validateBucketName(bucket)`, `sanitizePrefix(prefix)`, `objectPath(prefix, jobId, fileName)`, `pullBundle(config, jobId)`, `pushBundle(config, bundleJson)`.
- Produces in `ProjectRepository.kt`:
  - `ProjectStore` interface (`RoomProjectStore` backed by `ProjectDao` + `InMemoryProjectStore` for pure JVM unit tests)
  - `ProjectRepository`: `createOfflineProject(...)`, `importCqOfflineJson(json)`, `exportCqOfflineJson(projectId)`, `saveMember(projectId, member)` (Review Focus #2: forces `requiresWebResignoff = true`), `deleteMember(projectId, memberId)` (sets `requiresWebResignoff = true`), `updateMixConfig(projectId, mix)` (sets `requiresWebResignoff = true`), `pullFromGcs(config, jobId)`, `pushToGcs(config, projectId)` (forces `requires_web_resignoff` accurately), `calculateAndVerifyProject(projectId)`.

- [ ] **Step 1: Write failing tests in `CqOfflineRepositoryAndSyncTest.kt`**
  - Cover Review Focus #1 (deserializing & re-serializing all 6 member types matching `backend/app/exporter.py` JSON shape), Review Focus #2 (`requiresWebResignoff` starts `false` on signed import and latches `true` after any member/mix mutation), Review Focus #4 (bucket/prefix traversal rejection, 401/404/network error handling via fake `HttpTransport`, pull/push round-trip), and offline `BoqEngine` + `BaselineBoundsChecker` verification.
- [ ] **Step 2: Run test to verify failure** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 3: Implement `CqOfflineBundle.kt`, `GcsSyncManager.kt`, and `ProjectRepository.kt`**.
- [ ] **Step 4: Run test to verify pass** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 5: Commit** (`feat(phase6): implement .cqoffline.json 1:1 codec, ProjectRepository, and GcsSyncManager`).

---

### Task 3: Offline A4 `BoqPdfExporter` & `BoqViewModel` (`BoqPdfExporter.kt`, `BoqViewModel.kt`)

**Files:**
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\export\BoqPdfExporter.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\domain\BoqViewModel.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\domain\BoqViewModelAndPdfTest.kt`

**Interfaces:**
- Consumes: `BoqEngine`, `BaselineBoundsChecker`, `UnitConversions`, `ProjectRepository`, `GcsSyncManager`.
- Produces in `BoqPdfExporter.kt`:
  - `BoqPdfReportModel(projectName, jobId, requiresWebResignoff, baselinePassed, mixLabel, concreteGrade, steelGrade, materialRows, barSummaryRows, memberRows, warnings)`
  - `PdfCanvasBackend` interface + `AndroidPdfDocumentBackend` (draws `android.graphics.pdf.PdfDocument` multi-page A4 `595x842` procurement BOQ & BBS)
  - `BoqPdfExporter`: `buildReportModel(project, calcResult): BoqPdfReportModel`, `exportToFile(report, outputFile): File`.
- Produces in `BoqViewModel.kt`:
  - `BoqUiState(projects, activeProject, calculationResult, lastReportModel, gcsConfig, syncStatusMessage, errorMessage, isBusy)`
  - `BoqViewModel(repository, gcsSyncManager, pdfExporter)`: `loadProjects()`, `selectProject(projectId)`, `createProject(name)`, `importBundleJson(json)`, `saveMember(member)`, `deleteMember(memberId)`, `updateMixConfig(mix)`, `recalculate()`, `exportBundleJson(): String`, `exportPdf(outputFile): Result<File>`, `pullFromGcs(config, jobId)`, `pushToGcs(config)`, `clearMessages()`.

- [ ] **Step 1: Write failing tests in `BoqViewModelAndPdfTest.kt`**
  - Test loading projects, importing a `.cqoffline.json`, adding/editing each of the 6 structural member types, verifying `requiresWebResignoff` flips to `true`, verifying `BaselineBoundsChecker` invalidation (`stage5Unlocked == false`) blocks commercial PDF export when geometry/bounds fail, verifying valid BOQ produces `BoqPdfReportModel` with exact rounded quantities & invokes `PdfCanvasBackend`, and verifying GCS pull/push state transitions cleanly without network.
- [ ] **Step 2: Run tests to verify failure**.
- [ ] **Step 3: Implement `BoqPdfExporter.kt` and `BoqViewModel.kt`**.
- [ ] **Step 4: Run tests to verify pass** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 5: Commit** (`feat(phase6): implement offline BoqPdfExporter and BoqViewModel`).

---

### Task 4: Compose Theme, Unit Input Widgets, 4 Offline Screens & `MainActivity` (`Theme.kt`, `DimensionInputs.kt`, `ui/*Screens.kt`, `MainActivity.kt`, `AndroidManifest.xml`)

**Files:**
- Modify: `e:\aiapp\android\app\src\main\AndroidManifest.xml`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\Theme.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\DimensionInputs.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ProjectListScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\DashboardScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ReviewScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ResultsScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\MainActivity.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\ui\DimensionInputsHelperTest.kt`

**Interfaces:**
- `DimensionInputs.kt`: Unit-preserving dimension parser/formatter bridge (`UnitSystem.METRIC_MM`, `METRIC_CM`, `METRIC_M`, `IMPERIAL_FT_IN`) + Compose `@Composable DimensionInputField(...)` and `RebarQuickPresets` validating inputs live via `UnitConversions` (Review Focus #3).
- `ProjectListScreen.kt`: Project list cards with `requiresWebResignoff` badge, new offline project dialog, `.cqoffline.json` import (file/JSON), and optional GCS pull/settings dialog.
- `DashboardScreen.kt`: Mix config panel (`Nominal M20` / `Design` / `Custom`, wastage %, concrete & steel grades), member cards across all 6 `ElementType`s, add/edit bottom sheet/dialog using `DimensionInputs`.
- `ReviewScreen.kt`: `BaselineBoundsChecker` pass/violation list, baseline vs calculated volume table, auto-patch alerts, and web re-sign-off banner when `requiresWebResignoff == true`.
- `ResultsScreen.kt`: Concrete/cement/sand/20mm & 10mm aggregate cards, BBS & 12m bar/bundle summary table, A4 PDF export (with Stage 4C lock check), `.cqoffline.json` export & GCS push button.
- `MainActivity.kt`: Initializes `CivilQuantDatabase` + `ProjectRepository` + `GcsSyncManager` + `BoqPdfExporter` + `BoqViewModel`, wires 4-destination `NavHost` + Material 3 `Scaffold` cleanly.

- [ ] **Step 1: Write failing unit tests in `DimensionInputsHelperTest.kt`** covering imperial `ft-in` (`10'-6"`, `9"`) and metric (`230mm`, `15cm`, `4.5m`) UI helper conversions -> meters and validation messages (Review Focus #3).
- [ ] **Step 2: Run tests to verify failure**.
- [ ] **Step 3: Implement `AndroidManifest.xml`, `Theme.kt`, `DimensionInputs.kt`, `ProjectListScreen.kt`, `DashboardScreen.kt`, `ReviewScreen.kt`, `ResultsScreen.kt`, and `MainActivity.kt`**.
- [ ] **Step 4: Run full offline Android verification**:
  - `.\gradlew.bat :app:testDebugUnitTest :app:assembleDebug --offline --rerun-tasks`
  - Also run backend `python -m pytest backend/tests/test_boq_engine.py backend/tests/test_calc_verifier.py -v` to confirm Python-Kotlin golden fixture parity remains green.
- [ ] **Step 5: Commit** (`feat(phase6): implement Jetpack Compose UI screens, DimensionInputs, and MainActivity`).
