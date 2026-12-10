from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import (  # noqa: E402
    BINDING_WIRE_KG_PER_MT,
    BUNDLE_COUNTS_BY_DIA,
    CEMENT_BAG_VOL_M3,
    CEMENT_BAG_WEIGHT_KG,
    CUFT_PER_BRASS,
    DRY_VOLUME_FACTOR,
    LD_FACTORS,
    M3_TO_CUFT,
    SAND_DENSITY_KG_M3,
    STANDARD_BAR_LENGTH_M,
    STANDARD_DIAMETERS_MM,
    STONE_DENSITY_KG_M3,
    UNIT_WEIGHT_FACTOR,
    BarSummary,
    BbsLineItem,
    BoqResult,
    MaterialBreakdown,
    MemberInput,
    MemberResult,
    MixConfig,
    calculate_project_boq,
    get_ld_factor,
    parse_length_to_meters,
    round_half_up,
    snap_diameter_mm,
)

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "boq_parity_cases.json"
FIXTURE_DATA: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
CASES_BY_ID: dict[str, dict[str, Any]] = {c["id"]: c for c in FIXTURE_DATA["cases"]}


def _build_mix_config(raw: dict[str, Any]) -> MixConfig:
    return MixConfig(**raw)


def _build_members(raw_members: list[dict[str, Any]]) -> list[MemberInput]:
    return [MemberInput(**m) for m in raw_members]


def _assert_boq_matches_expected(result: BoqResult, expected: dict[str, Any]) -> None:
    assert isinstance(result, BoqResult)
    assert isinstance(result.materials, MaterialBreakdown)

    material_fields = [
        "net_wet_m3",
        "gross_wet_m3",
        "dry_vol_m3",
        "gross_wet_cuft",
        "gross_wet_brass",
        "cement_m3",
        "cement_bags",
        "cement_kg",
        "sand_m3",
        "sand_kg",
        "sand_cuft",
        "sand_brass",
        "agg_total_m3",
        "agg_20mm_m3",
        "agg_10mm_m3",
        "agg_kg",
        "agg_20mm_kg",
        "agg_10mm_kg",
    ]
    for field_name in material_fields:
        assert getattr(result.materials, field_name) == expected[field_name], f"Mismatch in {field_name}"

    assert result.total_net_steel_kg == expected["total_net_steel_kg"]
    assert result.total_binding_wire_kg == expected["total_binding_wire_kg"]
    assert result.warnings == expected["warnings"]

    assert len(result.bar_summary) == len(expected["bar_summary"])
    for actual_bar, exp_bar in zip(result.bar_summary, expected["bar_summary"]):
        assert isinstance(actual_bar, BarSummary)
        assert actual_bar.dia_mm == exp_bar["dia_mm"]
        assert actual_bar.total_length_m == exp_bar["total_length_m"]
        assert actual_bar.weight_kg == exp_bar["weight_kg"]
        assert actual_bar.bars_12m == exp_bar["bars_12m"]
        assert actual_bar.bundles == exp_bar["bundles"]

    assert len(result.members) == len(expected["members"])
    for actual_member, exp_member in zip(result.members, expected["members"]):
        assert isinstance(actual_member, MemberResult)
        assert actual_member.id == exp_member["id"]
        assert actual_member.net_wet_m3 == exp_member["net_wet_m3"]
        assert actual_member.steel_kg == exp_member["steel_kg"]
        assert actual_member.steel_intensity_kg_m3 == exp_member["steel_intensity_kg_m3"]
        assert actual_member.warnings == exp_member["warnings"]
        assert len(actual_member.bbs_lines) == len(exp_member["bbs_lines"])
        for actual_line, exp_line in zip(actual_member.bbs_lines, exp_member["bbs_lines"]):
            assert isinstance(actual_line, BbsLineItem)
            assert actual_line.mark == exp_line["mark"]
            assert actual_line.dia_mm == exp_line["dia_mm"]
            assert actual_line.count == exp_line["count"]
            assert actual_line.cut_length_m == exp_line["cut_length_m"]
            assert actual_line.laps_per_bar == exp_line["laps_per_bar"]
            assert actual_line.total_length_m == exp_line["total_length_m"]
            assert actual_line.weight_kg == exp_line["weight_kg"]


def _run_case(case_id: str) -> None:
    case = CASES_BY_ID[case_id]
    result = calculate_project_boq(
        _build_members(case["members"]),
        _build_mix_config(case["mix_config"]),
    )
    _assert_boq_matches_expected(result, case["expected"])

    for alt in case.get("alt_mix_scenarios", []):
        alt_result = calculate_project_boq(
            _build_members(alt["members"]),
            _build_mix_config(alt["mix_config"]),
        )
        _assert_boq_matches_expected(alt_result, alt["expected"])


