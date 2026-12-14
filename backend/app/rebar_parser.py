"""Stage 4A parametric rebar parser and MemberInput / RawStage3Row bridge.

Converts Stage 3 verified ``InternalRowState`` rows into:
1. Unit-explicit ``RawStage3Row`` baselines for independent Stage 4C verification
   (attaching native unit tokens to bare numeric cells so ``calc_verifier``
   never misinterprets mm/cm/inch numbers as meters), and
2. Metric ``MemberInput`` objects for deterministic Stage 4B BOQ/BBS calculation.

When deterministic regex parsers cannot decode an unusual rebar notation, an
optional ``TextJsonGatewayProtocol`` AI mapper (Stage 4A) is invoked using
``backend/prompts/stage4_rebar_mapper.txt`` and degrades gracefully with
warnings if unavailable or if all AI slots fail.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.boq_engine import MemberInput, parse_length_to_meters, snap_diameter_mm
from app.calc_verifier import RawStage3Row
from app.models import ElementType, InternalRowState
from app.units import detect_unit_tag, parse_dimension_preserving_unit, parse_dual_unit_cell

_PROMPTS_DIR: Path = Path(__file__).resolve().parents[1] / "prompts"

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
    "in": "ft_in",
    "inch": "ft_in",
    "inches": "ft_in",
    "ft": "ft",
    "feet": "ft",
    "foot": "ft",
}

_UNIT_SUFFIX_BY_NORM: dict[str, str] = {
    "mm": "mm",
    "cm": "cm",
    "m": "m",
    "ft_in": '"',
    "ft": "'",
}

_BARE_NUM_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*$")
_MULTI_DIM_SPLIT_RE = re.compile(r"\s*(?:\u00d7|[xX*])\s*")
_PLAN_COUNT_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")

_DIM_TOKEN_PAT = (
    r"\d+'\s*-?\s*\d+(?:\s+\d+/\d+)?(?:\"|\bin\b)?"
    r"|\d+'"
    r"|\d+(?:\.\d+)?\s*(?:mm|cm|m|ft|in|\")"
)

_COUNT_DIA_RE = re.compile(
    r"(?<!@)\b(?:(top|bot|bottom|extra|curtail(?:ed)?|side|torsion|thru|through|starters?|primary|main|secondary|sec)\s*[:=-]\s*)?"
    r"(\d+)\s*(?:[-xX\u00d7#]|nos?\.?\s*[-xX\u00d7#]?|\s+)\s*"
    r"(?:[TY#ØΦ]|\bdia\.?\s*)?\s*(\d+(?:\.\d+)?)\s*(?:mm\b|dia\.?\b|Ø|Φ|\b)"
    r"(?:\s*\(?\s*(top|bot|bottom|extra|curtail(?:ed)?|side|torsion|thru|through|starters?|primary|main|secondary|sec)\s*\)?)?",
    re.IGNORECASE,
)

_SPACING_SPEC_RE = re.compile(
    r"(?:(\d+)\s*(?:L\b|-?\s*legged\b)[\s-]*)?"
    r"(?:\d+\s*[- ]?curtains?\s*)?"
    r"(?:[TY#ØΦ]\s*)?(\d+(?:\.\d+)?)\s*(?:mm|Ø|Φ|dia\.?)?\s*@\s*"
    r"(\d+(?:\.\d+)?)\s*(mm|cm|m|\"|in(?:ch(?:es)?)?)?\s*"
    r"(?:/\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|\"|in(?:ch(?:es)?)?)?)?",
    re.IGNORECASE,
)

_BOTH_WAYS_RE = re.compile(r"\b(?:both\s*ways?|b/w|each\s*way)\b", re.IGNORECASE)
_TOP_EXTRA_SIDES_RE = re.compile(r"\b(\d+)\s*sides?\b", re.IGNORECASE)

_STAIR_RISE_RE = re.compile(rf"\brise\s*[:=]?\s*({_DIM_TOKEN_PAT}|\d+(?:\.\d+)?)", re.IGNORECASE)
_STAIR_TREAD_RE = re.compile(
    rf"(?:\btread\s*[:=]?\s*({_DIM_TOKEN_PAT}|\d+(?:\.\d+)?)|({_DIM_TOKEN_PAT})\s*tread\b)",
    re.IGNORECASE,
)
_STAIR_RISER_RE = re.compile(
    rf"(?:\briser\s*[:=]?\s*({_DIM_TOKEN_PAT}|\d+(?:\.\d+)?)|({_DIM_TOKEN_PAT})\s*riser\b)",
    re.IGNORECASE,
)
_STAIR_STEPS_RE = re.compile(r"\b(?:(\d+)\s*steps?|steps?\s*[:=]?\s*(\d+))\b", re.IGNORECASE)
_STAIR_LANDING_COUNT_LEN_RE = re.compile(
    rf"\b(\d+)\s*landings?\s*(?:of|@|:|=|\s)?\s*({_DIM_TOKEN_PAT})",
    re.IGNORECASE,
)
_STAIR_LANDING_LEN_RE = re.compile(
    rf"\blanding(?:_length|\s+length)?\s*[:=]?\s*({_DIM_TOKEN_PAT})",
    re.IGNORECASE,
)
_STAIR_LANDING_REBAR_RE = re.compile(
    r"\blanding[^;\n]*?(\d+(?:\.\d+)?)\s*mm\s*@\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|\"|in)?",
    re.IGNORECASE,
)
_STAIR_STEP_PAIR_RE = re.compile(
    rf"\bsteps?[^;\n]*?({_DIM_TOKEN_PAT})\s*[xX\u00d7]\s*({_DIM_TOKEN_PAT})",
    re.IGNORECASE,
)

_BE_LENGTH_RE = re.compile(
    rf"\b(?:L_?be|be\s*(?:zone|len(?:gth)?)?|boundary(?:\s+zone)?(?:\s+length)?)\s*[:=]?\s*({_DIM_TOKEN_PAT})",
    re.IGNORECASE,
)

_INCH_TO_M: float = 0.0254


class TextJsonGatewayProtocol(Protocol):
    """Protocol for optional Stage 4A text-only JSON AI rebar mapper."""

    def call_text_json(
        self,
        prompt: str,
        payload: dict[str, Any],
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        ...


@dataclass
class ParsedRebarBridgeResult:
    """Aggregate Stage 4A output bridging verified Stage 3 rows to BOQ & verifier inputs."""

    members: list[MemberInput] = field(default_factory=list)
    raw_rows: list[RawStage3Row] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped_row_ids: list[str] = field(default_factory=list)
    ai_mapped_row_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _CountDiaToken:
    count: int
    dia_mm: int
    raw_dia_mm: float
    role: str


@dataclass(frozen=True)
class _SpacingToken:
    legs: int
    has_legs: bool
    dia_mm: int
    raw_dia_mm: float
    s1_m: float
    s2_m: float
    both_ways: bool


def load_stage4_prompt(name: str = "stage4_rebar_mapper") -> str:
    """Load a Stage 4 prompt template from ``backend/prompts/`` safely."""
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
        raise FileNotFoundError(f"Stage 4 prompt template not found: {candidate}")
    return candidate.read_text(encoding="utf-8")


def _normalize_text(raw: str) -> str:
    return (
        raw.replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", '"')
        .replace("\u201d", '"')
        .replace("\u201c", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .strip()
    )


def _normalize_source_unit(raw_unit: str | None) -> str | None:
    if not isinstance(raw_unit, str) or not raw_unit.strip():
        return None
    key = raw_unit.strip().lower().replace(" ", "_")
    return _UNIT_ALIASES.get(key)


def _unit_suffix(source_unit: str | None) -> str:
    norm = _normalize_source_unit(source_unit)
    return _UNIT_SUFFIX_BY_NORM.get(norm, "") if norm else ""


def _add_warning(warnings: list[str], msg: str) -> None:
    text = msg.strip()
    if text and text not in warnings:
        warnings.append(text)


def _attach_unit_if_bare(raw: str, source_unit: str | None) -> str:
    """Attach explicit native unit token to bare numeric dimensions for calc_verifier."""
    if not isinstance(raw, str):
        return ""
    stripped = raw.strip()
    if not stripped:
        return ""

    suffix = _unit_suffix(source_unit)

    if _BARE_NUM_RE.match(stripped):
        return f"{stripped}{suffix}" if suffix else stripped

    if "/" in stripped and "'" not in stripped and '"' not in stripped:
        parts = [p.strip() for p in stripped.split("/")]
        if len(parts) == 2 and all(parts) and any(_BARE_NUM_RE.match(p) for p in parts):
            part_suffix = suffix
            if not part_suffix:
                explicit = [detect_unit_tag(p) for p in parts if detect_unit_tag(p) is not None]
                part_suffix = _unit_suffix(explicit[-1]) if explicit else ""
            if part_suffix:
                converted = [f"{p}{part_suffix}" if _BARE_NUM_RE.match(p) else p for p in parts]
                if all(
                    detect_unit_tag(c) is not None or parse_dimension_preserving_unit(c).is_valid
                    for c in converted
                ):
                    return "/".join(converted)

    if "(" not in stripped:
        parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(stripped) if p.strip()]
        if len(parts) > 1 and any(_BARE_NUM_RE.match(p) for p in parts):
            part_suffix = suffix
            if not part_suffix:
                explicit = [detect_unit_tag(p) for p in parts if detect_unit_tag(p) is not None]
                part_suffix = _unit_suffix(explicit[-1]) if explicit else ""
            if part_suffix:
                converted = [f"{p}{part_suffix}" if _BARE_NUM_RE.match(p) else p for p in parts]
                if all(
                    detect_unit_tag(c) is not None or parse_dimension_preserving_unit(c).is_valid
                    for c in converted
                ):
                    return " x ".join(converted)

    return stripped


def _parse_dim_m(raw: Any, source_unit: str | None) -> float:
    """Parse a dimension string or number into non-negative meters."""
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0.0 else 0.0
    if not isinstance(raw, str):
        return 0.0
    text = raw.strip()
    if not text:
        return 0.0

    norm_unit = _normalize_source_unit(source_unit)
    parsed = parse_dimension_preserving_unit(text, default_unit=norm_unit)
    if parsed.is_valid:
        return parsed.value_m

    dual = parse_dual_unit_cell(text)
    if len(dual) == 1 and dual[0].is_valid:
        return dual[0].value_m

    return 0.0


def _parse_dim_list_m(raw: str, source_unit: str | None) -> list[float]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(_normalize_text(raw)) if p.strip()]
    if not parts:
        return []
    norm_source = _normalize_source_unit(source_unit)
    if norm_source is not None:
        default_u: str | None = norm_source
    else:
        explicit = [detect_unit_tag(p) for p in parts if detect_unit_tag(p) is not None]
        default_u = explicit[-1] if explicit else None
    dims: list[float] = []
    for part in parts:
        val = _parse_dim_m(part, default_u)
        if val <= 0.0:
            return []
        dims.append(val)
    return dims


def _parse_plan_count_int(raw: str | int | float | None) -> int:
    if raw is None or isinstance(raw, bool):
        return 1
    if isinstance(raw, (int, float)):
        val = float(raw)
        return max(0, int(round(val))) if math.isfinite(val) else 0
    text = str(raw).strip()
    if not text:
        return 1
    m = _PLAN_COUNT_NUM_RE.search(text)
    if not m:
        return 0
    val = float(m.group(1))
    return max(0, int(round(val))) if math.isfinite(val) else 0


def _clean_plan_count_str(raw: str | int | float | None) -> str:
    if raw is None:
        return "1"
    text = str(raw).strip()
    if not text:
        return "1"
    if _BARE_NUM_RE.match(text):
        return text
    m = _PLAN_COUNT_NUM_RE.search(text)
    return m.group(1) if m else text


def _safe_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    if isinstance(raw, str):
        try:
            val = float(raw.strip())
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    return None


def _safe_int(raw: Any, default: int = 0) -> int:
    val = _safe_float(raw)
    return int(round(val)) if val is not None else default


def _snap_dia(raw_dia: float, warnings: list[str]) -> int:
    if not math.isfinite(raw_dia) or raw_dia <= 0.0:
        return 0
    snapped = snap_diameter_mm(raw_dia)
    if abs(raw_dia - snapped) > 1e-6:
        _add_warning(warnings, f"SNAPPED_DIA_{raw_dia:g}_TO_{snapped}")
    return snapped


def _normalize_count_role(role_raw: str) -> str:
    r = role_raw.strip().lower()
    if r in {"bot", "bottom"}:
        return "bot"
    if r in {"top"}:
        return "top"
    if r in {"extra", "curtail", "curtailed", "side", "torsion"}:
        return "extra"
    if r in {"thru", "through"}:
        return "thru"
    if r.startswith("starter"):
        return "starter"
    if r in {"primary", "main"}:
        return "primary"
    if r in {"secondary", "sec"}:
        return "secondary"
    return r


def _extract_count_dia_tokens(raw: str, warnings: list[str]) -> list[_CountDiaToken]:
    if not raw or not isinstance(raw, str):
        return []
    text = _normalize_text(raw)
    # Strip any spacing clauses (e.g., "8mm @ 100mm") before matching count-dia tokens.
    text_no_spacing = _SPACING_SPEC_RE.sub(" ", text)
    # Strip "2-curtain" / "4-legged" prefixes so they are never mistaken for bar counts.
    text_no_spacing = re.sub(r"\b\d+\s*[- ]?(?:curtains?|legged)\b", " ", text_no_spacing, flags=re.IGNORECASE)

    tokens: list[_CountDiaToken] = []
    for m in _COUNT_DIA_RE.finditer(text_no_spacing):
        cnt = int(m.group(2))
        raw_dia = float(m.group(3))
        if cnt <= 0 or raw_dia <= 0.0:
            continue
        snapped = _snap_dia(raw_dia, warnings)
        role = _normalize_count_role(m.group(4) or m.group(1) or "")
        tokens.append(_CountDiaToken(count=cnt, dia_mm=snapped, raw_dia_mm=raw_dia, role=role))
    return tokens


def _spacing_unit_scale(unit_raw: str | None, value: float) -> float:
    unit = (unit_raw or "").strip().lower()
    if unit == "mm":
        return 0.001
    if unit == "cm":
        return 0.01
    if unit == "m":
        return 1.0
    if unit in {'"', "in", "inch", "inches"}:
        return _INCH_TO_M
    # Unit omitted: sub-5.0 decimal values are meters; >= 5.0 are millimeters.
    return 1.0 if value < 5.0 else 0.001


def _extract_spacing_tokens(raw: str, warnings: list[str]) -> list[_SpacingToken]:
    if not raw or not isinstance(raw, str):
        return []
    text = _normalize_text(raw)
    both_ways = bool(_BOTH_WAYS_RE.search(text))
    tokens: list[_SpacingToken] = []
    for m in _SPACING_SPEC_RE.finditer(text):
        has_legs = m.group(1) is not None
        legs = int(m.group(1)) if has_legs else 2
        if legs not in (2, 4):
            legs = 4 if legs >= 3 else 2
        raw_dia = float(m.group(2))
        raw_s1 = float(m.group(3))
        u1_str = m.group(4)
        raw_s2 = float(m.group(5)) if m.group(5) else 0.0
        u2_str = m.group(6) or u1_str

        if raw_dia <= 0.0 or raw_s1 <= 0.0:
            continue

        s1_m = round(raw_s1 * _spacing_unit_scale(u1_str or u2_str, raw_s1), 6)
        s2_m = round(raw_s2 * _spacing_unit_scale(u2_str, raw_s2), 6) if raw_s2 > 0.0 else 0.0
        snapped = _snap_dia(raw_dia, warnings)
        tokens.append(
            _SpacingToken(
                legs=legs,
                has_legs=has_legs,
                dia_mm=snapped,
                raw_dia_mm=raw_dia,
                s1_m=s1_m,
                s2_m=s2_m,
                both_ways=both_ways,
            )
        )
    return tokens


def _parse_staircase_details(row: InternalRowState) -> tuple[float, float, float, int, float, int, int, float, str]:
    """Extract staircase geometry and landing reinforcement from row fields and raw_metadata.

    Returns ``(rise_m, tread_m, riser_m, num_steps, landing_length_m, num_landings,
    landing_bar_dia_mm, landing_spacing_m, clean_rise_str)``.
    """
    meta = row.raw_metadata or {}
    unit = row.source_unit
    breadth_raw = row.breadth.strip()

    rise_m = 0.0
    clean_rise_str = ""
    if breadth_raw:
        direct_rise = _parse_dim_m(breadth_raw, unit)
        if direct_rise > 0.0:
            rise_m = direct_rise
            clean_rise_str = _attach_unit_if_bare(breadth_raw, unit)

    notes_blob = " ; ".join(
        p for p in (breadth_raw, row.zone_or_level.strip()) if p
    )

    if rise_m <= 0.0 and notes_blob:
        m_rise = _STAIR_RISE_RE.search(notes_blob)
        if m_rise:
            tok = m_rise.group(1).strip()
            rise_m = _parse_dim_m(tok, unit)
            if rise_m > 0.0:
                clean_rise_str = _attach_unit_if_bare(tok, unit)
        elif ";" in breadth_raw or "," in breadth_raw:
            first_seg = re.split(r"[;,]", breadth_raw, maxsplit=1)[0].strip()
            if not re.search(r"\b(?:tread|riser|step|landing)\b", first_seg, re.IGNORECASE):
                cand = _parse_dim_m(first_seg, unit)
                if cand > 0.0:
                    rise_m = cand
                    clean_rise_str = _attach_unit_if_bare(first_seg, unit)

    if rise_m <= 0.0:
        for key in ("rise_m", "rise"):
            if key in meta:
                val = _parse_dim_m(meta[key], "m" if key.endswith("_m") else unit)
                if val > 0.0:
                    rise_m = val
                    clean_rise_str = f"{val:g}m"
                    break

    tread_m = 0.0
    riser_m = 0.0
    num_steps = 0
    landing_length_m = 0.0
    num_landings = 0
    landing_dia_mm = 0
    landing_spacing_m = 0.0

    if notes_blob:
        m_tread = _STAIR_TREAD_RE.search(notes_blob)
        if m_tread:
            tread_m = _parse_dim_m(m_tread.group(1) or m_tread.group(2), unit)
        m_riser = _STAIR_RISER_RE.search(notes_blob)
        if m_riser:
            riser_m = _parse_dim_m(m_riser.group(1) or m_riser.group(2), unit)
        if tread_m <= 0.0 and riser_m <= 0.0:
            m_pair = _STAIR_STEP_PAIR_RE.search(notes_blob)
            if m_pair:
                tread_m = _parse_dim_m(m_pair.group(1), unit)
                riser_m = _parse_dim_m(m_pair.group(2), unit)

        m_steps = _STAIR_STEPS_RE.search(notes_blob)
        if m_steps:
            num_steps = int(m_steps.group(1) or m_steps.group(2))

        m_land_cl = _STAIR_LANDING_COUNT_LEN_RE.search(notes_blob)
        if m_land_cl:
            num_landings = int(m_land_cl.group(1))
            landing_length_m = _parse_dim_m(m_land_cl.group(2), unit)
        else:
            m_land_l = _STAIR_LANDING_LEN_RE.search(notes_blob)
            if m_land_l:
                landing_length_m = _parse_dim_m(m_land_l.group(1), unit)
                if landing_length_m > 0.0:
                    num_landings = 1

        m_land_rb = _STAIR_LANDING_REBAR_RE.search(notes_blob)
        if m_land_rb:
            landing_dia_mm = snap_diameter_mm(float(m_land_rb.group(1)))
            raw_sp = float(m_land_rb.group(2))
            landing_spacing_m = round(raw_sp * _spacing_unit_scale(m_land_rb.group(3), raw_sp), 6)

    # Explicit raw_metadata keys override or fill missing values.
    if "tread_m" in meta or "tread" in meta:
        val = _parse_dim_m(meta.get("tread_m", meta.get("tread")), "m" if "tread_m" in meta else unit)
        if val > 0.0:
            tread_m = val
    if "riser_m" in meta or "riser" in meta:
        val = _parse_dim_m(meta.get("riser_m", meta.get("riser")), "m" if "riser_m" in meta else unit)
        if val > 0.0:
            riser_m = val
    if "num_steps" in meta:
        num_steps = max(0, _safe_int(meta["num_steps"], num_steps))
    if "landing_length_m" in meta or "landing_length" in meta:
        val = _parse_dim_m(
            meta.get("landing_length_m", meta.get("landing_length")),
            "m" if "landing_length_m" in meta else unit,
        )
        if val > 0.0:
            landing_length_m = val
    if "num_landings" in meta:
        num_landings = max(0, _safe_int(meta["num_landings"], num_landings))
    elif landing_length_m > 0.0 and num_landings == 0:
        num_landings = 1

    if "landing_bar_dia_mm" in meta:
        landing_dia_mm = snap_diameter_mm(meta["landing_bar_dia_mm"])
    if "landing_spacing_m" in meta:
        landing_spacing_m = parse_length_to_meters(meta["landing_spacing_m"])
    elif "landing_rebar_spec" in meta and isinstance(meta["landing_rebar_spec"], str):
        tmp_warn: list[str] = []
        toks = _extract_spacing_tokens(meta["landing_rebar_spec"], tmp_warn)
        if toks:
            landing_dia_mm = toks[0].dia_mm
            landing_spacing_m = toks[0].s1_m

    return (
        rise_m,
        tread_m,
        riser_m,
        num_steps,
        landing_length_m,
        num_landings,
        landing_dia_mm,
        landing_spacing_m,
        clean_rise_str,
    )


def _detect_slab_subtype(row: InternalRowState, drop_depth_m: float) -> str:
    meta_sub = str((row.raw_metadata or {}).get("subtype") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if meta_sub in {"one_way", "two_way", "cantilever", "sunk"}:
        return meta_sub
    if meta_sub == "sunken":
        return "sunk"

    haystack = " ".join(
        p for p in (row.mark, row.zone_or_level, row.main_rebar_spec, row.dist_or_sec_rebar_spec) if p
    )
    if re.search(r"\bsunk(?:en)?\b", haystack, re.IGNORECASE) or drop_depth_m > 0.0:
        return "sunk"
    if re.search(r"\bcant(?:ilever)?\b", haystack, re.IGNORECASE):
        return "cantilever"
    if re.search(r"\b(?:one|1)[-\s]?way\b", haystack, re.IGNORECASE):
        return "one_way"
    if re.search(r"\b(?:two|2)[-\s]?way\b", haystack, re.IGNORECASE):
        return "two_way"
    return "two_way"


def _split_triplet_dims(row: InternalRowState) -> tuple[float, float, float]:
    w = _parse_dim_m(row.width, row.source_unit)
    d = _parse_dim_m(row.depth_or_thick, row.source_unit)
    l = _parse_dim_m(row.span_or_length, row.source_unit)
    if w == 0.0 and row.width.strip():
        dims = _parse_dim_list_m(row.width, row.source_unit)
        if len(dims) == 3 and d == 0.0 and l == 0.0:
            return dims[0], dims[1], dims[2]
        if len(dims) == 2 and d == 0.0:
            return dims[0], dims[1], l
    return w, d, l


def _parse_footing_depths_m(raw_depth: str, source_unit: str | None) -> tuple[float, float]:
    if not raw_depth or not raw_depth.strip():
        return 0.0, 0.0
    if "/" in raw_depth and "'" not in raw_depth and '"' not in raw_depth:
        parts = [p.strip() for p in raw_depth.split("/", 1)]
        d_edge = _parse_dim_m(parts[0], source_unit)
        d_total = _parse_dim_m(parts[1], source_unit) or d_edge
        return d_edge, d_total
    d_single = _parse_dim_m(raw_depth, source_unit)
    return d_single, d_single


def row_to_raw_stage3_row(row: InternalRowState) -> RawStage3Row:
    """Convert ``InternalRowState`` to ``RawStage3Row`` preserving units on bare numeric cells."""
    unit = row.source_unit
    mark = row.mark.strip() or row.row_id

    width_str = _attach_unit_if_bare(row.width, unit)
    depth_str = _attach_unit_if_bare(row.depth_or_thick, unit)
    span_str = _attach_unit_if_bare(row.span_or_length, unit)
    breadth_str = _attach_unit_if_bare(row.breadth, unit)

    if row.element_type == ElementType.STAIRCASE:
        _, _, _, _, _, _, _, _, clean_rise = _parse_staircase_details(row)
        if clean_rise:
            breadth_str = clean_rise
    elif row.element_type == ElementType.SHEAR_WALL:
        # Support stage1_shear_wall_schedule.txt convention where breadth holds height
        # and depth_or_thick is empty or repeats wall thickness.
        thick_m = _parse_dim_m(row.width, unit)
        height_m = _parse_dim_m(row.depth_or_thick, unit)
        if breadth_str and (
            not depth_str
            or (thick_m > 0.0 and height_m > 0.0 and abs(height_m - thick_m) < 1e-9)
        ):
            depth_str = breadth_str
            breadth_str = ""

    return RawStage3Row(
        row_id=row.row_id,
        element_type=row.element_type.value,
        mark=mark,
        width=width_str,
        depth_or_thick=depth_str,
        span_or_length=span_str,
        breadth=breadth_str,
        plan_count=_clean_plan_count_str(row.plan_count),
        concrete_grade=row.concrete_grade.strip(),
        steel_grade=row.steel_grade.strip(),
        main_rebar_spec=row.main_rebar_spec.strip(),
        dist_or_sec_rebar_spec=row.dist_or_sec_rebar_spec.strip(),
        stirrup_or_tie_spec=row.stirrup_or_tie_spec.strip(),
        source_unit=row.source_unit.strip(),
        status_flag=row.status_flag.value,
        manual_review_status=row.manual_review_status.strip(),
    )


def _extract_ai_spacing(obj: dict[str, Any]) -> float:
    for key in ("spacing_m", "spacing"):
        if key in obj:
            val = _safe_float(obj[key])
            if val is not None and val > 0.0:
                return val
            if isinstance(obj[key], str):
                parsed = parse_length_to_meters(obj[key])
                if parsed > 0.0:
                    return parsed
    if "spacing_mm" in obj:
        val_mm = _safe_float(obj["spacing_mm"])
        if val_mm is not None and val_mm > 0.0:
            return round(val_mm / 1000.0, 6)
    return 0.0


def _apply_ai_payload(
    member: MemberInput,
    payload: dict[str, Any],
    warnings: list[str],
) -> tuple[MemberInput, bool]:
    """Apply validated structured AI rebar JSON fields onto ``member``."""
    m_type = member.member_type
    updates: dict[str, Any] = {}

    raw_warnings = payload.get("warnings")
    if isinstance(raw_warnings, list):
        for w in raw_warnings:
            if isinstance(w, str) and w.strip():
                _add_warning(warnings, w.strip())

    raw_sub = str(payload.get("subtype") or "").strip().lower()
    if raw_sub in {"one_way", "two_way", "cantilever", "sunk", "isolated", "isolated_sloped"}:
        updates["subtype"] = raw_sub

    main_obj = payload.get("main") if isinstance(payload.get("main"), dict) else {}
    top_obj = payload.get("top") if isinstance(payload.get("top"), dict) else {}
    bot_obj = payload.get("bottom") if isinstance(payload.get("bottom"), dict) else {}
    extra_obj = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
    dist_obj = payload.get("dist_or_secondary") if isinstance(payload.get("dist_or_secondary"), dict) else {}
    stir_obj = payload.get("stirrup_or_tie") if isinstance(payload.get("stirrup_or_tie"), dict) else {}
    top_ex_obj = payload.get("top_extra") if isinstance(payload.get("top_extra"), dict) else {}
    start_obj = payload.get("starters") if isinstance(payload.get("starters"), dict) else {}
    land_obj = payload.get("landing") if isinstance(payload.get("landing"), dict) else {}
    be_obj = payload.get("boundary_element") if isinstance(payload.get("boundary_element"), dict) else {}

    if m_type == "beam":
        top_cnt = _safe_int(top_obj.get("bar_count", payload.get("top_bar_count")), 0)
        top_dia = _snap_dia(_safe_float(top_obj.get("dia_mm", payload.get("top_bar_dia_mm"))) or 0.0, warnings)
        bot_cnt = _safe_int(bot_obj.get("bar_count", payload.get("bottom_bar_count")), 0)
        bot_dia = _snap_dia(_safe_float(bot_obj.get("dia_mm", payload.get("bottom_bar_dia_mm"))) or 0.0, warnings)
        ext_cnt = _safe_int(extra_obj.get("bar_count", payload.get("extra_bar_count")), 0)
        ext_dia = _snap_dia(_safe_float(extra_obj.get("dia_mm", payload.get("extra_bar_dia_mm"))) or 0.0, warnings)

        if top_cnt == 0 and bot_cnt == 0 and main_obj:
            m_cnt = _safe_int(main_obj.get("bar_count"), 0)
            m_dia = _snap_dia(_safe_float(main_obj.get("dia_mm")) or 0.0, warnings)
            if m_cnt > 0 and m_dia > 0:
                bot_cnt, bot_dia = m_cnt, m_dia

        if top_cnt > 0 and top_dia > 0 and member.top_bar_count == 0:
            updates["top_bar_count"] = top_cnt
            updates["top_bar_dia_mm"] = top_dia
        if bot_cnt > 0 and bot_dia > 0 and member.bottom_bar_count == 0:
            updates["bottom_bar_count"] = bot_cnt
            updates["bottom_bar_dia_mm"] = bot_dia
        if ext_cnt > 0 and ext_dia > 0 and member.extra_bar_count == 0:
            updates["extra_bar_count"] = ext_cnt
            updates["extra_bar_dia_mm"] = ext_dia

        st_legs = _safe_int(stir_obj.get("legs", payload.get("stirrup_legs")), 2)
        st_dia = _snap_dia(_safe_float(stir_obj.get("dia_mm", payload.get("stirrup_dia_mm"))) or 0.0, warnings)
        st_sp = _extract_ai_spacing(stir_obj) or (_safe_float(payload.get("stirrup_spacing_m")) or 0.0)
        if st_dia > 0 and st_sp > 0.0 and member.stirrup_dia_mm == 0:
            updates["stirrup_legs"] = st_legs if st_legs in (2, 4) else 2
            updates["stirrup_dia_mm"] = st_dia
            updates["stirrup_spacing_m"] = st_sp

    elif m_type == "column":
        p_cnt = _safe_int(main_obj.get("bar_count", payload.get("primary_bar_count")), 0)
        p_dia = _snap_dia(_safe_float(main_obj.get("dia_mm", payload.get("primary_bar_dia_mm"))) or 0.0, warnings)
        s_cnt = _safe_int(dist_obj.get("bar_count", payload.get("secondary_bar_count")), 0)
        s_dia = _snap_dia(_safe_float(dist_obj.get("dia_mm", payload.get("secondary_bar_dia_mm"))) or 0.0, warnings)
        if p_cnt > 0 and p_dia > 0 and member.primary_bar_count == 0:
            updates["primary_bar_count"] = p_cnt
            updates["primary_bar_dia_mm"] = p_dia
        if s_cnt > 0 and s_dia > 0 and member.secondary_bar_count == 0:
            updates["secondary_bar_count"] = s_cnt
            updates["secondary_bar_dia_mm"] = s_dia

        t_dia = _snap_dia(_safe_float(stir_obj.get("dia_mm", payload.get("tie_dia_mm"))) or 0.0, warnings)
        t_c = _extract_ai_spacing(stir_obj) or (_safe_float(payload.get("tie_conf_spacing_m")) or 0.0)
        t_u = _safe_float(stir_obj.get("unconf_spacing_m", payload.get("tie_unconf_spacing_m"))) or t_c
        if t_dia > 0 and t_c > 0.0 and member.tie_dia_mm == 0:
            updates["tie_dia_mm"] = t_dia
            updates["tie_conf_spacing_m"] = t_c
            updates["tie_unconf_spacing_m"] = t_u

    elif m_type in {"slab", "staircase"}:
        m_dia = _snap_dia(_safe_float(main_obj.get("dia_mm", payload.get("main_bar_dia_mm"))) or 0.0, warnings)
        m_sp = _extract_ai_spacing(main_obj) or (_safe_float(payload.get("main_spacing_m")) or 0.0)
        d_dia = _snap_dia(_safe_float(dist_obj.get("dia_mm", payload.get("dist_bar_dia_mm"))) or 0.0, warnings)
        d_sp = _extract_ai_spacing(dist_obj) or (_safe_float(payload.get("dist_spacing_m")) or 0.0)
        if m_dia > 0 and m_sp > 0.0 and member.main_bar_dia_mm == 0:
            updates["main_bar_dia_mm"] = m_dia
            updates["main_spacing_m"] = m_sp
        if d_dia > 0 and d_sp > 0.0 and member.dist_bar_dia_mm == 0:
            updates["dist_bar_dia_mm"] = d_dia
            updates["dist_spacing_m"] = d_sp

        if m_type == "slab":
            te_sides = _safe_int(top_ex_obj.get("sides", payload.get("top_extra_sides")), 0)
            te_dia = _snap_dia(_safe_float(top_ex_obj.get("dia_mm", payload.get("top_extra_dia_mm"))) or 0.0, warnings)
            te_sp = _extract_ai_spacing(top_ex_obj) or (_safe_float(payload.get("top_extra_spacing_m")) or 0.0)
            if te_sides > 0 and te_dia > 0 and te_sp > 0.0 and member.top_extra_sides == 0:
                updates["top_extra_sides"] = te_sides
                updates["top_extra_dia_mm"] = te_dia
                updates["top_extra_spacing_m"] = te_sp
        else:
            l_dia = _snap_dia(_safe_float(land_obj.get("dia_mm", payload.get("landing_bar_dia_mm"))) or 0.0, warnings)
            l_sp = _extract_ai_spacing(land_obj) or (_safe_float(payload.get("landing_spacing_m")) or 0.0)
            if l_dia > 0 and l_sp > 0.0 and member.landing_bar_dia_mm == 0:
                updates["landing_bar_dia_mm"] = l_dia
                updates["landing_spacing_m"] = l_sp

    elif m_type == "footing":
        bx_dia = _snap_dia(_safe_float(main_obj.get("dia_mm", payload.get("bar_x_dia_mm"))) or 0.0, warnings)
        bx_sp = _extract_ai_spacing(main_obj) or (_safe_float(payload.get("bar_x_spacing_m")) or 0.0)
        by_dia = _snap_dia(_safe_float(dist_obj.get("dia_mm", payload.get("bar_y_dia_mm"))) or 0.0, warnings)
        by_sp = _extract_ai_spacing(dist_obj) or (_safe_float(payload.get("bar_y_spacing_m")) or 0.0)
        if bx_dia > 0 and bx_sp > 0.0 and member.bar_x_dia_mm == 0:
            updates["bar_x_dia_mm"] = bx_dia
            updates["bar_x_spacing_m"] = bx_sp
        if by_dia > 0 and by_sp > 0.0 and member.bar_y_dia_mm == 0:
            updates["bar_y_dia_mm"] = by_dia
            updates["bar_y_spacing_m"] = by_sp

        st_cnt = _safe_int(start_obj.get("bar_count", payload.get("starter_count")), 0)
        st_dia = _snap_dia(_safe_float(start_obj.get("dia_mm", payload.get("starter_dia_mm"))) or 0.0, warnings)
        if st_cnt > 0 and st_dia > 0 and member.starter_count == 0:
            updates["starter_count"] = st_cnt
            updates["starter_dia_mm"] = st_dia

    elif m_type == "shear_wall":
        v_dia = _snap_dia(_safe_float(main_obj.get("dia_mm", payload.get("vert_bar_dia_mm"))) or 0.0, warnings)
        v_sp = _extract_ai_spacing(main_obj) or (_safe_float(payload.get("vert_spacing_m")) or 0.0)
        h_dia = _snap_dia(_safe_float(dist_obj.get("dia_mm", payload.get("horiz_bar_dia_mm"))) or 0.0, warnings)
        h_sp = _extract_ai_spacing(dist_obj) or (_safe_float(payload.get("horiz_spacing_m")) or 0.0)
        if v_dia > 0 and v_sp > 0.0 and member.vert_bar_dia_mm == 0:
            updates["vert_bar_dia_mm"] = v_dia
            updates["vert_spacing_m"] = v_sp
        if h_dia > 0 and h_sp > 0.0 and member.horiz_bar_dia_mm == 0:
            updates["horiz_bar_dia_mm"] = h_dia
            updates["horiz_spacing_m"] = h_sp

        be_len = _safe_float(be_obj.get("zone_length_m", payload.get("boundary_zone_length_m"))) or 0.0
        be_cnt = _safe_int(be_obj.get("bar_count", payload.get("boundary_bar_count")), 0)
        be_dia = _snap_dia(_safe_float(be_obj.get("bar_dia_mm", payload.get("boundary_bar_dia_mm"))) or 0.0, warnings)
        bt_dia = _snap_dia(
            _safe_float(be_obj.get("tie_dia_mm", stir_obj.get("dia_mm", payload.get("boundary_tie_dia_mm")))) or 0.0,
            warnings,
        )
        bt_sp = (
            _safe_float(be_obj.get("tie_spacing_m"))
            or _extract_ai_spacing(stir_obj)
            or (_safe_float(payload.get("boundary_tie_spacing_m")) or 0.0)
        )
        if be_len > 0.0 and member.boundary_zone_length_m == 0.0:
            updates["boundary_zone_length_m"] = be_len
        if be_cnt > 0 and be_dia > 0 and member.boundary_bar_count == 0:
            updates["boundary_bar_count"] = be_cnt
            updates["boundary_bar_dia_mm"] = be_dia
        if bt_dia > 0 and bt_sp > 0.0 and member.boundary_tie_dia_mm == 0:
            updates["boundary_tie_dia_mm"] = bt_dia
            updates["boundary_tie_spacing_m"] = bt_sp

    if not updates:
        return member, False
    return dataclasses.replace(member, **updates), True


def _build_slab_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]]]:
    meta = row.raw_metadata or {}
    unit = row.source_unit
    _, t_m, lx_m = _split_triplet_dims(row)
    ly_m = _parse_dim_m(row.breadth, unit)

    drop_depth_m = _parse_dim_m(
        meta.get("drop_depth_m", meta.get("drop_depth")),
        "m" if "drop_depth_m" in meta else unit,
    )
    wall_thick_m = _parse_dim_m(
        meta.get("wall_thick_m", meta.get("wall_thick")),
        "m" if "wall_thick_m" in meta else unit,
    )
    subtype = _detect_slab_subtype(row, drop_depth_m)

    chair_dia_mm = snap_diameter_mm(meta.get("chair_dia_mm", meta.get("chair_dia", 12))) or 12
    chair_rate = _safe_float(meta.get("chair_rate_per_m2"))
    chair_rate_per_m2 = chair_rate if chair_rate is not None else 1.0
    cranks = max(0, _safe_int(meta.get("cranks_per_bar"), 0))
    bends = max(0, _safe_int(meta.get("bends_90_per_bar"), 0))

    unparsed: list[tuple[str, str]] = []
    main_dia, main_sp = 0, 0.0
    dist_dia, dist_sp = 0, 0.0

    main_raw = row.main_rebar_spec.strip()
    dist_raw = row.dist_or_sec_rebar_spec.strip()
    stir_raw = row.stirrup_or_tie_spec.strip()

    if main_raw:
        main_tokens = _extract_spacing_tokens(main_raw, warnings)
        if not main_tokens:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            main_dia, main_sp = main_tokens[0].dia_mm, main_tokens[0].s1_m
            if len(main_tokens) >= 2 and not dist_raw:
                dist_dia, dist_sp = main_tokens[1].dia_mm, main_tokens[1].s1_m
            elif main_tokens[0].both_ways and not dist_raw:
                dist_dia, dist_sp = main_dia, main_sp

    if dist_raw:
        dist_tokens = _extract_spacing_tokens(dist_raw, warnings)
        if not dist_tokens:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        else:
            dist_dia, dist_sp = dist_tokens[0].dia_mm, dist_tokens[0].s1_m

    top_extra_sides = max(0, _safe_int(meta.get("top_extra_sides"), 0))
    top_extra_dia = snap_diameter_mm(meta.get("top_extra_dia_mm", 0))
    top_extra_sp = parse_length_to_meters(meta.get("top_extra_spacing_m", 0.0))

    top_extra_str = str(meta.get("top_extra") or "").strip()
    if top_extra_str:
        if top_extra_sides == 0:
            m_sides = _TOP_EXTRA_SIDES_RE.search(top_extra_str)
            top_extra_sides = int(m_sides.group(1)) if m_sides else (4 if subtype == "two_way" else 2)
        te_toks = _extract_spacing_tokens(top_extra_str, warnings)
        if te_toks:
            top_extra_dia = top_extra_dia or te_toks[0].dia_mm
            top_extra_sp = top_extra_sp or te_toks[0].s1_m
    elif stir_raw:
        stir_toks = _extract_spacing_tokens(stir_raw, warnings)
        if stir_toks and (top_extra_sides > 0 or "extra" in stir_raw.lower() or "top" in stir_raw.lower()):
            if top_extra_sides == 0:
                m_sides = _TOP_EXTRA_SIDES_RE.search(stir_raw)
                top_extra_sides = int(m_sides.group(1)) if m_sides else (4 if subtype == "two_way" else 2)
            top_extra_dia = top_extra_dia or stir_toks[0].dia_mm
            top_extra_sp = top_extra_sp or stir_toks[0].s1_m
        elif not stir_toks:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))

    member = MemberInput(
        id=member_id,
        member_type="slab",
        subtype=subtype,
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        lx_m=lx_m,
        ly_m=ly_m,
        thickness_m=t_m,
        drop_depth_m=drop_depth_m,
        wall_thick_m=wall_thick_m,
        chair_dia_mm=chair_dia_mm,
        chair_rate_per_m2=chair_rate_per_m2,
        main_bar_dia_mm=main_dia,
        main_spacing_m=main_sp,
        dist_bar_dia_mm=dist_dia,
        dist_spacing_m=dist_sp,
        cranks_per_bar=cranks,
        bends_90_per_bar=bends,
        top_extra_sides=top_extra_sides,
        top_extra_dia_mm=top_extra_dia,
        top_extra_spacing_m=top_extra_sp,
    )
    return member, unparsed


def _build_beam_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    default_slab_thickness_m: float,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]], float]:
    width_m, depth_m, length_m = _split_triplet_dims(row)
    t_slab_m = _parse_dim_m(row.breadth, row.source_unit)
    if t_slab_m <= 0.0 and default_slab_thickness_m > 0.0:
        t_slab_m = float(default_slab_thickness_m)

    unparsed: list[tuple[str, str]] = []
    top_cnt, top_dia = 0, 0
    bot_cnt, bot_dia = 0, 0
    ext_cnt, ext_dia = 0, 0

    main_raw = row.main_rebar_spec.strip()
    if main_raw:
        tokens = _extract_count_dia_tokens(main_raw, warnings)
        if not tokens:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            tagged = [t for t in tokens if t.role in {"top", "bot", "extra"}]
            if tagged:
                for tok in tokens:
                    if tok.role == "top":
                        if top_cnt == 0:
                            top_cnt, top_dia = tok.count, tok.dia_mm
                        else:
                            _add_warning(
                                warnings,
                                f"IGNORED_DUPLICATE_ROLE_REBAR:{row.row_id}:top:{tok.count}-{tok.raw_dia_mm:g}mm",
                            )
                    elif tok.role == "bot":
                        if bot_cnt == 0:
                            bot_cnt, bot_dia = tok.count, tok.dia_mm
                        else:
                            _add_warning(
                                warnings,
                                f"IGNORED_DUPLICATE_ROLE_REBAR:{row.row_id}:bot:{tok.count}-{tok.raw_dia_mm:g}mm",
                            )
                    elif tok.role == "extra":
                        if ext_cnt == 0:
                            ext_cnt, ext_dia = tok.count, tok.dia_mm
                        else:
                            _add_warning(
                                warnings,
                                f"IGNORED_DUPLICATE_ROLE_REBAR:{row.row_id}:extra:{tok.count}-{tok.raw_dia_mm:g}mm",
                            )
                    elif tok.role in {"thru", ""}:
                        if bot_cnt == 0:
                            bot_cnt, bot_dia = tok.count, tok.dia_mm
                        elif top_cnt == 0:
                            top_cnt, top_dia = tok.count, tok.dia_mm
                        else:
                            _add_warning(
                                warnings,
                                f"IGNORED_DUPLICATE_ROLE_REBAR:{row.row_id}:{tok.role or 'untagged'}:{tok.count}-{tok.raw_dia_mm:g}mm",
                            )
            elif len(tokens) == 1:
                # Single untagged / 'thru' spec goes to bottom_bar_count so total matches
                # calc_verifier and IS-456 minimum tension steel check uses full bar area.
                bot_cnt, bot_dia = tokens[0].count, tokens[0].dia_mm
            else:
                top_cnt, top_dia = tokens[0].count, tokens[0].dia_mm
                bot_cnt, bot_dia = tokens[1].count, tokens[1].dia_mm
                if len(tokens) >= 3:
                    ext_cnt, ext_dia = tokens[2].count, tokens[2].dia_mm

    dist_raw = row.dist_or_sec_rebar_spec.strip()
    if dist_raw:
        dist_tokens = _extract_count_dia_tokens(dist_raw, warnings)
        if not dist_tokens:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        elif ext_cnt == 0:
            ext_cnt, ext_dia = dist_tokens[0].count, dist_tokens[0].dia_mm

    stir_legs, stir_dia, stir_sp = 2, 0, 0.0
    stir_raw = row.stirrup_or_tie_spec.strip()
    if stir_raw:
        stir_tokens = _extract_spacing_tokens(stir_raw, warnings)
        if not stir_tokens:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))
        else:
            stir_legs = stir_tokens[0].legs if stir_tokens[0].has_legs else 2
            stir_dia = stir_tokens[0].dia_mm
            stir_sp = stir_tokens[0].s1_m

    member = MemberInput(
        id=member_id,
        member_type="beam",
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        width_m=width_m,
        depth_m=depth_m,
        length_m=length_m,
        slab_thickness_m=t_slab_m,
        top_bar_count=top_cnt,
        top_bar_dia_mm=top_dia,
        bottom_bar_count=bot_cnt,
        bottom_bar_dia_mm=bot_dia,
        extra_bar_count=ext_cnt,
        extra_bar_dia_mm=ext_dia,
        stirrup_legs=stir_legs,
        stirrup_dia_mm=stir_dia,
        stirrup_spacing_m=stir_sp,
    )
    return member, unparsed, t_slab_m


def _build_column_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]]]:
    meta = row.raw_metadata or {}
    width_m, depth_m, height_m = _split_triplet_dims(row)

    unparsed: list[tuple[str, str]] = []
    p_cnt, p_dia = 0, 0
    s_cnt, s_dia = 0, 0

    main_raw = row.main_rebar_spec.strip()
    if main_raw:
        tokens = _extract_count_dia_tokens(main_raw, warnings)
        if not tokens:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            p_cnt, p_dia = tokens[0].count, tokens[0].dia_mm
            if len(tokens) >= 2:
                s_cnt, s_dia = tokens[1].count, tokens[1].dia_mm

    dist_raw = row.dist_or_sec_rebar_spec.strip()
    if dist_raw:
        dist_tokens = _extract_count_dia_tokens(dist_raw, warnings)
        if not dist_tokens:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        elif s_cnt == 0:
            s_cnt, s_dia = dist_tokens[0].count, dist_tokens[0].dia_mm

    tie_dia, tie_conf_m, tie_unconf_m = 0, 0.0, 0.0
    stir_raw = row.stirrup_or_tie_spec.strip()
    if stir_raw:
        tie_tokens = _extract_spacing_tokens(stir_raw, warnings)
        if not tie_tokens:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))
        else:
            tie_dia = tie_tokens[0].dia_mm
            tie_conf_m = tie_tokens[0].s1_m
            tie_unconf_m = tie_tokens[0].s2_m if tie_tokens[0].s2_m > 0.0 else tie_tokens[0].s1_m

    member = MemberInput(
        id=member_id,
        member_type="column",
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        width_m=width_m,
        depth_m=depth_m,
        height_m=height_m,
        primary_bar_count=p_cnt,
        primary_bar_dia_mm=p_dia,
        secondary_bar_count=s_cnt,
        secondary_bar_dia_mm=s_dia,
        include_lap=bool(meta.get("include_lap", False)),
        tie_dia_mm=tie_dia,
        tie_conf_spacing_m=tie_conf_m,
        tie_unconf_spacing_m=tie_unconf_m,
    )
    return member, unparsed


def _build_footing_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]]]:
    meta = row.raw_metadata or {}
    unit = row.source_unit

    length_m = _parse_dim_m(row.span_or_length, unit) or _parse_dim_m(row.width, unit)
    breadth_m = _parse_dim_m(row.breadth, unit) or _parse_dim_m(row.width, unit)
    edge_depth_m, total_depth_m = _parse_footing_depths_m(row.depth_or_thick, unit)

    col_w_m = _parse_dim_m(
        meta.get("col_width_m", meta.get("col_width", meta.get("pedestal_width"))),
        "m" if "col_width_m" in meta else unit,
    )
    col_d_m = _parse_dim_m(
        meta.get("col_depth_m", meta.get("col_depth", meta.get("pedestal_depth"))),
        "m" if "col_depth_m" in meta else unit,
    )
    if (col_w_m == 0.0 or col_d_m == 0.0) and isinstance(meta.get("col_size"), str):
        col_dims = _parse_dim_list_m(meta["col_size"], unit)
        if len(col_dims) >= 2:
            col_w_m, col_d_m = col_dims[0], col_dims[1]

    hook_raw = meta.get("starter_foot_hook_m", 0.3)
    starter_hook_m = _parse_dim_m(hook_raw, "m") or 0.3

    subtype = str(meta.get("subtype") or "").strip().lower()
    if not subtype:
        subtype = "isolated_sloped" if total_depth_m > edge_depth_m else "isolated"

    unparsed: list[tuple[str, str]] = []
    bx_dia, bx_sp = 0, 0.0
    by_dia, by_sp = 0, 0.0
    starter_cnt, starter_dia = 0, 0

    main_raw = row.main_rebar_spec.strip()
    if main_raw:
        main_tokens = _extract_spacing_tokens(main_raw, warnings)
        if not main_tokens:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            bx_dia, bx_sp = main_tokens[0].dia_mm, main_tokens[0].s1_m
            if len(main_tokens) >= 2:
                by_dia, by_sp = main_tokens[1].dia_mm, main_tokens[1].s1_m
            elif main_tokens[0].both_ways:
                by_dia, by_sp = bx_dia, bx_sp

    dist_raw = row.dist_or_sec_rebar_spec.strip()
    if dist_raw:
        starter_tokens = _extract_count_dia_tokens(dist_raw, warnings)
        y_tokens = _extract_spacing_tokens(dist_raw, warnings)
        if not starter_tokens and not y_tokens:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        else:
            if starter_tokens:
                starter_cnt, starter_dia = starter_tokens[0].count, starter_tokens[0].dia_mm
            if y_tokens and by_dia == 0:
                by_dia, by_sp = y_tokens[0].dia_mm, y_tokens[0].s1_m

    stir_raw = row.stirrup_or_tie_spec.strip()
    if stir_raw:
        stir_starters = _extract_count_dia_tokens(stir_raw, warnings)
        if stir_starters and starter_cnt == 0:
            starter_cnt, starter_dia = stir_starters[0].count, stir_starters[0].dia_mm
        elif not stir_starters:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))

    member = MemberInput(
        id=member_id,
        member_type="footing",
        subtype=subtype,
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        length_m=length_m,
        breadth_m=breadth_m,
        edge_depth_m=edge_depth_m,
        total_depth_m=total_depth_m,
        col_width_m=col_w_m,
        col_depth_m=col_d_m,
        bar_x_dia_mm=bx_dia,
        bar_x_spacing_m=bx_sp,
        bar_y_dia_mm=by_dia,
        bar_y_spacing_m=by_sp,
        starter_count=starter_cnt,
        starter_dia_mm=starter_dia,
        starter_foot_hook_m=starter_hook_m,
    )
    return member, unparsed


def _build_staircase_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]]]:
    unit = row.source_unit
    width_m = _parse_dim_m(row.width, unit)
    waist_m = _parse_dim_m(row.depth_or_thick, unit)
    run_m = _parse_dim_m(row.span_or_length, unit)

    (
        rise_m,
        tread_m,
        riser_m,
        num_steps,
        landing_length_m,
        num_landings,
        landing_dia_mm,
        landing_sp_m,
        _,
    ) = _parse_staircase_details(row)

    unparsed: list[tuple[str, str]] = []
    main_dia, main_sp = 0, 0.0
    dist_dia, dist_sp = 0, 0.0

    main_raw = row.main_rebar_spec.strip()
    if main_raw:
        m_toks = _extract_spacing_tokens(main_raw, warnings)
        if not m_toks:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            main_dia, main_sp = m_toks[0].dia_mm, m_toks[0].s1_m

    dist_raw = row.dist_or_sec_rebar_spec.strip()
    if dist_raw:
        d_toks = _extract_spacing_tokens(dist_raw, warnings)
        if not d_toks:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        else:
            dist_dia, dist_sp = d_toks[0].dia_mm, d_toks[0].s1_m

    stir_raw = row.stirrup_or_tie_spec.strip()
    if stir_raw:
        l_toks = _extract_spacing_tokens(stir_raw, warnings)
        if not l_toks:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))
        else:
            landing_dia_mm = l_toks[0].dia_mm
            landing_sp_m = l_toks[0].s1_m

    member = MemberInput(
        id=member_id,
        member_type="staircase",
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        width_m=width_m,
        waist_thickness_m=waist_m,
        run_m=run_m,
        rise_m=rise_m,
        tread_m=tread_m,
        riser_m=riser_m,
        num_steps=num_steps,
        landing_length_m=landing_length_m,
        num_landings=num_landings,
        main_bar_dia_mm=main_dia,
        main_spacing_m=main_sp,
        dist_bar_dia_mm=dist_dia,
        dist_spacing_m=dist_sp,
        landing_bar_dia_mm=landing_dia_mm,
        landing_spacing_m=landing_sp_m,
    )
    return member, unparsed


def _build_shear_wall_member(
    row: InternalRowState,
    member_id: str,
    qty: int,
    c_grade: str | None,
    s_grade: str | None,
    warnings: list[str],
) -> tuple[MemberInput, list[tuple[str, str]]]:
    meta = row.raw_metadata or {}
    unit = row.source_unit

    thick_m = _parse_dim_m(row.width, unit)
    height_m = _parse_dim_m(row.depth_or_thick, unit)
    length_m = _parse_dim_m(row.span_or_length, unit)
    breadth_m = _parse_dim_m(row.breadth, unit)
    if breadth_m > 0.0 and (height_m <= 0.0 or abs(height_m - thick_m) < 1e-9):
        height_m = breadth_m

    unparsed: list[tuple[str, str]] = []
    vert_dia, vert_sp = 0, 0.0
    horiz_dia, horiz_sp = 0, 0.0
    be_len_m = _parse_dim_m(
        meta.get("boundary_zone_length_m", meta.get("boundary_zone_length", meta.get("be_length_m", meta.get("be_length")))),
        "m" if ("boundary_zone_length_m" in meta or "be_length_m" in meta) else unit,
    )
    be_cnt = max(0, _safe_int(meta.get("boundary_bar_count", meta.get("be_bar_count")), 0))
    be_dia = snap_diameter_mm(meta.get("boundary_bar_dia_mm", meta.get("be_bar_dia_mm", 0)))
    bt_dia, bt_sp = 0, 0.0

    main_raw = row.main_rebar_spec.strip()
    if main_raw:
        v_toks = _extract_spacing_tokens(main_raw, warnings)
        if not v_toks:
            unparsed.append(("main_rebar_spec", main_raw))
        else:
            vert_dia, vert_sp = v_toks[0].dia_mm, v_toks[0].s1_m

    dist_raw = row.dist_or_sec_rebar_spec.strip()
    if dist_raw:
        h_toks = _extract_spacing_tokens(dist_raw, warnings)
        if not h_toks:
            unparsed.append(("dist_or_sec_rebar_spec", dist_raw))
        else:
            horiz_dia, horiz_sp = h_toks[0].dia_mm, h_toks[0].s1_m

    stir_raw = row.stirrup_or_tie_spec.strip()
    if stir_raw:
        be_bar_toks = _extract_count_dia_tokens(stir_raw, warnings)
        bt_toks = _extract_spacing_tokens(stir_raw, warnings)
        if be_bar_toks and be_cnt == 0:
            be_cnt, be_dia = be_bar_toks[0].count, be_bar_toks[0].dia_mm
        if bt_toks:
            bt_dia, bt_sp = bt_toks[0].dia_mm, bt_toks[0].s1_m
        if not be_bar_toks and not bt_toks:
            unparsed.append(("stirrup_or_tie_spec", stir_raw))

    if be_len_m <= 0.0:
        notes_blob = " ; ".join(
            p for p in (stir_raw, row.zone_or_level.strip(), row.breadth.strip()) if p
        )
        m_be = _BE_LENGTH_RE.search(notes_blob)
        if m_be:
            be_len_m = _parse_dim_m(m_be.group(1), unit)

    if isinstance(meta.get("boundary_bars"), str) and be_cnt == 0:
        meta_be = _extract_count_dia_tokens(meta["boundary_bars"], warnings)
        if meta_be:
            be_cnt, be_dia = meta_be[0].count, meta_be[0].dia_mm

    member = MemberInput(
        id=member_id,
        member_type="shear_wall",
        qty=qty,
        concrete_grade=c_grade,
        steel_grade=s_grade,
        length_m=length_m,
        height_m=height_m,
        thickness_m=thick_m,
        vert_bar_dia_mm=vert_dia,
        vert_spacing_m=vert_sp,
        horiz_bar_dia_mm=horiz_dia,
        horiz_spacing_m=horiz_sp,
        boundary_zone_length_m=be_len_m,
        boundary_bar_count=be_cnt,
        boundary_bar_dia_mm=be_dia,
        boundary_tie_dia_mm=bt_dia,
        boundary_tie_spacing_m=bt_sp,
    )
    return member, unparsed


def parse_rebar_row(
    row: InternalRowState,
    ai_gateway: TextJsonGatewayProtocol | None = None,
    default_slab_thickness_m: float = 0.0,
) -> tuple[MemberInput, RawStage3Row, list[str], bool]:
    """Parse one ``InternalRowState`` into ``(MemberInput, RawStage3Row, warnings, ai_mapped)``."""
    warnings: list[str] = []
    raw_row = row_to_raw_stage3_row(row)
    member_id = raw_row.mark
    qty = _parse_plan_count_int(row.plan_count)
    c_grade = row.concrete_grade.strip() or None
    s_grade = row.steel_grade.strip() or None

    el_type = row.element_type
    unparsed: list[tuple[str, str]] = []

    if el_type == ElementType.SLAB:
        member, unparsed = _build_slab_member(row, member_id, qty, c_grade, s_grade, warnings)
    elif el_type == ElementType.BEAM:
        member, unparsed, resolved_t_slab = _build_beam_member(
            row, member_id, qty, c_grade, s_grade, default_slab_thickness_m, warnings
        )
        if not raw_row.breadth.strip() and resolved_t_slab > 0.0:
            raw_row = dataclasses.replace(raw_row, breadth=f"{resolved_t_slab:g}m")
    elif el_type == ElementType.COLUMN:
        member, unparsed = _build_column_member(row, member_id, qty, c_grade, s_grade, warnings)
    elif el_type == ElementType.FOOTING:
        member, unparsed = _build_footing_member(row, member_id, qty, c_grade, s_grade, warnings)
    elif el_type == ElementType.STAIRCASE:
        member, unparsed = _build_staircase_member(row, member_id, qty, c_grade, s_grade, warnings)
    elif el_type == ElementType.SHEAR_WALL:
        member, unparsed = _build_shear_wall_member(row, member_id, qty, c_grade, s_grade, warnings)
    else:
        _add_warning(warnings, f"UNSUPPORTED_ELEMENT_TYPE:{row.row_id}:{el_type}")
        member = MemberInput(
            id=member_id,
            member_type=str(el_type).lower(),
            qty=qty,
            concrete_grade=c_grade,
            steel_grade=s_grade,
        )

    ai_mapped = False
    if unparsed:
        if ai_gateway is None:
            for field_name, raw_val in unparsed:
                _add_warning(
                    warnings,
                    f"UNPARSEABLE_REBAR:{row.row_id}:{field_name}:{raw_val!r} (no AI gateway)",
                )
        else:
            payload = {
                "row_id": row.row_id,
                "element_type": row.element_type.value,
                "mark": member_id,
                "zone_or_level": row.zone_or_level,
                "width": raw_row.width,
                "depth_or_thick": raw_row.depth_or_thick,
                "span_or_length": raw_row.span_or_length,
                "breadth": raw_row.breadth,
                "concrete_grade": row.concrete_grade,
                "steel_grade": row.steel_grade,
                "main_rebar_spec": row.main_rebar_spec,
                "dist_or_sec_rebar_spec": row.dist_or_sec_rebar_spec,
                "stirrup_or_tie_spec": row.stirrup_or_tie_spec,
                "unparsed_fields": [f for f, _ in unparsed],
            }
            metadata = {
                "stage": "4A",
                "row_id": row.row_id,
                "mark": member_id,
                "element_type": row.element_type.value,
            }
            try:
                prompt = load_stage4_prompt("stage4_rebar_mapper")
                ai_resp = ai_gateway.call_text_json(
                    prompt=prompt,
                    payload=payload,
                    schema_name="stage4_rebar_mapper",
                    metadata=metadata,
                )
            except Exception as exc:
                _add_warning(
                    warnings,
                    f"{type(exc).__name__} on {row.row_id}: {exc}; degraded to deterministic partial parse.",
                )
            else:
                if isinstance(ai_resp, dict):
                    member, ai_mapped = _apply_ai_payload(member, ai_resp, warnings)
                    if not ai_mapped:
                        _add_warning(
                            warnings,
                            f"AI_MAPPER_NO_FIELDS:{row.row_id}: AI response yielded no usable rebar fields.",
                        )
                else:
                    _add_warning(
                        warnings,
                        f"AI_MAPPER_INVALID_PAYLOAD:{row.row_id}: expected dict from call_text_json.",
                    )

    return member, raw_row, warnings, ai_mapped


def parse_verified_rows_to_members(
    rows: list[InternalRowState],
    ai_gateway: TextJsonGatewayProtocol | None = None,
    default_slab_thickness_m: float = 0.0,
) -> ParsedRebarBridgeResult:
    """Convert Stage 3 ``InternalRowState`` rows into BOQ ``MemberInput`` + ``RawStage3Row`` lists."""
    members: list[MemberInput] = []
    raw_rows: list[RawStage3Row] = []
    warnings: list[str] = []
    skipped_row_ids: list[str] = []
    ai_mapped_row_ids: list[str] = []

    for row in rows:
        if row.manual_review_status.strip().upper() == "EXCLUDED":
            skipped_row_ids.append(row.row_id)
            continue

        member, raw_row, row_warnings, ai_mapped = parse_rebar_row(
            row,
            ai_gateway=ai_gateway,
            default_slab_thickness_m=default_slab_thickness_m,
        )
        members.append(member)
        raw_rows.append(raw_row)
        for w in row_warnings:
            _add_warning(warnings, w)
        if ai_mapped:
            ai_mapped_row_ids.append(row.row_id)

    return ParsedRebarBridgeResult(
        members=members,
        raw_rows=raw_rows,
        warnings=warnings,
        skipped_row_ids=skipped_row_ids,
        ai_mapped_row_ids=ai_mapped_row_ids,
    )
