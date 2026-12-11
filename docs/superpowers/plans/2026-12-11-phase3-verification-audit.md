# CivilQuant Phase 3: Stage 2 Cross-File Normalizer, Validator & Verifier AI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build CivilQuant's Stage 2 pipeline—Stage 2A cross-file normalization (`normalizer.py`), IS-code threshold validation (`validator.py`), and Stage 2B Verifier AI zoomed crop audit (`verifier_ai.py` + `prompts/stage2_verifier_audit.txt`).

**Architecture:** Extracted Stage 1 `InternalRowState` rows flow into `normalizer.py` (unit voting, grouped mark expansion, bay splitting, conditional `slab thick.` / dual-unit resolution, and cross-file schedule-to-plan linking), then into `validator.py` (IS-456 `M15` RCC rejection and dimensional/unit bounds flagging), and finally into `verifier_ai.py` (zoomed PNG crop re-reads on flagged/outlier rows plus an `OK` audit sample via `VlmGatewayProtocol`, producing `VerificationReport` and reversible `FieldPatch` audit metadata for Stage 3).

**Tech Stack:** Python 3.15 (`pydantic 2.14`, `opencv-python 5.1`, `numpy 2.5`, `pytest 9.2`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- Stage 2A (`normalizer.py`, `validator.py`): unit voting (`detect_document_unit`), fraction/dual-unit/conditional `slab thick.` resolution across files, grouped mark expansion, bay-size splitting (`Bay: L x B`), `link_cross_document_rows`, and `StatusFlag` assignment (`OK`, `PLAN_TAG_ONLY`, `SCHEDULE_ONLY`, `REVIEW_*`, `EXTRACTED_OFFLINE_FALLBACK`, `TYPICAL_TAG_MULTIPLIER`).
- Flag any `M15` concrete grade on RCC drawings (`IS 456: Minimum RCC grade is M20; M15 is PCC-only`) with `StatusFlag.REVIEW_GRADE`.
- Native drawing units (`ft-in`, `ft_in`, `mm`, `cm`, `m`) must remain preserved on `InternalRowState` rows for Stage 3 engineer inspection.
- Stage 2B (`verifier_ai.py`): re-reads zoomed crops on all flagged/outlier rows plus a deterministic audit sample (`sample_rate`) via `VlmGatewayProtocol`, emitting `VerificationReport` (`verifier_status`, `field_patches`, `is_code_warnings`) and storing reversible patch diffs in `raw_metadata["ai_patches"]` without mutating `row_id`, `source_file`, or `page_number`.
- `backend/app/calc_verifier.py` remains strictly isolated and MUST NOT import `normalizer.py`, `validator.py`, `verifier_ai.py`, `units.py`, or `models.py`.

## Review Focus

1. **Grouped mark expansion vs. dimensions/spacings (`"B1-B3, B5"`, `"C1 to C4"` vs `"150-200mm"`):** Mark range expansion must generate unique deterministic `row_id`s without misinterpreting dimension hyphens or overwriting `plan_count` across distinct marks (tested in Task 1).
2. **Cross-file zone/level disambiguation (`B1` at `L1` vs `B1` at `Roof`, vs `B1` schedule with blank `zone_or_level`):** Blank-zone schedules link to zoned plans, whereas conflicting non-empty zones never collapse into a single row (tested in Task 1).
3. **StatusFlag priority when multiple issues co-occur (`M15` + invalid dimension + `EXTRACTED_OFFLINE_FALLBACK`):** Highest-severity `StatusFlag` wins cleanly (`REVIEW_GRADE` / `REVIEW_UNIT` / `REVIEW_DIMENSION` > `EXTRACTED_OFFLINE_FALLBACK` > `PLAN_TAG_ONLY`/`SCHEDULE_ONLY` > `TYPICAL_TAG_MULTIPLIER` > `OK`) while ALL underlying issues remain recorded in `ValidationResult.issues` and `raw_metadata["review_reasons"]` (tested in Task 2).
4. **Low-confidence or protected-field AI patches & missing `bbox_px`:** Patches with `confidence < min_patch_confidence`, unknown field names, or protected identifiers (`row_id`, `source_file`, `page_number`) are never auto-applied (`applied=False`), and missing/out-of-bounds `bbox_px` falls back safely to a valid page crop (tested in Task 3).
5. **Mid-Stage 2B `AllAiSlotsFailedError`:** Rows already audited keep their patches/verdicts while remaining rows degrade cleanly (`OFFLINE_SKIPPED`) with diagnostic notice instead of losing work or raising (tested in Task 3).

---

### Task 1: Stage 2A Cross-File Normalizer (`normalizer.py`)

**Files:**
- Create: `e:\aiapp\backend\app\normalizer.py`
- Test: `e:\aiapp\backend\tests\test_normalizer.py`

**Interfaces:**
- Consumes: `InternalRowState`, `ElementType`, `SheetRole`, `StatusFlag` from `app.models`; `detect_unit_tag`, `parse_dimension_preserving_unit`, `parse_dual_unit_cell`, `format_in_unit` from `app.units`
- Produces:
  - `detect_document_unit(rows: list[InternalRowState], sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None) -> dict[str, str]` (returns voted dominant unit per `source_file` and `"__packet__"` overall)
  - `expand_grouped_marks(rows: list[InternalRowState]) -> list[InternalRowState]`
  - `split_bay_sizes(rows: list[InternalRowState]) -> list[InternalRowState]`
  - `resolve_conditional_and_dual_units(rows: list[InternalRowState], sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None) -> tuple[list[InternalRowState], list[str]]`
  - `link_cross_document_rows(rows: list[InternalRowState]) -> tuple[list[InternalRowState], list[str]]`
  - `normalize_stage2a(rows: list[InternalRowState], sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None) -> tuple[list[InternalRowState], dict[str, str], list[str]]`

- [ ] **Step 1: Write failing tests in `backend/tests/test_normalizer.py`**

Cover:
- `detect_document_unit` voting across rows + fallback to `sheet_defaults` (`"__packet__"` and per-file votes).
- `expand_grouped_marks`: `"B1, B2, B3"`, `"C1-C4"`, `"F1 to F3"` expand with unique `row_id`s (`<orig>__exp_1`, etc.) and `raw_metadata["expanded_from"]`; single marks and `"B1 (typ.)"` stay intact.
- `split_bay_sizes`: `"Bay: 4.5m x 3.2m"` and `"12'-0\" x 10'-6\""` in `span_or_length` split cleanly into `span_or_length` and `breadth`, preserving native unit tokens.
- `resolve_conditional_and_dual_units`: dual-unit cell `"230x450 (9\"x18\")"` keeps primary native unit and flags conflict if mismatch; conditional `"AS PER SLAB"` / blank beam `breadth` (slab thickness `t_slab`) resolves from matching slab `depth_or_thick` or `sheet_defaults["slab_thickness"]` across files; blank grades inherit `sheet_defaults`.
- `link_cross_document_rows`: schedule rows in `schedules.pdf` link with framing-plan tag rows in `plan.pdf` (`element_type`, normalized `mark`, compatible `zone_or_level`), merging `plan_count` / `zone_or_level` / `TYPICAL_TAG_MULTIPLIER` and recording `raw_metadata["linked_sources"]`; unmatched plan rows receive `StatusFlag.PLAN_TAG_ONLY`, unmatched schedule rows receive `StatusFlag.SCHEDULE_ONLY`, and conflicting non-empty zones (`L1` vs `Roof`) stay separate.

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_normalizer.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.normalizer'`.

- [ ] **Step 3: Implement `backend/app/normalizer.py`**

Implement clean, modular pure-Python normalization passes (`detect_document_unit`, `expand_grouped_marks`, `split_bay_sizes`, `resolve_conditional_and_dual_units`, `link_cross_document_rows`, and `normalize_stage2a` orchestrator), preserving native `source_unit` and storing normalized metric reference values in `raw_metadata["normalized_m"]`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/test_normalizer.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/normalizer.py backend/tests/test_normalizer.py
git commit -m "feat(phase3): implement Stage 2A cross-file normalizer, mark expander, and linker"
```

---

### Task 2: Stage 2A Engineering Threshold Validator (`validator.py`)

**Files:**
- Create: `e:\aiapp\backend\app\validator.py`
- Test: `e:\aiapp\backend\tests\test_validator.py`

**Interfaces:**
- Consumes: `InternalRowState`, `ElementType`, `StatusFlag` from `app.models`; `parse_dimension_preserving_unit`, `parse_dual_unit_cell` from `app.units`
- Produces:
  - Pydantic v2 models: `ValidationIssue(row_id: str, code: str, severity: str, field_name: str, message: str)`, `ValidationResult(rows: list[InternalRowState], issues: list[ValidationIssue], flagged_row_ids: list[str], is_code_warnings: list[str], summary: dict[str, int])`
  - Constants: `ELEMENT_DIMENSION_BOUNDS_MM` (IS-456 engineering sanity bounds for `SLAB`, `BEAM`, `COLUMN`, `FOOTING`, `STAIRCASE`, `SHEAR_WALL`)
  - Functions: `validate_stage2a_rows(rows: list[InternalRowState]) -> ValidationResult`

- [ ] **Step 1: Write failing tests in `backend/tests/test_validator.py`**

Cover:
- Valid rows across all 6 element types (`SLAB`, `BEAM`, `COLUMN`, `FOOTING`, `STAIRCASE`, `SHEAR_WALL`) resolve to `StatusFlag.OK` and `manual_review_status="READY_FOR_REVIEW"`.
- `concrete_grade = "M15"` on any RCC member sets `StatusFlag.REVIEW_GRADE`, `manual_review_status="NEEDS_HUMAN_REVIEW"`, and appends `"IS 456: Minimum RCC grade is M20; M15 is PCC-only"` to `is_code_warnings`.
- Out-of-bounds dimensions (e.g., `50mm` slab thickness `< 75mm`, `100mm` column width `< 150mm`, `120mm` beam width `< 150mm`, `100mm` footing depth `< 150mm`, `0mm` or missing required dimension) set `StatusFlag.REVIEW_DIMENSION`.
- Dual-unit conflicts or unparseable bare dimensions with missing/unknown `source_unit` set `StatusFlag.REVIEW_UNIT`.
- Preserves `PLAN_TAG_ONLY`, `SCHEDULE_ONLY`, `EXTRACTED_OFFLINE_FALLBACK`, and `TYPICAL_TAG_MULTIPLIER` with `manual_review_status="NEEDS_HUMAN_REVIEW"`.
- **Review Focus #3:** Combined `M15` + `50mm` slab + `EXTRACTED_OFFLINE_FALLBACK` selects `REVIEW_GRADE` as primary `status_flag` while preserving all issues in `ValidationResult.issues` and `raw_metadata["review_reasons"]`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_validator.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.validator'`.

- [ ] **Step 3: Implement `backend/app/validator.py`**

Implement IS-code engineering bounds per `ElementType`, `M15` RCC detection, unit/dual-unit checks via `units.py`, strict `StatusFlag` precedence (`REVIEW_GRADE` > `REVIEW_UNIT` > `REVIEW_DIMENSION` > `EXTRACTED_OFFLINE_FALLBACK` > `PLAN_TAG_ONLY` / `SCHEDULE_ONLY` > `TYPICAL_TAG_MULTIPLIER` > `OK`), and structured `ValidationResult` rollup.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/test_validator.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/validator.py backend/tests/test_validator.py
git commit -m "feat(phase3): implement Stage 2A IS-code validator and StatusFlag engine"
```

---

### Task 3: Stage 2B Verifier AI & Zoomed Audit (`verifier_ai.py`)

**Files:**
- Create: `e:\aiapp\backend\prompts\stage2_verifier_audit.txt`
- Create: `e:\aiapp\backend\app\verifier_ai.py`
- Test: `e:\aiapp\backend\tests\test_verifier_ai.py`

**Interfaces:**
- Consumes: `InternalRowState`, `NormalizedPage`, `BBoxPx`, `StatusFlag` from `app.models`; `ValidationResult` from `app.validator`; `VlmGatewayProtocol`, `AllAiSlotsFailedError` from `app.extractor_vlm`
- Produces:
  - Pydantic v2 models:
    - `FieldPatch(row_id: str, field_name: str, old_value: str, new_value: str, reason: str, confidence: float = 1.0, applied: bool = False)`
    - `VerificationReport(verifier_status: str, audited_row_ids: list[str], field_patches: list[FieldPatch], is_code_warnings: list[str], cross_file_mismatches: list[str], audit_sample_size: int = 0, diagnostics: list[str] = [])`
  - Functions:
    - `load_stage2_prompt(name: str = "stage2_verifier_audit") -> str`
    - `crop_row_region_png(row: InternalRowState, page: NormalizedPage | None, pad_px: int = 48, target_min_edge: int = 512) -> bytes`
    - `verify_rows_stage2b(rows: list[InternalRowState], validation: ValidationResult, pages_by_key: dict[tuple[str, int], NormalizedPage], vlm_gateway: VlmGatewayProtocol | None = None, sample_rate: float = 0.15, apply_high_confidence_patches: bool = True, min_patch_confidence: float = 0.75) -> tuple[list[InternalRowState], VerificationReport]`

- [ ] **Step 1: Create `backend/prompts/stage2_verifier_audit.txt`**

Author a concise, structured JSON-output audit prompt instructing the Verifier VLM to inspect the zoomed blueprint crop against the extracted row fields, propose reversible `field_patches` only when visual evidence contradicts extracted text (preserving native units), and emit `is_code_warnings`.

- [ ] **Step 2: Write failing tests in `backend/tests/test_verifier_ai.py`**

Cover:
- Audits **all** flagged rows (`REVIEW_*`, `PLAN_TAG_ONLY`, `SCHEDULE_ONLY`, `EXTRACTED_OFFLINE_FALLBACK`, `TYPICAL_TAG_MULTIPLIER`) plus a deterministic `sample_rate` subset of `OK` rows (`audit_sample_size >= 1` when `OK` rows exist).
- Zoomed crop PNG encodes cleanly around `row.bbox_px` with `pad_px` and upscales to `min_edge >= 512`, and falls back safely when `bbox_px is None` or `page is None` (or out-of-bounds coordinates).
- High-confidence patch (`confidence >= 0.75`, e.g., correcting `"2300mm"` -> `"230mm"`) applies to `row.width`, records `FieldPatch(applied=True)` in `VerificationReport`, and stores reversible diff metadata (`old_value`, `new_value`, `reason`, `confidence`, `applied`) in `row.raw_metadata["ai_patches"]`, setting `row.verifier_status = "PATCHED"`.
- **Review Focus #4:** Low-confidence patch (`confidence = 0.50 < 0.75`), unknown field name, or protected field (`row_id`, `source_file`, `page_number`) is NEVER applied (`applied=False`, row unchanged).
- **Review Focus #5:** When `vlm_gateway is None`, returns `verifier_status = "OFFLINE_SKIPPED"` and preserves `validation.is_code_warnings`; when `vlm_gateway` raises `AllAiSlotsFailedError` on the 2nd row, row 1 retains its audited patch/status while remaining rows degrade cleanly (`verifier_status = "OFFLINE_SKIPPED"`) with diagnostic notice.

- [ ] **Step 3: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_verifier_ai.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.verifier_ai'`.

- [ ] **Step 4: Implement `backend/app/verifier_ai.py`**

Implement zoomed crop helper, deterministic flagged + `OK`-sample selection, `VlmGatewayProtocol` visual re-read invocation, protected-field / confidence-threshold patch application with `raw_metadata["ai_patches"]` history, cross-file mismatch summary, and `AllAiSlotsFailedError` graceful handling.

- [ ] **Step 5: Run full backend test suite to verify pass**

Run: `python -m pytest backend/tests/ -v`  
Expected: All Phase 1 + Phase 2 + Phase 3 tests PASS (including `test_non_circular_ast_imports_guard`).

- [ ] **Step 6: Commit**

```powershell
git add backend/prompts/stage2_verifier_audit.txt backend/app/verifier_ai.py backend/tests/test_verifier_ai.py
git commit -m "feat(phase3): implement Stage 2B Verifier AI zoomed crop audit and VerificationReport"
```
