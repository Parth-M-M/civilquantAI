# CivilQuant Phase 1: Deterministic Core & Parity Suite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and verify CivilQuant's deterministic IS-456/2502/13920/1200 `BoqEngine` and non-circular `calc_verifier` / `BaselineBoundsChecker` in both Python and Kotlin with 100% `ROUND_HALF_UP` parity against a shared golden fixture suite.

**Architecture:** Place `backend/` and `android/` side-by-side under `e:\aiapp` with a shared `fixtures/boq_parity_cases.json` at the repo root. Python (`backend/app/boq_engine.py`, `backend/app/calc_verifier.py`) and Kotlin (`android/app/src/main/java/com/civilquant/offline/domain/BoqEngine.kt`, `BaselineBoundsChecker.kt`, `UnitConversions.kt`) implement identical formulas and constants, while `calc_verifier.py` and `BaselineBoundsChecker.kt` independently tokenize raw strings with zero shared parser imports. *(Phases 2–6—ingestion/VLM extraction, Stage 2 audit, Stage 3 review/exports, auth/BYOK vault/GCS/web UI, and full Android Compose/Room UI—will each get their own follow-on plan once Phase 1 passes 100%.)*

**Tech Stack:** Python 3.15 (`decimal.Decimal`, `dataclasses`, `json`, `math`, `pytest 9.2`), OpenJDK 17, Gradle 8.9 (`gradle-8.9-bin`), Kotlin 2.0, JUnit 4, Android SDK `android-35`.

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- Internal geometry and steel math run in `float64` / `Double`; display and export rounding uses `Decimal(..., ROUND_HALF_UP)` (Python) and `BigDecimal(..., RoundingMode.HALF_UP)` (Kotlin) to `4` decimal places (`0.0001 m³`) for volumes and `2` decimal places (`0.01 kg`) for weights/lengths/bags.
- Governing constants: `STANDARD_BAR_LENGTH_M = 12.0`, `CEMENT_BAG_WEIGHT_KG = 50.0`, `CEMENT_BAG_VOL_M3 = 0.035`, `DRY_VOLUME_FACTOR = 1.54`, `M3_TO_CUFT = 35.3147`, `CUFT_PER_BRASS = 100.0`, `SAND_DENSITY_KG_M3 = 1600.0`, `STONE_DENSITY_KG_M3 = 1500.0`, `BINDING_WIRE_KG_PER_MT = 11.0`, `UNIT_WEIGHT_FACTOR = 162.2`.
- Standard bar diameters (`mm`): `[6, 8, 10, 12, 16, 20, 25, 32]`; commercial 12 m bundle counts: `{6: 16, 8: 10, 10: 7, 12: 5, 16: 3, 20: 2, 25: 1, 32: 1}`.
- IS 456 grade-dependent $L_d$ factors: `M20/Fe415 -> 47`, `M25/Fe415 -> 40`, `M20/Fe500 -> 57`, `M25/Fe500 -> 49`, `M25/Fe550 -> 54`, `M30/Fe500 -> 45` (fallback `47` only if unspecified); minimum RCC grade is `M20` (`M15` flagged `PCC_ONLY_M15_IN_RCC`).
- `calc_verifier.py` and `BaselineBoundsChecker.kt` MUST NOT import from `boq_engine`, `rebar_parser`, or `units`; whitelisted auto-patches (`mm_in_stirrup_swap`, `ft_in_unit_mismatch`, `qty_double_count`) trigger at most `2` recalculation passes and invalidate sign-off (`is_valid = False`).

## Review Focus

1. **Imperial + Unicode raw dimension strings (`9" × 18" × 10'`, `10'-6"`, `1′ 6″`) in `calc_verifier.py`:** Unicode prime/double-prime/multiplication signs and mixed whitespace must parse to exact metric meters without falling back or crashing (tested in Task 3).
2. **Unspecified vs. `M15` vs. `M25/Fe500` concrete/steel grades:** Missing grade falls back to `47d`; `M15` emits `PCC_ONLY_M15_IN_RCC` error; `M25/Fe500` uses `49d` (tested in Tasks 2 & 3).
3. **Column confinement boundary (`H == 2 * lo` exact vs `H < 2 * lo`) and `secondary_bar_count == 0`:** Boundary ties at `lo` are never double-counted, and `0` secondary bars emit zero secondary BBS lines (tested in Task 2).
4. **High-dosage Design/Custom Mix subtraction (`cement_m3 >= dry_vol_m3`) or zero-volume members:** Remaining aggregate volume clamps at `0.0` with no negative sand/stone volumes or division-by-zero (tested in Task 2).
5. **Auto-patch loop cap (`max 2` passes) & cryptographic sign-off invalidation:** Any whitelisted patch or >2 pass failure halts recalculation, sets `signoff.is_valid = False`, and records `invalidated_reason` (tested in Task 3).

