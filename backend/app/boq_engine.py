"""Deterministic IS-456/2502/13920/1200 BOQ and BBS calculation engine."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

STANDARD_BAR_LENGTH_M: float = 12.0
CEMENT_BAG_WEIGHT_KG: float = 50.0
CEMENT_BAG_VOL_M3: float = 0.035
DRY_VOLUME_FACTOR: float = 1.54
M3_TO_CUFT: float = 35.3147
CUFT_PER_BRASS: float = 100.0
SAND_DENSITY_KG_M3: float = 1600.0
STONE_DENSITY_KG_M3: float = 1500.0
BINDING_WIRE_KG_PER_MT: float = 11.0
UNIT_WEIGHT_FACTOR: float = 162.2

STANDARD_DIAMETERS_MM: list[int] = [6, 8, 10, 12, 16, 20, 25, 32]
BUNDLE_COUNTS_BY_DIA: dict[int, int] = {
    6: 16,
    8: 10,
    10: 7,
    12: 5,
    16: 3,
    20: 2,
    25: 1,
    32: 1,
}
LD_FACTORS: dict[tuple[str, str], int] = {
    ("M20", "Fe415"): 47,
    ("M25", "Fe415"): 40,
    ("M20", "Fe500"): 57,
    ("M25", "Fe500"): 49,
    ("M25", "Fe550"): 54,
    ("M30", "Fe500"): 45,
}
DEFAULT_LD_FACTOR: int = 47

_FT_TO_M: float = 0.3048
_IN_TO_M: float = 0.0254

_IMPERIAL_FT_IN_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(?:'|ft|feet|foot)(?:[\s-]*(\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)?)?\s*$""",
    re.IGNORECASE,
)
_IMPERIAL_IN_ONLY_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)\s*$""",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)\s*$""",
    re.IGNORECASE,
)


@dataclass
class MixConfig:
    mode: str = "nominal_m20"
    concrete_grade: str = "M20"
    steel_grade: str = "Fe415"
    wastage_percent: float = 0.0
    cement_kg_per_m3: float | None = None
    bags_per_m3: float | None = None
    fine_agg_fraction: float = 0.35
    fine_agg_ratio: float = 1.5
    coarse_agg_ratio: float = 3.0
    agg_20mm_ratio: float = 0.36
    beam_cover_mm: float = 20.0


@dataclass
class MemberInput:
    id: str
    member_type: str
    subtype: str = ""
    qty: float | int = 1
    concrete_grade: str | None = None
    steel_grade: str | None = None

    # Slab fields
    lx_m: float | str = 0.0
    ly_m: float | str = 0.0
    thickness_m: float | str = 0.0
    drop_depth_m: float | str = 0.0
    wall_thick_m: float | str = 0.0
    chair_dia_mm: float | str = 12
    chair_rate_per_m2: float = 1.0
    main_bar_dia_mm: float | str = 0
    main_spacing_m: float | str = 0.0
    dist_bar_dia_mm: float | str = 0
    dist_spacing_m: float | str = 0.0
    cranks_per_bar: int = 0
    bends_90_per_bar: int = 0
    top_extra_sides: int = 0
    top_extra_dia_mm: float | str = 0
    top_extra_spacing_m: float | str = 0.0

    # Shared & Beam/Column fields
    width_m: float | str = 0.0
    depth_m: float | str = 0.0
    length_m: float | str = 0.0
    height_m: float | str = 0.0
    slab_thickness_m: float | str = 0.0
    top_bar_count: int = 0
    top_bar_dia_mm: float | str = 0
    bottom_bar_count: int = 0
    bottom_bar_dia_mm: float | str = 0
    extra_bar_count: int = 0
    extra_bar_dia_mm: float | str = 0
    stirrup_legs: int = 2
    stirrup_dia_mm: float | str = 0
    stirrup_spacing_m: float | str = 0.0

    # Column-specific fields
    primary_bar_count: int = 0
    primary_bar_dia_mm: float | str = 0
    secondary_bar_count: int = 0
    secondary_bar_dia_mm: float | str = 0
    include_lap: bool = False
    tie_dia_mm: float | str = 0
    tie_conf_spacing_m: float | str = 0.0
    tie_unconf_spacing_m: float | str = 0.0

    # Footing fields
    breadth_m: float | str = 0.0
    edge_depth_m: float | str = 0.0
    total_depth_m: float | str = 0.0
    col_width_m: float | str = 0.0
    col_depth_m: float | str = 0.0
    bar_x_dia_mm: float | str = 0
    bar_x_spacing_m: float | str = 0.0
    bar_y_dia_mm: float | str = 0
    bar_y_spacing_m: float | str = 0.0
    starter_count: int = 0
    starter_dia_mm: float | str = 0
    starter_foot_hook_m: float | str = 0.3

    # Staircase fields
    run_m: float | str = 0.0
    rise_m: float | str = 0.0
    waist_thickness_m: float | str = 0.0
    tread_m: float | str = 0.0
    riser_m: float | str = 0.0
    num_steps: int = 0
    landing_length_m: float | str = 0.0
    num_landings: int = 0
    landing_bar_dia_mm: float | str = 0
    landing_spacing_m: float | str = 0.0

    # Shear wall fields
    vert_bar_dia_mm: float | str = 0
    vert_spacing_m: float | str = 0.0
    horiz_bar_dia_mm: float | str = 0
    horiz_spacing_m: float | str = 0.0
    boundary_zone_length_m: float | str = 0.0
    boundary_bar_count: int = 0
    boundary_bar_dia_mm: float | str = 0
    boundary_tie_dia_mm: float | str = 0
    boundary_tie_spacing_m: float | str = 0.0


