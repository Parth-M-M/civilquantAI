"""Stage 0/1 structural schedule table detection, anchor classification, PLAN bbox, and tiling."""

from __future__ import annotations

import math
import re
from pathlib import Path

import cv2
import numpy as np

from app.models import (
    BBoxPx,
    NormalizedPage,
    PlanTile,
    ScheduleKind,
    SheetRole,
    TableRegion,
    TextBlock,
)
from app.units import detect_unit_tag

DEFAULT_TILE_SIZE: int = 1536
DEFAULT_OVERLAP_RATIO: float = 0.20

_MIN_TABLE_WIDTH_PX: int = 80
_MIN_TABLE_HEIGHT_PX: int = 50
_MIN_TABLE_AREA_PX: float = 6000.0
_MIN_PLAN_EDGE_PX: float = 64.0
_MIN_PLAN_AREA_FRACTION: float = 0.02

_SCHEDULE_PRIMARY_PATTERNS: tuple[tuple[ScheduleKind, re.Pattern[str]], ...] = (
    (
        ScheduleKind.SHEAR_WALL_SCHEDULE,
        re.compile(
            r"\b(?:SHEAR\s*WALL|RETAINING\s*WALL|CORE\s*WALL|WALL)\s+SCHEDULE\b|"
            r"\bSCHEDULE\s+OF\s+(?:SHEAR\s*)?WALLS?\b",
            re.IGNORECASE,
        ),
    ),
    (
        ScheduleKind.STAIRCASE_SCHEDULE,
        re.compile(
            r"\b(?:STAIRCASE|STAIR|FLIGHT|WAIST\s+SLAB)\s+SCHEDULE\b|"
            r"\bSCHEDULE\s+OF\s+STAIRCASES?\b|\bSTAIRCASE\s+DETAILS?\b",
            re.IGNORECASE,
        ),
    ),
    (
        ScheduleKind.FOOTING_SCHEDULE,
        re.compile(
            r"\b(?:FOOTING|FOUNDATION|ISOLATED\s+FOOTING|COMBINED\s+FOOTING|PAD\s+FOOTING|RAFT)\s+SCHEDULE\b|"
            r"\bSCHEDULE\s+OF\s+FOOTINGS?\b",
            re.IGNORECASE,
        ),
    ),
    (
        ScheduleKind.COLUMN_SCHEDULE,
        re.compile(
            r"\b(?:COLUMN|COL\.?)\s+SCHEDULE\b|\bSCHEDULE\s+OF\s+COLUMNS?\b",
            re.IGNORECASE,
        ),
    ),
    (
        ScheduleKind.BEAM_SCHEDULE,
        re.compile(
            r"\b(?:BEAM|PLINTH\s+BEAM|GRADE\s+BEAM|LINTEL|TIE\s+BEAM|ROOF\s+BEAM)\s+SCHEDULE\b|"
            r"\bSCHEDULE\s+OF\s+BEAMS?\b",
            re.IGNORECASE,
        ),
    ),
    (
        ScheduleKind.SLAB_SCHEDULE,
        re.compile(
            r"\b(?:SLAB|ONE[- ]WAY\s+SLAB|TWO[- ]WAY\s+SLAB|ROOF\s+SLAB)\s+SCHEDULE\b|"
            r"\bSCHEDULE\s+OF\s+SLABS?\b",
            re.IGNORECASE,
        ),
    ),
)

_SCHEDULE_SECONDARY_PATTERNS: tuple[tuple[ScheduleKind, re.Pattern[str]], ...] = (
    (
        ScheduleKind.SHEAR_WALL_SCHEDULE,
        re.compile(r"\b(?:SHEAR\s*WALL|BOUNDARY\s+ELEMENT)\b", re.IGNORECASE),
    ),
    (
        ScheduleKind.STAIRCASE_SCHEDULE,
        re.compile(r"\b(?:RISER|TREAD|WAIST\s+SLAB)\b", re.IGNORECASE),
    ),
    (
        ScheduleKind.FOOTING_SCHEDULE,
        re.compile(r"\b(?:FOOTING\s*(?:NO|MARK|ID|SIZE)|PEDESTAL)\b", re.IGNORECASE),
    ),
    (
        ScheduleKind.COLUMN_SCHEDULE,
        re.compile(r"\b(?:COLUMN\s*(?:NO|MARK|ID|SIZE)|LATERAL\s+TIES)\b", re.IGNORECASE),
    ),
    (
        ScheduleKind.BEAM_SCHEDULE,
        re.compile(r"\b(?:BEAM\s*(?:NO|MARK|ID|SIZE)|STIRRUPS?)\b", re.IGNORECASE),
    ),
    (
        ScheduleKind.SLAB_SCHEDULE,
        re.compile(r"\b(?:SLAB\s*(?:NO|MARK|ID|THICK(?:NESS)?)|DIST(?:RIBUTION)?\s*BARS?)\b", re.IGNORECASE),
    ),
)