---

### Task 1: Repository Init & Shared Golden Parity Fixtures

**Files:**
- Create: `e:\aiapp\.gitignore`
- Create: `e:\aiapp\fixtures\boq_parity_cases.json`
- Test: `e:\aiapp\backend\tests\test_fixtures_schema.py`

**Interfaces:**
- Produces: `fixtures/boq_parity_cases.json` containing `cases` list (`id`, `name`, `category`, `mix_config`, `members`, `raw_stage3_rows`, `expected`) covering all 15 Spec §5.2.4 parity cases plus Cases 16–18 (Footing, Staircase, Shear Wall).

- [ ] **Step 1: Initialize git repo and `.gitignore`**

Ignore `__pycache__/`, `.pytest_cache/`, `*.pyc`, `.venv/`, `data/`, `android/.gradle/`, `android/**/build/`, `android/local.properties`.

- [ ] **Step 2: Write the failing fixture-validation test**

```python
# backend/tests/test_fixtures_schema.py
import json
from pathlib import Path

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "boq_parity_cases.json"

def test_parity_fixture_contains_all_15_plus_extended_cases():
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == 18
    assert ids[:15] == [f"case_{i:02d}" for i in range(1, 16)]
    for case in data["cases"]:
        assert {"id", "name", "mix_config", "members", "expected"} <= case.keys()
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m pytest backend/tests/test_fixtures_schema.py -v`  
Expected: FAIL with `FileNotFoundError` for `fixtures/boq_parity_cases.json`.

- [ ] **Step 4: Author `fixtures/boq_parity_cases.json` with deterministic test vectors for Cases 01–18**

Include exact inputs and expected values (calculated analytically by hand/IS-456 formulas, verified to 4 decimals volume / 2 decimals weight) for:
- `case_01`: Imperial-to-metric (`9" x 18" x 10'`, `1'-6"`, `10' 6"`) & diameter snapping (`7mm -> 8mm`, `15mm -> 16mm`, `NaN`/negative clamping).
- `case_02`: Nominal `M20 (1:1.5:3)` concrete breakdown + `M15` RCC rejection flag (`PCC_ONLY_M15_IN_RCC`).
- `case_03`: `Sunk Slab` (`3.0m x 2.0m x 0.125m`, `0.30m` perimeter drop, `0.15m` wall) + `12 mm` spacer chairs (`1 / m²`).
- `case_04`: `Cantilever` slab (`spanX=4.0m > spanY=1.5m`) main bar distribution & `M25/Fe500` `49d` $L_d$.
- `case_05`: `Two-Way` & `One-Way` slabs with $45^\circ$ crank (`0.42 * h_crank`), $90^\circ$ (`2d`) bend deductions, and top extra `L/4` bars.
- `case_06`: `Beam` (`0.23m x 0.45m x 4.5m`, `t_slab=0.15m` and zero-net-rib `D=0.15m, t_slab=0.15m`), `M25/Fe500` (`49d`), `2L`/`4L` stirrups with `20d_st` hooks.
- `case_07`: `Column` (`0.30m x 0.45m x 3.2m`, primary + `secondary_bar_count=0`, `l_o` split without double-counting, plus short column `H=0.80m <= 2*l_o` confined-only ties).
- `case_08`: `Custom Mix` (`8.5 bags/m³`) & `Design Mix` (`M35`, `400 kg/m³` + `36:64` 20mm/10mm split).
- `case_09`: `12 m` bar rounding, commercial bundle counts (`16mm: 3/bdl`, `12mm: 5/bdl`), and `18G GI` binding wire (`11.0 kg/MT`).
- `case_10`: Zero/negative/`NaN` dimension, quantity, spacing, and `cement_m3 >= dry_vol_m3` edge-case guards.
- `case_11`: `ROUND_HALF_UP` midpoint tie-breakers (`0.00015 -> 0.0002`, `1.005 -> 1.01`, `2.675 -> 2.68`).
- `case_12`: `9" × 18" × 10'` column baseline (`0.3186 m³`) + bounds verification.
- `case_13`: Beam `0.85/f_y` minimum steel (`Fe415 -> 0.205%` vs `Fe500 -> 0.170%`) & `4.0% b*D` cap.
- `case_14`: Residential slab (`4.0m x 3.0m x 0.150m`, `8mm @ 200mm` both ways $\approx 26\text{ kg/m}^3$ passing `[20, 180]`).
- `case_15`: Multi-member project mass & volume conservation (`grossWetM3`, `dryVolM3`, `agg20+agg10`, BBS-to-total steel within `±0.2%`).
- `case_16`: Isolated sloped `Footing` (`2.0m x 2.0m`, edge `0.25m`, total `0.55m`, col `0.30m x 0.45m`) + orthogonal mesh + pedestal starters.
- `case_17`: `Staircase` flight (`run=3.0m`, `rise=1.65m`, `width=1.2m`, `t_waist=0.15m`, `11` steps `0.27m x 0.15m`, `1.2m` landing).
- `case_18`: `Shear Wall` (`3.5m x 3.0m x 0.25m`, two-curtain `12mm @ 150mm` vert + `10mm @ 175mm` horiz + boundary element ties).