@dataclass
class BbsLineItem:
    mark: str
    dia_mm: int
    count: int
    cut_length_m: float
    laps_per_bar: int
    total_length_m: float
    weight_kg: float


@dataclass
class BarSummary:
    dia_mm: int
    total_length_m: float
    weight_kg: float
    bars_12m: int
    bundles: int


@dataclass
class MemberResult:
    id: str
    net_wet_m3: float
    steel_kg: float
    steel_intensity_kg_m3: float
    warnings: list[str] = field(default_factory=list)
    bbs_lines: list[BbsLineItem] = field(default_factory=list)


@dataclass
class MaterialBreakdown:
    net_wet_m3: float
    gross_wet_m3: float
    dry_vol_m3: float
    gross_wet_cuft: float
    gross_wet_brass: float
    cement_m3: float
    cement_bags: float
    cement_kg: float
    sand_m3: float
    sand_kg: float
    sand_cuft: float
    sand_brass: float
    agg_total_m3: float
    agg_20mm_m3: float
    agg_10mm_m3: float
    agg_kg: float
    agg_20mm_kg: float
    agg_10mm_kg: float


@dataclass
class BoqResult:
    materials: MaterialBreakdown
    total_net_steel_kg: float
    total_binding_wire_kg: float
    bar_summary: list[BarSummary]
    members: list[MemberResult]
    warnings: list[str]

    @property
    def net_wet_m3(self) -> float:
        return self.materials.net_wet_m3

    @property
    def gross_wet_m3(self) -> float:
        return self.materials.gross_wet_m3

    @property
    def dry_vol_m3(self) -> float:
        return self.materials.dry_vol_m3

    @property
    def agg_total_m3(self) -> float:
        return self.materials.agg_total_m3

    @property
    def agg_20mm_m3(self) -> float:
        return self.materials.agg_20mm_m3

    @property
    def agg_10mm_m3(self) -> float:
        return self.materials.agg_10mm_m3