def test_constants_match_fixture_spec() -> None:
    constants = FIXTURE_DATA["constants"]
    assert STANDARD_BAR_LENGTH_M == constants["STANDARD_BAR_LENGTH_M"]
    assert CEMENT_BAG_WEIGHT_KG == constants["CEMENT_BAG_WEIGHT_KG"]
    assert CEMENT_BAG_VOL_M3 == constants["CEMENT_BAG_VOL_M3"]
    assert DRY_VOLUME_FACTOR == constants["DRY_VOLUME_FACTOR"]
    assert M3_TO_CUFT == constants["M3_TO_CUFT"]
    assert CUFT_PER_BRASS == constants["CUFT_PER_BRASS"]
    assert SAND_DENSITY_KG_M3 == constants["SAND_DENSITY_KG_M3"]
    assert STONE_DENSITY_KG_M3 == constants["STONE_DENSITY_KG_M3"]
    assert BINDING_WIRE_KG_PER_MT == constants["BINDING_WIRE_KG_PER_MT"]
    assert UNIT_WEIGHT_FACTOR == constants["UNIT_WEIGHT_FACTOR"]
    assert STANDARD_DIAMETERS_MM == constants["STANDARD_DIAMETERS_MM"]
    assert {str(k): v for k, v in BUNDLE_COUNTS_BY_DIA.items()} == constants["BUNDLE_COUNTS_BY_DIA"]
    assert LD_FACTORS == {
        ("M20", "Fe415"): 47,
        ("M25", "Fe415"): 40,
        ("M20", "Fe500"): 57,
        ("M25", "Fe500"): 49,
        ("M25", "Fe550"): 54,
        ("M30", "Fe500"): 45,
    }
    assert get_ld_factor("M25", "Fe500") == 49
    assert get_ld_factor(None, None) == 47


def test_case_01_units_and_snapping() -> None:
    case = CASES_BY_ID["case_01"]
    for vec in case["unit_test_vectors"]["parse_length_to_meters"]:
        assert parse_length_to_meters(vec["input"]) == pytest.approx(vec["expected_m"], abs=1e-9)
    for vec in case["unit_test_vectors"]["snap_diameter_mm"]:
        assert snap_diameter_mm(vec["input"]) == vec["expected_mm"]
    _run_case("case_01")


def test_case_02_mix_and_grades() -> None:
    _run_case("case_02")


def test_case_03_slab_sunk() -> None:
    _run_case("case_03")


def test_case_04_slab_cantilever() -> None:
    _run_case("case_04")


def test_case_05_slab_two_way_one_way() -> None:
    _run_case("case_05")


def test_case_06_beam() -> None:
    _run_case("case_06")


def test_case_07_column() -> None:
    _run_case("case_07")


def test_case_08_mix_custom_design() -> None:
    _run_case("case_08")


def test_case_09_commercial_rollup() -> None:
    _run_case("case_09")


def test_case_10_edge_cases() -> None:
    _run_case("case_10")


def test_case_11_rounding_midpoints() -> None:
    case = CASES_BY_ID["case_11"]
    for vec in case["unit_test_vectors"]["round_half_up"]:
        assert round_half_up(vec["value"], vec["decimals"]) == vec["expected"]
    _run_case("case_11")


@pytest.mark.parametrize("case_id", ["case_12", "case_13", "case_14", "case_15"])
def test_cases_12_to_15_boq_parity(case_id: str) -> None:
    _run_case(case_id)


def test_case_16_footing() -> None:
    _run_case("case_16")


def test_case_17_staircase() -> None:
    _run_case("case_17")


def test_case_18_shear_wall() -> None:
    _run_case("case_18")


def test_round_half_up_midpoints() -> None:
    assert round_half_up(0.00015, 4) == 0.0002
    assert round_half_up(2.675, 2) == 2.68
    assert round_half_up(1.005, 2) == 1.01


def test_m15_rcc_rejected_flag() -> None:
    mix = MixConfig(mode="nominal_m20", concrete_grade="M15", steel_grade="Fe415")
    member = MemberInput(
        id="COL_M15",
        member_type="column",
        qty=1,
        concrete_grade="M15",
        steel_grade="Fe415",
        width_m=0.3,
        depth_m=0.3,
        height_m=3.0,
        primary_bar_count=4,
        primary_bar_dia_mm=12,
        secondary_bar_count=0,
        secondary_bar_dia_mm=0,
        tie_dia_mm=8,
        tie_conf_spacing_m=0.1,
        tie_unconf_spacing_m=0.2,
    )
    result = calculate_project_boq([member], mix)
    assert "PCC_ONLY_M15_IN_RCC" in result.warnings
    assert "PCC_ONLY_M15_IN_RCC" in result.members[0].warnings


