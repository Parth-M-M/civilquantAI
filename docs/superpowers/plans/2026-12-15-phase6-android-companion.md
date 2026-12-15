# CivilQuant Phase 6: Full-Feature Android App (Online Web Parity + 100% Offline Field Engine) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the unified Android Jetpack Compose app (`CivilQuant`) delivering **full parity with the Phase 5 web platform** (Auth, BYOK API Vault, GCS bucket config, multi-file `.pdf`/`.dxf`/image blueprint upload via `POST /api/jobs`, Stage 3 crop viewer + grid edits + SHA-256 sign-off, Stage 4 calculate & advisory, Stage 5 downloads/GCS sync) **paired seamlessly with the 100% offline Room v5 + `BoqEngine.kt` + `BaselineBoundsChecker.kt` + `BoqPdfExporter.kt` field engine**.

**Architecture:** `MainActivity` hosts Navigation-Compose across 5 cohesive Material 3 tabs/screens (`Projects & Upload`, `Dashboard & Stage 3 Review`, `Audit & Sign-Off`, `Results & Export`, `Account & Vault`) driven by `BoqViewModel` (`StateFlow`). In **Online Mode**, `CivilQuantApiClient` (using `HttpURLConnection` + injectable `HttpTransport` with cookie/JWT + CSRF double-submit + multipart streaming) talks to every Spec §8.2 `/api/auth/*`, `/api/settings/*`, and `/api/jobs/*` route on the FastAPI backend—including loading zoomed blueprint crop PNGs via `BitmapFactory` -> `ImageBitmap`—and can save any verified `.cqoffline.json` locally. In **Offline Mode**, `ProjectRepository` + Room v5 + `BoqEngine.kt` + `BaselineBoundsChecker.kt` + `BoqPdfExporter.kt` run completely without network and flip `requiresWebResignoff = true` on local edits. All Gradle dependencies match the verified local `--offline` Gradle cache.