_GENERIC_SCHEDULE_RE = re.compile(r"\bSCHEDULE\b", re.IGNORECASE)
_PLAN_TITLE_RE = re.compile(
    r"\b(?:FRAMING|FLOOR|FOUNDATION|ROOF|KEY|STRUCTURAL|SLAB)\s+PLAN\b",
    re.IGNORECASE,
)

_CONCRETE_GRADE_RE = re.compile(
    r"\bM\s*(15|20|25|30|35|40|45|50|55|60|65|70|80)\b",
    re.IGNORECASE,
)
_ALT_CONCRETE_RE = re.compile(
    r"\b(?:CONCRETE\s+GRADE|MIX|F'?C)\b[^.\n]*?\b(C\d{2}(?:/\d{2})?|\d{4}\s*psi)\b",
    re.IGNORECASE,
)
_STEEL_GRADE_RE = re.compile(r"\bFe\s*(415|500|550|600)(D)?\b", re.IGNORECASE)
_ALT_STEEL_RE = re.compile(
    r"\b(?:ASTM\s+A\d+\s+)?Gr(?:ade)?\.?\s*(40|60|75|80)\b",
    re.IGNORECASE,
)

_UNIT_NOTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "mm",
        re.compile(
            r"\b(?:ALL\s+)?(?:DIMENSIONS?|DIM\.?|UNITS?)\b[^.\n]*?\b(MM|MILLIMET(?:ER|RE)S?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cm",
        re.compile(
            r"\b(?:ALL\s+)?(?:DIMENSIONS?|DIM\.?|UNITS?)\b[^.\n]*?\b(CM|CENTIMET(?:ER|RE)S?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ft_in",
        re.compile(
            r"\b(?:ALL\s+)?(?:DIMENSIONS?|DIM\.?|UNITS?)\b[^.\n]*?\b"
            r"(FT[- /]?IN|FEET(?:\s*(?:AND|&)\s*INCHES)?|IMPERIAL|INCHES)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "m",
        re.compile(
            r"\b(?:ALL\s+)?(?:DIMENSIONS?|DIM\.?|UNITS?)\b[^.\n]*?\b(M|MET(?:ER|RE)S?)\b",
            re.IGNORECASE,
        ),
    ),
)

_ALL_DIMS_NOTE_RE = re.compile(r"\bALL\s+(?:DIMENSIONS?|DIM\.?)\b", re.IGNORECASE)
_ANY_DIMS_NOTE_RE = re.compile(r"\b(?:DIMENSIONS?|DIM\.?)\b", re.IGNORECASE)
_CONCRETE_LINE_RE = re.compile(r"\b(?:CONCRETE|MIX|RCC|F'?C)\b", re.IGNORECASE)
_GRADE_LINE_RE = re.compile(r"\bGRADE\b", re.IGNORECASE)
_FASTENER_SUFFIX_RE = re.compile(
    r"^\s*(?:ANCHOR|BOLTS?|NUTS?|WASHERS?|STUDS?|SCREWS?)\b",
    re.IGNORECASE,
)

_SLAB_THICK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:TYPICAL\s+|ALL\s+|GENERAL\s+)?SLAB(?:S)?\s*"
        r"(?:THICKNESS|THK\.?|THICK)\s*(?:IS|ARE|=|:|OF)?\s*"
        r"(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|inches|\")?(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:TYPICAL\s+|ALL\s+|GENERAL\s+)?SLAB(?:S)?\s*(?:IS|ARE|=|:)?\s*"
        r"(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|inches|\")\s*(?:THICK|THK\.?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d+(?:\.\d+)?)\s*(mm|cm|m|\")\s*(?:THICK|THK\.?)\s*SLAB(?:S)?\b",
        re.IGNORECASE,
    ),
)


