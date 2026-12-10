# CivilQuant — Unified Blueprint-to-BOQ Platform Design Specification

**Date:** 2026-12-10  
**Workspace:** `e:\aiapp`  
**App Name:** `civilquant`  
**Source Blueprint:** `civilquant_ai_master_blueprint (1).md`  
**Approach Selected:** Option 1 — Monorepo with Shared Golden Parity Fixtures from Phase 1  
**User Decisions Confirmed:** Start from scratch for both Python and Kotlin engines; **calculate everything** (include Slabs, Beams, Columns **plus** Footings, Staircases, and Shear Walls rather than skipping them).

---

## 1. Intent & Why

CivilQuant converts multi-sheet structural drawings (`.pdf`, `.dxf`, and raster scans) into verified quantities, Bar Bending Schedules (BBS), and commercial A4 procurement BOQs under Indian Standards (**IS 456:2000**, **IS 2502:1963**, **IS 13920:2016**, **IS 1200 Part II**), paired with an offline Android companion app (`CivilQuant Offline`).

It solves five core structural-takeoff failure modes across **Stages 0–5**:
1. **Manual data-entry bottleneck** on multi-sheet drawings.
2. **LLM arithmetic hallucinations** (AI extracts perception data; deterministic code computes all geometry, steel, and concrete math).
3. **Silent extraction errors** via cross-file AI auditing and a mandatory, cryptographically signed human verification gate (Stage 3).
4. **Cloud AI outages** via a provider-agnostic BYOK Failsafe Gateway with checkpointing and local vector/OCR fallbacks.
5. **Unit/parsing bugs** via an independent, non-circular baseline bounds checker (`calc_verifier.py` / `BaselineBoundsChecker.kt`) that re-parses Stage 3 raw strings and invalidates prior sign-off if any discrepancy or auto-patch occurs.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Deterministic Engineering Core (Phase 1):** Exact 1:1 Python (`boq_engine.py`, `calc_verifier.py`) and Kotlin (`BoqEngine.kt`, `BaselineBoundsChecker.kt`) math and `ROUND_HALF_UP` parity verified against a shared golden fixture suite (`fixtures/boq_parity_cases.json`), covering Slabs, Beams, Columns, Footings, Staircases, and Shear Walls.
- **Multi-File Blueprint Ingestion & Extraction (Phases 2–3):** Mixed `.pdf`, `.dxf`, and raster upload packets (`POST /api/jobs`), smart vector-vs-scan routing, SHX discovery, cropped schedule VLM extraction, 20%-overlap plan tiling with exact deduplication, offline vector/OCR fallbacks, and cross-file Stage 2 normalization + Verifier AI audit.
- **Human-in-the-Loop Gate (Phase 4):** Split-pane crop viewer + editable grid (`Stage 3`) with `manual_edit_audit` trail and `SHA-256` cryptographic sign-off (`ManualSignOffRecord`).
- **Multi-Tenant Security, BYOK Vault, Gateway & GCS Sync (Phase 5):** Argon2id auth, `HttpOnly; SameSite=Lax` JWT + `jti` revocation, CSRF double-submit, login rate-limiting, envelope-encrypted (`AES-256-GCM`) per-user API keys, bucket-scoped GCS sync, DPDP 30-day TTL + hard delete, and the 6-stage web dashboard (`web_api.py` + `ui/index.html`).
- **Offline Site Companion (Phase 6):** Native Kotlin / Jetpack Compose / Room v5 Android app importing/exporting `.cqoffline.json` via GCS or local file and running `BoqEngine.kt` + `BaselineBoundsChecker.kt` + `BoqPdfExporter.kt` 100% offline.