def test_column_exact_2lo_boundary_no_double_count() -> None:
    # b=0.3, D=0.45 -> lo = max(0.3, 0.45, H/6, 0.45) = 0.45 -> 2*lo = 0.90 exact
    mix = MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500")
    member = MemberInput(
        id="COL_EXACT_2LO",
        member_type="column",
        qty=1,
        concrete_grade="M25",
        steel_grade="Fe500",
        width_m=0.3,
        depth_m=0.45,
        height_m=0.90,
        primary_bar_count=4,
        primary_bar_dia_mm=16,
        secondary_bar_count=0,
        secondary_bar_dia_mm=0,
        tie_dia_mm=8,
        tie_conf_spacing_m=0.1,
        tie_unconf_spacing_m=0.2,
    )
    result = calculate_project_boq([member], mix)
    marks = [line.mark for line in result.members[0].bbs_lines]
    assert marks == ["primary", "tie"]
    tie_line = result.members[0].bbs_lines[1]
    # Short column / exact 2*lo boundary: floor(0.90 / 0.1) + 1 = 10 ties, no double-counting
    assert tie_line.count == 10


def test_high_cement_dosage_clamps_aggregates_non_negative() -> None:
    mix = MixConfig(
        mode="design",
        concrete_grade="M50",
        steel_grade="Fe500",
        cement_kg_per_m3=2500.0,
    )
    slab = MemberInput(
        id="SLAB_HIGH_CEMENT",
        member_type="slab",
        subtype="two_way",
        qty=1,
        concrete_grade="M50",
        steel_grade="Fe500",
        lx_m=1.0,
        ly_m=1.0,
        thickness_m=1.0,
    )
    result = calculate_project_boq([slab], mix)
    assert result.materials.cement_m3 >= result.materials.dry_vol_m3
    assert result.materials.sand_m3 == 0.0
    assert result.materials.sand_kg == 0.0
    assert result.materials.agg_total_m3 == 0.0
    assert result.materials.agg_20mm_m3 == 0.0
    assert result.materials.agg_10mm_m3 == 0.0
    assert result.materials.agg_kg == 0.0


def test_blank_grade_fallback_and_beam_cover_sanitization() -> None:
    mix = MixConfig(
        mode="nominal_m20",
        concrete_grade="M25",
        steel_grade="Fe500",
        beam_cover_mm=float("nan"),
    )
    beam_blank = MemberInput(
        id="B_BLANK_GRADE",
        member_type="beam",
        qty=1,
        concrete_grade="   ",
        steel_grade="",
        width_m=0.23,
        depth_m=0.45,
        length_m=4.0,
        slab_thickness_m=0.15,
        top_bar_count=2,
        top_bar_dia_mm=16,
        bottom_bar_count=3,
        bottom_bar_dia_mm=16,
        stirrup_legs=2,
        stirrup_dia_mm=8,
        stirrup_spacing_m=0.15,
    )
    beam_default_mix = MixConfig(
        mode="nominal_m20",
        concrete_grade="M25",
        steel_grade="Fe500",
        beam_cover_mm=20.0,
    )
    beam_explicit = MemberInput(
        id="B_BLANK_GRADE",
        member_type="beam",
        qty=1,
        concrete_grade="M25",
        steel_grade="Fe500",
        width_m=0.23,
        depth_m=0.45,
        length_m=4.0,
        slab_thickness_m=0.15,
        top_bar_count=2,
        top_bar_dia_mm=16,
        bottom_bar_count=3,
        bottom_bar_dia_mm=16,
        stirrup_legs=2,
        stirrup_dia_mm=8,
        stirrup_spacing_m=0.15,
    )
    res_blank = calculate_project_boq([beam_blank], mix)
    res_explicit = calculate_project_boq([beam_explicit], beam_default_mix)
    assert res_blank == res_explicit

    # Negative beam cover clamps to 0.0 mm
    res_neg_cover = calculate_project_boq(
        [beam_explicit],
        MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500", beam_cover_mm=-5.0),
    )
    res_zero_cover = calculate_project_boq(
        [beam_explicit],
        MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500", beam_cover_mm=0.0),
    )
    assert res_neg_cover == res_zero_cover


def test_compact_imperial_and_unicode_dash_parsing() -> None:
    assert parse_length_to_meters("1'6\"") == pytest.approx(0.4572, abs=1e-9)
    assert parse_length_to_meters("10\u2032\u20136\u2033") == pytest.approx(3.2004, abs=1e-9)
    assert parse_length_to_meters("10\u2032\u20146\u2033") == pytest.approx(3.2004, abs=1e-9)
    assert parse_length_to_meters("10\u20186\u201c") == pytest.approx(3.2004, abs=1e-9)
    assert parse_length_to_meters("\u22125.0") == 0.0


