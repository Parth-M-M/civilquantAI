"""Stage 1 VLM extraction orchestrator (Pass 1A/1B/1C), checkpoints, and offline fallbacks."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

from app.classifier import (
    bbox_iou,
    compute_plan_bbox,
    generate_plan_tiles,
    resolve_sheet_defaults,
)
from app.models import (
    BBoxPx,
    ElementType,
    IngestPacketResult,
    InternalRowState,
    NormalizedPage,
    PageKind,
    PlanTile,
    ScheduleKind,
    SheetRole,
    StatusFlag,
    TableRegion,
    TextBlock,
)
from app.units import detect_unit_tag

SHX_DISCOVERY_MIN_KINDS: int = 3
SHX_MERGE_IOU_THRESHOLD: float = 0.35
DEFAULT_DEDUP_IOU_THRESHOLD: float = 0.25
DEFAULT_DEDUP_CENTER_DIST_PX: float = 30.0

_PROMPTS_DIR: Path = Path(__file__).resolve().parents[1] / "prompts"

_SCHEDULE_DISPATCH: dict[ScheduleKind, tuple[str, ElementType]] = {
    ScheduleKind.BEAM_SCHEDULE: ("stage1_beam_schedule", ElementType.BEAM),
    ScheduleKind.SLAB_SCHEDULE: ("stage1_slab_schedule", ElementType.SLAB),
    ScheduleKind.COLUMN_SCHEDULE: ("stage1_column_schedule", ElementType.COLUMN),
    ScheduleKind.FOOTING_SCHEDULE: ("stage1_footing_schedule", ElementType.FOOTING),
    ScheduleKind.STAIRCASE_SCHEDULE: ("stage1_staircase_schedule", ElementType.STAIRCASE),
    ScheduleKind.SHEAR_WALL_SCHEDULE: ("stage1_shear_wall_schedule", ElementType.SHEAR_WALL),
    ScheduleKind.FALLBACK_SCHEDULE: ("stage1_fallback_schedule", ElementType.BEAM),
}

_UNIT_ALIASES: dict[str, str] = {
    "mm": "mm",
    "millimeter": "mm",
    "millimeters": "mm",
    "millimetre": "mm",
    "millimetres": "mm",
    "cm": "cm",
    "centimeter": "cm",
    "centimeters": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "ft_in": "ft_in",
    "ft-in": "ft_in",
    "ft/in": "ft_in",
    "imperial": "ft_in",
    "ft": "ft_in",
    "feet": "ft_in",
    "foot": "ft_in",
    "in": "ft_in",
    "inch": "ft_in",
    "inches": "ft_in",
}

_TYPICAL_TAG_RE = re.compile(r"\btyp(?:ical)?\.?\b|\b(\d+)\s*nos?\.?\b", re.IGNORECASE)
_NOS_COUNT_RE = re.compile(r"\b(\d+)\s*nos?\.?\b", re.IGNORECASE)
_TYP_SUFFIX_STRIP_RE = re.compile(
    r"\s*(?:\([^)]*(?:typ|nos)[^)]*\)|\btyp(?:ical)?\.?\b|\b\d+\s*nos?\.?\b).*$",
    re.IGNORECASE,
)

_MARK_RE = re.compile(
    r"\b((?:FB|GB|PB|LB|RB|TB|MB|CB|SW|ST|CF|PF|B|S|C|F|W|P)[- ]?\d+[A-Z]?)\b",
    re.IGNORECASE,
)
_HEADER_WORDS_RE = re.compile(
    r"^\s*(?:MARK|SL\.?\s*NO|SR\.?\s*NO|BEAM\s*(?:NO|MARK|ID)|COLUMN\s*(?:NO|MARK|ID)|"
    r"SLAB\s*(?:NO|MARK|ID)|FOOTING\s*(?:NO|MARK|ID)|SIZE|WIDTH|DEPTH|THICKNESS|"
    r"MAIN\s+BARS?|STIRRUPS?|TIES|REMARKS?|SCHEDULE)\b",
    re.IGNORECASE,
)
_DIM_TOKEN_PAT = (
    r"(?:"
    r"\d+'\s*-?\s*\d+(?:\s+\d+/\d+)?(?:\"|\bin\b)?"
    r"|\d+'"
    r"|\d+(?:\.\d+)?(?:\s*[-\s]\s*\d+/\d+)?(?:\s*(?:mm|cm|m|in|ft)\b|\s*\")?"
    r")"
)
_DIM_PAIR_RE = re.compile(
    rf"({_DIM_TOKEN_PAT})\s*[xX\u00d7]\s*({_DIM_TOKEN_PAT})(?:\s*[xX\u00d7]\s*({_DIM_TOKEN_PAT}))?",
    re.IGNORECASE,
)
_SINGLE_DIM_RE = re.compile(
    r"""(\d+'\s*-?\s*\d+(?:\s+\d+/\d+)?"|\d+(?:\.\d+)?\s*(?:(?:mm|cm|m|ft|in)\b|"))""",
    re.IGNORECASE,
)
_CONCRETE_RE = re.compile(r"\bM\s*(15|20|25|30|35|40|45|50|55|60|65|70|80)\b", re.IGNORECASE)
_STEEL_RE = re.compile(r"\bFe\s*(415|500|550|600)(D)?\b", re.IGNORECASE)
_STIRRUP_SPEC_RE = re.compile(
    r"((?:(?:\d+\s*L\s*[-\s]*)?(?:[TY#]\s*\d+|\d+(?:\.\d+)?\s*(?:mm)?)\s*)@\s*\d+(?:\.\d+)?(?:\s*(?:mm|cm|m|in|\")?\s*/\s*\d+(?:\.\d+)?)?\s*(?:mm|cm|m|in|\")?\s*(?:c/c|C/C)?)",
    re.IGNORECASE,
)
_MAIN_REBAR_RE = re.compile(
    r"(\d+\s*[-#TY]\s*\d+(?:\.\d+)?\s*(?:mm)?(?:\s*(?:bot|top|thru|extra))?(?:[^;\n]*\d+\s*[-#TY]\s*\d+(?:\.\d+)?\s*(?:mm)?(?:\s*(?:bot|top|thru|extra))?)?)",
    re.IGNORECASE,
)


class AllAiSlotsFailedError(Exception):
    """Raised when all configured AI provider slots/models have failed."""