def _intersection_box(a: BBoxPx, b: BBoxPx) -> tuple[float, float, float, float] | None:
    ix0 = max(a.x0, b.x0)
    iy0 = max(a.y0, b.y0)
    ix1 = min(a.x1, b.x1)
    iy1 = min(a.y1, b.y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    return (ix0, iy0, ix1, iy1)


def bbox_iou(a: BBoxPx, b: BBoxPx) -> float:
    """Compute axis-aligned Intersection over Union in [0.0, 1.0]."""
    inter = _intersection_box(a, b)
    if inter is None:
        return 0.0
    ix0, iy0, ix1, iy1 = inter
    inter_area = (ix1 - ix0) * (iy1 - iy0)
    union_area = a.area + b.area - inter_area
    if union_area <= 0.0:
        return 0.0
    return min(1.0, max(0.0, inter_area / union_area))


def _bbox_distance(a: BBoxPx, b: BBoxPx) -> float:
    dx = max(0.0, max(a.x0 - b.x1, b.x0 - a.x1))
    dy = max(0.0, max(a.y0 - b.y1, b.y0 - a.y1))
    return math.hypot(dx, dy)


def _load_page_bgr(page: NormalizedPage, image_bgr: np.ndarray | None) -> np.ndarray:
    if image_bgr is not None:
        if image_bgr.size == 0:
            raise ValueError("Provided image_bgr array is empty.")
        return image_bgr
    img_path = Path(page.image_path)
    loaded = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    if loaded is None or loaded.size == 0:
        raise FileNotFoundError(f"Could not load normalized page image from {page.image_path!r}.")
    return loaded


def _extract_table_grid_mask(image_bgr: np.ndarray) -> np.ndarray:
    if image_bgr.ndim == 2:
        gray = image_bgr.copy()
    elif image_bgr.ndim == 3 and image_bgr.shape[2] == 4:
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGRA2GRAY)
    else:
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)

    # Normalize dark-background blueprints to dark-lines-on-light-background.
    if float(np.median(gray)) < 128.0:
        gray = cv2.bitwise_not(gray)

    h, w = gray.shape[:2]
    inv = cv2.bitwise_not(gray)
    binary = cv2.adaptiveThreshold(
        inv,
        255,
        cv2.ADAPTIVE_THRESH_MEAN_C,
        cv2.THRESH_BINARY,
        15,
        -2,
    )

    h_len = max(25, min(60, w // 45))
    v_len = max(25, min(60, h // 45))
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))

    horiz = cv2.dilate(cv2.erode(binary, h_kernel), h_kernel)
    vert = cv2.dilate(cv2.erode(binary, v_kernel), v_kernel)
    grid = cv2.bitwise_or(horiz, vert)
    return cv2.morphologyEx(grid, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))


def _collect_direct_child_areas(
    idx: int,
    contours: tuple[np.ndarray, ...] | list[np.ndarray],
    hierarchy: np.ndarray,
) -> list[float]:
    areas: list[float] = []
    child_idx = int(hierarchy[idx][2])
    while child_idx != -1:
        _, _, cw, ch = cv2.boundingRect(contours[child_idx])
        if cw >= 12 and ch >= 10:
            area = float(cv2.contourArea(contours[child_idx]))
            if area >= 150.0:
                areas.append(area)
        child_idx = int(hierarchy[child_idx][0])
    return areas


def _find_candidate_table_boxes(image_bgr: np.ndarray) -> list[BBoxPx]:
    grid = _extract_table_grid_mask(image_bgr)
    contours, hierarchy = cv2.findContours(grid, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None or len(contours) == 0:
        return []

    img_h, img_w = grid.shape[:2]
    hier = hierarchy[0]
    candidates: list[BBoxPx] = []

    for idx, cnt in enumerate(contours):
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw < _MIN_TABLE_WIDTH_PX or ch < _MIN_TABLE_HEIGHT_PX:
            continue
        bbox_area = float(cw * ch)
        if bbox_area < _MIN_TABLE_AREA_PX:
            continue
        aspect = cw / float(ch)
        if aspect < 0.08 or aspect > 15.0:
            continue

        contour_area = float(cv2.contourArea(cnt))
        if contour_area / bbox_area < 0.78:
            continue

        child_areas = _collect_direct_child_areas(idx, contours, hier)
        if len(child_areas) < 2:
            continue
        # Reject outer sheet borders wrapping a single huge background hole or sparse plan frame.
        if max(child_areas) / bbox_area > 0.80:
            continue
        if sum(child_areas) / bbox_area < 0.30:
            continue
        if cw >= 0.96 * img_w and ch >= 0.96 * img_h and len(child_areas) < 4:
            continue

        candidates.append(
            BBoxPx(
                x0=float(x),
                y0=float(y),
                x1=float(x + cw),
                y1=float(y + ch),
            )
        )

    # Keep outer table frames and deduplicate nested cell boxes inside them.
    candidates.sort(key=lambda b: b.area, reverse=True)
    kept: list[BBoxPx] = []
    for cand in candidates:
        is_nested = False
        for outer in kept:
            inter = _intersection_box(cand, outer)
            if inter is None:
                continue
            inter_area = (inter[2] - inter[0]) * (inter[3] - inter[1])
            if (cand.area > 0.0 and inter_area / cand.area >= 0.70) or bbox_iou(cand, outer) >= 0.50:
                is_nested = True
                break
        if not is_nested:
            kept.append(cand)

    return kept


def _eligible_anchor_blocks(bbox: BBoxPx, text_blocks: list[TextBlock]) -> list[tuple[float, TextBlock]]:
    max_prox = max(150.0, 0.20 * max(bbox.width, bbox.height))
    above_limit = max(180.0, 0.25 * bbox.height)
    below_limit = max(120.0, 0.15 * bbox.height)
    x_pad = 100.0

    matches: list[tuple[float, TextBlock]] = []
    for tb in text_blocks:
        if not tb.text.strip():
            continue
        tb_box = tb.bbox_px
        dist = _bbox_distance(bbox, tb_box)
        horiz_near = tb_box.x1 >= (bbox.x0 - x_pad) and tb_box.x0 <= (bbox.x1 + x_pad)
        above_ok = horiz_near and tb_box.y1 <= bbox.y0 + 20.0 and (bbox.y0 - tb_box.y1) <= above_limit
        below_ok = horiz_near and tb_box.y0 >= bbox.y1 - 20.0 and (tb_box.y0 - bbox.y1) <= below_limit

        if dist == 0.0:
            matches.append((0.0, tb))
        elif above_ok:
            matches.append((dist, tb))
        elif below_ok:
            # Prefer titles above/inside over captions below so stacked tables don't steal headers.
            matches.append((dist + 60.0, tb))
        elif dist <= max_prox:
            matches.append((dist + 40.0, tb))

    matches.sort(key=lambda item: item[0])
    return matches


def _classify_table_anchor(
    bbox: BBoxPx,
    text_blocks: list[TextBlock],
    sheet_role: SheetRole,
) -> tuple[ScheduleKind, float, str, bool]:
    """Return (schedule_kind, confidence, anchor_text, is_labeled_plan_only)."""
    eligible = _eligible_anchor_blocks(bbox, text_blocks)

    best_primary: tuple[float, ScheduleKind, str] | None = None
    best_secondary: tuple[float, ScheduleKind, str] | None = None
    generic_anchor = ""
    has_plan_label = False

    for dist, tb in eligible:
        text = tb.text.strip()
        if _PLAN_TITLE_RE.search(text):
            has_plan_label = True
        if not generic_anchor and _GENERIC_SCHEDULE_RE.search(text):
            generic_anchor = text

        for kind, pattern in _SCHEDULE_PRIMARY_PATTERNS:
            if pattern.search(text):
                if best_primary is None or dist < best_primary[0]:
                    best_primary = (dist, kind, text)
                break

        for kind, pattern in _SCHEDULE_SECONDARY_PATTERNS:
            if pattern.search(text):
                if best_secondary is None or dist < best_secondary[0]:
                    best_secondary = (dist, kind, text)
                break

    if best_primary is not None:
        return best_primary[1], 0.95, best_primary[2], False
    if best_secondary is not None:
        return best_secondary[1], 0.75, best_secondary[2], False
    if generic_anchor:
        return ScheduleKind.FALLBACK_SCHEDULE, 0.60, generic_anchor, False

    if has_plan_label:
        return ScheduleKind.FALLBACK_SCHEDULE, 0.0, "", True

    if sheet_role == SheetRole.FOUNDATION_PLAN:
        return ScheduleKind.FOOTING_SCHEDULE, 0.55, "", False
    if sheet_role == SheetRole.STAIRCASE_DETAIL:
        return ScheduleKind.STAIRCASE_SCHEDULE, 0.55, "", False

    return ScheduleKind.FALLBACK_SCHEDULE, 0.45, "", False


def detect_table_regions(
    page: NormalizedPage,
    image_bgr: np.ndarray | None = None,
) -> list[TableRegion]:
    """Detect schedule table regions via OpenCV RETR_TREE contours and text anchors."""
    bgr = _load_page_bgr(page, image_bgr)
    candidate_boxes = _find_candidate_table_boxes(bgr)
    if not candidate_boxes:
        return []

    classified: list[tuple[BBoxPx, ScheduleKind, float, str]] = []
    for box in candidate_boxes:
        kind, conf, anchor_text, is_labeled_plan = _classify_table_anchor(
            box, page.text_blocks, page.sheet_role
        )
        if is_labeled_plan:
            continue
        classified.append((box, kind, conf, anchor_text))

    classified.sort(key=lambda item: (round(item[0].y0, 1), round(item[0].x0, 1)))
    return [
        TableRegion(
            region_id=f"p{page.page_number}_tbl_{idx:02d}",
            source_file=page.source_file,
            page_number=page.page_number,
            bbox_px=box,
            schedule_kind=kind,
            confidence=conf,
            anchor_text=anchor_text,
        )
        for idx, (box, kind, conf, anchor_text) in enumerate(classified, start=1)
    ]


def _normalize_slab_unit(raw_unit: str | None, default_unit: str | None) -> str:
    if raw_unit:
        u = raw_unit.strip().lower()
        if u in {"mm", "cm", "m"}:
            return u
        if u in {"in", "inch", "inches"}:
            return "in"
        if u == '"':
            return '"'
    if default_unit in {"mm", "cm", "m"}:
        return default_unit
    return ""


def _extract_concrete_grade(prioritized: list[str]) -> str | None:
    concrete_lines = [t for t in prioritized if _CONCRETE_LINE_RE.search(t)]
    concrete_set = set(id(t) for t in concrete_lines)
    grade_lines = [
        t for t in prioritized if id(t) not in concrete_set and _GRADE_LINE_RE.search(t)
    ]
    grade_set = set(id(t) for t in grade_lines)
    other_lines = [
        t for t in prioritized if id(t) not in concrete_set and id(t) not in grade_set
    ]

    for group in (concrete_lines, grade_lines, other_lines):
        for text in group:
            for m_conc in _CONCRETE_GRADE_RE.finditer(text):
                if _FASTENER_SUFFIX_RE.match(text[m_conc.end():]):
                    continue
                return f"M{m_conc.group(1)}"
            m_alt = _ALT_CONCRETE_RE.search(text)
            if m_alt:
                return re.sub(r"\s+", " ", m_alt.group(1).strip())
    return None


def _extract_default_unit_note(prioritized: list[str]) -> str | None:
    best: tuple[int, int, int, int, str] | None = None
    for line_idx, text in enumerate(prioritized):
        if _ALL_DIMS_NOTE_RE.search(text):
            tier = 0
        elif _ANY_DIMS_NOTE_RE.search(text):
            tier = 1
        else:
            tier = 2
        for pat_idx, (unit_name, pattern) in enumerate(_UNIT_NOTE_PATTERNS):
            match = pattern.search(text)
            if match is None:
                continue
            cand = (tier, match.start(1), line_idx, pat_idx, unit_name)
            if best is None or cand < best:
                best = cand
    return best[4] if best is not None else None


def resolve_sheet_defaults(page: NormalizedPage) -> dict[str, str]:
    """Extract sheet-level concrete_grade, steel_grade, default_unit, and slab_thickness."""
    defaults: dict[str, str] = {}
    texts = [tb.text.strip() for tb in page.text_blocks if tb.text.strip()]
    if not texts:
        return defaults

    # Prioritize general notes / specification lines over arbitrary drawing tags.
    note_keywords = re.compile(
        r"\b(?:GENERAL|NOTES?|CONCRETE|GRADE|STEEL|REINFORCEMENT|DIMENSIONS?|UNITS?|SLAB|THICK)\b",
        re.IGNORECASE,
    )
    prioritized = sorted(texts, key=lambda t: (0 if note_keywords.search(t) else 1))

    concrete_grade = _extract_concrete_grade(prioritized)
    if concrete_grade is not None:
        defaults["concrete_grade"] = concrete_grade

    for text in prioritized:
        if "steel_grade" not in defaults:
            m_steel = _STEEL_GRADE_RE.search(text)
            if m_steel:
                suffix = "D" if m_steel.group(2) else ""
                defaults["steel_grade"] = f"Fe{m_steel.group(1)}{suffix}"
            else:
                m_alt_steel = _ALT_STEEL_RE.search(text)
                if m_alt_steel:
                    defaults["steel_grade"] = f"Grade {m_alt_steel.group(1)}"
        if "steel_grade" in defaults:
            break

    unit_note = _extract_default_unit_note(prioritized)
    if unit_note is not None:
        defaults["default_unit"] = unit_note

    if "default_unit" not in defaults:
        unit_counts: dict[str, int] = {}
        for text in texts:
            tag = detect_unit_tag(text)
            if tag is not None:
                unit_counts[tag] = unit_counts.get(tag, 0) + 1
        if unit_counts:
            defaults["default_unit"] = max(unit_counts.items(), key=lambda kv: kv[1])[0]

    default_unit = defaults.get("default_unit")
    for text in prioritized:
        for pattern in _SLAB_THICK_PATTERNS:
            m_slab = pattern.search(text)
            if m_slab:
                val = m_slab.group(1)
                unit = _normalize_slab_unit(m_slab.group(2), default_unit)
                if unit == '"':
                    defaults["slab_thickness"] = f'{val}"'
                elif unit:
                    defaults["slab_thickness"] = f"{val} {unit}"
                else:
                    defaults["slab_thickness"] = val
                return defaults

    return defaults


def compute_plan_bbox(
    width_px: int,
    height_px: int,
    table_regions: list[TableRegion],
) -> BBoxPx | None:
    """Compute the largest complementary axis-aligned PLAN bbox excluding all table regions."""
    if width_px <= 0 or height_px <= 0:
        raise ValueError(f"Page dimensions must be positive, got {width_px}x{height_px}.")

    w_f = float(width_px)
    h_f = float(height_px)
    if not table_regions:
        return BBoxPx(x0=0.0, y0=0.0, x1=w_f, y1=h_f)

    clipped: list[BBoxPx] = []
    xs_set: set[float] = {0.0, w_f}
    ys_set: set[float] = {0.0, h_f}
    for region in table_regions:
        bx = region.bbox_px
        x0 = max(0.0, min(w_f, bx.x0))
        y0 = max(0.0, min(h_f, bx.y0))
        x1 = max(0.0, min(w_f, bx.x1))
        y1 = max(0.0, min(h_f, bx.y1))
        if x1 > x0 and y1 > y0:
            clipped.append(BBoxPx(x0=x0, y0=y0, x1=x1, y1=y1))
            xs_set.update((x0, x1))
            ys_set.update((y0, y1))

    if not clipped:
        return BBoxPx(x0=0.0, y0=0.0, x1=w_f, y1=h_f)

    xs = sorted(xs_set)
    ys = sorted(ys_set)
    n_rows = len(ys) - 1
    n_cols = len(xs) - 1

    blocked = [[False] * n_cols for _ in range(n_rows)]
    for r in range(n_rows):
        cy = 0.5 * (ys[r] + ys[r + 1])
        for c in range(n_cols):
            cx = 0.5 * (xs[c] + xs[c + 1])
            for tbl in clipped:
                if tbl.x0 <= cx <= tbl.x1 and tbl.y0 <= cy <= tbl.y1:
                    blocked[r][c] = True
                    break

    best_area = 0.0
    best_bbox: BBoxPx | None = None

    for r0 in range(n_rows):
        col_free = [True] * n_cols
        for r1 in range(r0, n_rows):
            for c in range(n_cols):
                if blocked[r1][c]:
                    col_free[c] = False

            span_h = ys[r1 + 1] - ys[r0]
            run_start: int | None = None
            for c in range(n_cols + 1):
                is_free = c < n_cols and col_free[c]
                if is_free and run_start is None:
                    run_start = c
                elif not is_free and run_start is not None:
                    span_w = xs[c] - xs[run_start]
                    area = span_w * span_h
                    if area > best_area:
                        best_area = area
                        best_bbox = BBoxPx(
                            x0=xs[run_start],
                            y0=ys[r0],
                            x1=xs[c],
                            y1=ys[r1 + 1],
                        )
                    run_start = None

    if best_bbox is None:
        return None
    if (
        best_bbox.width < _MIN_PLAN_EDGE_PX
        or best_bbox.height < _MIN_PLAN_EDGE_PX
        or best_bbox.area < _MIN_PLAN_AREA_FRACTION * (w_f * h_f)
    ):
        return None
    return best_bbox


def _axis_windows(start: float, end: float, size: int, stride_px: int) -> list[tuple[float, float]]:
    if end - start <= float(size):
        return [(start, end)]
    windows: list[tuple[float, float]] = []
    cur = start
    while True:
        w_end = min(end, cur + float(size))
        windows.append((cur, w_end))
        if w_end >= end:
            break
        cur += float(stride_px)
    return windows


def generate_plan_tiles(
    page_number: int,
    source_file: str,
    plan_bbox: BBoxPx,
    tile_size: int = DEFAULT_TILE_SIZE,
    overlap_ratio: float = DEFAULT_OVERLAP_RATIO,
) -> list[PlanTile]:
    """Slice plan_bbox into <= tile_size x tile_size tiles with explicit overlap_bands_px."""
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if tile_size <= 0:
        raise ValueError(f"tile_size must be > 0, got {tile_size}")
    if not (0.0 <= overlap_ratio < 1.0):
        raise ValueError(f"overlap_ratio must be in [0.0, 1.0), got {overlap_ratio}")
    if plan_bbox.width <= 0.0 or plan_bbox.height <= 0.0:
        return []

    overlap_px = int(round(tile_size * overlap_ratio))
    stride_px = max(1, tile_size - overlap_px)

    x_windows = _axis_windows(plan_bbox.x0, plan_bbox.x1, tile_size, stride_px)
    y_windows = _axis_windows(plan_bbox.y0, plan_bbox.y1, tile_size, stride_px)

    grid: list[list[BBoxPx]] = [
        [
            BBoxPx(x0=x0, y0=y0, x1=x1, y1=y1)
            for (x0, x1) in x_windows
        ]
        for (y0, y1) in y_windows
    ]

    n_rows = len(grid)
    n_cols = len(grid[0]) if n_rows else 0
    tiles: list[PlanTile] = []

    for r in range(n_rows):
        for c in range(n_cols):
            tile_box = grid[r][c]
            bands: list[BBoxPx] = []
            for dr, dc in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nr, nc = r + dr, c + dc
                if 0 <= nr < n_rows and 0 <= nc < n_cols:
                    inter = _intersection_box(tile_box, grid[nr][nc])
                    if inter is not None:
                        bands.append(BBoxPx(x0=inter[0], y0=inter[1], x1=inter[2], y1=inter[3]))
            tiles.append(
                PlanTile(
                    tile_id=f"p{page_number}_r{r:02d}_c{c:02d}",
                    source_file=source_file,
                    page_number=page_number,
                    bbox_px=tile_box,
                    overlap_bands_px=bands,
                )
            )

    return tiles