- [ ] **Step 5: Run fixture test to verify pass and commit**

Run: `python -m pytest backend/tests/test_fixtures_schema.py -v`  
Expected: PASS (`1 passed`).

```powershell
git add .gitignore fixtures/boq_parity_cases.json backend/tests/test_fixtures_schema.py
git commit -m "chore: init civilquant monorepo and shared 18-case golden parity fixtures"
```

---

### Task 2: Python Deterministic `BoqEngine` (`boq_engine.py`) & 18 Tests

**Files:**
- Create: `e:\aiapp\backend\app\__init__.py`
- Create: `e:\aiapp\backend\app\boq_engine.py`
- Test: `e:\aiapp\backend\tests\test_boq_engine.py`

**Interfaces:**
- Consumes: `fixtures/boq_parity_cases.json` (in tests)
- Produces:
  - Constants: `STANDARD_BAR_LENGTH_M`, `CEMENT_BAG_WEIGHT_KG`, `CEMENT_BAG_VOL_M3`, `DRY_VOLUME_FACTOR`, `M3_TO_CUFT`, `CUFT_PER_BRASS`, `SAND_DENSITY_KG_M3`, `STONE_DENSITY_KG_M3`, `BINDING_WIRE_KG_PER_MT`, `UNIT_WEIGHT_FACTOR`, `STANDARD_DIAMETERS_MM`, `BUNDLE_COUNTS_BY_DIA`, `LD_FACTORS`
  - Helpers: `round_half_up(value: float, decimals: int) -> float`, `snap_diameter_mm(dia_mm: float) -> int`, `parse_length_to_meters(raw: str | float) -> float`, `get_ld_factor(concrete_grade: str | None, steel_grade: str | None) -> int`
  - Dataclasses: `MixConfig`, `MemberInput`, `BbsLineItem`, `BarSummary`, `MemberResult`, `MaterialBreakdown`, `BoqResult`
  - Engine entry: `calculate_project_boq(members: list[MemberInput], mix_config: MixConfig) -> BoqResult`

- [ ] **Step 1: Write failing tests in `backend/tests/test_boq_engine.py`**

Implement test functions mapping 1:1 to `case_01` through `case_11`, `case_16` through `case_18`, plus explicit edge-case tests for:
- `test_round_half_up_midpoints` (`0.00015 -> 0.0002`, `2.675 -> 2.68`)
- `test_m15_rcc_rejected_flag` (`PCC_ONLY_M15_IN_RCC` in `boq_result.warnings`)
- `test_column_exact_2lo_boundary_no_double_count` (`H_m == 2 * l_o` and `secondary_bar_count == 0`)
- `test_high_cement_dosage_clamps_aggregates_non_negative` (`cement_m3 >= dry_vol_m3`)

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_boq_engine.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.boq_engine'`.

