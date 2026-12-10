"""Non-circular baseline bounds verifier and max-2 recalculation loop (Stage 4C)."""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.boq_engine import BoqResult, MemberInput, MixConfig, calculate_project_boq

_INCH_TO_M: float = 0.0254
_FOOT_TO_M: float = 0.3048
_DRY_VOLUME_FACTOR: float = 1.54
_UNIT_WEIGHT_DENOM: float = 162.2

_ALLOWED_PATCH_RULES: frozenset[str] = frozenset(
    {"mm_in_stirrup_swap", "ft_in_unit_mismatch", "qty_double_count"}
)

_INTENSITY_BOUNDS_KG_M3: dict[str, tuple[float, float]] = {
    "slab": (20.0, 180.0),
    "beam": (45.0, 350.0),
    "column": (50.0, 450.0),
    "footing": (25.0, 160.0),
    "staircase": (35.0, 190.0),
    "shear_wall": (55.0, 320.0),
}

_FT_IN_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(?:'|ft|feet|foot)(?:[\s-]*(\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)?)?\s*$""",
    re.IGNORECASE,
)
_IN_ONLY_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)\s*$""",
    re.IGNORECASE,
)
_METRIC_DIM_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)\s*$""",
    re.IGNORECASE,
)
_PLAIN_NUM_RE = re.compile(r"""^\s*([+-]?\d+(?:\.\d+)?)\s*$""")
_MULTI_DIM_SPLIT_RE = re.compile(r"""\s*(?:\u00d7|[xX*])\s*""")

_COUNT_DIA_RE = re.compile(
    r"""(\d+)\s*[-xX\u00d7]\s*(\d+(?:\.\d+)?)\s*mm(?:\s+(top|bot|bottom|extra|starters?))?""",
    re.IGNORECASE,
)
_SPACING_SPEC_RE = re.compile(
    r"""(?:(\d+)\s*L\b[\s-]*)?(?:\d+\s*[- ]?curtains?\s*)?(\d+(?:\.\d+)?)\s*mm\s*@\s*(\d+(?:\.\d+)?)\s*(?:/\s*(\d+(?:\.\d+)?)\s*)?(mm|cm|m|"|in)?""",
    re.IGNORECASE,
)
_FY_RE = re.compile(r"""(\d{3,4})""")

_UNIT_CONVERSION_RATIOS: tuple[float, ...] = (
    1.0 / _INCH_TO_M,  # inches entered in meters field (e.g. 9.0 vs 0.2286)
    1.0 / _FOOT_TO_M,  # feet entered in meters field (e.g. 10.0 vs 3.048)
    1000.0,            # mm entered in meters field
    100.0,             # cm entered in meters field
    _INCH_TO_M,
    _FOOT_TO_M,
    0.001,
    0.01,
)


@dataclass
class RawStage3Row:
    row_id: str
    element_type: str
    mark: str
    width: str = ""
    depth_or_thick: str = ""
    span_or_length: str = ""
    breadth: str = ""
    plan_count: str | int = "1"
    concrete_grade: str = ""
    steel_grade: str = ""
    main_rebar_spec: str = ""
    dist_or_sec_rebar_spec: str = ""
    stirrup_or_tie_spec: str = ""
    source_unit: str = ""
    status_flag: str = "OK"
    manual_review_status: str = "VERIFIED"


@dataclass
class SignOffState:
    is_valid: bool = True
    invalidated_reason: str | None = None
    signed_by: str | None = None
    snapshot_sha256: str | None = None
    acknowledged_warnings: list[str] = field(default_factory=list)


@dataclass
class BoundsViolation:
    code: str
    member_id: str | None = None
    severity: str = "error"
    message: str = ""
    actual: float | str | None = None
    expected: str | float | None = None
    patchable_rule: str | None = None


@dataclass
class AutoPatch:
    rule: str
    member_id: str
    field_name: str
    old_value: Any
    new_value: Any
    reason: str = ""


@dataclass
class BaselineVerificationReport:
    passed: bool
    stage5_unlocked: bool
    baseline_volumes_m3: dict[str, float] = field(default_factory=dict)
    violations: list[BoundsViolation] = field(default_factory=list)
    patches_applied: list[AutoPatch] = field(default_factory=list)
    recalc_passes: int = 0
    min_steel_pct: dict[str, float] = field(default_factory=dict)
    max_steel_pct: float = 4.0
    intensity_bounds_kg_m3: dict[str, tuple[float, float]] = field(
        default_factory=lambda: dict(_INTENSITY_BOUNDS_KG_M3)
    )
    checked_members: int = 0
    conservation_passed: bool = True


@dataclass(frozen=True)
class _CountDiaSpec:
    count: int
    dia_mm: float
    role: str


@dataclass(frozen=True)
class _SpacingSpec:
    legs: int
    has_legs: bool
    dia_mm: float
    s1_m: float
    s2_m: float


def _round_half_up(value: float, decimals: int) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return 0.0
    quant = Decimal(10) ** -decimals
    rounded = float(Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP))
    return 0.0 if rounded == 0.0 else rounded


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


def _safe_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        try:
            val = float(cleaned)
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    return None


def independent_parse_dim_m(raw: str | float | int | None) -> float:
    """Independently parse an ASCII/Unicode imperial or metric dimension into meters."""
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0.0 else 0.0
    if not isinstance(raw, str):
        return 0.0

    text = _normalize_text(raw)
    if not text:
        return 0.0

    m_ft_in = _FT_IN_RE.match(text)
    if m_ft_in:
        feet = float(m_ft_in.group(1))
        inches = float(m_ft_in.group(2)) if m_ft_in.group(2) is not None else 0.0
        meters = feet * _FOOT_TO_M + inches * _INCH_TO_M
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    m_in = _IN_ONLY_RE.match(text)
    if m_in:
        meters = float(m_in.group(1)) * _INCH_TO_M
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    m_metric = _METRIC_DIM_RE.match(text)
    if m_metric:
        num = float(m_metric.group(1))
        unit = m_metric.group(2).lower()
        scale = 0.001 if unit == "mm" else (0.01 if unit == "cm" else 1.0)
        meters = num * scale
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    if _PLAIN_NUM_RE.match(text):
        val = _safe_float(text)
        return val if val is not None and val > 0.0 else 0.0

    return 0.0


def independent_parse_dims_m(raw: str) -> list[float]:
    """Parse multiplication-delimited dimension strings (e.g. '9″ × 18″ × 10′') into meters."""
    if not isinstance(raw, str):
        return []
    text = _normalize_text(raw)
    if not text:
        return []
    parts = [part.strip() for part in _MULTI_DIM_SPLIT_RE.split(text) if part.strip()]
    if not parts:
        return []
    parsed: list[float] = []
    for part in parts:
        val = independent_parse_dim_m(part)
        if val <= 0.0:
            return []
        parsed.append(val)
    return parsed


def _parse_spacing_m(raw: Any) -> float | None:
    """Parse spacing in meters (plain numbers stay raw; unit-suffixed strings convert to meters)."""
    plain = _safe_float(raw)
    if plain is not None:
        return plain
    if not isinstance(raw, str):
        return None
    text = _normalize_text(raw)
    if not text:
        return None
    m_ft_in = _FT_IN_RE.match(text)
    if m_ft_in:
        feet = float(m_ft_in.group(1))
        inches = float(m_ft_in.group(2)) if m_ft_in.group(2) is not None else 0.0
        meters = feet * _FOOT_TO_M + inches * _INCH_TO_M
        return meters if math.isfinite(meters) else None
    m_in = _IN_ONLY_RE.match(text)
    if m_in:
        meters = float(m_in.group(1)) * _INCH_TO_M
        return meters if math.isfinite(meters) else None
    m_metric = _METRIC_DIM_RE.match(text)
    if m_metric:
        num = float(m_metric.group(1))
        unit = m_metric.group(2).lower()
        scale = 0.001 if unit == "mm" else (0.01 if unit == "cm" else 1.0)
        meters = num * scale
        return meters if math.isfinite(meters) else None
    return None


def _parse_plan_count(raw: str | int | float | None) -> int:
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, str) and not raw.strip():
        return 1
    val = _safe_float(raw)
    if val is None or val <= 0.0:
        return 0
    rounded = _round_half_up(val, 0)
    return int(rounded) if abs(val - rounded) < 1e-6 else int(math.floor(val))


def _parse_fy_mpa(steel_grade: str | None) -> float:
    if not steel_grade:
        return 415.0
    m = _FY_RE.search(steel_grade)
    if not m:
        return 415.0
    val = float(m.group(1))
    return val if val > 0.0 else 415.0