**Tech Stack:** Kotlin `2.0.21`, AGP `8.7.3`, KSP `2.0.21-1.0.28`, Compose BOM `2024.12.01`, Material 3 `1.3.1`, Navigation Compose `2.8.5`, Room `2.6.1`, Coroutines `1.7.3`, Gson `2.10.1`, JUnit `4.13.2`, Android SDK `35` (always run Gradle with `--offline`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- **Phase 1 Parity & Non-Circularity:** `BoqEngine.kt`, `UnitConversions.kt`, `BaselineBoundsChecker.kt`, and `BoqEngineTest.kt` MUST remain behaviorally intact and `BaselineBoundsChecker.kt` MUST NOT import `UnitConversions.kt`, `CqOfflineBundle.kt`, or repository/network classes.
- **Offline Gradle Cache Discipline:** `android/build.gradle.kts` and `android/app/build.gradle.kts` may reference ONLY dependency coordinates already cached in `C:\Users\parth\.gradle\caches` (`AGP 8.7.3`, `Kotlin 2.0.21`, `KSP 2.0.21-1.0.28`, `Room 2.6.1`, `Compose BOM 2024.12.01`, `Navigation 2.8.5`, `Activity-Compose 1.9.3`, `Lifecycle 2.8.7`, `Core-KTX 1.15.0`, `Coroutines 1.7.3`, `Gson 2.10.1`). Zero external uncached image/HTTP libraries (use `HttpURLConnection` + injectable `HttpTransport` + `BitmapFactory`). Every Gradle command MUST pass `--offline`.
- **Full Web API Parity (`Spec §5.3.4 / §8.2`):** Android `CivilQuantApiClient` supports Auth (`signup`, `login`, `logout`, `me`, `deleteAccount`), BYOK Vault (`list`, `upsert`, `test`, `delete` across `gemini`, `openai`, `openrouter`, `groq`, `kimi`, `mistral`, `anthropic`, `ollama`), GCS Settings (`get`, `save`, `test`), and full Jobs lifecycle (`createJob` multipart `.pdf`/`.dxf`/raster upload with `.dwg` client+server rejection, `listJobs`, `getJobDetail`, `resumeJob`, `deleteJob`, `fetchCropPng`, `fetchRows`, `patchRow` / AI patch accept-revert, `addRow`, `splitRow`, `excludeRow`, `approveRow`, `bulkApprove`, `signOff`, `calculate`, `syncGcs`, `downloadArtifact`).
- **1:1 `.cqoffline.json` & Re-Sign-Off Policy (`Spec §5.3.3`):** Offline edits in Room v5 latch `requiresWebResignoff = true` (`requires_web_resignoff: true`), while remote Stage 5 exports/downloads obey server `409 Conflict` gating cleanly until Stage 3 sign-off passes.
- **Zero Hardcoded Secrets:** Server URL defaults cleanly (`http://10.0.2.2:8000` configurable in UI), and zero real API keys or service-account JSONs appear in Kotlin source or tests.

## Review Focus

1. **CSRF Cookie + Header & Multipart Upload Alignment (`CivilQuantApiClient` <-> `web_api.py`):** Every authenticated mutating HTTP request (`POST`, `PATCH`, `DELETE`) must automatically attach the `cq_access_token` cookie + `cq_csrf_token` cookie AND `X-CSRF-Token` header matching Phase 5 `web_api.py` expectations, and multipart uploads must preserve sanitized basenames, `auto_run`, and `sheet_roles` form fields cleanly while rejecting `.dwg` before/during upload (tested in Task 2).
2. **`.cqoffline.json` Cross-Language Field Parity (`Python -> Kotlin -> Python`):** All `MemberInput` snake_case fields (`chair_rate_per_m2`, `waist_thickness_m`, `boundary_tie_spacing_m`, `edge_depth_m`, `total_depth_m`, `stirrup_legs`, etc.) and `MixConfig` fields must round-trip via `Gson` without dropping fields or coercing `null` unexpectedly (tested in Task 2).
3. **`requiresWebResignoff = true` Latch Across Edits & Restarts:** Importing a signed bundle starts `requiresWebResignoff = false`, whereas any local Room edit latches `requiresWebResignoff = true` in persistence, UI state, and exported/pushed `.cqoffline.json` (tested in Tasks 1, 2 & 3).
4. **Remote Stage 3 + Stage 4C Error Handling (`401` / `403` / `409` / Network Offline):** Server HTTP `401` (revoked/expired JWT), `409` (Stage 4C invalidation / unverified Stage 5 export), `400` (`.dwg` / validation / SSRF), or offline socket errors must surface clean actionable UI states in `BoqViewModel` without crashing or wiping unsaved local projects (tested in Tasks 2 & 3).
5. **Unit-Safe Dimension Entry & `--offline` APK Compilation:** `DimensionInputs.kt` converts imperial (`9"`, `10'-6"`) and metric (`230mm`, `4.5m`) via `UnitConversions` safely, and both `.\gradlew.bat :app:testDebugUnitTest :app:assembleDebug --offline --rerun-tasks` succeed cleanly (verified in Tasks 1 & 4).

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
- Produces Room v5 (`version = 5`, `exportSchema = false`) entities: `ProjectEntity`, `MemberEntity`, `SignOffStatusEntity`, `GcsSyncConfigEntity`, `SyncHistoryEntity`, plus `ProjectDao` and `CivilQuantDatabase` (`MIGRATION_1_2` .. `MIGRATION_4_5`).

- [ ] **Step 1: Update Gradle build scripts and verify existing Phase 1 parity tests (`14/14`) pass under `--offline`**
- [ ] **Step 2: Write failing schema/migration unit tests in `RoomSchemaTest.kt`**
- [ ] **Step 3: Implement `Entities.kt`, `ProjectDao.kt`, and `CivilQuantDatabase.kt`**
- [ ] **Step 4: Run `.\gradlew.bat :app:testDebugUnitTest :app:compileDebugKotlin --offline`**
- [ ] **Step 5: Commit** (`feat(phase6): configure Compose/KSP/Room v5 build and offline schema`)

---

### Task 2: `.cqoffline.json` Codec, `GcsSyncManager`, `CivilQuantApiClient` & `ProjectRepository`

**Files:**
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\repository\CqOfflineBundle.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\remote\GcsSyncManager.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\remote\CivilQuantApiClient.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\data\repository\ProjectRepository.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\data\repository\CqOfflineRepositoryAndSyncTest.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\data\remote\CivilQuantApiClientTest.kt`

**Interfaces:**
- Consumes: `BoqEngine`, `MixConfig`, `MemberInput`, `BoqResult`, `BaselineBoundsChecker`, `RawStage3Row`, `SignOffState`, `VerifiedCalculationResult` from `domain`; `Entities.kt`, `ProjectDao.kt` from `data.local`.
- Produces in `GcsSyncManager.kt`: shared `HttpTransport`, `HttpResponse`, `UrlConnectionHttpTransport`, `GcsSyncConfig`, `GcsSyncResult`, `validateBucketName`, `sanitizePrefix`, `pullBundle`, `pushBundle`.
- Produces in `CivilQuantApiClient.kt` (full Spec §8.2 REST parity over injectable `HttpTransport` + Gson):
  - Session state: `ApiSession(serverUrl, accessCookie, csrfToken, userEmail, tokenUsage)` & `ApiException(statusCode, detail, code)`
  - Auth: `signup`, `login`, `logout`, `getMe`, `deleteAccount`
  - Settings: `listApiKeys`, `saveApiKey`, `testApiKey`, `deleteApiKey`, `getGcsConfig`, `saveGcsConfig`, `testGcsConfig`
  - Jobs & Uploads: `listJobs`, `uploadBlueprintJob(files: List<UploadFilePart>, autoRun, sheetRoles)` (multipart/form-data builder rejecting `.dwg` client-side + propagating server `400`/`413`), `getJobDetail`, `resumeJob`, `deleteJob`
  - Stage 3–5 Remote Actions: `fetchCropPngBytes(jobId, rowId)`, `fetchRows(jobId)`, `patchRow(jobId, rowId, updates, aiPatchAction, fieldName)`, `addRow`, `splitRow`, `excludeRow`, `approveRow`, `bulkApprove`, `signOffJob(jobId, acknowledgedWarnings)`, `calculateJob(jobId, mixConfig)`, `syncJobGcs(jobId, action)`, `downloadExport(jobId, artifact)`
- Produces in `CqOfflineBundle.kt` & `ProjectRepository.kt`: exact snake_case Gson codec, Room/in-memory `ProjectStore`, `requiresWebResignoff` latch on local mutations, offline BOQ + bounds calculations, and downloading server `.cqoffline.json` directly into offline Room storage.

- [ ] **Step 1: Write failing tests in `CqOfflineRepositoryAndSyncTest.kt` and `CivilQuantApiClientTest.kt`**
  - Verify Review Focus #1 (cookie + `X-CSRF-Token` headers, multipart boundary format for PDF/DXF uploads, `.dwg` rejection, `409` handling), Review Focus #2 (6-type `.cqoffline.json` parity), Review Focus #3 (`requiresWebResignoff` latch), Review Focus #4 (GCS path traversal & offline HTTP failure handling).
- [ ] **Step 2: Run tests to verify failure** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 3: Implement `CqOfflineBundle.kt`, `GcsSyncManager.kt`, `CivilQuantApiClient.kt`, and `ProjectRepository.kt`**.
- [ ] **Step 4: Run tests to verify pass** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 5: Commit** (`feat(phase6): implement full backend API client, .cqoffline.json codec, GCS sync, and repository`).

---

### Task 3: Offline A4 `BoqPdfExporter` & Unified Online/Offline `BoqViewModel` (`BoqPdfExporter.kt`, `BoqViewModel.kt`)

**Files:**
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\export\BoqPdfExporter.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\domain\BoqViewModel.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\domain\BoqViewModelAndPdfTest.kt`

**Interfaces:**
- Consumes: `BoqEngine`, `BaselineBoundsChecker`, `UnitConversions`, `ProjectRepository`, `GcsSyncManager`, `CivilQuantApiClient`.
- Produces in `BoqPdfExporter.kt`: `BoqPdfReportModel`, `PdfCanvasBackend`, `AndroidPdfDocumentBackend`, `BoqPdfExporter`.
- Produces in `BoqViewModel.kt`:
  - `AppMode` (`OFFLINE`, `ONLINE`), `BoqUiState` holding BOTH offline state (`projects`, `activeProject`, `calculationResult`, `lastReportModel`) AND online server state (`serverUrl`, `authUserEmail`, `apiKeys`, `remoteGcsConfig`, `tokenUsage`, `remoteJobs`, `activeRemoteJob`, `remoteRows`, `selectedRowId`, `selectedCropPngBytes`, `remoteCalcResult`, `privacyAccepted`, `isBusy`, `statusMessage`, `errorMessage`).
  - Unified actions covering: server Auth, BYOK Vault/GCS config, Privacy Notice consent, multi-file blueprint Upload (`POST /api/jobs`) + Job Resume, Stage 3 crop loading + row edit / Accept AI / Revert AI / Add / Split / Exclude / Approve / Bulk Approve / SHA-256 Sign-Off, Stage 4 Calculate + Stage 5 artifact download + **"Save to Offline Mode"**, plus all offline member CRUD, local `.cqoffline.json` import/export, GCS pull/push, and offline A4 PDF export!

- [ ] **Step 1: Write failing tests in `BoqViewModelAndPdfTest.kt`**
  - Verify offline workflows (6-type member CRUD, `requiresWebResignoff` latch, Stage 4C gate blocking PDF on violations, `BoqPdfReportModel` values) AND online workflows (login, vault save/test, blueprint multipart upload, Stage 3 crop PNG fetch + edit + sign-off, Stage 4 calculate + `409` invalidation banner, downloading `.cqoffline.json` into offline Room mode).
- [ ] **Step 2: Run tests to verify failure**.
- [ ] **Step 3: Implement `BoqPdfExporter.kt` and `BoqViewModel.kt`**.
- [ ] **Step 4: Run tests to verify pass** (`.\gradlew.bat :app:testDebugUnitTest --offline`).
- [ ] **Step 5: Commit** (`feat(phase6): implement BoqPdfExporter and unified online/offline BoqViewModel`).

---

### Task 4: Full Jetpack Compose UI (`Theme.kt`, `DimensionInputs.kt`, 5 Screens, `MainActivity.kt`, `AndroidManifest.xml`)

**Files:**
- Modify: `e:\aiapp\android\app\src\main\AndroidManifest.xml` (add `INTERNET` + `usesCleartextTraffic="true"` for local FastAPI dev URLs)
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\Theme.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\DimensionInputs.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ProjectListScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\SettingsScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\DashboardScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ReviewScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\ui\ResultsScreen.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\MainActivity.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\ui\DimensionInputsHelperTest.kt`

**Interfaces:**
- `DimensionInputs.kt`: unit-preserving parsers/formatters + `@Composable DimensionInputField` (`mm`/`cm`/`m`/`ft-in`) + rebar presets (Review Focus #5).
- `ProjectListScreen.kt`: Mode toggle (`Online Server` vs `Offline Projects`), multi-file blueprint picker (`OpenMultipleDocuments` supporting `.pdf`/`.dxf`/images with DPDP Privacy Notice + sheet roles -> `POST /api/jobs`), server jobs list (resume/delete/open), offline Room v5 projects, `.cqoffline.json` import, and GCS pull.
- `DashboardScreen.kt`: Dual-mode workspace — in **Online Mode**, interactive **Stage 3 Mobile Inspector**: horizontal crop image card (`BitmapFactory` -> `ImageBitmap` with `25%–400%` zoom slider), editable extracted row grid, 1-click Accept AI / Revert pills, Add/Split/Exclude/Approve/Bulk Approve; in **Offline Mode**, MixConfig card + 6-type structural Member CRUD (`DimensionInputs`).
- `ReviewScreen.kt`: Stage 3 SHA-256 Sign-Off gate (warning checklist + `Sign Off` action) in Online Mode, plus Stage 4C `BaselineBoundsChecker` pass/lock audit + `requiresWebResignoff` banner in Offline Mode.
- `ResultsScreen.kt`: Online Stage 4 Calculate (`MixConfig`) + Stage 4D Advisory memo + Stage 5 artifact export (`boq_pdf`, `boq_csv`, `bbs_csv`, `takeoff_csv`, `cqoffline_json`, GCS push, & **"Save to Offline Mode"** button), plus Offline BOQ/BBS procurement cards, 12m bundle table, and offline A4 PDF / `.cqoffline.json` export.
- `SettingsScreen.kt`: Server URL configuration, Signup / Login / Logout / Token Usage badge / DPDP Delete Account, BYOK API Vault manager (`gemini`, `openai`, `openrouter`, `groq`, `kimi`, `mistral`, `anthropic`, `ollama`) with masked keys & Ping Test, and GCS Bucket Config + Test.
- `MainActivity.kt`: 5-destination Material 3 Navigation Bar (`Projects`, `Inspect`, `Audit`, `BOQ`, `Vault`) + light/dark **Outdoor Daylight vs Dark Slate** theme toggle!

- [ ] **Step 1: Write failing unit tests in `DimensionInputsHelperTest.kt`**.
- [ ] **Step 2: Run tests to verify failure**.
- [ ] **Step 3: Implement `AndroidManifest.xml`, `Theme.kt`, `DimensionInputs.kt`, `ProjectListScreen.kt`, `SettingsScreen.kt`, `DashboardScreen.kt`, `ReviewScreen.kt`, `ResultsScreen.kt`, and `MainActivity.kt`**.
- [ ] **Step 4: Run full offline verification**:
  - `.\gradlew.bat :app:testDebugUnitTest :app:assembleDebug --offline --rerun-tasks`
  - `python -m pytest backend/tests/test_boq_engine.py backend/tests/test_calc_verifier.py backend/tests/test_web_api_e2e.py -v`
- [ ] **Step 5: Commit** (`feat(phase6): implement full online/offline Jetpack Compose UI and MainActivity`).