- [ ] **Step 3: Implement `backend/app/boq_engine.py`**

Implement clean, modular pure-Python functions per member family (`_calc_slab`, `_calc_beam`, `_calc_column`, `_calc_footing`, `_calc_staircase`, `_calc_shear_wall`) and `_calc_mix_materials`, preserving full `float` precision internally and applying `Decimal(str(val)).quantize(..., ROUND_HALF_UP)` on all output volumes (`4` decimals) and weights/lengths/bags (`2` decimals).

- [ ] **Step 4: Run tests to verify pass and check parity with `fixtures/boq_parity_cases.json`**

Run: `python -m pytest backend/tests/test_boq_engine.py -v`  
Expected: All tests PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/__init__.py backend/app/boq_engine.py backend/tests/test_boq_engine.py
git commit -m "feat(phase1): implement deterministic IS-456/2502/13920/1200 BoqEngine and parity tests"
```

---

### Task 3: Python Non-Circular Baseline Bounds Verifier (`calc_verifier.py`)

**Files:**
- Create: `e:\aiapp\backend\app\calc_verifier.py`
- Test: `e:\aiapp\backend\tests\test_calc_verifier.py`

**Interfaces:**
- Consumes: `BoqResult`, `MemberInput`, `MixConfig`, `calculate_project_boq` (only DTO/runner contracts—MUST NEVER import parsing/unit helpers from `boq_engine`, `rebar_parser`, or `units`)
- Produces:
  - Dataclasses: `RawStage3Row`, `SignOffState`, `BoundsViolation`, `AutoPatch`, `BaselineVerificationReport`
  - Functions: `independent_parse_dim_m(raw: str) -> float`, `verify_baseline_bounds(raw_rows: list[RawStage3Row], members: list[MemberInput], mix_config: MixConfig, boq_result: BoqResult, signoff: SignOffState | None = None) -> BaselineVerificationReport`, `run_verified_calculation_loop(raw_rows: list[RawStage3Row], members: list[MemberInput], mix_config: MixConfig, signoff: SignOffState, max_recalc_passes: int = 2) -> tuple[BoqResult, BaselineVerificationReport, SignOffState]`

- [ ] **Step 1: Write failing tests in `backend/tests/test_calc_verifier.py`**

Cover:
- `case_12`: `9" × 18" × 10'` (unicode `×`, `″`, `′`) column parses independently to `0.3186 m³` and passes within `max(0.001, 0.005 * V_base)`.
- `case_13`: Beam `0.85/f_y` minimum tension steel (`Fe415 -> 0.205%` vs `Fe500 -> 0.170%`) and `4.0% b*D` maximum cap.
- `case_14`: Residential slab (`150 mm`, `8mm @ 200mm`) passes `[20, 180] kg/m³`.
- `case_15`: Project-wide conservation (`grossWetM3`, `dryVolM3`, `agg20+agg10`, BBS-to-total steel within `max(0.1, 0.002 * totalNetSteelKg)`).
- Extended bounds checks for `Footing`, `Staircase`, and `Shear Wall`.
- Whitelisted auto-patch (`mm_in_stirrup_swap`, `ft_in_unit_mismatch`, `qty_double_count`) recalculates (max `2` passes), sets `signoff.is_valid = False`, and sets `signoff.invalidated_reason`.
- Unresolvable >2-pass failure halts loop, invalidates sign-off, and blocks Stage 5 (`stage5_unlocked == False`).
- AST/import guard test verifying `calc_verifier.py` does NOT import `parse_length_to_meters`, `units`, or `rebar_parser`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_calc_verifier.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.calc_verifier'`.

- [ ] **Step 3: Implement `backend/app/calc_verifier.py`**

Write self-contained regex tokenizers for ASCII and unicode imperial/metric strings (`'`, `"`, `′`, `″`, `ft`, `in`, `mm`, `cm`, `m`, `×`, `x`), independent volume/steel-ratio/intensity/cut-length/conservation assertions, whitelisted patch rules, and the `max_recalc_passes=2` loop with `SignOffState` invalidation.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/ -v`  
Expected: All Phase 1 Python tests PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/calc_verifier.py backend/tests/test_calc_verifier.py
git commit -m "feat(phase1): add non-circular baseline bounds verifier with sign-off invalidation"
```