def _circle_area_mm2(dia_mm: float) -> float:
    return math.pi * (dia_mm / 2.0) ** 2 if dia_mm > 0.0 else 0.0


def _parse_count_dia_specs(raw: str) -> list[_CountDiaSpec]:
    """Tokenize count-diameter rebar specs like '6-16mm' or '2-12mm top, 3-12mm bot'."""
    if not raw or not isinstance(raw, str):
        return []
    text = _normalize_text(raw)
    specs: list[_CountDiaSpec] = []
    for m in _COUNT_DIA_RE.finditer(text):
        cnt = int(m.group(1))
        dia = float(m.group(2))
        role_raw = (m.group(3) or "").strip().lower()
        if role_raw == "bottom":
            role = "bot"
        elif role_raw.startswith("starter"):
            role = "starter"
        else:
            role = role_raw
        specs.append(_CountDiaSpec(count=cnt, dia_mm=dia, role=role))
    return specs


def _parse_spacing_specs(raw: str) -> list[_SpacingSpec]:
    """Parse all stirrup/tie/mesh spacing specs independently into _SpacingSpec tokens."""
    if not raw or not isinstance(raw, str):
        return []
    text = _normalize_text(raw)
    specs: list[_SpacingSpec] = []
    for m in _SPACING_SPEC_RE.finditer(text):
        has_legs = m.group(1) is not None
        legs = int(m.group(1)) if has_legs else 2
        dia_mm = float(m.group(2))
        raw_s1 = float(m.group(3))
        raw_s2 = float(m.group(4)) if m.group(4) else 0.0
        unit = (m.group(5) or "mm").lower()
        if unit == "mm":
            scale = 0.001
        elif unit == "cm":
            scale = 0.01
        elif unit in ('"', "in"):
            scale = _INCH_TO_M
        else:
            scale = 1.0
        specs.append(
            _SpacingSpec(
                legs=legs,
                has_legs=has_legs,
                dia_mm=dia_mm,
                s1_m=raw_s1 * scale,
                s2_m=raw_s2 * scale,
            )
        )
    return specs


def _parse_spacing_spec(raw: str) -> _SpacingSpec | None:
    specs = _parse_spacing_specs(raw)
    return specs[0] if specs else None


def _parse_raw_dim_triplet(row: RawStage3Row) -> tuple[float, float, float]:
    """Extract (width_m, depth_m, span_m) independently, supporting 'W x D x L' in width."""
    w = independent_parse_dim_m(row.width)
    d = independent_parse_dim_m(row.depth_or_thick)
    l = independent_parse_dim_m(row.span_or_length)
    if w == 0.0 and row.width:
        dims = independent_parse_dims_m(row.width)
        if len(dims) == 3 and d == 0.0 and l == 0.0:
            return dims[0], dims[1], dims[2]
        if len(dims) == 2 and d == 0.0:
            return dims[0], dims[1], l
    return w, d, l


def _parse_footing_depths(raw_depth: str) -> tuple[float, float]:
    if not raw_depth:
        return 0.0, 0.0
    if "/" in raw_depth:
        parts = [p.strip() for p in raw_depth.split("/", 1)]
        d_edge = independent_parse_dim_m(parts[0])
        d_total = independent_parse_dim_m(parts[1]) or d_edge
        return d_edge, d_total
    d_single = independent_parse_dim_m(raw_depth)
    return d_single, d_single


def _extract_expected_raw_dims(
    member: MemberInput,
    row: RawStage3Row | None,
) -> tuple[dict[str, float], float]:
    """Compute independent raw metric dimension map and baseline volume for one member."""
    m_type = member.member_type.strip().lower()
    qty = _parse_plan_count(row.plan_count) if row is not None else _parse_plan_count(member.qty)
    if qty <= 0:
        return {}, 0.0

    dim_map: dict[str, float] = {}
    if m_type == "column":
        if row is not None:
            b, d, h = _parse_raw_dim_triplet(row)
        else:
            b = independent_parse_dim_m(member.width_m)
            d = independent_parse_dim_m(member.depth_m)
            h = independent_parse_dim_m(member.height_m)
        dim_map = {"width_m": b, "depth_m": d, "height_m": h}
        return dim_map, b * d * h * qty

    if m_type == "beam":
        if row is not None:
            b, d, length = _parse_raw_dim_triplet(row)
            t_slab = independent_parse_dim_m(row.breadth)
        else:
            b = independent_parse_dim_m(member.width_m)
            d = independent_parse_dim_m(member.depth_m)
            length = independent_parse_dim_m(member.length_m)
            t_slab = independent_parse_dim_m(member.slab_thickness_m)
        dim_map = {"width_m": b, "depth_m": d, "length_m": length, "slab_thickness_m": t_slab}
        net_d = max(0.0, d - t_slab)
        return dim_map, b * net_d * length * qty

    if m_type == "slab":
        if row is not None:
            _, t_m, lx = _parse_raw_dim_triplet(row)
            ly = independent_parse_dim_m(row.breadth)
        else:
            lx = independent_parse_dim_m(member.lx_m)
            ly = independent_parse_dim_m(member.ly_m)
            t_m = independent_parse_dim_m(member.thickness_m)
        dim_map = {"lx_m": lx, "ly_m": ly, "thickness_m": t_m}
        vol = lx * ly * t_m * qty
        if (member.subtype or "").strip().lower() == "sunk":
            drop_d = independent_parse_dim_m(member.drop_depth_m)
            wall_t = independent_parse_dim_m(member.wall_thick_m)
            vol += 2.0 * (lx + ly) * drop_d * wall_t * qty
        return dim_map, vol

    if m_type == "footing":
        if row is not None:
            length = independent_parse_dim_m(row.span_or_length) or independent_parse_dim_m(row.width)
            breadth = independent_parse_dim_m(row.breadth) or independent_parse_dim_m(row.width)
            d_edge, d_total = _parse_footing_depths(row.depth_or_thick)
        else:
            length = independent_parse_dim_m(member.length_m)
            breadth = independent_parse_dim_m(member.breadth_m)
            d_edge = independent_parse_dim_m(member.edge_depth_m)
            d_total = independent_parse_dim_m(member.total_depth_m) or d_edge
        dim_map = {
            "length_m": length,
            "breadth_m": breadth,
            "edge_depth_m": d_edge,
            "total_depth_m": d_total,
        }
        v_pad = length * breadth * d_edge
        col_w = independent_parse_dim_m(member.col_width_m)
        col_d = independent_parse_dim_m(member.col_depth_m)
        v_slope = 0.0
        if d_total > d_edge and col_w > 0.0 and col_d > 0.0:
            a_top = col_w * col_d
            a_bot = length * breadth
            v_slope = ((d_total - d_edge) / 3.0) * (a_top + a_bot + math.sqrt(a_top * a_bot))
        return dim_map, (v_pad + v_slope) * qty

    if m_type == "staircase":
        if row is not None:
            width = independent_parse_dim_m(row.width)
            t_waist = independent_parse_dim_m(row.depth_or_thick)
            run = independent_parse_dim_m(row.span_or_length)
            rise = independent_parse_dim_m(row.breadth)
        else:
            width = independent_parse_dim_m(member.width_m)
            t_waist = independent_parse_dim_m(member.waist_thickness_m)
            run = independent_parse_dim_m(member.run_m)
            rise = independent_parse_dim_m(member.rise_m)
        dim_map = {
            "width_m": width,
            "waist_thickness_m": t_waist,
            "run_m": run,
            "rise_m": rise,
        }
        slope_len = math.hypot(run, rise)
        tread = independent_parse_dim_m(member.tread_m)
        riser = independent_parse_dim_m(member.riser_m)
        n_steps = max(0, int(member.num_steps))
        landing_len = independent_parse_dim_m(member.landing_length_m)
        n_landings = max(0, int(member.num_landings))
        v_waist = slope_len * width * t_waist
        v_steps = 0.5 * tread * riser * width * n_steps
        v_land = landing_len * width * t_waist * n_landings
        return dim_map, (v_waist + v_steps + v_land) * qty

    if m_type == "shear_wall":
        if row is not None:
            thick = independent_parse_dim_m(row.width)
            height = independent_parse_dim_m(row.depth_or_thick)
            length = independent_parse_dim_m(row.span_or_length)
        else:
            thick = independent_parse_dim_m(member.thickness_m)
            height = independent_parse_dim_m(member.height_m)
            length = independent_parse_dim_m(member.length_m)
        dim_map = {"thickness_m": thick, "height_m": height, "length_m": length}
        return dim_map, length * height * thick * qty

    return {}, 0.0


