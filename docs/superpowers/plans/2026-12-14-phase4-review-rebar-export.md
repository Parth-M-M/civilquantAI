# CivilQuant Phase 4: Stage 3 Human Review Gate, Stage 4A/4D Bridge & Stage 5 Exporters Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build CivilQuant's Stage 3 manual verification/SHA-256 sign-off gate (`manual_review.py`), Stage 4A deterministic+AI rebar/member parser (`rebar_parser.py`), Stage 4D advisory/sensitivity reporter (`calculator_ai.py`), Stage 5 multi-format exporters including `.cqoffline.json` and A4 PDF (`exporter.py`), and CLI `--pause-for-review` / `--resume-from-csv --user` runner (`run_pipeline.py`).

**Architecture:** Verified Stage 2 `InternalRowState` rows enter Stage 3 (`manual_review.py`) for field edits, AI-patch accept/revert, bay splitting, row add/exclude, 20-col CSV round-trip, immutable audit trail logging, and `SHA-256` cryptographic sign-off (`ManualSignOffRecord`). Signed rows flow through Stage 4A (`rebar_parser.py`) into `(list[MemberInput], list[RawStage3Row])`, run through Phase 1 `boq_engine` (4B) and `calc_verifier` (4C), optionally generate an advisory/sensitivity memo (`calculator_ai.py`, 4D) without altering any numbers, and—only while `ManualSignOffRecord.is_valid` and `BaselineVerificationReport.stage5_unlocked` remain true—emit CSVs, A4 PDF, JSON reports, PNG audit overlays, and `.cqoffline.json` via `exporter.py`.