---

### Task 4: Kotlin `BoqEngine.kt`, `BaselineBoundsChecker.kt` & 18-Case Parity Suite (`android/`)

**Files:**
- Create: `e:\aiapp\android\settings.gradle.kts`
- Create: `e:\aiapp\android\build.gradle.kts`
- Create: `e:\aiapp\android\gradle\wrapper\gradle-wrapper.properties`
- Create: `e:\aiapp\android\gradlew.bat` (and `gradlew`)
- Create: `e:\aiapp\android\app\build.gradle.kts`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\domain\UnitConversions.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\domain\BoqEngine.kt`
- Create: `e:\aiapp\android\app\src\main\java\com\civilquant\offline\domain\BaselineBoundsChecker.kt`
- Test: `e:\aiapp\android\app\src\test\java\com\civilquant\offline\domain\BoqEngineTest.kt`

**Interfaces:**
- Consumes: `../fixtures/boq_parity_cases.json`
- Produces:
  - `UnitConversions.kt`: `roundHalfUp(value: Double, decimals: Int): Double`, `snapDiameterMm(diaMm: Double): Int`, `parseLengthToMeters(raw: String): Double`
  - `BoqEngine.kt`: `calculateProjectBoq(members: List<MemberInput>, mixConfig: MixConfig): BoqResult` matching `boq_engine.py` 1:1
  - `BaselineBoundsChecker.kt`: `verifyBaselineBounds(rawRows: List<RawStage3Row>, members: List<MemberInput>, mixConfig: MixConfig, boqResult: BoqResult, signoff: SignOffState? = null): BaselineVerificationReport` (zero imports from `UnitConversions.kt` or `BoqEngine.kt` parsing helpers)

- [ ] **Step 1: Scaffold minimal Gradle 8.9 Kotlin + JUnit 4 module in `android/`**

Configure `android/gradle/wrapper/gradle-wrapper.properties` pointing to cached `gradle-8.9-bin` (plus `local.properties` or `ANDROID_HOME` env pointing to `C:\Users\parth\AppData\Local\Android\Sdk`) and `app/build.gradle.kts` using `org.jetbrains.kotlin.jvm` or `com.android.library` / `com.android.application` with JUnit 4 + `org.json:json` (or `kotlinx-serialization-json`) for unit tests so `./gradlew :app:test` / `testDebugUnitTest` executes cleanly on OpenJDK 17.

- [ ] **Step 2: Write failing JUnit 4 parity suite `BoqEngineTest.kt`**

Load `fixtures/boq_parity_cases.json` and assert exact equality on every case `case_01` through `case_18` (`BoqEngine.calculateProjectBoq` and `BaselineBoundsChecker.verifyBaselineBounds` + `ROUND_HALF_UP` midpoints + `SignOffState` invalidation).

- [ ] **Step 3: Run Gradle test to verify failure**

Run: `.\gradlew.bat test` (in `e:\aiapp\android`)  
Expected: FAIL with unresolved symbols `BoqEngine`, `UnitConversions`, `BaselineBoundsChecker`.

- [ ] **Step 4: Implement `UnitConversions.kt`, `BoqEngine.kt`, and `BaselineBoundsChecker.kt`**

Port exact logic from Tasks 2 and 3 using `java.math.BigDecimal.valueOf(val).setScale(decimals, RoundingMode.HALF_UP)` and keeping `BaselineBoundsChecker.kt` strictly independent of `UnitConversions.kt`.

- [ ] **Step 5: Run full Python + Kotlin parity test suites**

Run:
- `python -m pytest backend/tests/ -v`
- `.\gradlew.bat test` (in `e:\aiapp\android`)
Expected: **100% PASS** on both Python and Kotlin suites against the exact same `fixtures/boq_parity_cases.json` vectors.

- [ ] **Step 6: Commit**

```powershell
git add android/
git commit -m "feat(phase1): implement Kotlin BoqEngine, BaselineBoundsChecker, and 18-case parity tests"
```