def _check_bbs_lines_sanity(
    member_id: str,
    member_result: Any,
    violations: list[BoundsViolation],
) -> None:
    for line in member_result.bbs_lines:
        if line.count <= 0:
            continue
        if line.cut_length_m <= 0.0:
            violations.append(
                BoundsViolation(
                    code="INVALID_CUT_LENGTH",
                    member_id=member_id,
                    message=f"BBS line {line.mark} has non-positive cut length {line.cut_length_m}.",
                    actual=line.cut_length_m,
                    expected="> 0.0",
                )
            )
            continue
        min_expected_len = line.count * line.cut_length_m - 0.15
        if line.total_length_m < min_expected_len:
            violations.append(
                BoundsViolation(
                    code="BBS_LENGTH_MISMATCH",
                    member_id=member_id,
                    message=f"BBS line {line.mark} total length {line.total_length_m} < count * cut_len.",
                    actual=line.total_length_m,
                    expected=f">= {min_expected_len:.2f}",
                )
            )
        expected_wt = line.total_length_m * (line.dia_mm ** 2) / _UNIT_WEIGHT_DENOM
        wt_tol = max(0.15, 0.01 * expected_wt)
        if abs(line.weight_kg - expected_wt) > wt_tol:
            violations.append(
                BoundsViolation(
                    code="BBS_WEIGHT_MISMATCH",
                    member_id=member_id,
                    message=f"BBS line {line.mark} weight {line.weight_kg} differs from d^2/162.2*L ({expected_wt:.2f}).",
                    actual=line.weight_kg,
                    expected=f"{expected_wt:.2f} +/- {wt_tol:.2f}",
                )
            )


def _is_dia_spacing_swapped(dia: float | None, sp: float | None) -> bool:
    if dia is None or sp is None or dia < 50.0:
        return False
    return (0.0 < sp <= 0.032) or (6.0 <= sp <= 32.0)