def test_ieee754_exact_multiple_bar_count_epsilon() -> None:
    mix = MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500")
    # 1.2 / 0.2 == 5.999999999999999 -> must yield 7 bars (not 6)
    # 1.4 / 0.2 == 6.999999999999999 -> must yield 8 bars (not 7)
    slab = MemberInput(
        id="SLAB_EPS",
        member_type="slab",
        subtype="two_way",
        qty=1,
        lx_m=1.2,
        ly_m=1.4,
        thickness_m=0.15,
        main_bar_dia_mm=10,
        main_spacing_m=0.2,
        dist_bar_dia_mm=8,
        dist_spacing_m=0.2,
    )
    # 0.6 / 0.1 == 5.999999999999999 -> must yield 7 stirrups (not 6)
    beam = MemberInput(
        id="BEAM_EPS",
        member_type="beam",
        qty=1,
        width_m=0.23,
        depth_m=0.4,
        length_m=0.6,
        slab_thickness_m=0.15,
        top_bar_count=2,
        top_bar_dia_mm=12,
        bottom_bar_count=2,
        bottom_bar_dia_mm=12,
        stirrup_legs=2,
        stirrup_dia_mm=8,
        stirrup_spacing_m=0.1,
    )
    res = calculate_project_boq([slab, beam], mix)
    slab_lines = {line.mark: line.count for line in res.members[0].bbs_lines}
    beam_lines = {line.mark: line.count for line in res.members[1].bbs_lines}
    assert slab_lines["main"] == 8
    assert slab_lines["dist"] == 7
    assert beam_lines["stirrup_2L"] == 7


def test_unit_suffixed_spacing_sunk_chair_gate_and_tall_col_unconf_warning() -> None:
    mix = MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500")
    beam_suffixed = MemberInput(
        id="B_SUF",
        member_type="beam",
        qty=1,
        width_m=0.23,
        depth_m=0.4,
        length_m=4.0,
        slab_thickness_m=0.15,
        top_bar_count=2,
        top_bar_dia_mm=12,
        bottom_bar_count=3,
        bottom_bar_dia_mm=12,
        stirrup_legs=2,
        stirrup_dia_mm=8,
        stirrup_spacing_m="150mm",
    )
    beam_inch = MemberInput(
        id="B_INCH",
        member_type="beam",
        qty=1,
        width_m=0.23,
        depth_m=0.4,
        length_m=4.0,
        slab_thickness_m=0.15,
        top_bar_count=2,
        top_bar_dia_mm=12,
        bottom_bar_count=3,
        bottom_bar_dia_mm=12,
        stirrup_legs=2,
        stirrup_dia_mm=8,
        stirrup_spacing_m='6"',
    )
    col_suffixed = MemberInput(
        id="C_SUF",
        member_type="column",
        qty=1,
        width_m=0.3,
        depth_m=0.45,
        height_m=3.2,
        primary_bar_count=6,
        primary_bar_dia_mm=16,
        tie_dia_mm=8,
        tie_conf_spacing_m="100mm",
        tie_unconf_spacing_m="200mm",
    )
    sunk_no_chair = MemberInput(
        id="SUNK_0",
        member_type="slab",
        subtype="sunk",
        qty=1,
        lx_m=3.0,
        ly_m=2.0,
        thickness_m=0.125,
        drop_depth_m=0.3,
        wall_thick_m=0.15,
        chair_dia_mm=0,
        chair_rate_per_m2=0.0,
        main_bar_dia_mm=8,
        main_spacing_m="150mm",
        dist_bar_dia_mm=8,
        dist_spacing_m="200mm",
    )
    tall_col_no_unconf = MemberInput(
        id="COL_NO_UNCONF",
        member_type="column",
        qty=1,
        width_m=0.3,
        depth_m=0.45,
        height_m=3.2,
        primary_bar_count=6,
        primary_bar_dia_mm=16,
        tie_dia_mm=8,
        tie_conf_spacing_m=0.1,
        tie_unconf_spacing_m=0.0,
    )
    res = calculate_project_boq([beam_suffixed, beam_inch, col_suffixed, sunk_no_chair, tall_col_no_unconf], mix)
    assert res.members[0].warnings == []
    assert res.members[0].bbs_lines[2].count == 27
    assert res.members[1].warnings == []
    assert res.members[1].bbs_lines[2].count == 27
    assert res.members[2].warnings == []
    assert res.members[2].bbs_lines[1].count == 22
    assert res.members[3].warnings == []
    assert [line.mark for line in res.members[3].bbs_lines] == ["main", "dist"]
    assert "INVALID_SPACING_OR_DIA" in res.members[4].warnings
