# CivilQuant Phase 2: Multi-File Ingestion & Stage 1 Extraction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build CivilQuant's Stage 0 multi-file blueprint ingestion/preprocessing pipeline (`models.py`, `units.py`, `ingest.py`, `classifier.py`) and Stage 1 VLM + offline fallback extractor (`extractor_vlm.py` + `prompts/stage1_*.txt`).

**Architecture:** Mixed `.pdf`, `.dxf`, and raster packets flow through `ingest.py` (validation, smart vector-vs-scan classification, LAB CLAHE + Canny/Hough deskew, DXF Y-flip traversal) into `classifier.py` (OpenCV `RETR_TREE` table boxes, anchors, `PLAN` bbox, `1536 px` 20%-overlap tiling). `extractor_vlm.py` orchestrates Pass 1A SHX discovery (`IoU >= 0.35`, recomputing `PLAN` bbox), Pass 1B cropped schedules, and Pass 1C plan tiles (`IoU >= 0.25` or `center_dist <= 30 px` overlap-band dedup) via an injectable `VlmGatewayProtocol` with per-region checkpointing and deterministic vector/DXF + local OCR offline fallbacks.

**Tech Stack:** Python 3.15 (`pydantic 2.14`, `pymupdf 1.28`, `ezdxf 1.4`, `opencv-python 5.1`, `numpy 2.5`, `pillow 13.0`, `pytest 9.2`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- Upload packet limits: max `25` files, `50 MB` per file, `200 MB` per packet; strict path-traversal rejection; `.dwg` rejected with explicit prompt to export as `.dxf`.
- Smart vector vs. scan classification: classify `VECTOR_PDF` ONLY when **both** vector line/path count `>= 25` **and** selectable text blocks cover `>= 3` schedule/tag patterns.
- Preprocessing: LAB-space CLAHE + Canny/HoughLinesP deskew (`0.3° <= |angle| <= 15°` corrected; `> 15°` flagged for orientation check); low-DPI raster upscaling; DXF recursive entity/block traversal with Y-flip.
- Classifier & Tiling: OpenCV `RETR_TREE` table detection & complementary `PLAN` bbox with `tile_size = 1536`, `overlap_ratio = 0.20`.
- Pass 1A (SHX Discovery): runs on `VECTOR_PDF` pages with `< 3` schedule kinds (`IoU >= 0.35` dedup) and recomputes `PLAN` bbox before Pass 1C.
- Pass 1C dedup: cross-tile dedup merges ONLY detections inside the `20%` overlap band satisfying `IoU >= 0.25` or `center_dist <= 30 px` at 300 DPI; `"typ."` / `"N nos."` callouts flagged `TYPICAL_TAG_MULTIPLIER`.
- Offline fallback: when all AI slots fail, `VECTOR_PDF` / `DXF` run deterministic table-cell + `TextBlock` regex extraction, and `SCANNED_PDF` / `IMAGE` run local offline OCR over OpenCV table cells, tagging fallback rows `EXTRACTED_OFFLINE_FALLBACK` (`NEEDS_HUMAN_REVIEW`).
- `backend/app/calc_verifier.py` remains strictly isolated and MUST NOT import `units.py` or `models.py` parsing helpers.
- Native drawing units (`ft-in`, `mm`, `cm`, `m`) are preserved on extracted `InternalRowState` rows, and `CSV_COLUMNS` matches the exact 20-column schema in Spec §5.3.2.

## Review Focus

1. **Scanned PDF with embedded text stamp (`>= 25` vector border lines OR `>= 3` text blocks, never both thresholds met):** Must classify as `SCANNED_PDF` and never `VECTOR_PDF` (tested in Task 2).
2. **Packet upload abuse & `.dwg` rejection (`../` path traversal, 26 files, `> 50 MB` file, `> 200 MB` packet, `.dwg`):** Must fail loudly with typed exceptions before processing (tested in Task 2).
3. **Deskew angle boundaries (`0.1°`, `5.0°`, `25.0°`):** `< 0.3°` untouched, `0.3°–15°` deskewed, `> 15°` left unrotated with `needs_orientation_check=True` (tested in Task 2).
4. **Plan-tile deduplication boundary (`<= 30 px` inside 20% overlap band vs `20 px` in non-overlap interior vs `45 px` inside overlap band):** Only overlap-band close/overlapping detections merge; adjacent real marks are never collapsed (tested in Task 4).
5. **Checkpoint resume & missing `tesseract` binary degradation:** Partial Pass 1B/1C progress persists to disk checkpoints and resumes cleanly; when AI fails and `tesseract` is missing, offline scan fallback emits structured warnings rather than crashing (tested in Task 4).

---

### Task 1: Shared Schemas (`models.py`) & Unit-Preserving Parsers (`units.py`)

**Files:**
- Create: `e:\aiapp\backend\app\models.py`
- Create: `e:\aiapp\backend\app\units.py`
- Test: `e:\aiapp\backend\tests\test_models_units.py`

**Interfaces:**
- Produces in `backend/app/models.py`:
  - `CSV_COLUMNS: tuple[str, ...]` (exact 20 columns from Spec §5.3.2)
  - Enums: `ElementType` (`SLAB`, `BEAM`, `COLUMN`, `FOOTING`, `STAIRCASE`, `SHEAR_WALL`), `SheetRole`, `PageKind` (`VECTOR_PDF`, `SCANNED_PDF`, `DXF_SHEET`, `IMAGE`), `ScheduleKind`, `StatusFlag`
  - Pydantic v2 models: `BBoxPx`, `TextBlock`, `VectorSegment`, `NormalizedPage`, `TableRegion`, `PlanTile`, `IngestPacketResult`, `InternalRowState` (with `to_csv_dict() -> dict[str, str]`)
- Produces in `backend/app/units.py`:
  - `ParsedDimension` (Pydantic model: `raw`, `value_m`, `value_mm`, `unit`, `is_valid`, `needs_review`)
  - `detect_unit_tag(raw: str) -> str | None` (`"ft_in"`, `"mm"`, `"cm"`, `"m"`)
  - `parse_dimension_preserving_unit(raw: str, default_unit: str | None = None) -> ParsedDimension`
  - `parse_dual_unit_cell(raw: str) -> list[ParsedDimension]`
  - `format_in_unit(value_m: float, target_unit: str) -> str`

- [ ] **Step 1: Write failing tests in `backend/tests/test_models_units.py`**

Test `CSV_COLUMNS` exact 20-column order and `InternalRowState.to_csv_dict()`, plus `parse_dimension_preserving_unit` for `9"`, `1'-4 1/2"`, `230mm`, `45 cm`, `3.2 m`, dual units `230x450 (9"x18")`, invalid/empty inputs (`is_valid=False, needs_review=True`), and `format_in_unit` round-trips.

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_models_units.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.models'`.

- [ ] **Step 3: Implement `backend/app/models.py` and `backend/app/units.py`**

Implement Pydantic v2 models cleanly with strict validation and unit-preserving regexes (supporting fractional feet-inches `1'-4 1/2"`, Unicode primes `′`/`″`, `mm`/`cm`/`m`, and `default_unit` inheritance).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/test_models_units.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/models.py backend/app/units.py backend/tests/test_models_units.py
git commit -m "feat(phase2): add Stage 0-3 Pydantic models and unit-preserving parsers"
```

---

### Task 2: Multi-File Ingestion, Smart Classification & Geometric Preprocessing (`ingest.py`)

**Files:**
- Create: `e:\aiapp\backend\app\ingest.py`
- Test: `e:\aiapp\backend\tests\test_ingest.py`

**Interfaces:**
- Consumes: `PageKind`, `SheetRole`, `BBoxPx`, `TextBlock`, `VectorSegment`, `NormalizedPage`, `IngestPacketResult` from `app.models`
- Produces:
  - Constants: `MAX_PACKET_FILES = 25`, `MAX_FILE_BYTES = 50 * 1024 * 1024`, `MAX_PACKET_BYTES = 200 * 1024 * 1024`, `TARGET_DPI = 300`, `MIN_VECTOR_PATHS = 25`, `MIN_SCHEDULE_TEXT_MATCHES = 3`
  - Exceptions: `IngestError`, `DwgNotSupportedError`, `PathTraversalError`, `PacketLimitError`, `UnsupportedFileTypeError`
  - Functions:
    - `sanitize_upload_filename(filename: str) -> str`
    - `classify_pdf_page_kind(vector_line_count: int, text_blocks: list[TextBlock]) -> PageKind`
    - `preprocess_raster_image(image_bgr: np.ndarray, dpi: int = 300) -> tuple[np.ndarray, float, bool, int]` (`processed_bgr`, `deskew_angle_deg`, `needs_orientation_check`, `effective_dpi`)
    - `ingest_packet(files: Sequence[tuple[str, bytes, SheetRole | None]], output_dir: Path) -> IngestPacketResult`

- [ ] **Step 1: Write failing tests in `backend/tests/test_ingest.py`**

Generate real in-memory test fixtures using `fitz` (PyMuPDF), `ezdxf`, and `cv2`/`numpy`:
- Reject `.dwg` with `DwgNotSupportedError` mentioning `.dxf` export.
- Reject `../../secret.pdf`, `C:\evil.pdf`, null bytes with `PathTraversalError`.
- Reject `26` files, `> 50 MB` file (via size check/header or streaming counter), `> 200 MB` packet with `PacketLimitError`.
- **Review Focus #1:** Vector PDF (`>= 30` vector lines + `>= 4` schedule/tag text blocks) classifies `VECTOR_PDF`; PDF with `>= 40` lines but only `1` text match (`"TITLE"`) or `5` text matches with only `5` border lines classifies `SCANNED_PDF`.
- **Review Focus #3:** Synthetic grid image rotated `4.0°` deskews (`0.3° <= |angle| <= 15°`, `needs_orientation_check=False`); rotated `25.0°` is NOT rotated and sets `needs_orientation_check=True`; rotated `0.0°` stays unrotated (`angle == 0.0`).
- Low-DPI raster (`400x300` at `72 DPI`) upscales so short edge `>= 1600 px`.
- Real multi-file packet (1 vector PDF + 1 DXF with nested `INSERT` block + 1 PNG scan) ingests together into `NormalizedPage` artifacts with DXF Y-flip verified (`y_img` inverted relative to DXF Y).

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_ingest.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.ingest'`.

- [ ] **Step 3: Implement `backend/app/ingest.py`**

Implement streaming/buffered multi-file packet validation, PyMuPDF (`fitz`) vector/text extraction + 300-DPI rendering, `ezdxf` recursive `INSERT` block traversal with Y-flip and rendered raster generation, LAB-space CLAHE + Canny/HoughLinesP median-angle deskew, and low-DPI upscaling.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/test_ingest.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/ingest.py backend/tests/test_ingest.py
git commit -m "feat(phase2): implement multi-file PDF/DXF/raster ingestion and smart preprocessing"
```

---

### Task 3: Structural Table & Plan Region Classifier (`classifier.py`)

**Files:**
- Create: `e:\aiapp\backend\app\classifier.py`
- Test: `e:\aiapp\backend\tests\test_classifier.py`

**Interfaces:**
- Consumes: `BBoxPx`, `TextBlock`, `NormalizedPage`, `TableRegion`, `PlanTile`, `ScheduleKind`, `SheetRole` from `app.models`
- Produces:
  - Constants: `DEFAULT_TILE_SIZE = 1536`, `DEFAULT_OVERLAP_RATIO = 0.20`
  - Functions:
    - `bbox_iou(a: BBoxPx, b: BBoxPx) -> float`
    - `detect_table_regions(page: NormalizedPage, image_bgr: np.ndarray | None = None) -> list[TableRegion]` (OpenCV `RETR_TREE` grid/border contours + text anchor classification into `BEAM_SCHEDULE`, `SLAB_SCHEDULE`, `COLUMN_SCHEDULE`, `FOOTING_SCHEDULE`, `STAIRCASE_SCHEDULE`, `SHEAR_WALL_SCHEDULE`, `FALLBACK_SCHEDULE`)
    - `resolve_sheet_defaults(page: NormalizedPage) -> dict[str, str]` (sheet-level `concrete_grade`, `steel_grade`, `default_unit`, `slab_thickness` extracted from general notes/title blocks)
    - `compute_plan_bbox(width_px: int, height_px: int, table_regions: list[TableRegion]) -> BBoxPx | None`
    - `generate_plan_tiles(page_number: int, source_file: str, plan_bbox: BBoxPx, tile_size: int = 1536, overlap_ratio: float = 0.20) -> list[PlanTile]`

- [ ] **Step 1: Write failing tests in `backend/tests/test_classifier.py`**

Create synthetic blueprint images (`3500x2400`) containing two drawn grid tables (with nearby `"BEAM SCHEDULE"` and `"COLUMN SCHEDULE"` `TextBlock` anchors) and a framing-plan area:
- Verify `RETR_TREE` detects both table bounding boxes and classifies their `ScheduleKind` accurately.
- Verify `compute_plan_bbox` excludes detected table boxes cleanly.
- Verify `generate_plan_tiles` produces `<= 1536x1536` tiles with `20%` (`307 px`) overlap between adjacent tiles.
- Verify `resolve_sheet_defaults` extracts default `M25`, `Fe500`, `mm` from general note `TextBlock`s.
- Verify `bbox_iou` exact values (`0.0` disjoint, `1.0` identical, partial overlap).

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_classifier.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.classifier'`.

- [ ] **Step 3: Implement `backend/app/classifier.py`**

Implement morphological horizontal/vertical line extraction + `cv2.findContours(..., cv2.RETR_TREE, ...)` table box filtering, anchor matching against `TextBlock`s, complementary `PLAN` bbox computation, and `20%`-overlap tile grid generation.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest backend/tests/test_classifier.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/app/classifier.py backend/tests/test_classifier.py
git commit -m "feat(phase2): implement RETR_TREE table detection, anchors, PLAN bbox, and tiling"
```

---

### Task 4: Stage 1 Prompts & Extractor AI + Offline Fallbacks (`extractor_vlm.py`)

**Files:**
- Create: `e:\aiapp\backend\prompts\stage1_shx_discovery.txt`
- Create: `e:\aiapp\backend\prompts\stage1_beam_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_slab_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_column_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_footing_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_staircase_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_shear_wall_schedule.txt`
- Create: `e:\aiapp\backend\prompts\stage1_plan_tags.txt`
- Create: `e:\aiapp\backend\prompts\stage1_fallback_schedule.txt`
- Create: `e:\aiapp\backend\app\extractor_vlm.py`
- Test: `e:\aiapp\backend\tests\test_extractor_vlm.py`

**Interfaces:**
- Consumes: `models.py` (`InternalRowState`, `NormalizedPage`, `TableRegion`, `PlanTile`, `ScheduleKind`, `PageKind`, `StatusFlag`, `ElementType`, `BBoxPx`), `classifier.py` (`bbox_iou`, `compute_plan_bbox`, `generate_plan_tiles`, `resolve_sheet_defaults`), `units.py` (`detect_unit_tag`)
- Produces:
  - Exceptions / Protocols: `AllAiSlotsFailedError`, `VlmGatewayProtocol` (`call_vision_json(prompt: str, image_bytes: bytes, schema_name: str, metadata: dict) -> dict`)
  - Functions:
    - `load_stage1_prompt(name: str) -> str`
    - `dedup_plan_detections(detections: list[InternalRowState], tiles: list[PlanTile], iou_threshold: float = 0.25, center_dist_px: float = 30.0) -> list[InternalRowState]`
    - `extract_packet_stage1(packet: IngestPacketResult, table_regions_by_page: dict[tuple[str, int], list[TableRegion]], vlm_gateway: VlmGatewayProtocol | None = None, checkpoint_dir: Path | None = None, ocr_fn: Callable[[np.ndarray], str] | None = None) -> tuple[list[InternalRowState], list[str]]` (returns extracted rows + diagnostic warnings)

- [ ] **Step 1: Create `backend/prompts/stage1_*.txt` prompt templates**

Author concise, structured JSON-output vision prompts for SHX discovery, Beam/Slab/Column/Footing/Staircase/Shear Wall schedules, Plan tags (`typ.` / `N nos.` annotation rules), and Fallback schedule extraction—all explicitly instructing native unit preservation (`ft-in`, `mm`, `cm`, `m`) and zero arithmetic calculation.

- [ ] **Step 2: Write failing tests in `backend/tests/test_extractor_vlm.py`**

Cover:
- **Pass 1A (SHX Discovery):** `VECTOR_PDF` page with `1` detected schedule runs SHX discovery, merges newly discovered schedule boxes (`IoU >= 0.35` dedup), and recomputes `PLAN` bbox before Pass 1C.
- **Pass 1B:** Dispatches schedule-specific prompt per `ScheduleKind` (`Beam`, `Slab`, `Column`, `Footing`, `Staircase`, `ShearWall`, or `Fallback`), preserves native drawing units (`source_unit`), and attaches exact crop `bbox_px`, `source_file`, and `page_number`.
- **Pass 1C & Review Focus #4:**
  - Two detections of `"B1"` inside the `20%` tile overlap band within `22 px` (`<= 30 px`) or `IoU >= 0.25` merge into 1 row.
  - Two detections `"B1"` and `"B2"` only `20 px` apart in a **non-overlap** tile interior do NOT merge (2 rows preserved).
  - Two detections inside the overlap band `45 px` apart (`> 30 px`, `IoU < 0.25`) do NOT merge.
  - `"S1 (typ. 4 nos.)"` / `"C2 typ."` tags receive `StatusFlag.TYPICAL_TAG_MULTIPLIER`.
- **Offline Fallback & Review Focus #5:**
  - When `vlm_gateway` raises `AllAiSlotsFailedError`, `VECTOR_PDF` and `DXF_SHEET` fall back to deterministic `TextBlock`/table-cell regex extraction, while `SCANNED_PDF`/`IMAGE` call `ocr_fn` over detected `TableRegion`s, tagging rows `EXTRACTED_OFFLINE_FALLBACK` + `NEEDS_HUMAN_REVIEW`.
  - When `vlm_gateway` fails mid-packet after Pass 1B crop 1, checkpoint JSON persists completed regions so a second run skips already-checkpointed crops.
  - When `vlm_gateway` fails on a `SCANNED_PDF` and `ocr_fn=None` with no `tesseract` binary installed, fallback degrades gracefully without raising and emits an `OCR_UNAVAILABLE` warning.

- [ ] **Step 3: Run tests to verify failure**

Run: `python -m pytest backend/tests/test_extractor_vlm.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'app.extractor_vlm'`.

- [ ] **Step 4: Implement `backend/app/extractor_vlm.py`**

Implement prompt loading, Pass 1A (`IoU >= 0.35` merge + `PLAN` bbox recomputation), Pass 1B cropped schedule dispatch, Pass 1C tile dispatch + overlap-band-only deduplication (`IoU >= 0.25` or `center_dist <= 30 px`) + `TYPICAL_TAG_MULTIPLIER` detection, JSON checkpoint persistence/resume, and offline vector/DXF regex + pluggable local OCR fallbacks.

- [ ] **Step 5: Run full backend test suite to verify pass**

Run: `python -m pytest backend/tests/ -v`  
Expected: All Phase 1 + Phase 2 tests PASS (with zero regressions to `test_boq_engine.py` or `test_calc_verifier.py`).

- [ ] **Step 6: Commit**

```powershell
git add backend/prompts/ backend/app/extractor_vlm.py backend/tests/test_extractor_vlm.py
git commit -m "feat(phase2): implement Stage 1 VLM extractor, prompts, checkpoints, and offline fallbacks"
```