def _check_stirrup_or_tie_spacing_sanity(
    member: MemberInput,
    row: RawStage3Row | None,
    violations: list[BoundsViolation],
) -> None:
    m_type = member.member_type.strip().lower()
    if m_type == "beam":
        sp = _parse_spacing_m(member.stirrup_spacing_m)
        dia = _safe_float(member.stirrup_dia_mm)
        if _is_dia_spacing_swapped(dia, sp):
            violations.append(
                BoundsViolation(
                    code="STIRRUP_DIA_SPACING_SWAPPED",
                    member_id=member.id,
                    message=f"Beam stirrup dia ({dia}) and spacing ({sp}) appear swapped.",
                    actual=f"dia={dia}, sp={sp}",
                    expected="dia in mm <= 32, spacing in m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )
        elif sp is not None and sp >= 10.0:
            violations.append(
                BoundsViolation(
                    code="STIRRUP_SPACING_UNIT_ERROR",
                    member_id=member.id,
                    message=f"Beam stirrup spacing {sp} m appears to be in mm.",
                    actual=sp,
                    expected="< 1.0 m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )
    elif m_type == "column":
        s_conf = _parse_spacing_m(member.tie_conf_spacing_m)
        s_unconf = _parse_spacing_m(member.tie_unconf_spacing_m)
        dia = _safe_float(member.tie_dia_mm)
        if _is_dia_spacing_swapped(dia, s_conf):
            violations.append(
                BoundsViolation(
                    code="TIE_DIA_SPACING_SWAPPED",
                    member_id=member.id,
                    message=f"Column tie dia ({dia}) and spacing ({s_conf}) appear swapped.",
                    actual=f"dia={dia}, sp={s_conf}",
                    expected="dia in mm <= 32, spacing in m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )
        if (s_conf is not None and s_conf >= 10.0) or (s_unconf is not None and s_unconf >= 10.0):
            violations.append(
                BoundsViolation(
                    code="TIE_SPACING_UNIT_ERROR",
                    member_id=member.id,
                    message="Column tie spacing >= 10 m appears to be in mm.",
                    actual=f"conf={s_conf}, unconf={s_unconf}",
                    expected="< 1.0 m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )
    elif m_type == "shear_wall":
        bt_sp = _parse_spacing_m(member.boundary_tie_spacing_m)
        bt_dia = _safe_float(member.boundary_tie_dia_mm)
        if _is_dia_spacing_swapped(bt_dia, bt_sp):
            violations.append(
                BoundsViolation(
                    code="BOUNDARY_TIE_DIA_SPACING_SWAPPED",
                    member_id=member.id,
                    message=f"Shear wall boundary tie dia ({bt_dia}) and spacing ({bt_sp}) appear swapped.",
                    actual=f"dia={bt_dia}, sp={bt_sp}",
                    expected="dia in mm <= 32, spacing in m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )
        elif bt_sp is not None and bt_sp >= 10.0:
            violations.append(
                BoundsViolation(
                    code="BOUNDARY_TIE_SPACING_UNIT_ERROR",
                    member_id=member.id,
                    message=f"Shear wall boundary tie spacing {bt_sp} m appears to be in mm.",
                    actual=bt_sp,
                    expected="< 1.0 m",
                    patchable_rule="mm_in_stirrup_swap",
                )
            )

    if row is not None and row.stirrup_or_tie_spec:
        parsed_spec = _parse_spacing_spec(row.stirrup_or_tie_spec)
        if parsed_spec is not None and parsed_spec.s1_m > 0.0:
            raw_s1_m = parsed_spec.s1_m
            if m_type == "beam":
                sp = _parse_spacing_m(member.stirrup_spacing_m) or 0.0
                if sp > 0.0 and abs(sp / raw_s1_m - 1000.0) < 10.0:
                    if not any(v.member_id == member.id and v.patchable_rule == "mm_in_stirrup_swap" for v in violations):
                        violations.append(
                            BoundsViolation(
                                code="STIRRUP_SPACING_UNIT_ERROR",
                                member_id=member.id,
                                message=f"Stirrup spacing {sp}m is 1000x raw spec {raw_s1_m}m.",
                                actual=sp,
                                expected=raw_s1_m,
                                patchable_rule="mm_in_stirrup_swap",
                            )
                        )
            elif m_type == "column":
                s_conf = _parse_spacing_m(member.tie_conf_spacing_m) or 0.0
                if s_conf > 0.0 and abs(s_conf / raw_s1_m - 1000.0) < 10.0:
                    if not any(v.member_id == member.id and v.patchable_rule == "mm_in_stirrup_swap" for v in violations):
                        violations.append(
                            BoundsViolation(
                                code="TIE_SPACING_UNIT_ERROR",
                                member_id=member.id,
                                message=f"Column tie spacing {s_conf}m is 1000x raw spec {raw_s1_m}m.",
                                actual=s_conf,
                                expected=raw_s1_m,
                                patchable_rule="mm_in_stirrup_swap",
                            )
                        )
            elif m_type == "shear_wall":
                bt_sp = _parse_spacing_m(member.boundary_tie_spacing_m) or 0.0
                if bt_sp > 0.0 and abs(bt_sp / raw_s1_m - 1000.0) < 10.0:
                    if not any(v.member_id == member.id and v.patchable_rule == "mm_in_stirrup_swap" for v in violations):
                        violations.append(
                            BoundsViolation(
                                code="BOUNDARY_TIE_SPACING_UNIT_ERROR",
                                member_id=member.id,
                                message=f"Boundary tie spacing {bt_sp}m is 1000x raw spec {raw_s1_m}m.",
                                actual=bt_sp,
                                expected=raw_s1_m,
                                patchable_rule="mm_in_stirrup_swap",
                            )
                        )


def _check_count_dia_match(
    member_id: str,
    label: str,
    expected_cnt: int,
    expected_dia: float,
    actual_cnt: int,
    actual_dia: float,
    violations: list[BoundsViolation],
) -> None:
    if actual_cnt != expected_cnt or abs(actual_dia - expected_dia) > 1e-6:
        violations.append(
            BoundsViolation(
                code="RAW_REBAR_MISMATCH",
                member_id=member_id,
                message=(
                    f"{label} rebar ({actual_cnt}-{actual_dia:g}mm) disagrees with Stage 3 spec "
                    f"({expected_cnt}-{expected_dia:g}mm)."
                ),
                actual=f"{actual_cnt}-{actual_dia:g}mm",
                expected=f"{expected_cnt}-{expected_dia:g}mm",
            )
        )


def _check_spacing_spec_match(
    member_id: str,
    label: str,
    raw_spec: _SpacingSpec,
    actual_dia: float,
    actual_s1_m: float,
    violations: list[BoundsViolation],
    actual_legs: int | None = None,
    actual_s2_m: float | None = None,
    skip_dia_spacing_on_swap: bool = False,
) -> None:
    if raw_spec.has_legs and actual_legs is not None and actual_legs != raw_spec.legs:
        violations.append(
            BoundsViolation(
                code="RAW_REBAR_MISMATCH",
                member_id=member_id,
                message=f"{label} legs ({actual_legs}L) disagrees with Stage 3 spec ({raw_spec.legs}L).",
                actual=f"{actual_legs}L",
                expected=f"{raw_spec.legs}L",
            )
        )
    if skip_dia_spacing_on_swap:
        return
    dia_diff = abs(actual_dia - raw_spec.dia_mm) > 1e-6
    s1_diff = raw_spec.s1_m > 0.0 and abs(actual_s1_m - raw_spec.s1_m) > 1e-4
    s2_diff = raw_spec.s2_m > 0.0 and actual_s2_m is not None and abs(actual_s2_m - raw_spec.s2_m) > 1e-4
    if dia_diff or s1_diff or s2_diff:
        exp_str = f"{raw_spec.dia_mm:g}mm @ {raw_spec.s1_m:g}m" + (
            f"/{raw_spec.s2_m:g}m" if raw_spec.s2_m > 0.0 else ""
        )
        act_str = f"{actual_dia:g}mm @ {actual_s1_m:g}m" + (
            f"/{actual_s2_m:g}m" if raw_spec.s2_m > 0.0 and actual_s2_m is not None else ""
        )
        violations.append(
            BoundsViolation(
                code="RAW_REBAR_MISMATCH",
                member_id=member_id,
                message=f"{label} ({act_str}) disagrees with Stage 3 spec ({exp_str}).",
                actual=act_str,
                expected=exp_str,
            )
        )


def _check_raw_rebar_specs(
    member: MemberInput,
    row: RawStage3Row | None,
    violations: list[BoundsViolation],
) -> None:
    if row is None:
        return
    m_type = member.member_type.strip().lower()
    has_swap_rule = any(
        v.member_id == member.id and v.patchable_rule == "mm_in_stirrup_swap" for v in violations
    )

    main_raw = (row.main_rebar_spec or "").strip()
    dist_raw = (row.dist_or_sec_rebar_spec or "").strip()
    stirrup_raw = (row.stirrup_or_tie_spec or "").strip()

    if m_type == "beam":
        if main_raw:
            tokens = _parse_count_dia_specs(main_raw)
            tagged = [t for t in tokens if t.role in ("top", "bot", "extra")]
            if tagged:
                for role, act_cnt, raw_dia in (
                    ("top", int(member.top_bar_count), member.top_bar_dia_mm),
                    ("bot", int(member.bottom_bar_count), member.bottom_bar_dia_mm),
                    ("extra", int(member.extra_bar_count), member.extra_bar_dia_mm),
                ):
                    role_tokens = [t for t in tagged if t.role == role]
                    if len(role_tokens) == 1:
                        _check_count_dia_match(
                            member.id,
                            f"beam.{role}",
                            role_tokens[0].count,
                            role_tokens[0].dia_mm,
                            act_cnt,
                            _safe_float(raw_dia) or 0.0,
                            violations,
                        )
            elif len(tokens) == 1:
                tot_cnt = int(member.top_bar_count) + int(member.bottom_bar_count) + int(member.extra_bar_count)
                first_dia = (
                    _safe_float(member.bottom_bar_dia_mm)
                    or _safe_float(member.top_bar_dia_mm)
                    or _safe_float(member.extra_bar_dia_mm)
                    or 0.0
                )
                _check_count_dia_match(
                    member.id,
                    "beam.main",
                    tokens[0].count,
                    tokens[0].dia_mm,
                    tot_cnt,
                    first_dia,
                    violations,
                )
        if dist_raw:
            dist_tokens = _parse_count_dia_specs(dist_raw)
            if len(dist_tokens) == 1:
                _check_count_dia_match(
                    member.id,
                    "beam.extra",
                    dist_tokens[0].count,
                    dist_tokens[0].dia_mm,
                    int(member.extra_bar_count),
                    _safe_float(member.extra_bar_dia_mm) or 0.0,
                    violations,
                )
        if stirrup_raw:
            sp_spec = _parse_spacing_spec(stirrup_raw)
            if sp_spec is not None:
                mem_legs = int(member.stirrup_legs)
                _check_spacing_spec_match(
                    member.id,
                    "beam.stirrup",
                    sp_spec,
                    _safe_float(member.stirrup_dia_mm) or 0.0,
                    _parse_spacing_m(member.stirrup_spacing_m) or 0.0,
                    violations,
                    actual_legs=mem_legs,
                    skip_dia_spacing_on_swap=has_swap_rule,
                )

    elif m_type == "column":
        if main_raw:
            tokens = _parse_count_dia_specs(main_raw)
            if len(tokens) == 1:
                _check_count_dia_match(
                    member.id,
                    "column.primary",
                    tokens[0].count,
                    tokens[0].dia_mm,
                    int(member.primary_bar_count),
                    _safe_float(member.primary_bar_dia_mm) or 0.0,
                    violations,
                )
            elif len(tokens) >= 2:
                _check_count_dia_match(
                    member.id,
                    "column.primary",
                    tokens[0].count,
                    tokens[0].dia_mm,
                    int(member.primary_bar_count),
                    _safe_float(member.primary_bar_dia_mm) or 0.0,
                    violations,
                )
                _check_count_dia_match(
                    member.id,
                    "column.secondary",
                    tokens[1].count,
                    tokens[1].dia_mm,
                    int(member.secondary_bar_count),
                    _safe_float(member.secondary_bar_dia_mm) or 0.0,
                    violations,
                )
        if dist_raw:
            dist_tokens = _parse_count_dia_specs(dist_raw)
            if len(dist_tokens) == 1:
                _check_count_dia_match(
                    member.id,
                    "column.secondary",
                    dist_tokens[0].count,
                    dist_tokens[0].dia_mm,
                    int(member.secondary_bar_count),
                    _safe_float(member.secondary_bar_dia_mm) or 0.0,
                    violations,
                )
        if stirrup_raw:
            sp_spec = _parse_spacing_spec(stirrup_raw)
            if sp_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "column.tie",
                    sp_spec,
                    _safe_float(member.tie_dia_mm) or 0.0,
                    _parse_spacing_m(member.tie_conf_spacing_m) or 0.0,
                    violations,
                    actual_s2_m=_parse_spacing_m(member.tie_unconf_spacing_m) or 0.0,
                    skip_dia_spacing_on_swap=has_swap_rule,
                )

    elif m_type == "slab":
        both_ways = "both ways" in main_raw.lower()
        if main_raw:
            sp_spec = _parse_spacing_spec(main_raw)
            if sp_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "slab.main",
                    sp_spec,
                    _safe_float(member.main_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.main_spacing_m) or 0.0,
                    violations,
                )
                if both_ways and not dist_raw:
                    _check_spacing_spec_match(
                        member.id,
                        "slab.dist",
                        sp_spec,
                        _safe_float(member.dist_bar_dia_mm) or 0.0,
                        _parse_spacing_m(member.dist_spacing_m) or 0.0,
                        violations,
                    )
        if dist_raw:
            dist_spec = _parse_spacing_spec(dist_raw)
            if dist_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "slab.dist",
                    dist_spec,
                    _safe_float(member.dist_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.dist_spacing_m) or 0.0,
                    violations,
                )

    elif m_type == "footing":
        both_ways = "both ways" in main_raw.lower()
        if main_raw:
            specs = _parse_spacing_specs(main_raw)
            if len(specs) == 1:
                _check_spacing_spec_match(
                    member.id,
                    "footing.bar_x",
                    specs[0],
                    _safe_float(member.bar_x_dia_mm) or 0.0,
                    _parse_spacing_m(member.bar_x_spacing_m) or 0.0,
                    violations,
                )
                if both_ways:
                    _check_spacing_spec_match(
                        member.id,
                        "footing.bar_y",
                        specs[0],
                        _safe_float(member.bar_y_dia_mm) or 0.0,
                        _parse_spacing_m(member.bar_y_spacing_m) or 0.0,
                        violations,
                    )
            elif len(specs) >= 2:
                _check_spacing_spec_match(
                    member.id,
                    "footing.bar_x",
                    specs[0],
                    _safe_float(member.bar_x_dia_mm) or 0.0,
                    _parse_spacing_m(member.bar_x_spacing_m) or 0.0,
                    violations,
                )
                _check_spacing_spec_match(
                    member.id,
                    "footing.bar_y",
                    specs[1],
                    _safe_float(member.bar_y_dia_mm) or 0.0,
                    _parse_spacing_m(member.bar_y_spacing_m) or 0.0,
                    violations,
                )
        if dist_raw:
            starter_tokens = _parse_count_dia_specs(dist_raw)
            if len(starter_tokens) == 1:
                _check_count_dia_match(
                    member.id,
                    "footing.starters",
                    starter_tokens[0].count,
                    starter_tokens[0].dia_mm,
                    int(member.starter_count),
                    _safe_float(member.starter_dia_mm) or 0.0,
                    violations,
                )
            else:
                y_spec = _parse_spacing_spec(dist_raw)
                if y_spec is not None:
                    _check_spacing_spec_match(
                        member.id,
                        "footing.bar_y",
                        y_spec,
                        _safe_float(member.bar_y_dia_mm) or 0.0,
                        _parse_spacing_m(member.bar_y_spacing_m) or 0.0,
                        violations,
                    )

    elif m_type == "staircase":
        if main_raw:
            sp_spec = _parse_spacing_spec(main_raw)
            if sp_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "staircase.main",
                    sp_spec,
                    _safe_float(member.main_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.main_spacing_m) or 0.0,
                    violations,
                )
        if dist_raw:
            dist_spec = _parse_spacing_spec(dist_raw)
            if dist_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "staircase.dist",
                    dist_spec,
                    _safe_float(member.dist_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.dist_spacing_m) or 0.0,
                    violations,
                )
        if stirrup_raw:
            land_spec = _parse_spacing_spec(stirrup_raw)
            if land_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "staircase.landing",
                    land_spec,
                    _safe_float(member.landing_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.landing_spacing_m) or 0.0,
                    violations,
                )

    elif m_type == "shear_wall":
        if main_raw:
            v_spec = _parse_spacing_spec(main_raw)
            if v_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "shear_wall.vert",
                    v_spec,
                    _safe_float(member.vert_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.vert_spacing_m) or 0.0,
                    violations,
                )
        if dist_raw:
            h_spec = _parse_spacing_spec(dist_raw)
            if h_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "shear_wall.horiz",
                    h_spec,
                    _safe_float(member.horiz_bar_dia_mm) or 0.0,
                    _parse_spacing_m(member.horiz_spacing_m) or 0.0,
                    violations,
                )
        if stirrup_raw:
            be_tokens = _parse_count_dia_specs(stirrup_raw)
            if len(be_tokens) == 1:
                _check_count_dia_match(
                    member.id,
                    "shear_wall.boundary_vert",
                    be_tokens[0].count,
                    be_tokens[0].dia_mm,
                    int(member.boundary_bar_count),
                    _safe_float(member.boundary_bar_dia_mm) or 0.0,
                    violations,
                )
            bt_spec = _parse_spacing_spec(stirrup_raw)
            if bt_spec is not None:
                _check_spacing_spec_match(
                    member.id,
                    "shear_wall.boundary_tie",
                    bt_spec,
                    _safe_float(member.boundary_tie_dia_mm) or 0.0,
                    _parse_spacing_m(member.boundary_tie_spacing_m) or 0.0,
                    violations,
                    skip_dia_spacing_on_swap=has_swap_rule,
                )


def _check_member_steel_bounds(
    member: MemberInput,
    row: RawStage3Row | None,
    member_result: Any,
    dim_map: dict[str, float],
    v_base: float,
    mix_config: MixConfig,
    violations: list[BoundsViolation],
    min_steel_pct_out: dict[str, float],
) -> None:
    m_type = member.member_type.strip().lower()
    s_grade = (member.steel_grade or "").strip() or (mix_config.steel_grade or "").strip() or "Fe415"
    fy = _parse_fy_mpa(s_grade)

    # Check intensity bounds
    bounds = _INTENSITY_BOUNDS_KG_M3.get(m_type)
    if bounds is not None and member_result.net_wet_m3 > 0.0:
        lo_kg, hi_kg = bounds
        intensity = member_result.steel_intensity_kg_m3
        if intensity < lo_kg or intensity > hi_kg:
            violations.append(
                BoundsViolation(
                    code="STEEL_INTENSITY_OUT_OF_BOUNDS",
                    member_id=member.id,
                    message=(
                        f"{m_type} steel intensity {intensity} kg/m3 outside [{lo_kg}, {hi_kg}] kg/m3."
                    ),
                    actual=intensity,
                    expected=f"[{lo_kg}, {hi_kg}]",
                )
            )

    if m_type == "beam":
        b_mm = dim_map.get("width_m", 0.0) * 1000.0
        d_mm = dim_map.get("depth_m", 0.0) * 1000.0
        gross_area = b_mm * d_mm
        if gross_area > 0.0:
            min_pct = (0.85 / fy) * 100.0
            grade_key = f"Fe{int(fy)}"
            min_steel_pct_out[grade_key] = _round_half_up(min_pct, 4)

            bot_dia = _safe_float(member.bottom_bar_dia_mm) or 0.0
            top_dia = _safe_float(member.top_bar_dia_mm) or 0.0
            ext_dia = _safe_float(member.extra_bar_dia_mm) or 0.0
            as_bot = max(0, int(member.bottom_bar_count)) * _circle_area_mm2(bot_dia)
            as_top = max(0, int(member.top_bar_count)) * _circle_area_mm2(top_dia)
            as_ext = max(0, int(member.extra_bar_count)) * _circle_area_mm2(ext_dia)

            bot_pct = (as_bot / gross_area) * 100.0
            total_pct = ((as_bot + as_top + as_ext) / gross_area) * 100.0

            if bot_pct < min_pct - 1e-6:
                violations.append(
                    BoundsViolation(
                        code="BEAM_MIN_STEEL_VIOLATION",
                        member_id=member.id,
                        message=(
                            f"Beam tension steel {bot_pct:.4f}% below IS-456 0.85/fy minimum {min_pct:.4f}%."
                        ),
                        actual=_round_half_up(bot_pct, 4),
                        expected=f">= {min_pct:.4f}%",
                    )
                )
            if total_pct > 4.0 + 1e-6:
                violations.append(
                    BoundsViolation(
                        code="BEAM_MAX_STEEL_VIOLATION",
                        member_id=member.id,
                        message=f"Beam total steel {total_pct:.4f}% exceeds 4.0% b*D cap.",
                        actual=_round_half_up(total_pct, 4),
                        expected="<= 4.0%",
                    )
                )

        # Stirrup count sanity check (use tokenized raw stirrup spacing when available)
        length_m = dim_map.get("length_m", 0.0)
        raw_st_spec = _parse_spacing_spec(row.stirrup_or_tie_spec) if row and row.stirrup_or_tie_spec else None
        st_sp = raw_st_spec.s1_m if raw_st_spec and raw_st_spec.s1_m > 0.0 else (_parse_spacing_m(member.stirrup_spacing_m) or 0.0)
        qty = max(1, int(_safe_float(member.qty) or 1))
        if length_m > 0.0 and 0.0 < st_sp < 10.0:
            exp_st_cnt = (math.floor(length_m / st_sp + 1e-9) + 1) * qty
            for line in member_result.bbs_lines:
                if line.mark.startswith("stirrup_") and abs(line.count - exp_st_cnt) > qty:
                    violations.append(
                        BoundsViolation(
                            code="STIRRUP_COUNT_MISMATCH",
                            member_id=member.id,
                            message=f"Beam stirrup count {line.count} differs from expected {exp_st_cnt}.",
                            actual=line.count,
                            expected=exp_st_cnt,
                        )
                    )

    elif m_type == "column":
        b_m = dim_map.get("width_m", 0.0)
        d_m = dim_map.get("depth_m", 0.0)
        h_m = dim_map.get("height_m", 0.0)
        gross_area = (b_m * 1000.0) * (d_m * 1000.0)
        if gross_area > 0.0:
            p_dia = _safe_float(member.primary_bar_dia_mm) or 0.0
            s_dia = _safe_float(member.secondary_bar_dia_mm) or 0.0
            as_long = (
                max(0, int(member.primary_bar_count)) * _circle_area_mm2(p_dia)
                + max(0, int(member.secondary_bar_count)) * _circle_area_mm2(s_dia)
            )
            col_pct = (as_long / gross_area) * 100.0
            if col_pct < 0.8 - 1e-6:
                violations.append(
                    BoundsViolation(
                        code="COLUMN_MIN_STEEL_VIOLATION",
                        member_id=member.id,
                        message=f"Column steel {col_pct:.4f}% below 0.8% minimum.",
                        actual=_round_half_up(col_pct, 4),
                        expected=">= 0.8%",
                    )
                )
            if col_pct > 6.0 + 1e-6:
                violations.append(
                    BoundsViolation(
                        code="COLUMN_MAX_STEEL_VIOLATION",
                        member_id=member.id,
                        message=f"Column steel {col_pct:.4f}% exceeds 6.0% maximum.",
                        actual=_round_half_up(col_pct, 4),
                        expected="<= 6.0%",
                    )
                )

        # Column tie count sanity check (IS 13920 confinement zones; prefer raw spec spacings if present)
        raw_tie_spec = _parse_spacing_spec(row.stirrup_or_tie_spec) if row and row.stirrup_or_tie_spec else None
        s_conf = (
            raw_tie_spec.s1_m
            if raw_tie_spec and raw_tie_spec.s1_m > 0.0
            else (_parse_spacing_m(member.tie_conf_spacing_m) or 0.0)
        )
        s_unconf = (
            raw_tie_spec.s2_m
            if raw_tie_spec and raw_tie_spec.s2_m > 0.0
            else (_parse_spacing_m(member.tie_unconf_spacing_m) or 0.0)
        )
        qty = max(1, int(_safe_float(member.qty) or 1))
        if h_m > 0.0 and 0.0 < s_conf < 10.0:
            lo = max(b_m, d_m, h_m / 6.0, 0.45)
            if h_m <= 2.0 * lo:
                exp_ties = (math.floor(h_m / s_conf + 1e-9) + 1) * qty
            else:
                h_unconf = h_m - 2.0 * lo
                conf_t = 2 * (math.floor(lo / s_conf + 1e-9) + 1)
                unconf_t = max(0, math.ceil(h_unconf / s_unconf) - 1) if 0.0 < s_unconf < 10.0 else 0
                exp_ties = (conf_t + unconf_t) * qty
            for line in member_result.bbs_lines:
                if line.mark == "tie" and abs(line.count - exp_ties) > qty:
                    violations.append(
                        BoundsViolation(
                            code="TIE_COUNT_MISMATCH",
                            member_id=member.id,
                            message=f"Column tie count {line.count} differs from expected {exp_ties}.",
                            actual=line.count,
                            expected=exp_ties,
                        )
                    )

    elif m_type == "footing":
        l_m = dim_map.get("length_m", 0.0)
        b_m = dim_map.get("breadth_m", 0.0)
        d_edge_m = dim_map.get("edge_depth_m", 0.0)
        qty = max(1, int(_safe_float(member.qty) or 1))
        if l_m > 0.0 and b_m > 0.0 and d_edge_m > 0.0:
            mean_d_mm = ((v_base / qty) / (l_m * b_m)) * 1000.0 if v_base > 0.0 else d_edge_m * 1000.0
            bx_dia = _safe_float(member.bar_x_dia_mm) or 0.0
            bx_sp = _parse_spacing_m(member.bar_x_spacing_m) or 0.0
            if bx_dia > 0.0 and bx_sp > 0.0:
                cnt_x = math.floor(b_m / bx_sp + 1e-9) + 1
                pct_x = (cnt_x * _circle_area_mm2(bx_dia) / (b_m * 1000.0 * mean_d_mm)) * 100.0
                if pct_x < 0.12 - 1e-6:
                    violations.append(
                        BoundsViolation(
                            code="FOOTING_MIN_STEEL_X_VIOLATION",
                            member_id=member.id,
                            message=f"Footing X-dir steel {pct_x:.4f}% below 0.12% minimum.",
                            actual=_round_half_up(pct_x, 4),
                            expected=">= 0.12%",
                        )
                    )
            by_dia = _safe_float(member.bar_y_dia_mm) or 0.0
            by_sp = _parse_spacing_m(member.bar_y_spacing_m) or 0.0
            if by_dia > 0.0 and by_sp > 0.0:
                cnt_y = math.floor(l_m / by_sp + 1e-9) + 1
                pct_y = (cnt_y * _circle_area_mm2(by_dia) / (l_m * 1000.0 * mean_d_mm)) * 100.0
                if pct_y < 0.12 - 1e-6:
                    violations.append(
                        BoundsViolation(
                            code="FOOTING_MIN_STEEL_Y_VIOLATION",
                            member_id=member.id,
                            message=f"Footing Y-dir steel {pct_y:.4f}% below 0.12% minimum.",
                            actual=_round_half_up(pct_y, 4),
                            expected=">= 0.12%",
                        )
                    )

    elif m_type == "shear_wall":
        t_mm = dim_map.get("thickness_m", 0.0) * 1000.0
        if t_mm > 0.0:
            v_dia = _safe_float(member.vert_bar_dia_mm) or 0.0
            v_sp_mm = (_parse_spacing_m(member.vert_spacing_m) or 0.0) * 1000.0
            if v_dia > 0.0 and v_sp_mm > 0.0:
                v_pct = (2.0 * _circle_area_mm2(v_dia) / (v_sp_mm * t_mm)) * 100.0
                if v_pct < 0.25 - 1e-6:
                    violations.append(
                        BoundsViolation(
                            code="SHEAR_WALL_MIN_CURTAIN_VERT_VIOLATION",
                            member_id=member.id,
                            message=f"Shear wall vertical curtain steel {v_pct:.4f}% below 0.25% IS-13920 minimum.",
                            actual=_round_half_up(v_pct, 4),
                            expected=">= 0.25%",
                        )
                    )
            h_dia = _safe_float(member.horiz_bar_dia_mm) or 0.0
            h_sp_mm = (_parse_spacing_m(member.horiz_spacing_m) or 0.0) * 1000.0
            if h_dia > 0.0 and h_sp_mm > 0.0:
                h_pct = (2.0 * _circle_area_mm2(h_dia) / (h_sp_mm * t_mm)) * 100.0
                if h_pct < 0.25 - 1e-6:
                    violations.append(
                        BoundsViolation(
                            code="SHEAR_WALL_MIN_CURTAIN_HORIZ_VIOLATION",
                            member_id=member.id,
                            message=f"Shear wall horizontal curtain steel {h_pct:.4f}% below 0.25% IS-13920 minimum.",
                            actual=_round_half_up(h_pct, 4),
                            expected=">= 0.25%",
                        )
                    )


def _is_unit_conversion_ratio(actual: float, expected: float) -> bool:
    if actual <= 0.0 or expected <= 0.0:
        return False
    ratio = actual / expected
    return any(abs(ratio - target) / target <= 0.02 for target in _UNIT_CONVERSION_RATIOS)


def _check_conservation(
    boq_result: BoqResult,
    mix_config: MixConfig,
    violations: list[BoundsViolation],
) -> bool:
    ok = True
    mat = boq_result.materials

    member_vol_sum = sum(m.net_wet_m3 for m in boq_result.members)
    vol_tol = max(0.001, 0.005 * max(mat.net_wet_m3, 0.0))
    if abs(member_vol_sum - mat.net_wet_m3) > vol_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_NET_VOLUME_MISMATCH",
                message=f"Sum of member net volumes ({member_vol_sum:.4f}) != project net_wet_m3 ({mat.net_wet_m3:.4f}).",
                actual=member_vol_sum,
                expected=mat.net_wet_m3,
            )
        )

    wastage = max(0.0, _safe_float(mix_config.wastage_percent) or 0.0)
    exp_gross = mat.net_wet_m3 * (1.0 + wastage / 100.0)
    gross_tol = max(0.001, 0.005 * max(exp_gross, 0.0))
    if mat.gross_wet_m3 < mat.net_wet_m3 - 1e-4 or abs(mat.gross_wet_m3 - exp_gross) > gross_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_GROSS_WET_MISMATCH",
                message=f"gross_wet_m3 ({mat.gross_wet_m3:.4f}) inconsistent with net_wet_m3 * (1 + wastage).",
                actual=mat.gross_wet_m3,
                expected=_round_half_up(exp_gross, 4),
            )
        )

    exp_dry = mat.gross_wet_m3 * _DRY_VOLUME_FACTOR
    dry_tol = max(0.002, 0.005 * max(exp_dry, 0.0))
    if abs(mat.dry_vol_m3 - exp_dry) > dry_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_DRY_VOL_MISMATCH",
                message=f"dry_vol_m3 ({mat.dry_vol_m3:.4f}) != gross_wet_m3 * 1.54 ({exp_dry:.4f}).",
                actual=mat.dry_vol_m3,
                expected=_round_half_up(exp_dry, 4),
            )
        )

    agg_sum = mat.agg_20mm_m3 + mat.agg_10mm_m3
    agg_tol = max(0.001, 0.005 * max(mat.agg_total_m3, 0.0))
    if abs(agg_sum - mat.agg_total_m3) > agg_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_AGGREGATE_SPLIT_MISMATCH",
                message=f"agg_20mm + agg_10mm ({agg_sum:.4f}) != agg_total_m3 ({mat.agg_total_m3:.4f}).",
                actual=agg_sum,
                expected=mat.agg_total_m3,
            )
        )

    bbs_steel_sum = sum(line.weight_kg for m in boq_result.members for line in m.bbs_lines)
    steel_tol = max(0.1, 0.002 * max(boq_result.total_net_steel_kg, 0.0))
    if abs(bbs_steel_sum - boq_result.total_net_steel_kg) > steel_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_BBS_STEEL_MISMATCH",
                message=(
                    f"BBS line steel sum ({bbs_steel_sum:.2f} kg) differs from "
                    f"total_net_steel_kg ({boq_result.total_net_steel_kg:.2f} kg)."
                ),
                actual=_round_half_up(bbs_steel_sum, 2),
                expected=boq_result.total_net_steel_kg,
            )
        )

    summary_steel_sum = sum(b.weight_kg for b in boq_result.bar_summary)
    if abs(summary_steel_sum - boq_result.total_net_steel_kg) > steel_tol:
        ok = False
        violations.append(
            BoundsViolation(
                code="CONSERVATION_BAR_SUMMARY_STEEL_MISMATCH",
                message=(
                    f"Bar summary steel sum ({summary_steel_sum:.2f} kg) differs from "
                    f"total_net_steel_kg ({boq_result.total_net_steel_kg:.2f} kg)."
                ),
                actual=_round_half_up(summary_steel_sum, 2),
                expected=boq_result.total_net_steel_kg,
            )
        )

    return ok