def round_half_up(value: float, decimals: int) -> float:
    """Round a finite float using Decimal ROUND_HALF_UP; non-finite clamps to 0.0."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return 0.0
    quant = Decimal(10) ** -decimals
    rounded = float(Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP))
    return 0.0 if rounded == 0.0 else rounded


def _to_finite_float(raw: Any) -> float | None:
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


def snap_diameter_mm(dia_mm: float | int | str) -> int:
    """Snap a bar diameter to the nearest standard Indian diameter (half-way up)."""
    val = _to_finite_float(dia_mm)
    if val is None or val <= 0.0:
        return 0
    return min(STANDARD_DIAMETERS_MM, key=lambda std: (abs(std - val), -std))


def parse_length_to_meters(raw: str | float | int | None) -> float:
    """Parse metric or imperial (ASCII/Unicode) length strings into non-negative meters."""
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

    normalized = (
        text.replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", '"')
        .replace("\u201d", '"')
        .replace("\u201c", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
    )

    m_ft_in = _IMPERIAL_FT_IN_RE.match(normalized)
    if m_ft_in:
        feet = float(m_ft_in.group(1))
        inches = float(m_ft_in.group(2)) if m_ft_in.group(2) is not None else 0.0
        meters = feet * _FT_TO_M + inches * _IN_TO_M
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    m_in = _IMPERIAL_IN_ONLY_RE.match(normalized)
    if m_in:
        meters = float(m_in.group(1)) * _IN_TO_M
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    m_metric = _METRIC_RE.match(normalized)
    if m_metric:
        num = float(m_metric.group(1))
        unit = m_metric.group(2).lower()
        factor = 0.001 if unit == "mm" else (0.01 if unit == "cm" else 1.0)
        meters = num * factor
        return meters if math.isfinite(meters) and meters > 0.0 else 0.0

    val = _to_finite_float(normalized)
    return val if val is not None and val > 0.0 else 0.0


def get_ld_factor(concrete_grade: str | None, steel_grade: str | None) -> int:
    """Return IS 456 development length multiplier (in bar diameters)."""
    if not concrete_grade or not concrete_grade.strip() or not steel_grade or not steel_grade.strip():
        return DEFAULT_LD_FACTOR
    c_norm = concrete_grade.strip().upper()
    s_raw = steel_grade.strip().upper().replace(" ", "")
    s_norm = f"Fe{s_raw[2:]}" if s_raw.startswith("FE") else s_raw
    return LD_FACTORS.get((c_norm, s_norm), DEFAULT_LD_FACTOR)


def _add_warning(warnings: list[str], code: str) -> None:
    if code not in warnings:
        warnings.append(code)


def _format_dia_raw(val: float) -> str:
    return str(int(val)) if val == int(val) else str(val)


def _resolve_bar_dia(raw_dia: Any, warnings: list[str]) -> tuple[int, bool]:
    """Parse and snap bar diameter. Returns (snapped_mm, is_valid_non_negative)."""
    val = _to_finite_float(raw_dia)
    if val is None or val < 0.0:
        return 0, False
    if val == 0.0:
        return 0, True
    snapped = snap_diameter_mm(val)
    if abs(val - snapped) > 1e-9:
        _add_warning(warnings, f"SNAPPED_DIA_{_format_dia_raw(val)}_TO_{snapped}")
    return snapped, True


def _parse_spacing_m(raw_spacing: Any) -> float | None:
    """Parse spacing in meters (plain numbers stay raw; unit-suffixed strings convert to meters)."""
    plain = _to_finite_float(raw_spacing)
    if plain is not None:
        return plain
    if not isinstance(raw_spacing, str):
        return None
    text = raw_spacing.strip()
    if not text:
        return None
    normalized = (
        text.replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", '"')
        .replace("\u201d", '"')
        .replace("\u201c", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
    )
    m_ft_in = _IMPERIAL_FT_IN_RE.match(normalized)
    if m_ft_in:
        feet = float(m_ft_in.group(1))
        inches = float(m_ft_in.group(2)) if m_ft_in.group(2) is not None else 0.0
        meters = feet * _FT_TO_M + inches * _IN_TO_M
        return meters if math.isfinite(meters) else None
    m_in = _IMPERIAL_IN_ONLY_RE.match(normalized)
    if m_in:
        meters = float(m_in.group(1)) * _IN_TO_M
        return meters if math.isfinite(meters) else None
    m_metric = _METRIC_RE.match(normalized)
    if m_metric:
        num = float(m_metric.group(1))
        unit = m_metric.group(2).lower()
        factor = 0.001 if unit == "mm" else (0.01 if unit == "cm" else 1.0)
        meters = num * factor
        return meters if math.isfinite(meters) else None
    return None


def _resolve_bar_spec(raw_dia: Any, raw_spacing: Any, warnings: list[str]) -> tuple[int, float] | None:
    """Validate and resolve a (diameter, spacing) pair; returns None when omitted or invalid."""
    dia, dia_ok = _resolve_bar_dia(raw_dia, warnings)
    spacing = _parse_spacing_m(raw_spacing)
    spacing_ok = spacing is not None and spacing >= 0.0

    if not dia_ok or not spacing_ok:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
        return None
    if dia == 0 and spacing == 0.0:
        return None
    if dia > 0 and spacing <= 0.0:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
        return None
    if dia == 0 and spacing > 0.0:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
        return None
    return dia, spacing


def _resolve_bar_count_spec(count: int, raw_dia: Any, warnings: list[str]) -> int | None:
    """Validate and snap bar diameter when count > 0."""
    if count < 0:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
        return None
    if count == 0:
        return None
    dia, dia_ok = _resolve_bar_dia(raw_dia, warnings)
    if not dia_ok or dia <= 0:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
        return None
    return dia


def _make_bbs_entry(
    mark: str,
    dia_mm: int,
    count: int,
    cut_len_m: float,
    ld_factor: int,
) -> tuple[BbsLineItem, float, float]:
    if count <= 0 or dia_mm <= 0 or cut_len_m <= 0.0:
        return (
            BbsLineItem(
                mark=mark,
                dia_mm=dia_mm,
                count=0,
                cut_length_m=0.0,
                laps_per_bar=0,
                total_length_m=0.0,
                weight_kg=0.0,
            ),
            0.0,
            0.0,
        )
    laps_per_bar = (
        math.floor((cut_len_m - 0.001) / STANDARD_BAR_LENGTH_M)
        if cut_len_m > STANDARD_BAR_LENGTH_M
        else 0
    )
    eff_cut_m = cut_len_m + laps_per_bar * ld_factor * (dia_mm / 1000.0)
    total_len_m = count * eff_cut_m
    weight_kg = total_len_m * (dia_mm ** 2) / UNIT_WEIGHT_FACTOR
    item = BbsLineItem(
        mark=mark,
        dia_mm=dia_mm,
        count=count,
        cut_length_m=round_half_up(cut_len_m, 2),
        laps_per_bar=laps_per_bar,
        total_length_m=round_half_up(total_len_m, 2),
        weight_kg=round_half_up(weight_kg, 2),
    )
    return item, total_len_m, weight_kg


def _calc_slab(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    lx = parse_length_to_meters(member.lx_m)
    ly = parse_length_to_meters(member.ly_m)
    t_m = parse_length_to_meters(member.thickness_m)
    if lx <= 0.0 or ly <= 0.0 or t_m <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    subtype = (member.subtype or "two_way").strip().lower()
    cover_m = 0.020
    net_wet_m3 = lx * ly * t_m * qty
    if subtype == "sunk":
        drop_depth = parse_length_to_meters(member.drop_depth_m)
        wall_thick = parse_length_to_meters(member.wall_thick_m)
        net_wet_m3 += 2.0 * (lx + ly) * drop_depth * wall_thick * qty

    entries: list[tuple[BbsLineItem, float, float]] = []
    main_spec = _resolve_bar_spec(member.main_bar_dia_mm, member.main_spacing_m, warnings)
    dist_spec = _resolve_bar_spec(member.dist_bar_dia_mm, member.dist_spacing_m, warnings)

    if subtype == "cantilever":
        if main_spec is not None:
            main_dia, main_sp = main_spec
            d_main = main_dia / 1000.0
            main_cnt = (math.floor(ly / main_sp + 1e-9) + 1) * qty
            main_cut = max(0.0, lx - cover_m) + ld_factor * d_main
            entries.append(_make_bbs_entry("main", main_dia, main_cnt, main_cut, ld_factor))
        if dist_spec is not None:
            dist_dia, dist_sp = dist_spec
            dist_cnt = (math.floor(lx / dist_sp + 1e-9) + 1) * qty
            dist_cut = max(0.0, ly - 2.0 * cover_m)
            entries.append(_make_bbs_entry("dist", dist_dia, dist_cnt, dist_cut, ld_factor))
        return net_wet_m3, entries

    short_span = min(lx, ly)
    long_span = max(lx, ly)
    bends = max(0, int(member.bends_90_per_bar))
    cranks = max(0, int(member.cranks_per_bar))
    hook_add = bends * max(0.0, t_m - 2.0 * cover_m)

    if main_spec is not None:
        main_dia, main_sp = main_spec
        d_main = main_dia / 1000.0
        h_crank = max(0.0, t_m - 2.0 * cover_m - d_main)
        main_cnt = (math.floor(long_span / main_sp + 1e-9) + 1) * qty
        main_cut = (
            max(0.0, short_span - 2.0 * cover_m)
            + hook_add
            + cranks * 0.42 * h_crank
            - bends * 2.0 * d_main
        )
        entries.append(_make_bbs_entry("main", main_dia, main_cnt, main_cut, ld_factor))

    top_sides = max(0, int(member.top_extra_sides))
    if top_sides > 0:
        top_spec = _resolve_bar_spec(member.top_extra_dia_mm, member.top_extra_spacing_m, warnings)
        if top_spec is not None:
            top_dia, top_sp = top_spec
            top_main_cnt = top_sides * (math.floor(long_span / top_sp + 1e-9) + 1) * qty
            entries.append(
                _make_bbs_entry("top_extra_main", top_dia, top_main_cnt, short_span / 4.0, ld_factor)
            )
            if subtype == "two_way":
                top_dist_cnt = top_sides * (math.floor(short_span / top_sp + 1e-9) + 1) * qty
                entries.append(
                    _make_bbs_entry("top_extra_dist", top_dia, top_dist_cnt, long_span / 4.0, ld_factor)
                )

    if dist_spec is not None:
        dist_dia, dist_sp = dist_spec
        d_dist = dist_dia / 1000.0
        dist_cnt = (math.floor(short_span / dist_sp + 1e-9) + 1) * qty
        if subtype == "two_way":
            h_crank_d = max(0.0, t_m - 2.0 * cover_m - d_dist)
            dist_cut = (
                max(0.0, long_span - 2.0 * cover_m)
                + hook_add
                + cranks * 0.42 * h_crank_d
                - bends * 2.0 * d_dist
            )
        else:
            dist_cut = max(0.0, long_span - 2.0 * cover_m)
        entries.append(_make_bbs_entry("dist", dist_dia, dist_cnt, dist_cut, ld_factor))

    if subtype == "sunk":
        chair_rate = _to_finite_float(member.chair_rate_per_m2) or 0.0
        if chair_rate > 0.0:
            chair_dia = _resolve_bar_count_spec(1, member.chair_dia_mm, warnings)
            if chair_dia is not None:
                chair_cnt = math.ceil(lx * ly * qty * chair_rate)
                chair_cut = 2.0 * max(0.05, t_m - 2.0 * cover_m) + 0.35
                entries.append(_make_bbs_entry("spacer_chair", chair_dia, chair_cnt, chair_cut, ld_factor))

    return net_wet_m3, entries


def _calc_beam(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    beam_cover_mm: float,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    w = parse_length_to_meters(member.width_m)
    depth = parse_length_to_meters(member.depth_m)
    length = parse_length_to_meters(member.length_m)
    if w <= 0.0 or depth <= 0.0 or length <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    t_slab = parse_length_to_meters(member.slab_thickness_m)
    net_depth = max(0.0, depth - t_slab)
    if net_depth <= 0.0:
        _add_warning(warnings, "ZERO_NET_RIB_DEPTH")
    net_wet_m3 = w * net_depth * length * qty

    cover_val = _to_finite_float(beam_cover_mm)
    safe_cover_mm = max(0.0, cover_val) if cover_val is not None else 20.0
    cover_m = safe_cover_mm / 1000.0
    entries: list[tuple[BbsLineItem, float, float]] = []

    for mark, bar_cnt, raw_dia in (
        ("top", int(member.top_bar_count), member.top_bar_dia_mm),
        ("bottom", int(member.bottom_bar_count), member.bottom_bar_dia_mm),
        ("extra", int(member.extra_bar_count), member.extra_bar_dia_mm),
    ):
        dia = _resolve_bar_count_spec(bar_cnt, raw_dia, warnings)
        if dia is not None:
            d_m = dia / 1000.0
            cut_len = length + 2.0 * ld_factor * d_m - 4.0 * d_m
            entries.append(_make_bbs_entry(mark, dia, bar_cnt * qty, cut_len, ld_factor))

    stirrup_spec = _resolve_bar_spec(member.stirrup_dia_mm, member.stirrup_spacing_m, warnings)
    if stirrup_spec is not None:
        st_dia, st_sp = stirrup_spec
        legs = int(member.stirrup_legs) if int(member.stirrup_legs) in (2, 4) else 2
        b_eff = max(0.0, w - 2.0 * cover_m)
        d_eff = max(0.0, depth - 2.0 * cover_m)
        d_st = st_dia / 1000.0
        st_cut = 2.0 * (b_eff + d_eff) + 20.0 * d_st
        if legs == 4:
            st_cut += 2.0 * d_eff + 20.0 * d_st
        st_cnt = (math.floor(length / st_sp + 1e-9) + 1) * qty
        entries.append(_make_bbs_entry(f"stirrup_{legs}L", st_dia, st_cnt, st_cut, ld_factor))

    return net_wet_m3, entries


def _calc_column(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    b = parse_length_to_meters(member.width_m)
    depth = parse_length_to_meters(member.depth_m)
    height = parse_length_to_meters(member.height_m)
    if b <= 0.0 or depth <= 0.0 or height <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    net_wet_m3 = b * depth * height * qty
    entries: list[tuple[BbsLineItem, float, float]] = []

    primary_dia = _resolve_bar_count_spec(int(member.primary_bar_count), member.primary_bar_dia_mm, warnings)
    if primary_dia is not None:
        d_m = primary_dia / 1000.0
        lap = ld_factor * d_m if member.include_lap else 0.0
        cut_len = height + ld_factor * d_m + lap
        entries.append(_make_bbs_entry("primary", primary_dia, int(member.primary_bar_count) * qty, cut_len, ld_factor))

    sec_dia = _resolve_bar_count_spec(int(member.secondary_bar_count), member.secondary_bar_dia_mm, warnings)
    if sec_dia is not None:
        d_m = sec_dia / 1000.0
        lap = ld_factor * d_m if member.include_lap else 0.0
        cut_len = height + ld_factor * d_m + lap
        entries.append(
            _make_bbs_entry("secondary", sec_dia, int(member.secondary_bar_count) * qty, cut_len, ld_factor)
        )

    tie_dia, tie_dia_ok = _resolve_bar_dia(member.tie_dia_mm, warnings)
    s_conf = _parse_spacing_m(member.tie_conf_spacing_m)
    s_unconf = _parse_spacing_m(member.tie_unconf_spacing_m)
    if not tie_dia_ok or s_conf is None or s_conf < 0.0 or (s_unconf is not None and s_unconf < 0.0):
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
    elif tie_dia > 0 and s_conf <= 0.0:
        _add_warning(warnings, "INVALID_SPACING_OR_DIA")
    elif tie_dia > 0 and s_conf > 0.0:
        cover_m = max(0.040, (primary_dia or 0) / 1000.0)
        b_eff = max(0.0, b - 2.0 * cover_m)
        d_eff = max(0.0, depth - 2.0 * cover_m)
        d_tie = tie_dia / 1000.0
        tie_cut = 2.0 * (b_eff + d_eff) + 20.0 * d_tie

        lo = max(b, depth, height / 6.0, 0.45)
        if height <= 2.0 * lo:
            tie_count = math.floor(height / s_conf + 1e-9) + 1
        else:
            h_unconf = height - 2.0 * lo
            conf_ties = 2 * (math.floor(lo / s_conf + 1e-9) + 1)
            if s_unconf is not None and s_unconf > 0.0:
                unconf_ties = max(0, math.ceil(h_unconf / s_unconf) - 1)
            else:
                _add_warning(warnings, "INVALID_SPACING_OR_DIA")
                unconf_ties = 0
            tie_count = conf_ties + unconf_ties

        entries.append(_make_bbs_entry("tie", tie_dia, tie_count * qty, tie_cut, ld_factor))

    return net_wet_m3, entries


def _calc_footing(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    length = parse_length_to_meters(member.length_m)
    breadth = parse_length_to_meters(member.breadth_m)
    d_edge = parse_length_to_meters(member.edge_depth_m)
    d_total = parse_length_to_meters(member.total_depth_m) or d_edge
    if length <= 0.0 or breadth <= 0.0 or d_edge <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    col_w = parse_length_to_meters(member.col_width_m)
    col_d = parse_length_to_meters(member.col_depth_m)
    v_pad = length * breadth * d_edge
    v_slope = 0.0
    if d_total > d_edge and col_w > 0.0 and col_d > 0.0:
        a_top = col_w * col_d
        a_bot = length * breadth
        v_slope = ((d_total - d_edge) / 3.0) * (a_top + a_bot + math.sqrt(a_top * a_bot))
    net_wet_m3 = (v_pad + v_slope) * qty

    cover_m = 0.050
    entries: list[tuple[BbsLineItem, float, float]] = []

    x_spec = _resolve_bar_spec(member.bar_x_dia_mm, member.bar_x_spacing_m, warnings)
    if x_spec is not None:
        dia_x, sp_x = x_spec
        d_x = dia_x / 1000.0
        cnt_x = (math.floor(breadth / sp_x + 1e-9) + 1) * qty
        cut_x = max(0.0, length - 2.0 * cover_m) + 2.0 * max(0.0, d_edge - 2.0 * cover_m) - 4.0 * d_x
        entries.append(_make_bbs_entry("bottom_mesh_x", dia_x, cnt_x, cut_x, ld_factor))

    y_spec = _resolve_bar_spec(member.bar_y_dia_mm, member.bar_y_spacing_m, warnings)
    if y_spec is not None:
        dia_y, sp_y = y_spec
        d_y = dia_y / 1000.0
        cnt_y = (math.floor(length / sp_y + 1e-9) + 1) * qty
        cut_y = max(0.0, breadth - 2.0 * cover_m) + 2.0 * max(0.0, d_edge - 2.0 * cover_m) - 4.0 * d_y
        entries.append(_make_bbs_entry("bottom_mesh_y", dia_y, cnt_y, cut_y, ld_factor))

    starter_dia = _resolve_bar_count_spec(int(member.starter_count), member.starter_dia_mm, warnings)
    if starter_dia is not None:
        d_s = starter_dia / 1000.0
        hook = parse_length_to_meters(member.starter_foot_hook_m)
        cut_s = max(0.0, d_total - cover_m) + hook + ld_factor * d_s - 2.0 * d_s
        entries.append(_make_bbs_entry("pedestal_starter", starter_dia, int(member.starter_count) * qty, cut_s, ld_factor))

    return net_wet_m3, entries


def _calc_staircase(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    run = parse_length_to_meters(member.run_m)
    rise = parse_length_to_meters(member.rise_m)
    width = parse_length_to_meters(member.width_m)
    t_waist = parse_length_to_meters(member.waist_thickness_m)
    if run <= 0.0 or rise <= 0.0 or width <= 0.0 or t_waist <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    slope_len = math.hypot(run, rise)
    tread = parse_length_to_meters(member.tread_m)
    riser = parse_length_to_meters(member.riser_m)
    n_steps = max(0, int(member.num_steps))
    landing_len = parse_length_to_meters(member.landing_length_m)
    n_landings = max(0, int(member.num_landings))

    v_waist = slope_len * width * t_waist
    v_steps = 0.5 * tread * riser * width * n_steps
    v_landing = landing_len * width * t_waist * n_landings
    net_wet_m3 = (v_waist + v_steps + v_landing) * qty

    cover_m = 0.020
    entries: list[tuple[BbsLineItem, float, float]] = []

    main_spec = _resolve_bar_spec(member.main_bar_dia_mm, member.main_spacing_m, warnings)
    if main_spec is not None:
        main_dia, main_sp = main_spec
        cnt_m = (math.floor(width / main_sp + 1e-9) + 1) * qty
        cut_m = slope_len + 2.0 * ld_factor * (main_dia / 1000.0)
        entries.append(_make_bbs_entry("waist_main", main_dia, cnt_m, cut_m, ld_factor))

    dist_spec = _resolve_bar_spec(member.dist_bar_dia_mm, member.dist_spacing_m, warnings)
    if dist_spec is not None:
        dist_dia, dist_sp = dist_spec
        cnt_d = (math.floor(slope_len / dist_sp + 1e-9) + 1) * qty
        cut_d = max(0.0, width - 2.0 * cover_m)
        entries.append(_make_bbs_entry("waist_dist", dist_dia, cnt_d, cut_d, ld_factor))

    if n_landings > 0 and landing_len > 0.0:
        land_spec = _resolve_bar_spec(member.landing_bar_dia_mm, member.landing_spacing_m, warnings)
        if land_spec is not None:
            land_dia, land_sp = land_spec
            cnt_lm = (math.floor(width / land_sp + 1e-9) + 1) * n_landings * qty
            cut_lm = max(0.0, landing_len - 2.0 * cover_m) + ld_factor * (land_dia / 1000.0)
            entries.append(_make_bbs_entry("landing_main", land_dia, cnt_lm, cut_lm, ld_factor))
        if dist_spec is not None:
            dist_dia, dist_sp = dist_spec
            eff_land = max(0.0, landing_len - 2.0 * cover_m)
            cnt_ld = (math.floor(eff_land / dist_sp + 1e-9) + 1) * n_landings * qty
            cut_ld = max(0.0, width - 2.0 * cover_m)
            entries.append(_make_bbs_entry("landing_dist", dist_dia, cnt_ld, cut_ld, ld_factor))

    return net_wet_m3, entries


def _calc_shear_wall(
    member: MemberInput,
    qty: int,
    ld_factor: int,
    warnings: list[str],
) -> tuple[float, list[tuple[BbsLineItem, float, float]]]:
    length = parse_length_to_meters(member.length_m)
    height = parse_length_to_meters(member.height_m)
    thick = parse_length_to_meters(member.thickness_m)
    if length <= 0.0 or height <= 0.0 or thick <= 0.0:
        _add_warning(warnings, "INVALID_DIMENSION")
        return 0.0, []
    if qty <= 0:
        return 0.0, []

    net_wet_m3 = length * height * thick * qty
    cover_m = 0.025
    entries: list[tuple[BbsLineItem, float, float]] = []

    vert_spec = _resolve_bar_spec(member.vert_bar_dia_mm, member.vert_spacing_m, warnings)
    if vert_spec is not None:
        v_dia, v_sp = vert_spec
        cnt_v = 2 * (math.floor(length / v_sp + 1e-9) + 1) * qty
        cut_v = height + ld_factor * (v_dia / 1000.0)
        entries.append(_make_bbs_entry("curtain_vert", v_dia, cnt_v, cut_v, ld_factor))

    horiz_spec = _resolve_bar_spec(member.horiz_bar_dia_mm, member.horiz_spacing_m, warnings)
    if horiz_spec is not None:
        h_dia, h_sp = horiz_spec
        d_h = h_dia / 1000.0
        cnt_h = 2 * (math.floor(height / h_sp + 1e-9) + 1) * qty
        cut_h = max(0.0, length - 2.0 * cover_m) + 2.0 * max(0.0, thick - 2.0 * cover_m) - 4.0 * d_h
        entries.append(_make_bbs_entry("curtain_horiz", h_dia, cnt_h, cut_h, ld_factor))

    l_be = parse_length_to_meters(member.boundary_zone_length_m)
    if l_be > 0.0:
        be_dia = _resolve_bar_count_spec(int(member.boundary_bar_count), member.boundary_bar_dia_mm, warnings)
        if be_dia is not None:
            cnt_be = 2 * int(member.boundary_bar_count) * qty
            cut_be = height + ld_factor * (be_dia / 1000.0)
            entries.append(_make_bbs_entry("boundary_vert", be_dia, cnt_be, cut_be, ld_factor))

        be_tie_spec = _resolve_bar_spec(member.boundary_tie_dia_mm, member.boundary_tie_spacing_m, warnings)
        if be_tie_spec is not None:
            bt_dia, bt_sp = be_tie_spec
            cnt_bt = 2 * (math.floor(height / bt_sp + 1e-9) + 1) * qty
            be_w_eff = max(0.0, l_be - 2.0 * cover_m)
            be_t_eff = max(0.0, thick - 2.0 * cover_m)
            cut_bt = 2.0 * (be_w_eff + be_t_eff) + 20.0 * (bt_dia / 1000.0)
            entries.append(_make_bbs_entry("boundary_tie", bt_dia, cnt_bt, cut_bt, ld_factor))

    return net_wet_m3, entries


def _calc_mix_materials(net_wet_m3: float, mix_config: MixConfig) -> MaterialBreakdown:
    wastage_val = _to_finite_float(mix_config.wastage_percent)
    wastage = wastage_val if wastage_val is not None and wastage_val > 0.0 else 0.0
    gross_wet_m3 = net_wet_m3 * (1.0 + wastage / 100.0)
    dry_vol_m3 = gross_wet_m3 * DRY_VOLUME_FACTOR
    gross_wet_cuft = gross_wet_m3 * M3_TO_CUFT
    gross_wet_brass = gross_wet_cuft / CUFT_PER_BRASS

    fa_ratio = max(0.0, _to_finite_float(mix_config.fine_agg_ratio) or 0.0)
    ca_ratio = max(0.0, _to_finite_float(mix_config.coarse_agg_ratio) or 0.0)
    mode = (mix_config.mode or "nominal_m20").strip().lower()
    if mode == "design":
        dosage = max(0.0, _to_finite_float(mix_config.cement_kg_per_m3) or 0.0)
        cement_kg = gross_wet_m3 * dosage
        cement_bags = cement_kg / CEMENT_BAG_WEIGHT_KG
        cement_m3 = cement_bags * CEMENT_BAG_VOL_M3
        rem_m3 = max(0.0, dry_vol_m3 - cement_m3)
        fa_frac_raw = _to_finite_float(mix_config.fine_agg_fraction)
        fa_frac = min(1.0, max(0.0, fa_frac_raw if fa_frac_raw is not None else 0.35))
        sand_m3 = rem_m3 * fa_frac
        agg_total_m3 = rem_m3 * (1.0 - fa_frac)
    elif mode == "custom":
        bags_per_m3 = max(0.0, _to_finite_float(mix_config.bags_per_m3) or 0.0)
        cement_bags = gross_wet_m3 * bags_per_m3
        cement_kg = cement_bags * CEMENT_BAG_WEIGHT_KG
        cement_m3 = cement_bags * CEMENT_BAG_VOL_M3
        rem_m3 = max(0.0, dry_vol_m3 - cement_m3)
        ratio_sum = fa_ratio + ca_ratio
        if ratio_sum > 0.0:
            sand_m3 = rem_m3 * (fa_ratio / ratio_sum)
            agg_total_m3 = rem_m3 * (ca_ratio / ratio_sum)
        else:
            sand_m3 = 0.0
            agg_total_m3 = 0.0
    else:
        sum_parts = 1.0 + fa_ratio + ca_ratio
        cement_m3 = dry_vol_m3 / sum_parts if sum_parts > 0.0 else 0.0
        cement_bags = cement_m3 / CEMENT_BAG_VOL_M3
        cement_kg = cement_bags * CEMENT_BAG_WEIGHT_KG
        sand_m3 = fa_ratio * cement_m3
        agg_total_m3 = ca_ratio * cement_m3

    agg_20_raw = _to_finite_float(mix_config.agg_20mm_ratio)
    agg_20_ratio = min(1.0, max(0.0, agg_20_raw if agg_20_raw is not None else 0.36))
    agg_20mm_m3 = agg_total_m3 * agg_20_ratio
    agg_10mm_m3 = agg_total_m3 * (1.0 - agg_20_ratio)

    sand_kg = sand_m3 * SAND_DENSITY_KG_M3
    sand_cuft = sand_m3 * M3_TO_CUFT
    sand_brass = sand_cuft / CUFT_PER_BRASS

    agg_kg = agg_total_m3 * STONE_DENSITY_KG_M3
    agg_20mm_kg = agg_20mm_m3 * STONE_DENSITY_KG_M3
    agg_10mm_kg = agg_10mm_m3 * STONE_DENSITY_KG_M3

    return MaterialBreakdown(
        net_wet_m3=round_half_up(net_wet_m3, 4),
        gross_wet_m3=round_half_up(gross_wet_m3, 4),
        dry_vol_m3=round_half_up(dry_vol_m3, 4),
        gross_wet_cuft=round_half_up(gross_wet_cuft, 4),
        gross_wet_brass=round_half_up(gross_wet_brass, 4),
        cement_m3=round_half_up(cement_m3, 4),
        cement_bags=round_half_up(cement_bags, 2),
        cement_kg=round_half_up(cement_kg, 2),
        sand_m3=round_half_up(sand_m3, 4),
        sand_kg=round_half_up(sand_kg, 2),
        sand_cuft=round_half_up(sand_cuft, 4),
        sand_brass=round_half_up(sand_brass, 4),
        agg_total_m3=round_half_up(agg_total_m3, 4),
        agg_20mm_m3=round_half_up(agg_20mm_m3, 4),
        agg_10mm_m3=round_half_up(agg_10mm_m3, 4),
        agg_kg=round_half_up(agg_kg, 2),
        agg_20mm_kg=round_half_up(agg_20mm_kg, 2),
        agg_10mm_kg=round_half_up(agg_10mm_kg, 2),
    )


def calculate_project_boq(members: list[MemberInput], mix_config: MixConfig) -> BoqResult:
    """Calculate deterministic concrete, aggregate, steel BBS, and commercial bundle BOQ."""
    project_warnings: list[str] = []
    member_results: list[MemberResult] = []
    total_net_wet_m3 = 0.0
    total_steel_kg_raw = 0.0
    dia_totals: dict[int, tuple[float, float]] = {}

    for member in members:
        m_warnings: list[str] = []
        c_grade = ((member.concrete_grade or "").strip() or (mix_config.concrete_grade or "").strip()).upper()
        s_grade = (member.steel_grade or "").strip() or (mix_config.steel_grade or "").strip() or None
        if c_grade == "M15":
            _add_warning(m_warnings, "PCC_ONLY_M15_IN_RCC")

        qty_raw = _to_finite_float(member.qty)
        qty_valid = qty_raw is not None and qty_raw > 0.0
        if not qty_valid:
            _add_warning(m_warnings, "NON_POSITIVE_QTY")
        qty = int(qty_raw) if qty_valid and qty_raw == int(qty_raw) else (math.floor(qty_raw) if qty_valid else 0)

        ld_factor = get_ld_factor(c_grade or None, s_grade)
        m_type = member.member_type.strip().lower()

        if m_type == "slab":
            m_vol, entries = _calc_slab(member, qty, ld_factor, m_warnings)
        elif m_type == "beam":
            m_vol, entries = _calc_beam(member, qty, ld_factor, mix_config.beam_cover_mm, m_warnings)
        elif m_type == "column":
            m_vol, entries = _calc_column(member, qty, ld_factor, m_warnings)
        elif m_type == "footing":
            m_vol, entries = _calc_footing(member, qty, ld_factor, m_warnings)
        elif m_type == "staircase":
            m_vol, entries = _calc_staircase(member, qty, ld_factor, m_warnings)
        elif m_type == "shear_wall":
            m_vol, entries = _calc_shear_wall(member, qty, ld_factor, m_warnings)
        else:
            _add_warning(m_warnings, f"UNSUPPORTED_MEMBER_TYPE_{m_type.upper()}")
            m_vol, entries = 0.0, []

        total_net_wet_m3 += m_vol
        m_steel_raw = 0.0
        bbs_lines: list[BbsLineItem] = []
        for item, len_raw, wt_raw in entries:
            if item.count <= 0:
                continue
            bbs_lines.append(item)
            m_steel_raw += wt_raw
            prev_len, prev_wt = dia_totals.get(item.dia_mm, (0.0, 0.0))
            dia_totals[item.dia_mm] = (prev_len + len_raw, prev_wt + wt_raw)

        total_steel_kg_raw += m_steel_raw
        intensity_raw = (m_steel_raw / m_vol) if m_vol > 0.0 else 0.0
        member_results.append(
            MemberResult(
                id=member.id,
                net_wet_m3=round_half_up(m_vol, 4),
                steel_kg=round_half_up(m_steel_raw, 2),
                steel_intensity_kg_m3=round_half_up(intensity_raw, 2),
                warnings=m_warnings,
                bbs_lines=bbs_lines,
            )
        )
        for w_code in m_warnings:
            _add_warning(project_warnings, w_code)

    if (mix_config.concrete_grade or "").strip().upper() == "M15":
        _add_warning(project_warnings, "PCC_ONLY_M15_IN_RCC")

    bar_summary: list[BarSummary] = []
    for dia_mm in sorted(dia_totals.keys()):
        len_raw, wt_raw = dia_totals[dia_mm]
        bars_12m = math.ceil((len_raw - 1e-9) / STANDARD_BAR_LENGTH_M) if len_raw > 0.0 else 0
        per_bundle = BUNDLE_COUNTS_BY_DIA.get(dia_mm, 1)
        bundles = math.ceil(bars_12m / per_bundle) if bars_12m > 0 else 0
        bar_summary.append(
            BarSummary(
                dia_mm=dia_mm,
                total_length_m=round_half_up(len_raw, 2),
                weight_kg=round_half_up(wt_raw, 2),
                bars_12m=bars_12m,
                bundles=bundles,
            )
        )

    materials = _calc_mix_materials(total_net_wet_m3, mix_config)
    binding_wire_raw = (total_steel_kg_raw / 1000.0) * BINDING_WIRE_KG_PER_MT

    return BoqResult(
        materials=materials,
        total_net_steel_kg=round_half_up(total_steel_kg_raw, 2),
        total_binding_wire_kg=round_half_up(binding_wire_raw, 2),
        bar_summary=bar_summary,
        members=member_results,
        warnings=project_warnings,
    )