**Tech Stack:** Python 3.15 (`pydantic 2.14`, `reportlab 5.1`, `opencv-python 5.1`, `numpy 2.5`, `pytest 9.2`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- `backend/app/calc_verifier.py` remains strictly isolated and MUST NOT be modified or import `units.py`, `rebar_parser.py`, `manual_review.py`, `calculator_ai.py`, or `exporter.py` (enforced by `test_non_circular_ast_imports_guard`).
- Canonical `snapshot_sha256` MUST match Spec §6.2: UTF-8 SHA-256 of `json.dumps({"rows": sorted_verified_rows, "acknowledged_warnings": sorted_warnings}, sort_keys=True, separators=(",", ":"))` where `sorted_verified_rows` is `row.to_csv_dict()` for all active (`manual_review_status != "EXCLUDED"`) rows sorted by `row_id`.
- `CSV_COLUMNS` exact 20-column schema (`app.models.CSV_COLUMNS`) and native drawing units (`mm`, `cm`, `m`, `ft-in`, `ft_in`) must be preserved across Stage 3 edits and CSV export/import round-trips.
- Stage 4D (`calculator_ai.py`) is strictly advisory and MUST NEVER alter any `BoqResult` concrete volumes, BBS counts, cut lengths, steel weights, or bundle counts.
- Stage 5 exports (`boq_pdf`, `bbs_csv`, `boq_csv`, `cqoffline_json`) MUST block (raising `Stage5ExportBlockedError`) whenever `signoff.is_valid` is `False`, `baseline_report.stage5_unlocked` is `False`, or active rows no longer match `signoff.snapshot_sha256`.

## Review Focus

1. **Post-SignOff Edit & Auto-Patch Invalidation Guard:** Any Stage 3 field edit after sign-off (drift in `snapshot_sha256`) or any Stage 4C auto-patch/bounds violation (`signoff.is_valid == False` / `stage5_unlocked == False`) must immediately block Stage 5 exports (`Stage5ExportBlockedError`), even if old sign-off metadata still exists (tested in Tasks 1 & 4).
2. **CSV Round-Trip & CLI `--resume-from-csv --user` Without Checkpoint Loss:** Resuming from an externally edited 20-column CSV with `--user <email>` must reject blank/missing `--user`, reject unresolved `REVIEW_*`/`NEEDS_HUMAN_REVIEW` rows (unless explicitly resolved in CSV or acknowledged), and preserve prior `bbox_px`/`raw_metadata` when a Stage 2 checkpoint JSON is supplied (tested in Tasks 1 & 4).
3. **Bare Unit Scale Preservation Into Non-Circular `RawStage3Row`:** When a verified `InternalRowState` has a bare numeric dimension (e.g., `width="230"`, `source_unit="mm"`), `rebar_parser.py` must attach the explicit unit token (`"230mm"`) on `RawStage3Row` while passing metric floats (`0.23`) to `MemberInput`, preventing `calc_verifier.independent_parse_dim_m` from misreading `230` as `230 m` (tested in Task 2).
4. **Imperative/Compound Rebar Specs Across All 6 Member Types:** Real drawings mix formats (`"2-16mm top + 3-16mm bot"`, `"4-16mm thru"`, `"4L 8mm @ 100/200mm c/c"`, `"12mm @ 150mm both ways"`, `"6-16mm starters"`, `"2-curtain 12mm @ 150mm"`); `rebar_parser.py` must deterministically map all 6 `ElementType`s cleanly into `MemberInput` + `RawStage3Row` so `boq_engine` + `calc_verifier` pass on every fixture element type (tested in Task 2).
5. **Advisory AI Outage & Conflict Guard in Stage 4D:** When `ai_gateway` is `None` or raises `AllAiSlotsFailedError`, `calculator_ai.py` must still compute deterministic `MixSensitivityScenario` comparisons and emit a valid Markdown memo (`ai_status="OFFLINE_DETERMINISTIC"`), and any AI narrative must leave verified `BoqResult` numbers byte-for-byte untouched (tested in Task 3).

---

### Task 1: Stage 3 Manual Verification, Audit Trail & SHA-256 Sign-Off (`manual_review.py`)

**Files:**
- Create: `e:\aiapp\backend\app\manual_review.py`
- Test: `e:\aiapp\backend\tests\test_manual_review.py`

**Interfaces:**
- Consumes: `CSV_COLUMNS`, `ElementType`, `InternalRowState`, `SheetRole`, `StatusFlag` from `app.models`; `parse_dimension_preserving_unit` from `app.units`; `SignOffState` from `app.calc_verifier`
- Produces:
  - Pydantic v2 models:
    - `ManualEditAuditEntry(audit_id: str, job_id: str, row_id: str, field_name: str, old_val: str, new_val: str, edited_by: str, edited_at: datetime)`
    - `ManualSignOffRecord(signoff_id: str, job_id: str, signed_by: str, snapshot_sha256: str, acknowledged_warnings: list[str] = [], is_valid: bool = True, invalidated_reason: str | None = None, signed_at: datetime)`
  - Exceptions:
    - `SignOffGateError(ValueError)`
  - Functions:
    - `compute_snapshot_sha256(rows: list[InternalRowState], acknowledged_warnings: list[str] | None = None) -> str`
    - `edit_row_fields(rows: list[InternalRowState], row_id: str, updates: dict[str, str], edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `accept_ai_patch(rows: list[InternalRowState], row_id: str, field_name: str, edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `revert_ai_patch(rows: list[InternalRowState], row_id: str, field_name: str, edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `add_missing_row(rows: list[InternalRowState], new_row: InternalRowState, edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `split_bay_row(rows: list[InternalRowState], row_id: str, split_specs: list[dict[str, str]], edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `exclude_row(rows: list[InternalRowState], row_id: str, reason: str, edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `approve_row(rows: list[InternalRowState], row_id: str, edited_by: str, acknowledge_review_flag: bool = False, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]`
    - `bulk_approve_rows(rows: list[InternalRowState], edited_by: str, job_id: str = "") -> tuple[list[InternalRowState], list[ManualEditAuditEntry], list[str]]` (returns updated rows, audit entries, and skipped `row_id`s that still need manual review)
    - `sign_off_review(rows: list[InternalRowState], signed_by: str, job_id: str = "", acknowledged_warnings: list[str] | None = None, required_warnings: list[str] | None = None) -> ManualSignOffRecord`
    - `verify_signoff_gate(rows: list[InternalRowState], signoff: ManualSignOffRecord | None) -> tuple[bool, str | None]`
    - `invalidate_sign_off(signoff: ManualSignOffRecord, reason: str) -> ManualSignOffRecord`
    - `to_calc_signoff_state(signoff: ManualSignOffRecord) -> SignOffState`
    - `sync_signoff_from_calc_verifier(signoff: ManualSignOffRecord, calc_signoff: SignOffState) -> ManualSignOffRecord`
    - `export_review_csv(rows: list[InternalRowState], output_path: Path | str) -> Path`
    - `import_review_csv(csv_path: Path | str, preserve_rows: list[InternalRowState] | None = None) -> list[InternalRowState]`

- [ ] **Step 1: Write failing tests in `backend/tests/test_manual_review.py`**
  - Test protected fields (`row_id`, `source_file`, `page_number`) raise `ValueError` on `edit_row_fields`; editing a valid dimension preserves native unit and logs `ManualEditAuditEntry` while editing an invalid dimension (`"bad_dim"`) sets `StatusFlag.REVIEW_UNIT` / `NEEDS_HUMAN_REVIEW`.
  - Test `accept_ai_patch` and `revert_ai_patch` round-trip using `raw_metadata["ai_patches"]` entries and emit audit entries.
  - Test `add_missing_row`, `split_bay_row`, `exclude_row`, `approve_row`, and `bulk_approve_rows` (confirming `bulk_approve_rows` approves `StatusFlag.OK` rows while skipping `REVIEW_*` / `PLAN_TAG_ONLY` / `SCHEDULE_ONLY` / `EXTRACTED_OFFLINE_FALLBACK` rows and returns their IDs as skipped).
  - Test `sign_off_review` blocks empty `signed_by`, unverified active rows, unacknowledged `REVIEW_*` / `UNSUPPORTED_FILE` flags, or unacknowledged `required_warnings`, and succeeds once resolved or acknowledged with exact Spec §6.2 canonical `snapshot_sha256`.
  - Test Review Focus #1: `verify_signoff_gate` returns `(False, "SNAPSHOT_HASH_MISMATCH")` after any active row edit post-sign-off, and `sync_signoff_from_calc_verifier` sets `is_valid=False` when `calc_verifier` invalidates `SignOffState`.
  - Test `export_review_csv` / `import_review_csv` exact 20-column `CSV_COLUMNS` round-trip preserving native units and restoring `bbox_px`/`raw_metadata` via `preserve_rows`.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest backend/tests/test_manual_review.py -v`
  - Expected: `ModuleNotFoundError: No module named 'app.manual_review'`.

- [ ] **Step 3: Implement `backend/app/manual_review.py`**
  - Deep-copy caller rows on every operation; validate edited dimension fields via `app.units.parse_dimension_preserving_unit`; detect `M15` grade on RCC rows (`StatusFlag.REVIEW_GRADE`); build canonical Spec §6.2 `snapshot_sha256` and strict sign-off verification + CSV serializer/deserializer.

- [ ] **Step 4: Run tests to verify pass**
  - Run: `python -m pytest backend/tests/test_manual_review.py -v`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - Commit: `feat(phase4): implement Stage 3 manual review audit, CSV round-trip, and SHA-256 sign-off gate`

---

### Task 2: Stage 4A Parametric Rebar & Member Bridge (`rebar_parser.py` + `stage4_rebar_mapper.txt`)

**Files:**
- Create: `e:\aiapp\backend\prompts\stage4_rebar_mapper.txt`
- Create: `e:\aiapp\backend\app\rebar_parser.py`
- Test: `e:\aiapp\backend\tests\test_rebar_parser.py`

**Interfaces:**
- Consumes: `InternalRowState`, `ElementType` from `app.models`; `MemberInput`, `parse_length_to_meters`, `snap_diameter_mm` from `app.boq_engine`; `RawStage3Row` from `app.calc_verifier`; `parse_dimension_preserving_unit` from `app.units`
- Produces:
  - Protocol & Models:
    - `TextJsonGatewayProtocol(Protocol)`: `call_text_json(self, prompt: str, payload: dict[str, Any], schema_name: str, metadata: dict[str, Any]) -> dict[str, Any]`
    - `ParsedRebarBridgeResult(BaseModel)`: `members: list[MemberInput]`, `raw_rows: list[RawStage3Row]`, `warnings: list[str]`, `skipped_row_ids: list[str]`, `ai_mapped_row_ids: list[str]` (Note: define with `model_config = ConfigDict(arbitrary_types_allowed=True)` or plain `@dataclass` since `MemberInput` and `RawStage3Row` are stdlib dataclasses — dataclass avoids Pydantic schema warnings cleanly!)
  - Functions:
    - `load_stage4_prompt(name: str = "stage4_rebar_mapper") -> str`
    - `row_to_raw_stage3_row(row: InternalRowState) -> RawStage3Row`
    - `parse_rebar_row(row: InternalRowState, ai_gateway: TextJsonGatewayProtocol | None = None, default_slab_thickness_m: float = 0.0) -> tuple[MemberInput, RawStage3Row, list[str], bool]`
    - `parse_verified_rows_to_members(rows: list[InternalRowState], ai_gateway: TextJsonGatewayProtocol | None = None, default_slab_thickness_m: float = 0.0) -> ParsedRebarBridgeResult`

- [ ] **Step 1: Create `backend/prompts/stage4_rebar_mapper.txt`**
  - Prompt instructing the optional Stage 4A mapper to return structured JSON counts/diameters/spacings (never computing volumes or weights) when regex cannot decode an unusual rebar notation.

- [ ] **Step 2: Write failing tests in `backend/tests/test_rebar_parser.py`**
  - Test Review Focus #3: bare numeric dimensions on `InternalRowState` (e.g., `width="230"`, `depth_or_thick="450"`, `span_or_length="4000"`, `source_unit="mm"`) receive explicit unit suffixes (`"230mm"`, etc.) on `RawStage3Row` while populating metric floats (`0.23`, `0.45`, `4.0`) on `MemberInput`.
  - Test Review Focus #4: parse and verify end-to-end `calculate_project_boq` + `verify_baseline_bounds` across all 6 `ElementType`s (`SLAB` two-way/one-way/cantilever/sunk, `BEAM` with top/bot/extra + `2L`/`4L` stirrups + `t_slab` deduction, `COLUMN` with primary/secondary + `100/200mm` confined/unconfined ties, `FOOTING` uniform + sloped `"0.25m/0.55m"` + `"12mm @ 150mm both ways"` + `"6-16mm starters"`, `STAIRCASE` waist + steps + landings notes, `SHEAR_WALL` `"2-curtain 12mm @ 150mm"` + `"8mm @ 100mm BE ties"` + boundary zone).
  - Test `manual_review_status == "EXCLUDED"` rows are skipped and recorded in `skipped_row_ids`.
  - Test unparseable rebar string invokes optional `ai_gateway.call_text_json` when provided and degrades gracefully with warning when `ai_gateway is None` or fails.

- [ ] **Step 3: Run tests to verify failure**
  - Run: `python -m pytest backend/tests/test_rebar_parser.py -v`
  - Expected: `ModuleNotFoundError: No module named 'app.rebar_parser'`.

- [ ] **Step 4: Implement `backend/app/rebar_parser.py`**
  - Implement clean per-element mappers, Unicode-normalized count-dia and spacing extractors (`T`/`Y`/`#`, `c/c`, `both ways`, `2L`/`4L`, `top`/`bot`/`extra`/`starters`, dual `s_conf/s_unconf`), safe unit-token attachment for `RawStage3Row`, and optional `TextJsonGatewayProtocol` fallback.

- [ ] **Step 5: Run tests to verify pass**
  - Run: `python -m pytest backend/tests/test_rebar_parser.py -v`
  - Expected: PASS.

- [ ] **Step 6: Commit**
  - Commit: `feat(phase4): implement Stage 4A parametric rebar parser and MemberInput bridge`

---

### Task 3: Stage 4D Advisory & Mix Sensitivity Reporter (`calculator_ai.py` + `stage4_calc_advisory.txt`)

**Files:**
- Create: `e:\aiapp\backend\prompts\stage4_calc_advisory.txt`
- Create: `e:\aiapp\backend\app\calculator_ai.py`
- Test: `e:\aiapp\backend\tests\test_calculator_ai.py`

**Interfaces:**
- Consumes: `BoqResult`, `MemberInput`, `MixConfig`, `calculate_project_boq` from `app.boq_engine`; `BaselineVerificationReport` from `app.calc_verifier`; `AllAiSlotsFailedError` from `app.extractor_vlm`; `TextJsonGatewayProtocol`, `load_stage4_prompt` from `app.rebar_parser`
- Produces:
  - Dataclasses:
    - `MixSensitivityScenario(scenario_name: str, wastage_percent: float, steel_grade: str, concrete_grade: str, net_wet_m3: float, gross_wet_m3: float, cement_bags: float, total_net_steel_kg: float, total_binding_wire_kg: float)`
    - `AdvisoryReport(report_markdown: str, ai_status: str, recommendations: list[str], sensitivity_scenarios: list[MixSensitivityScenario], diagnostics: list[str])`
  - Functions:
    - `run_mix_sensitivity(members: list[MemberInput], base_mix: MixConfig, wastage_deltas: tuple[float, ...] = (0.0, 2.0, 5.0)) -> list[MixSensitivityScenario]`
    - `generate_advisory_report(members: list[MemberInput], mix_config: MixConfig, boq_result: BoqResult, baseline_report: BaselineVerificationReport, ai_gateway: TextJsonGatewayProtocol | None = None) -> AdvisoryReport`

- [ ] **Step 1: Create `backend/prompts/stage4_calc_advisory.txt`**
  - Prompt generating concise procurement/wastage/IS-456 engineering observations JSON (`{"recommendations": [...], "executive_note": "..."}`) from pre-computed BOQ totals while explicitly forbidding changing any calculated figure.

- [ ] **Step 2: Write failing tests in `backend/tests/test_calculator_ai.py`**
  - Test `run_mix_sensitivity` deterministically computes wastage (`+2%`, `+5%`) and steel grade (`Fe500` vs `Fe415` where applicable) scenarios without mutating `base_mix` or `members`.
  - Test Review Focus #5: when `ai_gateway` is `None` or raises `AllAiSlotsFailedError`, `generate_advisory_report` returns `ai_status="OFFLINE_DETERMINISTIC"`, non-empty `report_markdown` containing verified totals, valid `sensitivity_scenarios`, and diagnostic note; when `ai_gateway` succeeds, returns `ai_status="AI_ENHANCED"` with AI recommendations while verified `BoqResult` stays completely unmodified.

- [ ] **Step 3: Run tests to verify failure**
  - Run: `python -m pytest backend/tests/test_calculator_ai.py -v`
  - Expected: `ModuleNotFoundError: No module named 'app.calculator_ai'`.

- [ ] **Step 4: Implement `backend/app/calculator_ai.py`**
  - Pure deterministic `run_mix_sensitivity`, deterministic Markdown report renderer (`calc_advisory_report.md`), and optional AI narrative enhancer with `AllAiSlotsFailedError` fallback.

- [ ] **Step 5: Run tests to verify pass**
  - Run: `python -m pytest backend/tests/test_calculator_ai.py -v`
  - Expected: PASS.

- [ ] **Step 6: Commit**
  - Commit: `feat(phase4): implement Stage 4D advisory memo and deterministic mix sensitivity`

---

### Task 4: Stage 5 Exporters, Overlay PNGs, `.cqoffline.json`, A4 PDF & CLI (`exporter.py` + `run_pipeline.py`)

**Files:**
- Create: `e:\aiapp\backend\app\exporter.py`
- Create: `e:\aiapp\backend\run_pipeline.py`
- Test: `e:\aiapp\backend\tests\test_exporter.py`
- Test: `e:\aiapp\backend\tests\test_run_pipeline.py`

**Interfaces:**
- Consumes: `CSV_COLUMNS`, `InternalRowState`, `NormalizedPage`, `StatusFlag` from `app.models`; `BoqResult`, `MemberInput`, `MixConfig`, `calculate_project_boq` from `app.boq_engine`; `BaselineVerificationReport`, `SignOffState`, `run_verified_calculation_loop` from `app.calc_verifier`; `ManualSignOffRecord`, `compute_snapshot_sha256`, `export_review_csv`, `import_review_csv`, `sign_off_review`, `sync_signoff_from_calc_verifier`, `to_calc_signoff_state`, `verify_signoff_gate` from `app.manual_review`; `parse_verified_rows_to_members` from `app.rebar_parser`; `AdvisoryReport`, `generate_advisory_report` from `app.calculator_ai`; Stage 0–2 offline functions (`ingest_packet`, `classify_packet`, `extract_stage1_rows`, `normalize_stage2a`, `validate_stage2a_rows`, `verify_rows_stage2b`)
- Produces:
  - Exception: `Stage5ExportBlockedError(RuntimeError)`
  - `exporter.py` functions:
    - `assert_stage5_unlocked(rows: list[InternalRowState], signoff: ManualSignOffRecord | None, baseline_report: BaselineVerificationReport | None) -> None`
    - `render_bbs_csv(boq_result: BoqResult, output_path: Path | str) -> Path`
    - `render_boq_csv(boq_result: BoqResult, output_path: Path | str) -> Path`
    - `render_boq_pdf(boq_result: BoqResult, project_meta: dict[str, Any], signoff: ManualSignOffRecord, baseline_report: BaselineVerificationReport, output_path: Path | str) -> Path`
    - `build_cqoffline_bundle(job_id: str, project_meta: dict[str, Any], mix_config: MixConfig, members: list[MemberInput], boq_result: BoqResult, signoff: ManualSignOffRecord) -> dict[str, Any]`
    - `render_audit_overlays(rows: list[InternalRowState], pages_by_key: dict[tuple[str, int], NormalizedPage], output_dir: Path | str) -> list[Path]`
    - `export_stage5_bundle(...) -> dict[str, Path]` (returns keys matching Spec §8.2 artifacts: `takeoff_csv`, `bbs_csv`, `boq_csv`, `boq_pdf`, `audit_json`, `baseline_report_json`, `advisory_md`, `cqoffline_json`, plus overlay paths list or directory)
  - `backend/run_pipeline.py` CLI:
    - `run_pause_for_review(input_paths: list[Path], output_dir: Path) -> dict[str, Any]`
    - `run_resume_from_csv(csv_path: Path, user_email: str, output_dir: Path, checkpoint_path: Path | None = None, acknowledged_warnings: list[str] | None = None, mix_config: MixConfig | None = None, allow_review_ack: bool = False) -> dict[str, Any]`
    - `main(argv: list[str] | None = None) -> int` supporting `--pause-for-review` and `--resume-from-csv <csv> --user <email>`

- [ ] **Step 1: Write failing tests in `backend/tests/test_exporter.py` and `backend/tests/test_run_pipeline.py`**
  - Test Review Focus #1: `export_stage5_bundle` raises `Stage5ExportBlockedError` if `signoff.is_valid` is `False`, if `baseline_report.stage5_unlocked` is `False`, or if `rows` were edited after sign-off (hash drift).
  - Test valid `export_stage5_bundle` writes all expected artifacts: 20-col `takeoff_csv`, `bbs_csv`, `boq_csv`, non-empty `%PDF-` A4 `boq_pdf`, `audit_json`, `baseline_report_json`, `advisory_md`, `cqoffline_json` matching Spec §5.3.3 (`schema_version`, `job_id`, `source_snapshot_sha256`, `requires_web_resignoff=False`, typed `members`, `boq_summary`), and PNG `audit_overlays`.
  - Test Review Focus #2 in `test_run_pipeline.py`: `--pause-for-review` ingests a generated sample DXF/PNG blueprint packet offline into `takeoff_review.csv` + `stage2_checkpoint.json` (`status="AWAITING_MANUAL_VERIFICATION"`); `--resume-from-csv` fails cleanly without `--user` or when unresolved rows exist, and succeeds end-to-end when CSV rows are verified and signed off with `--user engineer@example.com`, producing all Stage 5 artifacts.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest backend/tests/test_exporter.py backend/tests/test_run_pipeline.py -v`
  - Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/app/exporter.py` and `backend/run_pipeline.py`**
  - Use `reportlab.lib.pagesizes.A4` + `platypus` tables cleanly for A4 procurement PDF; use OpenCV for PNG audit overlays; serialize `.cqoffline.json` using dataclasses/JSON cleanly matching Spec §5.3.3; wire CLI cleanly with argparse.

- [ ] **Step 4: Run full backend test suite to verify pass**
  - Run: `python -m pytest backend/tests/ -v`
  - Expected: All Phase 1–4 tests pass cleanly including `test_non_circular_ast_imports_guard` (`calc_verifier.py` untouched).

- [ ] **Step 5: Commit**
  - Commit: `feat(phase4): implement Stage 5 exporters, A4 PDF, .cqoffline.json, and pause/resume CLI`