def verify_baseline_bounds(
    raw_rows: list[RawStage3Row],
    members: list[MemberInput],
    mix_config: MixConfig,
    boq_result: BoqResult,
    signoff: SignOffState | None = None,
) -> BaselineVerificationReport:
    """Independently verify BOQ outputs against Stage 3 raw strings and IS bounds."""
    violations: list[BoundsViolation] = []
    baseline_volumes: dict[str, float] = {}
    min_steel_pct_out: dict[str, float] = {}

    rows_by_mark: dict[str, RawStage3Row] = {}
    for row in raw_rows:
        if row.mark in rows_by_mark:
            violations.append(
                BoundsViolation(
                    code="DUPLICATE_RAW_ROW_MARK",
                    member_id=row.mark,
                    message=f"Duplicate Stage 3 raw row mark '{row.mark}'.",
                )
            )
        else:
            rows_by_mark[row.mark] = row

    member_ids = {m.id for m in members}
    for row in raw_rows:
        if row.mark not in member_ids:
            violations.append(
                BoundsViolation(
                    code="UNMATCHED_RAW_ROW",
                    member_id=row.mark,
                    message=f"Stage 3 raw row '{row.mark}' ({row.row_id}) has no matching member in BoQ input.",
                )
            )

    results_by_id = {m_res.id: m_res for m_res in boq_result.members}

    mix_grade = (mix_config.concrete_grade or "").strip().upper()
    if mix_grade == "M15" or "PCC_ONLY_M15_IN_RCC" in boq_result.warnings:
        violations.append(
            BoundsViolation(
                code="PCC_ONLY_M15_IN_RCC",
                member_id=None,
                message="Concrete grade M15 is permitted for PCC only, not RCC structural members.",
                actual=mix_grade or "M15",
                expected=">= M20",
            )
        )

    seen_member_ids: set[str] = set()
    for member in members:
        if member.id in seen_member_ids:
            violations.append(
                BoundsViolation(
                    code="DUPLICATE_MEMBER_ID",
                    member_id=member.id,
                    message=f"Duplicate member id '{member.id}' in members.",
                )
            )
        seen_member_ids.add(member.id)

        row = rows_by_mark.get(member.id)
        m_res = results_by_id.get(member.id)
        if m_res is None:
            violations.append(
                BoundsViolation(
                    code="MISSING_MEMBER_RESULT",
                    member_id=member.id,
                    message=f"Member {member.id} missing from BoqResult.",
                )
            )
            continue

        m_grade = ((member.concrete_grade or "").strip() or mix_grade).upper()
        r_grade = row.concrete_grade.strip().upper() if row and row.concrete_grade else ""
        if m_grade == "M15" or r_grade == "M15" or "PCC_ONLY_M15_IN_RCC" in m_res.warnings:
            if not any(v.code == "PCC_ONLY_M15_IN_RCC" and v.member_id == member.id for v in violations):
                violations.append(
                    BoundsViolation(
                        code="PCC_ONLY_M15_IN_RCC",
                        member_id=member.id,
                        message=f"Member {member.id} uses M15 concrete, which is PCC-only under IS 456.",
                        actual="M15",
                        expected=">= M20",
                    )
                )

        dim_map, v_base = _extract_expected_raw_dims(member, row)
        baseline_volumes[member.id] = _round_half_up(v_base, 4)

        if row is not None:
            raw_qty = _parse_plan_count(row.plan_count)
            mem_qty = int(_safe_float(member.qty) or 0)
            if raw_qty > 0 and mem_qty != raw_qty:
                patch_rule = (
                    "qty_double_count" if mem_qty > raw_qty and mem_qty % raw_qty == 0 else None
                )
                violations.append(
                    BoundsViolation(
                        code="QTY_MISMATCH",
                        member_id=member.id,
                        message=f"Member qty ({mem_qty}) != Stage 3 plan_count ({raw_qty}).",
                        actual=mem_qty,
                        expected=raw_qty,
                        patchable_rule=patch_rule,
                    )
                )

        vol_tol = max(0.001, 0.005 * v_base)
        if abs(m_res.net_wet_m3 - v_base) > vol_tol:
            patch_rule = None
            if row is not None:
                for field_name, expected_m in dim_map.items():
                    actual_m = independent_parse_dim_m(getattr(member, field_name, 0.0))
                    if expected_m > 0.0 and _is_unit_conversion_ratio(actual_m, expected_m):
                        patch_rule = "ft_in_unit_mismatch"
                        break
            violations.append(
                BoundsViolation(
                    code="VOLUME_MISMATCH",
                    member_id=member.id,
                    message=(
                        f"Computed volume {m_res.net_wet_m3:.4f} m3 differs from baseline "
                        f"{v_base:.4f} m3 beyond +/-{vol_tol:.4f}."
                    ),
                    actual=m_res.net_wet_m3,
                    expected=_round_half_up(v_base, 4),
                    patchable_rule=patch_rule,
                )
            )

        _check_stirrup_or_tie_spacing_sanity(member, row, violations)
        _check_raw_rebar_specs(member, row, violations)
        _check_member_steel_bounds(
            member, row, m_res, dim_map, v_base, mix_config, violations, min_steel_pct_out
        )
        _check_bbs_lines_sanity(member.id, m_res, violations)

    conservation_ok = _check_conservation(boq_result, mix_config, violations)

    has_errors = any(v.severity == "error" for v in violations)
    passed = not has_errors
    signoff_ok = True if signoff is None else bool(signoff.is_valid)
    stage5_unlocked = passed and signoff_ok

    return BaselineVerificationReport(
        passed=passed,
        stage5_unlocked=stage5_unlocked,
        baseline_volumes_m3=baseline_volumes,
        violations=violations,
        min_steel_pct=min_steel_pct_out,
        checked_members=len(members),
        conservation_passed=conservation_ok,
    )