class VlmGatewayProtocol(Protocol):
    """Protocol for Stage 1 VLM calls (implemented by Phase 3 AIFailsafeGateway)."""

    def call_vision_json(
        self,
        prompt: str,
        image_bytes: bytes,
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        ...


def load_stage1_prompt(name: str) -> str:
    """Load a Stage 1 prompt template from backend/prompts/ safely."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Prompt name must be a non-empty string.")
    cleaned = name.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        raise ValueError(f"Unsafe prompt template name: {name!r}")

    filename = cleaned if cleaned.endswith(".txt") else f"{cleaned}.txt"
    prompts_root = _PROMPTS_DIR.resolve()
    candidate = (prompts_root / filename).resolve()
    if not candidate.is_relative_to(prompts_root):
        raise ValueError(f"Prompt path escapes prompts directory: {name!r}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Stage 1 prompt template not found: {candidate}")
    return candidate.read_text(encoding="utf-8")


def _normalize_unit_name(raw_unit: str | None) -> str | None:
    if not isinstance(raw_unit, str):
        return None
    key = raw_unit.strip().lower().replace(" ", "_")
    return _UNIT_ALIASES.get(key)


def _resolve_source_unit(
    raw_unit: str | None,
    dims: Sequence[str],
    default_unit: str | None = None,
) -> str:
    for dim in dims:
        if dim:
            tag = detect_unit_tag(dim)
            if tag is not None:
                return tag
    normalized = _normalize_unit_name(raw_unit)
    if normalized is not None:
        return normalized
    normalized_default = _normalize_unit_name(default_unit)
    if normalized_default is not None:
        return normalized_default
    return "mm"


def _parse_element_type(raw_val: Any, default: ElementType) -> ElementType:
    if isinstance(raw_val, ElementType):
        return raw_val
    if isinstance(raw_val, str) and raw_val.strip():
        token = raw_val.strip().upper().replace("-", "_").replace(" ", "_")
        aliases = {
            "SHEARWALL": "SHEAR_WALL",
            "WALL": "SHEAR_WALL",
            "STAIR": "STAIRCASE",
            "STAIRS": "STAIRCASE",
        }
        token = aliases.get(token, token)
        try:
            return ElementType(token)
        except ValueError:
            pass
    return default


def _infer_element_type_from_mark(mark: str, default: ElementType) -> ElementType:
    upper = mark.strip().upper()
    if upper.startswith("SW"):
        return ElementType.SHEAR_WALL
    if upper.startswith("ST"):
        return ElementType.STAIRCASE
    if upper.startswith(("FB", "GB", "PB", "LB", "RB", "TB", "MB", "CB", "B")):
        return ElementType.BEAM
    if upper.startswith("S"):
        return ElementType.SLAB
    if upper.startswith(("CF", "PF", "F")):
        return ElementType.FOOTING
    if upper.startswith("C"):
        return ElementType.COLUMN
    return default


def _parse_schedule_kind(raw_val: Any) -> ScheduleKind:
    if isinstance(raw_val, ScheduleKind):
        return raw_val
    if isinstance(raw_val, str) and raw_val.strip():
        token = raw_val.strip().upper().replace("-", "_").replace(" ", "_")
        try:
            return ScheduleKind(token)
        except ValueError:
            pass
    return ScheduleKind.FALLBACK_SCHEDULE


def _parse_bbox_value(
    raw_bbox: Any,
    max_w: float,
    max_h: float,
) -> BBoxPx | None:
    if raw_bbox is None:
        return None
    try:
        if isinstance(raw_bbox, BBoxPx):
            x0, y0, x1, y1 = raw_bbox.x0, raw_bbox.y0, raw_bbox.x1, raw_bbox.y1
        elif isinstance(raw_bbox, dict):
            x0 = float(raw_bbox["x0"])
            y0 = float(raw_bbox["y0"])
            x1 = float(raw_bbox["x1"])
            y1 = float(raw_bbox["y1"])
        elif isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            x0, y0, x1, y1 = (float(v) for v in raw_bbox)
        else:
            return None
    except (KeyError, TypeError, ValueError):
        return None

    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    cx0 = max(0.0, min(max_w, min(x0, x1)))
    cy0 = max(0.0, min(max_h, min(y0, y1)))
    cx1 = max(0.0, min(max_w, max(x0, x1)))
    cy1 = max(0.0, min(max_h, max(y0, y1)))
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    return BBoxPx(x0=cx0, y0=cy0, x1=cx1, y1=cy1)


def _translate_tile_bbox(
    raw_bbox: Any,
    tile: PlanTile,
    page_w: float,
    page_h: float,
    is_global: bool = False,
) -> BBoxPx:
    parsed = _parse_bbox_value(raw_bbox, max_w=page_w, max_h=page_h)
    if parsed is None:
        return tile.bbox_px

    if is_global:
        return parsed

    tb = tile.bbox_px
    # Already page-global if coordinates extend past tile dimensions while fitting inside tile_bbox.
    already_global = (
        (parsed.x1 > tb.width + 1.0 or parsed.y1 > tb.height + 1.0)
        and parsed.x0 >= tb.x0 - 1.0
        and parsed.y0 >= tb.y0 - 1.0
        and parsed.x1 <= tb.x1 + 1.0
        and parsed.y1 <= tb.y1 + 1.0
    )
    if already_global:
        return parsed

    gx0 = max(tb.x0, min(page_w, tb.x0 + parsed.x0))
    gy0 = max(tb.y0, min(page_h, tb.y0 + parsed.y0))
    gx1 = max(gx0, min(page_w, tb.x0 + parsed.x1))
    gy1 = max(gy0, min(page_h, tb.y0 + parsed.y1))
    if gx1 <= gx0 or gy1 <= gy0:
        return tile.bbox_px
    return BBoxPx(x0=gx0, y0=gy0, x1=gx1, y1=gy1)


def _detect_typical_tag(raw_item: dict[str, Any], mark: str) -> tuple[bool, str]:
    candidates = [
        mark,
        str(raw_item.get("raw_tag") or ""),
        str(raw_item.get("tag_text") or ""),
        str(raw_item.get("raw_text") or ""),
        str(raw_item.get("annotation") or ""),
    ]
    is_typ = bool(raw_item.get("is_typical", False))
    nos_count = ""
    for text in candidates:
        if text and _TYPICAL_TAG_RE.search(text):
            is_typ = True
        if text and not nos_count:
            m_nos = _NOS_COUNT_RE.search(text)
            if m_nos:
                nos_count = m_nos.group(1)

    raw_count = str(raw_item.get("plan_count") or "").strip()
    if raw_count and raw_count != "1":
        return is_typ, raw_count
    if nos_count:
        return is_typ, nos_count
    return is_typ, raw_count or "1"


def _str_field(raw: dict[str, Any], key: str, default: str = "") -> str:
    val = raw.get(key)
    if val is None:
        return default
    return str(val).strip()


def _safe_confidence(raw_val: Any, default: float = 0.9) -> float:
    try:
        val = float(raw_val)
        if math.isfinite(val):
            return max(0.0, min(1.0, val))
    except (TypeError, ValueError):
        pass
    return default


def _load_page_bgr(page: NormalizedPage) -> np.ndarray:
    img = cv2.imread(str(page.image_path), cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise FileNotFoundError(f"Could not load normalized page image from {page.image_path!r}.")
    return img


def _encode_png(image_bgr: np.ndarray, bbox: BBoxPx | None = None) -> bytes:
    target = image_bgr
    if bbox is not None:
        h, w = image_bgr.shape[:2]
        x0 = max(0, min(w - 1, int(math.floor(bbox.x0))))
        y0 = max(0, min(h - 1, int(math.floor(bbox.y0))))
        x1 = max(x0 + 1, min(w, int(math.ceil(bbox.x1))))
        y1 = max(y0 + 1, min(h, int(math.ceil(bbox.y1))))
        target = image_bgr[y0:y1, x0:x1]
    ok, buf = cv2.imencode(".png", target)
    if not ok:
        raise RuntimeError("Failed to encode image crop as PNG.")
    return buf.tobytes()


def _boxes_intersect(a: BBoxPx, b: BBoxPx) -> bool:
    return min(a.x1, b.x1) > max(a.x0, b.x0) and min(a.y1, b.y1) > max(a.y0, b.y0)


def _base_mark(mark: str) -> str:
    cleaned = _TYP_SUFFIX_STRIP_RE.sub("", mark.strip()).strip()
    return re.sub(r"\s+", " ", cleaned).upper()


def _marks_compatible(mark_a: str, mark_b: str) -> bool:
    ba = _base_mark(mark_a)
    bb = _base_mark(mark_b)
    if not ba or not bb:
        return True
    return ba == bb


def _row_completeness_score(row: InternalRowState) -> tuple[float, int]:
    populated = sum(
        1
        for val in (
            row.mark,
            row.width,
            row.depth_or_thick,
            row.span_or_length,
            row.breadth,
            row.main_rebar_spec,
            row.stirrup_or_tie_spec,
        )
        if val.strip()
    )
    return (row.confidence, populated)


def _merge_two_rows(primary: InternalRowState, secondary: InternalRowState) -> InternalRowState:
    if _row_completeness_score(secondary) > _row_completeness_score(primary):
        keep, drop = secondary, primary
    else:
        keep, drop = primary, secondary

    updates: dict[str, Any] = {}
    for attr in (
        "mark",
        "zone_or_level",
        "width",
        "depth_or_thick",
        "span_or_length",
        "breadth",
        "concrete_grade",
        "steel_grade",
        "main_rebar_spec",
        "dist_or_sec_rebar_spec",
        "stirrup_or_tie_spec",
    ):
        if not getattr(keep, attr).strip() and getattr(drop, attr).strip():
            updates[attr] = getattr(drop, attr)

    if StatusFlag.TYPICAL_TAG_MULTIPLIER in (keep.status_flag, drop.status_flag):
        updates["status_flag"] = StatusFlag.TYPICAL_TAG_MULTIPLIER
    if keep.plan_count == "1" and drop.plan_count not in {"", "1"}:
        updates["plan_count"] = drop.plan_count

    merged_meta = dict(keep.raw_metadata)
    tile_ids: list[str] = []
    for src in (keep, drop):
        tid = src.raw_metadata.get("tile_id")
        if tid and tid not in tile_ids:
            tile_ids.append(str(tid))
        for prev_tid in src.raw_metadata.get("merged_tile_ids", []):
            if prev_tid not in tile_ids:
                tile_ids.append(str(prev_tid))
    if tile_ids:
        merged_meta["merged_tile_ids"] = tile_ids
    updates["raw_metadata"] = merged_meta
    return keep.model_copy(update=updates)


def _tile_id_set(det: InternalRowState) -> set[str]:
    ids: set[str] = set()
    tid = det.raw_metadata.get("tile_id")
    if isinstance(tid, str) and tid:
        ids.add(tid)
    for prev_tid in det.raw_metadata.get("merged_tile_ids", []):
        if isinstance(prev_tid, str) and prev_tid:
            ids.add(prev_tid)
    return ids


def dedup_plan_detections(
    detections: list[InternalRowState],
    tiles: list[PlanTile],
    iou_threshold: float = DEFAULT_DEDUP_IOU_THRESHOLD,
    center_dist_px: float = DEFAULT_DEDUP_CENTER_DIST_PX,
) -> list[InternalRowState]:
    """Deduplicate cross-tile Pass 1C detections strictly inside tile overlap bands."""
    if len(detections) <= 1 or not tiles:
        return list(detections)

    bands_by_tile: dict[str, list[BBoxPx]] = {t.tile_id: t.overlap_bands_px for t in tiles}
    all_bands: list[BBoxPx] = [band for tile in tiles for band in tile.overlap_bands_px]
    if not all_bands:
        return list(detections)

    def _bands_for(det: InternalRowState) -> list[BBoxPx]:
        tids = _tile_id_set(det)
        matched = [b for tid in tids if tid in bands_by_tile for b in bands_by_tile[tid]]
        return matched if tids else all_bands

    def _share_overlap_band(a: InternalRowState, b: InternalRowState) -> bool:
        if a.bbox_px is None or b.bbox_px is None:
            return False
        tids_a = _tile_id_set(a)
        tids_b = _tile_id_set(b)
        if tids_a and tids_b and (tids_a & tids_b):
            return False
        bands_a = [band for band in _bands_for(a) if _boxes_intersect(a.bbox_px, band)]
        if not bands_a:
            return False
        bands_b = [band for band in _bands_for(b) if _boxes_intersect(b.bbox_px, band)]
        if not bands_b:
            return False
        return any(_boxes_intersect(ba, bb) for ba in bands_a for bb in bands_b)

    kept: list[InternalRowState] = []
    for det in detections:
        matched_idx: int | None = None
        for idx, existing in enumerate(kept):
            if existing.source_file != det.source_file or existing.page_number != det.page_number:
                continue
            if existing.element_type != det.element_type:
                continue
            if not _marks_compatible(existing.mark, det.mark):
                continue
            if not _share_overlap_band(existing, det):
                continue
            assert existing.bbox_px is not None and det.bbox_px is not None
            iou = bbox_iou(existing.bbox_px, det.bbox_px)
            cx_e, cy_e = existing.bbox_px.center
            cx_d, cy_d = det.bbox_px.center
            dist = math.hypot(cx_e - cx_d, cy_e - cy_d)
            if iou >= iou_threshold or dist <= center_dist_px:
                matched_idx = idx
                break

        if matched_idx is not None:
            kept[matched_idx] = _merge_two_rows(kept[matched_idx], det)
        else:
            kept.append(det)

    return kept


def _checkpoint_file(checkpoint_dir: Path, packet_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", packet_id).strip("_") or "packet"
    return checkpoint_dir / f"stage1_{safe_id}.json"


def _load_checkpoint(checkpoint_dir: Path | None, packet_id: str) -> dict[str, Any]:
    empty: dict[str, Any] = {"packet_id": packet_id, "pass1a": {}, "pass1b": {}, "pass1c": {}}
    if checkpoint_dir is None:
        return empty
    path = _checkpoint_file(checkpoint_dir, packet_id)
    if not path.is_file():
        return empty
    data = json.loads(path.read_text(encoding="utf-8"))
    for section in ("pass1a", "pass1b", "pass1c"):
        data.setdefault(section, {})
    return data


def _save_checkpoint(checkpoint_dir: Path | None, packet_id: str, state: dict[str, Any]) -> None:
    if checkpoint_dir is None:
        return
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    target = _checkpoint_file(checkpoint_dir, packet_id)
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, target)


def _merge_discovered_regions(
    existing: list[TableRegion],
    discovered: list[TableRegion],
    iou_threshold: float = SHX_MERGE_IOU_THRESHOLD,
) -> list[TableRegion]:
    merged = list(existing)
    for cand in discovered:
        if any(bbox_iou(cand.bbox_px, cur.bbox_px) >= iou_threshold for cur in merged):
            continue
        merged.append(cand)
    return merged


def _build_pass1b_row(
    raw_row: dict[str, Any],
    idx: int,
    page: NormalizedPage,
    region: TableRegion,
    default_etype: ElementType,
    sheet_defaults: dict[str, str],
) -> InternalRowState:
    mark = _str_field(raw_row, "mark")
    etype = _parse_element_type(raw_row.get("element_type"), default_etype)
    if region.schedule_kind == ScheduleKind.FALLBACK_SCHEDULE and not raw_row.get("element_type") and mark:
        etype = _infer_element_type_from_mark(mark, etype)

    width = _str_field(raw_row, "width")
    depth = _str_field(raw_row, "depth_or_thick")
    span = _str_field(raw_row, "span_or_length")
    breadth = _str_field(raw_row, "breadth")
    source_unit = _resolve_source_unit(
        raw_row.get("source_unit"),
        (width, depth, span, breadth),
        sheet_defaults.get("default_unit"),
    )
    return InternalRowState(
        row_id=f"{page.source_file}:p{page.page_number}:{region.region_id}:r{idx:03d}",
        source_file=page.source_file,
        page_number=page.page_number,
        sheet_role=page.sheet_role,
        element_type=etype,
        mark=mark,
        zone_or_level=_str_field(raw_row, "zone_or_level"),
        width=width,
        depth_or_thick=depth,
        span_or_length=span,
        breadth=breadth,
        plan_count=_str_field(raw_row, "plan_count", "1") or "1",
        concrete_grade=_str_field(raw_row, "concrete_grade"),
        steel_grade=_str_field(raw_row, "steel_grade"),
        main_rebar_spec=_str_field(raw_row, "main_rebar_spec"),
        dist_or_sec_rebar_spec=_str_field(raw_row, "dist_or_sec_rebar_spec"),
        stirrup_or_tie_spec=_str_field(raw_row, "stirrup_or_tie_spec"),
        source_unit=source_unit,
        status_flag=StatusFlag.OK,
        manual_review_status="PENDING",
        bbox_px=region.bbox_px,
        confidence=_safe_confidence(raw_row.get("confidence"), 0.95),
        raw_metadata={
            "pass": "1B",
            "region_id": region.region_id,
            "schedule_kind": region.schedule_kind.value,
        },
    )


def _build_pass1c_row(
    raw_det: dict[str, Any],
    idx: int,
    page: NormalizedPage,
    tile: PlanTile,
    sheet_defaults: dict[str, str],
) -> InternalRowState:
    mark = _str_field(raw_det, "mark")
    etype = _parse_element_type(raw_det.get("element_type"), ElementType.BEAM)
    if not raw_det.get("element_type") and mark:
        etype = _infer_element_type_from_mark(mark, etype)

    width = _str_field(raw_det, "width")
    depth = _str_field(raw_det, "depth_or_thick")
    span = _str_field(raw_det, "span_or_length")
    breadth = _str_field(raw_det, "breadth")
    source_unit = _resolve_source_unit(
        raw_det.get("source_unit"),
        (width, depth, span, breadth),
        sheet_defaults.get("default_unit"),
    )
    is_typ, plan_count = _detect_typical_tag(raw_det, mark)
    status_flag = StatusFlag.TYPICAL_TAG_MULTIPLIER if is_typ else StatusFlag.PLAN_TAG_ONLY
    has_global_bbox = "global_bbox_px" in raw_det and raw_det["global_bbox_px"] is not None
    raw_bbox = raw_det["global_bbox_px"] if has_global_bbox else raw_det.get("bbox_px")
    bbox = _translate_tile_bbox(
        raw_bbox,
        tile,
        float(page.width_px),
        float(page.height_px),
        is_global=has_global_bbox,
    )
    return InternalRowState(
        row_id=f"{page.source_file}:p{page.page_number}:{tile.tile_id}:d{idx:03d}",
        source_file=page.source_file,
        page_number=page.page_number,
        sheet_role=page.sheet_role,
        element_type=etype,
        mark=mark,
        zone_or_level=_str_field(raw_det, "zone_or_level"),
        width=width,
        depth_or_thick=depth,
        span_or_length=span,
        breadth=breadth,
        plan_count=plan_count,
        concrete_grade=_str_field(raw_det, "concrete_grade"),
        steel_grade=_str_field(raw_det, "steel_grade"),
        main_rebar_spec=_str_field(raw_det, "main_rebar_spec"),
        dist_or_sec_rebar_spec=_str_field(raw_det, "dist_or_sec_rebar_spec"),
        stirrup_or_tie_spec=_str_field(raw_det, "stirrup_or_tie_spec"),
        source_unit=source_unit,
        status_flag=status_flag,
        manual_review_status="PENDING",
        bbox_px=bbox,
        confidence=_safe_confidence(raw_det.get("confidence"), 0.90),
        raw_metadata={
            "pass": "1C",
            "tile_id": tile.tile_id,
            "raw_tag": _str_field(raw_det, "raw_tag"),
        },
    )


def _propagate_trailing_dim_unit(parts: Sequence[str]) -> list[str]:
    cleaned = [p.strip() for p in parts]
    trailing_tag: str | None = None
    for part in reversed(cleaned):
        if part:
            tag = detect_unit_tag(part)
            if tag in {"mm", "cm", "m"}:
                trailing_tag = tag
            break
    if trailing_tag is None:
        return cleaned
    return [
        f"{p}{trailing_tag}" if p and detect_unit_tag(p) is None else p
        for p in cleaned
    ]


def _parse_offline_text_line(
    line_text: str,
    row_id: str,
    page: NormalizedPage,
    bbox: BBoxPx,
    default_etype: ElementType,
    sheet_defaults: dict[str, str],
    source_tag: str,
) -> InternalRowState | None:
    cleaned = re.sub(r"\s+", " ", line_text).strip()
    if not cleaned or _HEADER_WORDS_RE.match(cleaned):
        return None

    m_mark = _MARK_RE.search(cleaned)
    if not m_mark:
        return None
    mark = re.sub(r"\s+", "", m_mark.group(1).upper())
    etype = _infer_element_type_from_mark(mark, default_etype)

    width = ""
    depth = ""
    span = ""
    breadth = ""
    m_pair = _DIM_PAIR_RE.search(cleaned)
    if m_pair:
        raw_parts = [m_pair.group(1), m_pair.group(2)]
        if m_pair.group(3):
            raw_parts.append(m_pair.group(3))
        dims = _propagate_trailing_dim_unit(raw_parts)
        if len(dims) == 3:
            span, breadth, depth = dims
        else:
            width, depth = dims[0], dims[1]
    else:
        m_single = _SINGLE_DIM_RE.search(cleaned)
        if m_single:
            dim_tok = m_single.group(1).strip()
            if etype in {ElementType.SLAB, ElementType.STAIRCASE}:
                depth = dim_tok
            else:
                width = dim_tok

    concrete = ""
    m_conc = _CONCRETE_RE.search(cleaned)
    if m_conc:
        concrete = f"M{m_conc.group(1)}"
    elif sheet_defaults.get("concrete_grade"):
        concrete = sheet_defaults["concrete_grade"]

    steel = ""
    m_steel = _STEEL_RE.search(cleaned)
    if m_steel:
        steel = f"Fe{m_steel.group(1)}{'D' if m_steel.group(2) else ''}"
    elif sheet_defaults.get("steel_grade"):
        steel = sheet_defaults["steel_grade"]

    stirrup = ""
    m_st = _STIRRUP_SPEC_RE.search(cleaned)
    if m_st:
        stirrup = m_st.group(1).strip()

    main_rebar = ""
    m_rebar = _MAIN_REBAR_RE.search(cleaned)
    if m_rebar:
        cand = m_rebar.group(1).strip()
        if cand != stirrup:
            main_rebar = cand
    if (
        not main_rebar
        and etype in {
            ElementType.SLAB,
            ElementType.FOOTING,
            ElementType.STAIRCASE,
            ElementType.SHEAR_WALL,
        }
        and stirrup
    ):
        main_rebar = stirrup
        stirrup = ""

    source_unit = _resolve_source_unit(
        None,
        (width, depth, span, breadth),
        sheet_defaults.get("default_unit"),
    )
    is_typ, plan_count = _detect_typical_tag({"raw_tag": cleaned}, mark)

    return InternalRowState(
        row_id=row_id,
        source_file=page.source_file,
        page_number=page.page_number,
        sheet_role=page.sheet_role,
        element_type=etype,
        mark=mark,
        width=width,
        depth_or_thick=depth,
        span_or_length=span,
        breadth=breadth,
        plan_count=plan_count,
        concrete_grade=concrete,
        steel_grade=steel,
        main_rebar_spec=main_rebar,
        stirrup_or_tie_spec=stirrup,
        source_unit=source_unit,
        status_flag=StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
        manual_review_status="NEEDS_HUMAN_REVIEW",
        bbox_px=bbox,
        confidence=0.65,
        raw_metadata={
            "offline_source": source_tag,
            "raw_line": cleaned,
            "is_typical_tag": is_typ,
        },
    )


def _cluster_text_blocks_into_rows(blocks: list[TextBlock]) -> list[str]:
    if not blocks:
        return []
    heights = sorted(max(8.0, tb.bbox_px.height) for tb in blocks)
    y_tol = max(12.0, 0.65 * heights[len(heights) // 2])
    ordered = sorted(blocks, key=lambda tb: (tb.bbox_px.center[1], tb.bbox_px.x0))

    clusters: list[tuple[float, list[TextBlock]]] = []
    for tb in ordered:
        cy = tb.bbox_px.center[1]
        if clusters and abs(cy - clusters[-1][0]) <= y_tol:
            grp = clusters[-1][1]
            grp.append(tb)
            avg_y = sum(item.bbox_px.center[1] for item in grp) / len(grp)
            clusters[-1] = (avg_y, grp)
        else:
            clusters.append((cy, [tb]))

    lines: list[str] = []
    for _, grp in clusters:
        grp.sort(key=lambda tb: tb.bbox_px.x0)
        joined = " ".join(tb.text.strip() for tb in grp if tb.text.strip())
        if joined:
            lines.append(joined)
    return lines


def _point_in_box(px: float, py: float, box: BBoxPx, pad: float = 10.0) -> bool:
    return (box.x0 - pad) <= px <= (box.x1 + pad) and (box.y0 - pad) <= py <= (box.y1 + pad)


def _extract_offline_vector_or_dxf(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    sheet_defaults: dict[str, str],
    completed_region_ids: set[str],
    skip_plan: bool,
    completed_plan_tiles: Sequence[PlanTile] = (),
) -> list[InternalRowState]:
    rows: list[InternalRowState] = []
    assigned_block_indices: set[int] = set()

    for region in page_regions:
        region_blocks: list[TextBlock] = []
        for idx, tb in enumerate(page.text_blocks):
            cx, cy = tb.bbox_px.center
            if _point_in_box(cx, cy, region.bbox_px):
                assigned_block_indices.add(idx)
                region_blocks.append(tb)

        if region.region_id in completed_region_ids:
            continue

        _, default_etype = _SCHEDULE_DISPATCH.get(
            region.schedule_kind,
            ("stage1_fallback_schedule", ElementType.BEAM),
        )
        for line_idx, line_text in enumerate(_cluster_text_blocks_into_rows(region_blocks), start=1):
            parsed = _parse_offline_text_line(
                line_text=line_text,
                row_id=f"{page.source_file}:p{page.page_number}:{region.region_id}:fb{line_idx:03d}",
                page=page,
                bbox=region.bbox_px,
                default_etype=default_etype,
                sheet_defaults=sheet_defaults,
                source_tag="vector_text_table",
            )
            if parsed is not None:
                rows.append(parsed)

    if not skip_plan:
        plan_blocks = [
            tb
            for idx, tb in enumerate(page.text_blocks)
            if idx not in assigned_block_indices
            and not any(
                _point_in_box(*tb.bbox_px.center, tile.bbox_px, pad=0.0)
                for tile in completed_plan_tiles
            )
        ]
        for line_idx, tb in enumerate(plan_blocks, start=1):
            parsed = _parse_offline_text_line(
                line_text=tb.text,
                row_id=f"{page.source_file}:p{page.page_number}:plan:fb{line_idx:03d}",
                page=page,
                bbox=tb.bbox_px,
                default_etype=ElementType.BEAM,
                sheet_defaults=sheet_defaults,
                source_tag="vector_text_plan",
            )
            if parsed is not None:
                rows.append(parsed)

    return rows


def _resolve_ocr_callable(
    ocr_fn: Callable[[np.ndarray], str] | None,
) -> Callable[[np.ndarray], str] | None:
    if ocr_fn is not None:
        return ocr_fn
    if shutil.which("tesseract") is None:
        return None
    if importlib.util.find_spec("pytesseract") is None:
        return None

    import pytesseract

    def _tesseract_ocr(crop_bgr: np.ndarray) -> str:
        rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
        return str(pytesseract.image_to_string(rgb))

    return _tesseract_ocr


def _extract_offline_raster(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    sheet_defaults: dict[str, str],
    ocr_fn: Callable[[np.ndarray], str] | None,
    completed_region_ids: set[str],
    skip_plan: bool,
    completed_plan_tiles: Sequence[PlanTile] = (),
    uncompleted_plan_tiles: Sequence[PlanTile] = (),
) -> tuple[list[InternalRowState], list[str]]:
    resolved_ocr = _resolve_ocr_callable(ocr_fn)
    if resolved_ocr is None:
        return (
            [],
            [
                f"OCR_UNAVAILABLE: {page.source_file} p{page.page_number}: "
                f"local tesseract binary not available for offline {page.page_kind.value} fallback."
            ],
        )

    image_bgr = _load_page_bgr(page)
    h, w = image_bgr.shape[:2]
    rows: list[InternalRowState] = []

    def _crop_array(box: BBoxPx) -> np.ndarray:
        x0 = max(0, min(w - 1, int(math.floor(box.x0))))
        y0 = max(0, min(h - 1, int(math.floor(box.y0))))
        x1 = max(x0 + 1, min(w, int(math.ceil(box.x1))))
        y1 = max(y0 + 1, min(h, int(math.ceil(box.y1))))
        return image_bgr[y0:y1, x0:x1]

    for region in page_regions:
        if region.region_id in completed_region_ids:
            continue
        _, default_etype = _SCHEDULE_DISPATCH.get(
            region.schedule_kind,
            ("stage1_fallback_schedule", ElementType.BEAM),
        )
        text = resolved_ocr(_crop_array(region.bbox_px)) or ""
        for line_idx, line in enumerate(text.splitlines(), start=1):
            parsed = _parse_offline_text_line(
                line_text=line,
                row_id=f"{page.source_file}:p{page.page_number}:{region.region_id}:ocr{line_idx:03d}",
                page=page,
                bbox=region.bbox_px,
                default_etype=default_etype,
                sheet_defaults=sheet_defaults,
                source_tag="local_ocr_table",
            )
            if parsed is not None:
                rows.append(parsed)

    if not skip_plan:
        if uncompleted_plan_tiles:
            for tile in uncompleted_plan_tiles:
                text = resolved_ocr(_crop_array(tile.bbox_px)) or ""
                for line_idx, line in enumerate(text.splitlines(), start=1):
                    parsed = _parse_offline_text_line(
                        line_text=line,
                        row_id=f"{page.source_file}:p{page.page_number}:{tile.tile_id}:ocr{line_idx:03d}",
                        page=page,
                        bbox=tile.bbox_px,
                        default_etype=ElementType.BEAM,
                        sheet_defaults=sheet_defaults,
                        source_tag="local_ocr_plan",
                    )
                    if parsed is not None:
                        rows.append(parsed)
        elif not completed_plan_tiles:
            if not page_regions:
                full_box = BBoxPx(x0=0.0, y0=0.0, x1=float(w), y1=float(h))
                text = resolved_ocr(image_bgr) or ""
                for line_idx, line in enumerate(text.splitlines(), start=1):
                    parsed = _parse_offline_text_line(
                        line_text=line,
                        row_id=f"{page.source_file}:p{page.page_number}:full:ocr{line_idx:03d}",
                        page=page,
                        bbox=full_box,
                        default_etype=ElementType.BEAM,
                        sheet_defaults=sheet_defaults,
                        source_tag="local_ocr_page",
                    )
                    if parsed is not None:
                        rows.append(parsed)
            elif page.sheet_role != SheetRole.SCHEDULE:
                plan_bbox = compute_plan_bbox(page.width_px, page.height_px, page_regions)
                if plan_bbox is not None:
                    text = resolved_ocr(_crop_array(plan_bbox)) or ""
                    for line_idx, line in enumerate(text.splitlines(), start=1):
                        parsed = _parse_offline_text_line(
                            line_text=line,
                            row_id=f"{page.source_file}:p{page.page_number}:plan:ocr{line_idx:03d}",
                            page=page,
                            bbox=plan_bbox,
                            default_etype=ElementType.BEAM,
                            sheet_defaults=sheet_defaults,
                            source_tag="local_ocr_plan",
                        )
                        if parsed is not None:
                            rows.append(parsed)

    return rows, []


def _run_pass1a_shx_discovery(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    image_bgr: np.ndarray,
    vlm_gateway: VlmGatewayProtocol,
    ckpt_state: dict[str, Any],
    checkpoint_dir: Path | None,
    packet_id: str,
) -> list[TableRegion]:
    if (
        page.page_kind != PageKind.VECTOR_PDF
        or len({r.schedule_kind for r in page_regions}) >= SHX_DISCOVERY_MIN_KINDS
    ):
        return page_regions

    key = f"{page.source_file}:{page.page_number}"
    cached = ckpt_state["pass1a"].get(key)
    if cached and cached.get("completed"):
        discovered = [TableRegion.model_validate(item) for item in cached.get("discovered_regions", [])]
        return _merge_discovered_regions(page_regions, discovered)

    prompt = load_stage1_prompt("stage1_shx_discovery")
    payload = vlm_gateway.call_vision_json(
        prompt=prompt,
        image_bytes=_encode_png(image_bgr),
        schema_name="stage1_shx_discovery",
        metadata={
            "pass": "1A",
            "source_file": page.source_file,
            "page_number": page.page_number,
            "width_px": page.width_px,
            "height_px": page.height_px,
        },
    )

    discovered: list[TableRegion] = []
    for idx, raw_tbl in enumerate(payload.get("tables", []), start=1):
        if not isinstance(raw_tbl, dict):
            continue
        bbox = _parse_bbox_value(
            raw_tbl.get("bbox_px", raw_tbl.get("bbox")),
            float(page.width_px),
            float(page.height_px),
        )
        if bbox is None:
            continue
        discovered.append(
            TableRegion(
                region_id=f"p{page.page_number}_shx_{idx:02d}",
                source_file=page.source_file,
                page_number=page.page_number,
                bbox_px=bbox,
                schedule_kind=_parse_schedule_kind(raw_tbl.get("schedule_kind")),
                confidence=_safe_confidence(raw_tbl.get("confidence"), 0.85),
                anchor_text=_str_field(raw_tbl, "anchor_text"),
            )
        )

    ckpt_state["pass1a"][key] = {
        "completed": True,
        "discovered_regions": [r.model_dump() for r in discovered],
    }
    _save_checkpoint(checkpoint_dir, packet_id, ckpt_state)
    return _merge_discovered_regions(page_regions, discovered)


def _run_pass1b_schedules(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    sheet_defaults: dict[str, str],
    image_bgr: np.ndarray,
    vlm_gateway: VlmGatewayProtocol,
    ckpt_state: dict[str, Any],
    checkpoint_dir: Path | None,
    packet_id: str,
) -> tuple[list[InternalRowState], set[str], bool]:
    rows_out: list[InternalRowState] = []
    completed_region_ids: set[str] = set()

    for region in page_regions:
        key = f"{page.source_file}:{page.page_number}:{region.region_id}"
        cached = ckpt_state["pass1b"].get(key)
        if cached and cached.get("completed"):
            completed_region_ids.add(region.region_id)
            rows_out.extend(InternalRowState.model_validate(item) for item in cached.get("rows", []))
            continue

        prompt_name, default_etype = _SCHEDULE_DISPATCH.get(
            region.schedule_kind,
            ("stage1_fallback_schedule", ElementType.BEAM),
        )
        prompt = load_stage1_prompt(prompt_name)
        try:
            payload = vlm_gateway.call_vision_json(
                prompt=prompt,
                image_bytes=_encode_png(image_bgr, region.bbox_px),
                schema_name=prompt_name,
                metadata={
                    "pass": "1B",
                    "source_file": page.source_file,
                    "page_number": page.page_number,
                    "region_id": region.region_id,
                    "schedule_kind": region.schedule_kind.value,
                    "bbox_px": region.bbox_px.model_dump(),
                    "sheet_defaults": sheet_defaults,
                },
            )
        except AllAiSlotsFailedError:
            return rows_out, completed_region_ids, True

        region_rows = [
            _build_pass1b_row(raw_row, idx, page, region, default_etype, sheet_defaults)
            for idx, raw_row in enumerate(payload.get("rows", []), start=1)
            if isinstance(raw_row, dict)
        ]
        ckpt_state["pass1b"][key] = {
            "completed": True,
            "rows": [r.model_dump() for r in region_rows],
        }
        _save_checkpoint(checkpoint_dir, packet_id, ckpt_state)
        completed_region_ids.add(region.region_id)
        rows_out.extend(region_rows)

    return rows_out, completed_region_ids, False


def _run_pass1c_plan_tiles(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    sheet_defaults: dict[str, str],
    image_bgr: np.ndarray,
    vlm_gateway: VlmGatewayProtocol,
    ckpt_state: dict[str, Any],
    checkpoint_dir: Path | None,
    packet_id: str,
) -> tuple[list[InternalRowState], bool, bool, list[PlanTile], list[PlanTile]]:
    plan_bbox = compute_plan_bbox(page.width_px, page.height_px, page_regions)
    if plan_bbox is None:
        return [], True, False, [], []

    tiles = generate_plan_tiles(
        page_number=page.page_number,
        source_file=page.source_file,
        plan_bbox=plan_bbox,
    )
    if not tiles:
        return [], True, False, [], []

    prompt = load_stage1_prompt("stage1_plan_tags")
    raw_detections: list[InternalRowState] = []
    completed_tiles: list[PlanTile] = []

    for idx_t, tile in enumerate(tiles):
        key = f"{page.source_file}:{page.page_number}:{tile.tile_id}"
        cached = ckpt_state["pass1c"].get(key)
        if cached and cached.get("completed"):
            raw_detections.extend(InternalRowState.model_validate(item) for item in cached.get("rows", []))
            completed_tiles.append(tile)
            continue

        try:
            payload = vlm_gateway.call_vision_json(
                prompt=prompt,
                image_bytes=_encode_png(image_bgr, tile.bbox_px),
                schema_name="stage1_plan_tags",
                metadata={
                    "pass": "1C",
                    "source_file": page.source_file,
                    "page_number": page.page_number,
                    "tile_id": tile.tile_id,
                    "bbox_px": tile.bbox_px.model_dump(),
                    "sheet_defaults": sheet_defaults,
                },
            )
        except AllAiSlotsFailedError:
            deduped = dedup_plan_detections(raw_detections, tiles)
            return deduped, False, True, completed_tiles, tiles[idx_t:]

        items = payload.get("detections")
        if items is None:
            items = payload.get("rows", [])
        tile_rows = [
            _build_pass1c_row(raw_det, idx, page, tile, sheet_defaults)
            for idx, raw_det in enumerate(items, start=1)
            if isinstance(raw_det, dict)
        ]
        ckpt_state["pass1c"][key] = {
            "completed": True,
            "rows": [r.model_dump() for r in tile_rows],
        }
        _save_checkpoint(checkpoint_dir, packet_id, ckpt_state)
        completed_tiles.append(tile)
        raw_detections.extend(tile_rows)

    return dedup_plan_detections(raw_detections, tiles), True, False, completed_tiles, []


def _run_offline_for_page(
    page: NormalizedPage,
    page_regions: list[TableRegion],
    sheet_defaults: dict[str, str],
    ocr_fn: Callable[[np.ndarray], str] | None,
    completed_region_ids: set[str],
    skip_plan: bool,
    completed_plan_tiles: Sequence[PlanTile] = (),
    uncompleted_plan_tiles: Sequence[PlanTile] = (),
) -> tuple[list[InternalRowState], list[str]]:
    if page.page_kind in {PageKind.VECTOR_PDF, PageKind.DXF_SHEET}:
        fb_rows = _extract_offline_vector_or_dxf(
            page=page,
            page_regions=page_regions,
            sheet_defaults=sheet_defaults,
            completed_region_ids=completed_region_ids,
            skip_plan=skip_plan,
            completed_plan_tiles=completed_plan_tiles,
        )
        return fb_rows, []
    return _extract_offline_raster(
        page=page,
        page_regions=page_regions,
        sheet_defaults=sheet_defaults,
        ocr_fn=ocr_fn,
        completed_region_ids=completed_region_ids,
        skip_plan=skip_plan,
        completed_plan_tiles=completed_plan_tiles,
        uncompleted_plan_tiles=uncompleted_plan_tiles,
    )


def extract_packet_stage1(
    packet: IngestPacketResult,
    table_regions_by_page: dict[tuple[str, int], list[TableRegion]],
    vlm_gateway: VlmGatewayProtocol | None = None,
    checkpoint_dir: Path | None = None,
    ocr_fn: Callable[[np.ndarray], str] | None = None,
) -> tuple[list[InternalRowState], list[str]]:
    """Run Stage 1 extraction (Pass 1A/1B/1C) with checkpointing and offline fallbacks."""
    ckpt_state = _load_checkpoint(checkpoint_dir, packet.packet_id)
    all_rows: list[InternalRowState] = []
    warnings: list[str] = []
    ai_failed = vlm_gateway is None
    if vlm_gateway is None:
        warnings.append("VLM gateway not provided; using offline extraction fallback.")

    for page in packet.pages:
        page_key = (page.source_file, page.page_number)
        page_regions = list(table_regions_by_page.get(page_key, []))
        sheet_defaults = resolve_sheet_defaults(page)
        completed_region_ids: set[str] = set()
        completed_plan_tiles: list[PlanTile] = []
        uncompleted_plan_tiles: list[PlanTile] = []
        skip_plan = False

        if not ai_failed and vlm_gateway is not None:
            image_bgr = _load_page_bgr(page)

            # Pass 1A: SHX Discovery on VECTOR_PDF with < 3 schedule kinds
            try:
                page_regions = _run_pass1a_shx_discovery(
                    page=page,
                    page_regions=page_regions,
                    image_bgr=image_bgr,
                    vlm_gateway=vlm_gateway,
                    ckpt_state=ckpt_state,
                    checkpoint_dir=checkpoint_dir,
                    packet_id=packet.packet_id,
                )
            except AllAiSlotsFailedError as exc:
                ai_failed = True
                warnings.append(
                    f"AI_FALLBACK: {page.source_file} p{page.page_number} Pass 1A failed ({exc}); "
                    "falling back to offline extraction."
                )

            # Pass 1B: Cropped schedule table extraction
            if not ai_failed:
                p1b_rows, completed_region_ids, p1b_failed = _run_pass1b_schedules(
                    page=page,
                    page_regions=page_regions,
                    sheet_defaults=sheet_defaults,
                    image_bgr=image_bgr,
                    vlm_gateway=vlm_gateway,
                    ckpt_state=ckpt_state,
                    checkpoint_dir=checkpoint_dir,
                    packet_id=packet.packet_id,
                )
                all_rows.extend(p1b_rows)
                if p1b_failed:
                    ai_failed = True
                    warnings.append(
                        f"AI_FALLBACK: {page.source_file} p{page.page_number} Pass 1B failed; "
                        "falling back to offline extraction for remaining regions."
                    )

            # Pass 1C: Recomputed PLAN bbox + 20%-overlap tiling + overlap-band deduplication
            if not ai_failed:
                (
                    p1c_rows,
                    skip_plan,
                    p1c_failed,
                    completed_plan_tiles,
                    uncompleted_plan_tiles,
                ) = _run_pass1c_plan_tiles(
                    page=page,
                    page_regions=page_regions,
                    sheet_defaults=sheet_defaults,
                    image_bgr=image_bgr,
                    vlm_gateway=vlm_gateway,
                    ckpt_state=ckpt_state,
                    checkpoint_dir=checkpoint_dir,
                    packet_id=packet.packet_id,
                )
                all_rows.extend(p1c_rows)
                if p1c_failed:
                    ai_failed = True
                    warnings.append(
                        f"AI_FALLBACK: {page.source_file} p{page.page_number} Pass 1C failed; "
                        "falling back to offline extraction."
                    )

        if ai_failed:
            fb_rows, fb_warnings = _run_offline_for_page(
                page=page,
                page_regions=page_regions,
                sheet_defaults=sheet_defaults,
                ocr_fn=ocr_fn,
                completed_region_ids=completed_region_ids,
                skip_plan=skip_plan,
                completed_plan_tiles=completed_plan_tiles,
                uncompleted_plan_tiles=uncompleted_plan_tiles,
            )
            all_rows.extend(fb_rows)
            warnings.extend(fb_warnings)

    return all_rows, warnings