### Non-Goals
- Direct native `.dwg` parsing (rejected at upload with a clear prompt instructing export to `.dxf`).
- Structural finite-element analysis (FEA) or member design/sizing.
- Server-funded LLM inference (all cloud AI calls execute via the authenticated user's BYOK vault slots).

### Anti-Goals
- Allowing any LLM to calculate concrete volumes, cut lengths, steel weights, or BOQ totals.
- Coupling `calc_verifier.py` / `BaselineBoundsChecker.kt` to `rebar_parser.py` or `units.py`.
- Allowing Stage 5 exports or GCS sync after an automatic deterministic patch without invalidating `signoff_records.is_valid` and requiring explicit human re-sign-off.
- Python–Kotlin rounding divergence between backend BOQs and Android offline BOQs.

---

## 3. Environment & Technical Constraints

Observed on the Windows workstation (`e:\aiapp`):
- **Python:** `3.15.2` (64-bit) — single installed Python runtime (`py -0`). Phase 2–5 native dependencies (`pymupdf`/`pypdfium2`, `opencv-python`, `argon2-cffi`, `cryptography`) will be verified against Python 3.15 wheel availability; pure-Python or alternative wheel-backed packages will be selected if any C extension lacks a 3.15 wheel without a C++ compiler.
- **JVM / Android:** OpenJDK `17.0.21.1` and Android SDK (`C:\Users\parth\AppData\Local\Android\Sdk`) are present; global `gradle` is not on `PATH`, so `android/` will include a Gradle wrapper (`gradlew.bat`).
- **OCR Binary:** `tesseract` is not currently on `PATH`. Offline raster OCR fallback supports `pytesseract` when installed plus graceful fallback diagnostics/pure-wheel OCR support so tests and offline runs behave predictably.

---

## 4. Approaches Considered

| Option | Description | Tradeoffs | Decision |
| :--- | :--- | :--- | :--- |
| **Option 1: Monorepo with Shared Golden Parity Fixtures from Phase 1** | Keep `backend/` and `android/` side-by-side in `e:\aiapp` with root `fixtures/boq_parity_cases.json`. Build `boq_engine.py` + `calc_verifier.py` alongside `BoqEngine.kt` + `BaselineBoundsChecker.kt` in Phase 1 and verify all parity cases on both runtimes immediately. | Slightly higher Phase 1 setup (Gradle wrapper + JUnit 4 harness), but guarantees zero math/rounding drift from day 1. | **Chosen** |
| **Option 2: Python Core First, Kotlin Mirror Deferred to Phase 6** | Build only Python backend in Phases 1–5 and port Kotlin at the end. | Faster path to web UI, but risks subtle drift caught only at Phase 6. | Rejected |
| **Option 3: Single Native Core (Rust/WASM/Chaquopy)** | Write math once and bind via FFI/JNI/embedded Python. | Violates the blueprint's pure-Python + native-Kotlin `BigDecimal` design and adds NDK build overhead. | Rejected |

---

## 5. System Architecture & Engineering Specification

### 5.1 Repository Layout (`e:\aiapp`)
```text
e:\aiapp\
├── fixtures\
│   └── boq_parity_cases.json      # Shared golden parity test vectors (Python + Kotlin)
├── docs\superpowers\specs\
├── backend\
│   ├── config\models.yaml         # Configurable provider model chains
│   ├── prompts\                   # Stage 1, 2, 4 prompt templates
│   ├── app\
│   │   ├── __init__.py
│   │   ├── db.py                  # 10-table SQLAlchemy schema (SQLite dev / PostgreSQL prod)
│   │   ├── models.py              # Pydantic v2 schemas: InternalRowState, CSV_COLUMNS, BaselineVerificationReport
│   │   ├── auth.py                # Argon2id, JWT+jti blocklist, CSRF, rate-limit, Google OAuth
│   │   ├── user_vault.py          # Envelope AES-256-GCM BYOK key store & token ledger
│   │   ├── cloud_sync.py          # Per-user bucket-scoped GCS connector & sync
│   │   ├── llm_gateway.py         # AIFailsafeGateway, circuit breaker, checkpointing
│   │   ├── ingest.py              # Multipart PDF, DXF, Raster (CLAHE + Hough deskew)
│   │   ├── classifier.py          # OpenCV RETR_TREE tables, anchors, PLAN bbox
│   │   ├── units.py               # Unit-preserving parsers/formatters
│   │   ├── extractor_vlm.py       # Stage 1: Gateway VLM + offline vector/OCR fallback
│   │   ├── normalizer.py          # Stage 2A: Mark expansion, unit voting, cross-file link
│   │   ├── validator.py           # Stage 2A: Threshold checks & StatusFlag assignment
│   │   ├── verifier_ai.py         # Stage 2B: Zoomed re-read & IS sanity audit
│   │   ├── manual_review.py       # Stage 3: Edit audit, row CRUD, SHA-256 sign-off gate
│   │   ├── rebar_parser.py        # Stage 4A: Deterministic regex + optional Calculator AI mapper
│   │   ├── boq_engine.py          # Stage 4B: Deterministic IS-456/2502/13920/1200 engine
│   │   ├── calc_verifier.py       # Stage 4C: Non-circular bounds verifier + max-2 recalc loop
│   │   ├── calculator_ai.py       # Stage 4D: Optional advisory memo & sensitivity report
│   │   ├── exporter.py            # 20-col CSV, BBS CSV, BOQ CSV, A4 PDF, PNG overlays, .cqoffline.json
│   │   ├── pipeline.py            # Multi-file pause/resume orchestrator
│   │   ├── web_api.py             # FastAPI + Uvicorn REST API
│   │   └── ui\index.html          # Auth + Vault/GCS + 6-stage split-pane web dashboard
│   ├── tests\                     # pytest suite across all phases
│   ├── run_pipeline.py            # CLI (--pause-for-review, --resume-from-csv --user)
│   └── requirements.txt
└── android\                       # CivilQuant Offline (Kotlin / Jetpack Compose / Room v5)
    ├── build.gradle.kts / settings.gradle.kts / gradle\wrapper\...
    └── app\src\
        ├── main\java\com\civilquant\offline\
        │   ├── MainActivity.kt
        │   ├── data\local\        # CivilQuantDatabase.kt (v5), Entities.kt, ProjectDao.kt
        │   ├── data\remote\       # GcsSyncManager.kt (.cqoffline.json push/pull)
        │   ├── data\repository\   # ProjectRepository.kt
        │   ├── domain\            # UnitConversions.kt, BoqEngine.kt, BaselineBoundsChecker.kt, BoqViewModel.kt
        │   ├── export\            # BoqPdfExporter.kt
        │   └── ui\                # Theme.kt, DimensionInputs.kt, ProjectList/Dashboard/Review/Results
        └── test\java\com\civilquant\offline\domain\
            └── BoqEngineTest.kt   # JUnit 4 parity + BaselineBoundsChecker tests
```

---

### 5.2 Phase 1 — Deterministic `BoqEngine` & Non-Circular `calc_verifier` (From-Scratch Specification)

#### 5.2.1 Precision, Constants & Rounding Parity
- Internal math runs in IEEE-754 `float64` (Python `float`) / `Double` (Kotlin).
- Display and export rounding uses `Decimal(str(val)).quantize(..., rounding=ROUND_HALF_UP)` (Python) and `BigDecimal.valueOf(val).setScale(..., RoundingMode.HALF_UP)` (Kotlin):
  - Volumes (`m³`, `cu.ft`, `brass`): **4 decimal places** (`0.0001`).
  - Weights / Lengths / Steel (`kg`, `MT`, `m`, `bags`): **2 decimal places** (`0.01`).
- Governing constants:
  - `STANDARD_BAR_LENGTH_M = 12.0`
  - `CEMENT_BAG_WEIGHT_KG = 50.0`, `CEMENT_BAG_VOL_M3 = 0.035`
  - `DRY_VOLUME_FACTOR = 1.54`
  - `M3_TO_CUFT = 35.3147`, `CUFT_PER_BRASS = 100.0`
  - `SAND_DENSITY_KG_M3 = 1600.0`, `STONE_DENSITY_KG_M3 = 1500.0`
  - `BINDING_WIRE_KG_PER_MT = 11.0`, `UNIT_WEIGHT_FACTOR = 162.2` ($w(D) = D^2 / 162.2\text{ kg/m}$)
- Standard Indian bar diameters (`mm`): `[6, 8, 10, 12, 16, 20, 25, 32]`. Any non-standard diameter snaps to the nearest standard diameter (half-way rounding up); `NaN`, `<= 0`, or infinite inputs clamp safely (returning `0` quantities and warning flags, never crashing or dividing by zero).
- Commercial bundle counts (`pieces per 12 m bundle` for commercial order rollup): `{6: 16, 8: 10, 10: 7, 12: 5, 16: 3, 20: 2, 25: 1, 32: 1}` (`ceil(bar_count_12m / pieces_per_bundle)`).

#### 5.2.2 IS 456:2000 Grade-Dependent $L_d$, Covers & Mix Rules
- **Minimum RCC Grade:** `M20`. Grade `M15` is flagged/rejected for RCC structural members (`PCC_ONLY_M15_IN_RCC`).
- **$L_d$ Table (IS 456 Cl. 26.2.1):**
  - `("M20", "Fe415"): 47`, `("M25", "Fe415"): 40`, `("M20", "Fe500"): 57`, `("M25", "Fe500"): 49`, `("M25", "Fe550"): 54`, `("M30", "Fe500"): 45`; fallback `47` only when concrete/steel grades are unspecified.
  - Over-12m bar lap allowance: when single continuous cut length $> 12.0\text{ m}$, lap count `floor((cut_len - 0.001) / 12.0)` adds `L_d` per lap to total running length (`standard_bars_12m = ceil(total_len_with_laps / 12.0)`).
- **Nominal Covers (Mild exposure default):**
  - Slab: `20 mm`
  - Beam: `20 mm` code default (`25 mm` configurable site default)
  - Column: `max(40 mm, main_bar_dia_mm)`
  - Footing: `50 mm` (earth-contact cover per IS 456 Cl. 26.4.2.2)
  - Staircase waist slab: `20 mm`
  - Shear Wall: `25 mm` (or `max(40 mm, boundary_dia)` in earth/severe conditions)
- **Concrete Mix Modes (with configurable `wastage_percent`, default `0.0%`):**
  - `gross_wet_m3 = net_wet_m3 * (1.0 + wastage_percent / 100.0)`
  - `dry_vol_m3 = gross_wet_m3 * 1.54`
  - **Nominal M20 (`1 : 1.5 : 3`):** Sum of parts `5.5`; `cement_m3 = dry_vol_m3 / 5.5` (`cement_bags = cement_m3 / 0.035`, `cement_kg = cement_bags * 50.0`), `sand_m3 = 1.5 * cement_m3`, `agg_total_m3 = 3.0 * cement_m3`.
  - **Design Mix (`M20–M50`, `cement_kg_per_m3`):** `cement_kg = gross_wet_m3 * cement_kg_per_m3`, `cement_bags = cement_kg / 50.0`, `cement_m3 = cement_bags * 0.035`. Remaining dry volume `rem_m3 = max(0.0, dry_vol_m3 - cement_m3)` splits into Fine:Coarse aggregate using configurable `fine_agg_fraction` (default `0.35`, i.e., `35:65` FA:CA).
  - **Custom Mix (`bags_per_m3`):** `cement_bags = gross_wet_m3 * bags_per_m3`, `cement_kg = cement_bags * 50.0`, `cement_m3 = cement_bags * 0.035`, remaining `dry_vol_m3 - cement_m3` split by configurable `fine_agg_ratio : coarse_agg_ratio` (default `1.5 : 3.0` = `33.33% : 66.67%`).
  - **Coarse Aggregate 20mm / 10mm Split (All Mixes):** Configurable `agg_20mm_ratio` defaulting to `0.36` (`36%` 20mm, `64%` 10mm) so `agg20_m3 + agg10_m3 == agg_total_m3` always holds. Mass & brass helpers: `sand_kg = sand_m3 * 1600`, `agg_kg = agg_total_m3 * 1500`, `cuft = vol_m3 * 35.3147`, `brass = cuft / 100.0`.

#### 5.2.3 Member Formulas ("Calculate Everything")
1. **Slabs (`One-Way`, `Two-Way`, `Cantilever`, `Sunk Slab`):**
   - `net_wet_m3 = Lx * Ly * t_m * qty + V_sunk_drop` (where `Sunk Slab` adds perimeter drop walls `2 * (Lx + Ly) * drop_depth * wall_thick * qty` plus `12 mm` spacer chairs at `1 chair / m²`).
   - Effective bar counts: `floor(span / spacing) + 1` (clamped if `spacing <= 0` -> `0`).
   - `Cantilever`: main tension steel runs along cantilever span (`spanX > spanY` uses `Lx` main with `L_d` anchorage into support) + distribution steel perpendicular.
   - `One-Way` / `Two-Way`: crank allowance `0.42 * h_crank` (`h_crank = max(0.0, t_m - 2*cover_m - bar_dia_m)`), bend deductions (`2*d` per 90° bend, `3*d` per 135° bend), and optional top extra `L/4` bars.
2. **Beams (IS 1200 Part II):**
   - `net_depth_m = max(0.0, D_m - t_slab_m)`; `net_wet_m3 = w_m * net_depth_m * L_m * qty` (zero net rib depth when `D_m <= t_slab_m` yields `0.0` concrete safely while still computing rebar).
   - Longitudinal top/bottom + extra bars: `cut_len = L_m + 2 * L_d - bend_deductions`.
   - `2L` / `4L` stirrups: effective stirrup perimeter `2 * (b_eff + d_eff) + 20 * d_st` (for `4L`, adds inner link legs `2 * d_eff + 20 * d_st`), count `floor(L_m / spacing) + 1` (or confined end zones + mid-span zones when two spacings given).
3. **Columns (IS 13920:2016):**
   - Clear height `H_m`: `net_wet_m3 = b_m * D_m * H_m * qty`.
   - Longitudinal primary bars + optional secondary bars (`secondary_bar_count == 0` skipped cleanly): `cut_len = H_m + L_d + lap`.
   - Confinement zones: `lo = max(b_m, D_m, H_m / 6.0, 0.45)`.
     - If `H_m <= 2 * lo` (short column): `H_conf = H_m`, `H_unconf = 0.0` (confined-only ties, `floor(H_m / s_conf) + 1`).
     - Else: `H_conf = 2 * lo`, `H_unconf = H_m - 2 * lo`; confined ties `2 * (floor(lo / s_conf) + 1)` and unconfined mid-height ties `max(0, ceil(H_unconf / s_unconf) - 1)` so boundary ties at `lo` are never double-counted.
4. **Footings (Isolated Pad / Trapezoidal Sloped / Combined + Pedestal):**
   - Pad volume: rectangular `L * B * D_edge * qty`; sloped trapezoidal add-on `(D_total - D_edge) / 3 * (A_top + A_bot + sqrt(A_top * A_bot)) * qty` where `A_top = col_b * col_D` (or pedestal area) and `A_bot = L * B`.
   - Bottom orthogonal mesh (`bar_x` along `L`, `bar_y` along `B`) with `50 mm` cover and 90° vertical end hooks (`D_edge - 2*cover`) minus `2d` per 90° bend; optional top mesh & pedestal starter bars (`L_d` + footing depth hook).
5. **Staircases (Waist Slab + Steps + Landings):**
   - Going slope length `S = sqrt(run^2 + rise^2)`, waist volume `S * width * t_waist * qty`, steps volume `0.5 * tread * riser * width * n_steps * qty`, landing volume `landing_len * width * t_waist * n_landings * qty`.
   - Inclined main longitudinal bars (`S + 2 * L_d`), distribution bars along width, and landing mesh.
6. **Shear Walls (IS 13920):**
   - Concrete volume `L_m * H_m * t_m * qty`.
   - Two-curtain vertical & horizontal reinforcement grids (`2 * (floor(L_m / s_v) + 1)` vertical bars; `2 * (floor(H_m / s_h) + 1)` horizontal bars) + boundary-element confinement links when boundary zone length `L_be > 0`.

#### 5.2.4 Non-Circular Baseline Bounds Verifier (`calc_verifier.py` & `BaselineBoundsChecker.kt`)
- **Zero shared parser imports** with `rebar_parser.py` or `units.py`. Uses its own lightweight string tokenizer on Stage 3 raw fields (`width`, `depth_or_thick`, `span_or_length`, `breadth`, `plan_count`, rebar strings).
- Checks every member's calculated volume (`±max(0.001, 0.005 * V_base)`), IS-456 steel ratio/intensity bounds, cut lengths, tie/stirrup counts, and project-wide conservation (`grossWetM3`, `dryVolM3`, `agg20 + agg10`, `abs(sum(BBS) - totalNetSteelKg) <= max(0.1, 0.002 * totalNetSteelKg)`), including Footings (`>= 0.12%` gross area per direction, intensity `[25, 160] kg/m³`), Staircases (intensity `[35, 190] kg/m³`), and Shear Walls (vertical/horizontal ratio `>= 0.25%` per IS 13920, intensity `[55, 320] kg/m³`).
- **Deterministic Auto-Patch & Invalidation:** Only whitelisted fixes (`mm_in_stirrup_swap`, `ft_in_unit_mismatch`, `qty_double_count`) trigger an automatic `4A -> 4B -> 4C` recalculation (max `2` passes). Any applied patch or unresolvable error sets `signoff_records.is_valid = False`, blocks Stage 5, and forces Stage 3 re-sign-off.

---

### 5.3 Normative Contracts Across Phases 2–6 (Pinned from Blueprint)

1. **10-Table Relational Schema (`db.py` — SQLite Dev / PostgreSQL Prod):**
   - `users` (`id`, `email`, `password_hash`, `email_verified`, `google_sub`, `created_at`)
   - `revoked_tokens` (`jti`, `user_id`, `expires_at`)
   - `api_vault_slots` (`id`, `user_id`, `priority`, `provider`, `model_chain_json`, `base_url`, `enc_dek`, `enc_api_key`, `nonce`, `is_active`)
   - `gcs_configs` (`user_id`, `bucket_name`, `prefix`, `auth_mode`, `enc_sa_json`, `enc_oauth_refresh`, `verified_at`)
   - `jobs` (`id`, `user_id`, `status`, `active_stage`, `verifier_status`, `baseline_status`, `created_at`, `expires_at`)
   - `job_files` (`id`, `job_id`, `source_file`, `mime_type`, `sha256`, `page_count`, `sheet_role`)
   - `extracted_rows` (`row_id`, `job_id`, `page_number`, `bbox_px_json`, `source_unit`, `status_flag`, `verifier_status`, `manual_review_status`, `row_data_json`)
   - `manual_edit_audit` (`id`, `job_id`, `row_id`, `field_name`, `old_val`, `new_val`, `edited_by`, `edited_at`)
   - `signoff_records` (`id`, `job_id`, `signed_by`, `snapshot_sha256`, `acknowledged_warnings_json`, `is_valid`, `invalidated_reason`, `signed_at`)
   - `token_usage_ledger` (`id`, `user_id`, `job_id`, `stage`, `slot_id`, `provider`, `model`, `input_tokens`, `output_tokens`, `recorded_at`)
   - *(Plus `login_attempts` table for DB-backed 5-failure / 15-min lockout tracking without external Redis.)*

2. **20-Column Verified Export Schema (`CSV_COLUMNS`):**
   `row_id`, `source_file`, `page_number`, `sheet_role`, `element_type`, `mark`, `zone_or_level`, `width`, `depth_or_thick`, `span_or_length`, `breadth`, `plan_count`, `concrete_grade`, `steel_grade`, `main_rebar_spec`, `dist_or_sec_rebar_spec`, `stirrup_or_tie_spec`, `source_unit`, `status_flag`, `manual_review_status`.

3. **`.cqoffline.json` Bundle Contract & Sync Policy:**
   Includes `schema_version`, `job_id`, `source_snapshot_sha256`, `requires_web_resignoff`, `project_meta`, `mix_config`, `members[]` (typed numeric dimensions + reinforcement specs for Slab, Beam, Column, Footing, Staircase, Shear Wall), and `boq_summary`. Any offline edit on Android flips `requires_web_resignoff = true` and invalidates `signoff_records.is_valid` when re-imported to the backend until re-signed in Stage 3.

4. **REST API Endpoints (`web_api.py`):**
   - Auth: `/api/auth/signup`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/verify-email`, `/api/auth/forgot-password`, `/api/auth/reset-password`, `/api/auth/account`, `/api/auth/google`, `/api/auth/me`
   - Settings: `/api/settings/api-keys`, `/api/settings/api-keys/test`, `/api/settings/gcs`, `/api/settings/gcs/test`
   - Jobs & Pipeline: `/api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/resume`, `/api/jobs/{id}/crops/{row_id}`, `/api/jobs/{id}/rows`, `/api/jobs/{id}/rows/{row_id}`, `/api/jobs/{id}/bulk-approve`, `/api/jobs/{id}/signoff`, `/api/jobs/{id}/calculate`, `/api/jobs/{id}/sync-gcs`, `/api/jobs/{id}/export/{artifact}` (`takeoff_csv`, `audit_json`, `baseline_report_json`, `advisory_md`, `bbs_csv`, `boq_csv`, `boq_pdf`, `cqoffline_json`, `audit/{file}`).

---

## 6. Architectural Decisions & Minor Calls Made

These minor engineering choices are settled here for consistency across phases:
1. **Deployment & Background Execution (Single-Instance + DB-Backed State):** Jobs run via FastAPI in-process background workers backed by DB + disk checkpoints (`data/jobs/<id>/checkpoints/`), and `revoked_tokens` / `login_attempts` live in SQLite/PostgreSQL so no external Redis/Celery broker is required.
2. **Canonical `snapshot_sha256`:** Computed over `json.dumps({"rows": sorted_verified_rows, "acknowledged_warnings": sorted_warnings}, sort_keys=True, separators=(",", ":"))` using UTF-8 SHA-256.
3. **`self_hosted` Mode Behavior:** Setting `CIVILQUANT_DEPLOYMENT_MODE=self_hosted` permits loopback/private `base_url` entries (e.g. local Ollama) in `llm_gateway.py` while keeping full Argon2id/JWT/CSRF authentication active.
4. **Android Input Model:** `CivilQuant Offline` uses structured numeric inputs (`DimensionInputs.kt`) and `.cqoffline.json` packet sync rather than porting the Stage 4A free-text regex parser to Kotlin.
5. **Left to the Builder:** Exact Pydantic intermediate DTO naming for Stages 0–2, Python 3.15-compatible library selections (e.g., `pypdf`/`pypdfium2` if `pymupdf` lacks a 3.15 wheel), exact HTML/Compose styling details, and Gradle/Compose BOM versions matching OpenJDK 17 + local Android SDK.