def _apply_whitelisted_patches(
    raw_rows: list[RawStage3Row],
    members: list[MemberInput],
    report: BaselineVerificationReport,
) -> tuple[list[MemberInput], list[AutoPatch]]:
    """Apply only whitelisted deterministic patches (mm_in_stirrup_swap, ft_in_unit_mismatch, qty_double_count)."""
    rows_by_mark = {r.mark: r for r in raw_rows}
    patch_rules_by_member: dict[str, set[str]] = {}
    for v in report.violations:
        if v.member_id and v.patchable_rule in _ALLOWED_PATCH_RULES:
            patch_rules_by_member.setdefault(v.member_id, set()).add(v.patchable_rule)

    patched_members: list[MemberInput] = []
    applied: list[AutoPatch] = []

    for member in members:
        rules = patch_rules_by_member.get(member.id)
        if not rules:
            patched_members.append(member)
            continue

        updated = dataclasses.replace(member)
        row = rows_by_mark.get(member.id)
        m_type = updated.member_type.strip().lower()

        if "qty_double_count" in rules and row is not None:
            raw_qty = _parse_plan_count(row.plan_count)
            old_qty = int(_safe_float(updated.qty) or 0)
            if raw_qty > 0 and old_qty > raw_qty and old_qty % raw_qty == 0:
                updated = dataclasses.replace(updated, qty=raw_qty)
                applied.append(
                    AutoPatch(
                        rule="qty_double_count",
                        member_id=updated.id,
                        field_name="qty",
                        old_value=old_qty,
                        new_value=raw_qty,
                        reason=f"Reset double-counted qty {old_qty} to Stage 3 plan_count {raw_qty}.",
                    )
                )

        if "ft_in_unit_mismatch" in rules and row is not None:
            dim_map, _ = _extract_expected_raw_dims(updated, row)
            for field_name, raw_m in dim_map.items():
                old_val = getattr(updated, field_name)
                old_m = independent_parse_dim_m(old_val)
                if raw_m > 0.0 and _is_unit_conversion_ratio(old_m, raw_m):
                    new_val = _round_half_up(raw_m, 6)
                    updated = dataclasses.replace(updated, **{field_name: new_val})
                    applied.append(
                        AutoPatch(
                            rule="ft_in_unit_mismatch",
                            member_id=updated.id,
                            field_name=field_name,
                            old_value=old_val,
                            new_value=new_val,
                            reason=f"Converted {field_name} from unconverted unit {old_val} to {new_val} m.",
                        )
                    )

        if "mm_in_stirrup_swap" in rules:
            if m_type == "beam":
                dia = _safe_float(updated.stirrup_dia_mm) or 0.0
                sp = _parse_spacing_m(updated.stirrup_spacing_m) or 0.0
                if _is_dia_spacing_swapped(dia, sp):
                    new_dia = int(_round_half_up(sp * 1000.0 if sp <= 0.032 else sp, 0))
                    new_sp = _round_half_up(dia / 1000.0, 4)
                    updated = dataclasses.replace(
                        updated, stirrup_dia_mm=new_dia, stirrup_spacing_m=new_sp
                    )
                    applied.append(
                        AutoPatch(
                            rule="mm_in_stirrup_swap",
                            member_id=updated.id,
                            field_name="stirrup_dia_mm/stirrup_spacing_m",
                            old_value=(dia, sp),
                            new_value=(new_dia, new_sp),
                            reason="Swapped and normalized beam stirrup diameter and spacing.",
                        )
                    )
                elif sp >= 10.0:
                    new_sp = _round_half_up(sp / 1000.0, 4)
                    updated = dataclasses.replace(updated, stirrup_spacing_m=new_sp)
                    applied.append(
                        AutoPatch(
                            rule="mm_in_stirrup_swap",
                            member_id=updated.id,
                            field_name="stirrup_spacing_m",
                            old_value=sp,
                            new_value=new_sp,
                            reason=f"Converted beam stirrup spacing from {sp} mm to {new_sp} m.",
                        )
                    )
            elif m_type == "column":
                dia = _safe_float(updated.tie_dia_mm) or 0.0
                s_conf = _parse_spacing_m(updated.tie_conf_spacing_m) or 0.0
                s_unconf = _parse_spacing_m(updated.tie_unconf_spacing_m) or 0.0
                if _is_dia_spacing_swapped(dia, s_conf):
                    new_dia = int(_round_half_up(s_conf * 1000.0 if s_conf <= 0.032 else s_conf, 0))
                    new_sp = _round_half_up(dia / 1000.0, 4)
                    updated = dataclasses.replace(
                        updated, tie_dia_mm=new_dia, tie_conf_spacing_m=new_sp
                    )
                    applied.append(
                        AutoPatch(
                            rule="mm_in_stirrup_swap",
                            member_id=updated.id,
                            field_name="tie_dia_mm/tie_conf_spacing_m",
                            old_value=(dia, s_conf),
                            new_value=(new_dia, new_sp),
                            reason="Swapped and normalized column tie diameter and spacing.",
                        )
                    )
                else:
                    if s_conf >= 10.0:
                        new_conf = _round_half_up(s_conf / 1000.0, 4)
                        updated = dataclasses.replace(updated, tie_conf_spacing_m=new_conf)
                        applied.append(
                            AutoPatch(
                                rule="mm_in_stirrup_swap",
                                member_id=updated.id,
                                field_name="tie_conf_spacing_m",
                                old_value=s_conf,
                                new_value=new_conf,
                                reason=f"Converted column confined tie spacing from {s_conf} mm to {new_conf} m.",
                            )
                        )
                    if s_unconf >= 10.0:
                        new_unconf = _round_half_up(s_unconf / 1000.0, 4)
                        updated = dataclasses.replace(updated, tie_unconf_spacing_m=new_unconf)
                        applied.append(
                            AutoPatch(
                                rule="mm_in_stirrup_swap",
                                member_id=updated.id,
                                field_name="tie_unconf_spacing_m",
                                old_value=s_unconf,
                                new_value=new_unconf,
                                reason=f"Converted column unconfined tie spacing from {s_unconf} mm to {new_unconf} m.",
                            )
                        )
            elif m_type == "shear_wall":
                bt_dia = _safe_float(updated.boundary_tie_dia_mm) or 0.0
                bt_sp = _parse_spacing_m(updated.boundary_tie_spacing_m) or 0.0
                if _is_dia_spacing_swapped(bt_dia, bt_sp):
                    new_dia = int(_round_half_up(bt_sp * 1000.0 if bt_sp <= 0.032 else bt_sp, 0))
                    new_sp = _round_half_up(bt_dia / 1000.0, 4)
                    updated = dataclasses.replace(
                        updated, boundary_tie_dia_mm=new_dia, boundary_tie_spacing_m=new_sp
                    )
                    applied.append(
                        AutoPatch(
                            rule="mm_in_stirrup_swap",
                            member_id=updated.id,
                            field_name="boundary_tie_dia_mm/boundary_tie_spacing_m",
                            old_value=(bt_dia, bt_sp),
                            new_value=(new_dia, new_sp),
                            reason="Swapped and normalized boundary tie diameter and spacing.",
                        )
                    )
                elif bt_sp >= 10.0:
                    new_bt = _round_half_up(bt_sp / 1000.0, 4)
                    updated = dataclasses.replace(updated, boundary_tie_spacing_m=new_bt)
                    applied.append(
                        AutoPatch(
                            rule="mm_in_stirrup_swap",
                            member_id=updated.id,
                            field_name="boundary_tie_spacing_m",
                            old_value=bt_sp,
                            new_value=new_bt,
                            reason=f"Converted boundary tie spacing from {bt_sp} mm to {new_bt} m.",
                        )
                    )

        patched_members.append(updated)

    return patched_members, applied


def run_verified_calculation_loop(
    raw_rows: list[RawStage3Row],
    members: list[MemberInput],
    mix_config: MixConfig,
    signoff: SignOffState,
    max_recalc_passes: int = 2,
) -> tuple[BoqResult, BaselineVerificationReport, SignOffState]:
    """Run deterministic 4B -> 4C verification with max-2 whitelisted recalc passes and sign-off invalidation."""
    current_members = [dataclasses.replace(m) for m in members]
    all_patches: list[AutoPatch] = []
    passes_run = 0

    boq_result = calculate_project_boq(current_members, mix_config)
    report = verify_baseline_bounds(raw_rows, current_members, mix_config, boq_result, signoff)

    if not report.passed:
        for pass_num in range(1, max(0, max_recalc_passes) + 1):
            next_members, step_patches = _apply_whitelisted_patches(raw_rows, current_members, report)
            if not step_patches:
                break

            passes_run = pass_num
            current_members = next_members
            all_patches.extend(step_patches)

            signoff.is_valid = False
            patch_names = ", ".join(dict.fromkeys(p.rule for p in all_patches))
            signoff.invalidated_reason = f"AUTO_PATCH_APPLIED: {patch_names}"

            boq_result = calculate_project_boq(current_members, mix_config)
            report = verify_baseline_bounds(raw_rows, current_members, mix_config, boq_result, signoff)
            report.patches_applied = list(all_patches)
            report.recalc_passes = passes_run
            report.stage5_unlocked = False

            if report.passed:
                break

    if all_patches:
        signoff.is_valid = False
        patch_names = ", ".join(dict.fromkeys(p.rule for p in all_patches))
        signoff.invalidated_reason = f"AUTO_PATCH_APPLIED: {patch_names}"
        report.patches_applied = list(all_patches)
        report.recalc_passes = passes_run
        report.stage5_unlocked = False

    if not report.passed:
        signoff.is_valid = False
        violation_codes = ", ".join(dict.fromkeys(v.code for v in report.violations))
        if signoff.invalidated_reason:
            signoff.invalidated_reason = (
                f"{signoff.invalidated_reason}; VERIFICATION_FAILED ({passes_run} passes): {violation_codes}"
            )
        else:
            signoff.invalidated_reason = (
                f"VERIFICATION_FAILED ({passes_run} passes): {violation_codes}"
            )
        report.stage5_unlocked = False

    return boq_result, report, signoff
