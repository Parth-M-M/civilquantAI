from __future__ import annotations

import ast
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import (  # noqa: E402
    BoqResult,
    MemberInput,
    MixConfig,
    calculate_project_boq,
)
from app.calc_verifier import (  # noqa: E402
    AutoPatch,
    BaselineVerificationReport,
    BoundsViolation,
    RawStage3Row,
    SignOffState,
    independent_parse_dim_m,
    independent_parse_dims_m,
    run_verified_calculation_loop,
    verify_baseline_bounds,
)

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "boq_parity_cases.json"
FIXTURE_DATA: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
CASES_BY_ID: dict[str, dict[str, Any]] = {c["id"]: c for c in FIXTURE_DATA["cases"]}


def _build_case_inputs(
    case_id: str,
) -> tuple[list[RawStage3Row], list[MemberInput], MixConfig, dict[str, Any]]:
    case = CASES_BY_ID[case_id]
    raw_rows = [RawStage3Row(**row) for row in case["raw_stage3_rows"]]
    members = [MemberInput(**m) for m in case["members"]]
    mix_config = MixConfig(**case["mix_config"])
    return raw_rows, members, mix_config, case["expected"]


def test_non_circular_ast_imports_guard() -> None:
    verifier_path = BACKEND_DIR / "app" / "calc_verifier.py"
    source = verifier_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    forbidden_modules = {"units", "rebar_parser", "app.units", "app.rebar_parser"}
    forbidden_boq_symbols = {
        "parse_length_to_meters",
        "snap_diameter_mm",
        "get_ld_factor",
        "round_half_up",
        "STANDARD_BAR_LENGTH_M",
        "CEMENT_BAG_WEIGHT_KG",
        "CEMENT_BAG_VOL_M3",
        "DRY_VOLUME_FACTOR",
        "M3_TO_CUFT",
        "CUFT_PER_BRASS",
        "SAND_DENSITY_KG_M3",
        "STONE_DENSITY_KG_M3",
        "BINDING_WIRE_KG_PER_MT",
        "UNIT_WEIGHT_FACTOR",
        "STANDARD_DIAMETERS_MM",
        "BUNDLE_COUNTS_BY_DIA",
        "LD_FACTORS",
        "DEFAULT_LD_FACTOR",
    }
    allowed_boq_imports = {"BoqResult", "MemberInput", "MixConfig", "calculate_project_boq"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in forbidden_modules
                assert not alias.name.endswith("boq_engine")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in forbidden_modules
            assert "units" not in mod.split(".")
            assert "rebar_parser" not in mod.split(".")
            if mod in {"app.boq_engine", "boq_engine"}:
                imported = {alias.name for alias in node.names}
                assert imported.isdisjoint(forbidden_boq_symbols)
                assert imported <= allowed_boq_imports


def test_unicode_and_ascii_independent_dim_parsing() -> None:
    pairs = [
        ("9\u2033", '9"', 0.2286),
        ("18\u2033", '18"', 0.4572),
        ("10\u2032", "10'", 3.048),
        ("10\u2032-6\u2033", "10'-6\"", 3.2004),
        ("1\u2032 6\u2033", "1' 6\"", 0.4572),
        ("10 ft 6 in", "10ft-6in", 3.2004),
        ("230mm", "230 mm", 0.23),
        ("15cm", "15 cm", 0.15),
        ("4.0m", "4.0", 4.0),
    ]
    for uni, asc, expected in pairs:
        assert independent_parse_dim_m(uni) == pytest.approx(expected, abs=1e-6)
        assert independent_parse_dim_m(asc) == pytest.approx(expected, abs=1e-6)
        assert independent_parse_dim_m(uni) == pytest.approx(independent_parse_dim_m(asc), abs=1e-12)

    # Multiplication expression (Review Focus #1): unicode '×' and ASCII 'x'
    unicode_dims = independent_parse_dims_m("9\u2033 \u00d7 18\u2033 \u00d7 10\u2032")
    ascii_dims = independent_parse_dims_m('9" x 18" x 10\'')
    assert unicode_dims == pytest.approx(ascii_dims, abs=1e-12)
    assert len(unicode_dims) == 3
    vol = unicode_dims[0] * unicode_dims[1] * unicode_dims[2]
    assert round(vol, 4) == 0.3186

    # Invalid / degenerate inputs never crash
    for bad in ("", "   ", "NaN", "-5.0", "invalid"):
        assert independent_parse_dim_m(bad) == 0.0
    assert independent_parse_dim_m("9\u2033 \u00d7 18\u2033 \u00d7 10\u2032") == independent_parse_dim_m(
        '9" x 18" x 10\''
    )


def test_case_12_imperial_unicode_column_verifier() -> None:
    raw_rows, members, mix_config, expected = _build_case_inputs("case_12")
    boq_result = calculate_project_boq(members, mix_config)
    report = verify_baseline_bounds(raw_rows, members, mix_config, boq_result)

    assert isinstance(report, BaselineVerificationReport)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []
    exp_v = expected["verifier"]["baseline_volumes_m3"]["C1_BASE"]
    assert report.baseline_volumes_m3["C1_BASE"] == pytest.approx(exp_v, abs=0.001)


def test_case_13_beam_steel_ratio_bounds() -> None:
    raw_rows, members, mix_config, expected = _build_case_inputs("case_13")
    boq_result = calculate_project_boq(members, mix_config)
    report = verify_baseline_bounds(raw_rows, members, mix_config, boq_result)

    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []
    assert report.min_steel_pct["Fe415"] == pytest.approx(0.2048, abs=0.001)
    assert report.min_steel_pct["Fe500"] == pytest.approx(0.17, abs=0.001)
    assert report.max_steel_pct == 4.0

    # Fe415 with only 2-10mm bottom steel (0.1707% < 0.2048%) must FAIL, whereas Fe500 passes
    under_reinforced_fe415 = dataclasses.replace(
        members[0],
        id="B13_UNDER_FE415",
        steel_grade="Fe415",
        bottom_bar_count=2,
        bottom_bar_dia_mm=10,
    )
    under_row = dataclasses.replace(
        raw_rows[0],
        row_id="R13_UNDER",
        mark="B13_UNDER_FE415",
        steel_grade="Fe415",
        main_rebar_spec="2-12mm top, 2-10mm bot",
    )
    under_boq = calculate_project_boq([under_reinforced_fe415], mix_config)
    under_report = verify_baseline_bounds([under_row], [under_reinforced_fe415], mix_config, under_boq)
    assert under_report.passed is False
    assert under_report.stage5_unlocked is False
    assert any("MIN_STEEL" in v.code for v in under_report.violations)

    # Over-reinforced beam (> 4.0% b*D) must FAIL
    over_reinforced = dataclasses.replace(
        members[0],
        id="B13_OVER",
        top_bar_count=6,
        top_bar_dia_mm=25,
        bottom_bar_count=6,
        bottom_bar_dia_mm=25,
    )
    over_row = dataclasses.replace(
        raw_rows[0],
        row_id="R13_OVER",
        mark="B13_OVER",
        main_rebar_spec="6-25mm top, 6-25mm bot",
    )
    over_boq = calculate_project_boq([over_reinforced], mix_config)
    over_report = verify_baseline_bounds([over_row], [over_reinforced], mix_config, over_boq)
    assert over_report.passed is False
    assert any("MAX_STEEL" in v.code for v in over_report.violations)


def test_case_14_slab_intensity_bounds() -> None:
    raw_rows, members, mix_config, expected = _build_case_inputs("case_14")
    boq_result = calculate_project_boq(members, mix_config)
    report = verify_baseline_bounds(raw_rows, members, mix_config, boq_result)

    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []
    assert report.intensity_bounds_kg_m3["slab"] == tuple(expected["verifier"]["intensity_bounds_kg_m3"])

    # Under-reinforced / unreinforced slab (< 20 kg/m3) fails intensity bound
    low_slab = dataclasses.replace(members[0], main_bar_dia_mm=6, main_spacing_m=0.45, dist_bar_dia_mm=6, dist_spacing_m=0.45)
    low_row = dataclasses.replace(raw_rows[0], main_rebar_spec="6mm @ 450mm", dist_or_sec_rebar_spec="6mm @ 450mm")
    low_boq = calculate_project_boq([low_slab], mix_config)
    low_report = verify_baseline_bounds([low_row], [low_slab], mix_config, low_boq)
    assert low_report.passed is False
    assert any("INTENSITY" in v.code for v in low_report.violations)


def test_case_15_project_conservation_and_tamper_detection() -> None:
    raw_rows, members, mix_config, _ = _build_case_inputs("case_15")
    boq_result = calculate_project_boq(members, mix_config)
    report = verify_baseline_bounds(raw_rows, members, mix_config, boq_result)

    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.conservation_passed is True
    assert report.violations == []

    # Tamper agg_20mm_m3 to break agg20 + agg10 == agg_total_m3 conservation
    bad_materials = dataclasses.replace(boq_result.materials, agg_20mm_m3=boq_result.materials.agg_20mm_m3 + 0.5)
    bad_boq = dataclasses.replace(boq_result, materials=bad_materials)
    bad_report = verify_baseline_bounds(raw_rows, members, mix_config, bad_boq)
    assert bad_report.passed is False
    assert bad_report.conservation_passed is False
    assert any("CONSERVATION" in v.code for v in bad_report.violations)

    # Tamper total_net_steel_kg to break BBS-to-total conservation
    bad_steel_boq = dataclasses.replace(boq_result, total_net_steel_kg=boq_result.total_net_steel_kg + 10.0)
    bad_steel_report = verify_baseline_bounds(raw_rows, members, mix_config, bad_steel_boq)
    assert bad_steel_report.passed is False
    assert bad_steel_report.conservation_passed is False
    assert any("CONSERVATION" in v.code for v in bad_steel_report.violations)


@pytest.mark.parametrize("case_id", ["case_16", "case_17", "case_18"])
def test_cases_16_17_18_extended_bounds(case_id: str) -> None:
    raw_rows, members, mix_config, expected = _build_case_inputs(case_id)
    boq_result = calculate_project_boq(members, mix_config)
    report = verify_baseline_bounds(raw_rows, members, mix_config, boq_result)

    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []
    m_type = members[0].member_type.strip().lower()
    assert report.intensity_bounds_kg_m3[m_type] == tuple(expected["verifier"]["intensity_bounds_kg_m3"])


def test_extended_bounds_negative_cases() -> None:
    # Footing < 0.12% per direction fails
    raw_f, mem_f, mix_f, _ = _build_case_inputs("case_16")
    weak_footing = dataclasses.replace(mem_f[0], bar_x_dia_mm=8, bar_x_spacing_m=0.45, starter_count=0)
    weak_f_boq = calculate_project_boq([weak_footing], mix_f)
    weak_f_report = verify_baseline_bounds(raw_f, [weak_footing], mix_f, weak_f_boq)
    assert weak_f_report.passed is False
    assert any("MIN_STEEL" in v.code or "INTENSITY" in v.code for v in weak_f_report.violations)

    # Staircase intensity > 190 kg/m3 fails
    raw_st, mem_st, mix_st, _ = _build_case_inputs("case_17")
    heavy_stair = dataclasses.replace(mem_st[0], main_bar_dia_mm=25, main_spacing_m=0.075)
    heavy_st_boq = calculate_project_boq([heavy_stair], mix_st)
    heavy_st_report = verify_baseline_bounds(raw_st, [heavy_stair], mix_st, heavy_st_boq)
    assert heavy_st_report.passed is False
    assert any("INTENSITY" in v.code for v in heavy_st_report.violations)

    # Shear wall < 0.25% curtain steel fails
    raw_sw, mem_sw, mix_sw, _ = _build_case_inputs("case_18")
    thin_sw = dataclasses.replace(mem_sw[0], horiz_bar_dia_mm=6, horiz_spacing_m=0.35)
    thin_sw_boq = calculate_project_boq([thin_sw], mix_sw)
    thin_sw_report = verify_baseline_bounds(raw_sw, [thin_sw], mix_sw, thin_sw_boq)
    assert thin_sw_report.passed is False
    assert any("MIN_STEEL" in v.code or "CURTAIN" in v.code for v in thin_sw_report.violations)


def test_m15_rcc_triggers_pcc_only_error_and_blocks_stage5() -> None:
    raw_rows, members, mix_config, _ = _build_case_inputs("case_12")
    m15_mix = dataclasses.replace(mix_config, concrete_grade="M15")
    m15_member = dataclasses.replace(members[0], concrete_grade="M15")
    m15_row = dataclasses.replace(raw_rows[0], concrete_grade="M15")

    signoff = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="abc123")
    boq_result, report, out_signoff = run_verified_calculation_loop(
        [m15_row], [m15_member], m15_mix, signoff
    )

    assert report.passed is False
    assert report.stage5_unlocked is False
    assert any(v.code == "PCC_ONLY_M15_IN_RCC" for v in report.violations)
    assert out_signoff.is_valid is False
    assert out_signoff.invalidated_reason


def test_whitelisted_autopatch_mm_in_stirrup_swap_invalidates_signoff() -> None:
    raw_rows, members, mix_config, _ = _build_case_inputs("case_13")
    # Enter stirrup spacing in mm (150.0 instead of 0.15) on B13_FE415
    broken_beam = dataclasses.replace(members[0], stirrup_spacing_m=150.0)
    signoff = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="sig1")

    boq_result, report, out_signoff = run_verified_calculation_loop(
        raw_rows, [broken_beam, members[1]], mix_config, signoff, max_recalc_passes=2
    )

    assert report.passed is True
    assert report.recalc_passes == 1
    assert any(p.rule == "mm_in_stirrup_swap" for p in report.patches_applied)
    assert out_signoff.is_valid is False
    assert "mm_in_stirrup_swap" in (out_signoff.invalidated_reason or "")
    assert report.stage5_unlocked is False


def test_whitelisted_autopatch_ft_in_unit_mismatch_and_qty_double_count() -> None:
    raw_rows, members, mix_config, _ = _build_case_inputs("case_12")
    # Unconverted imperial dimensions (9, 18, 10 instead of 0.2286, 0.4572, 3.048) AND double-counted qty (2 instead of 1)
    mismatched_col = dataclasses.replace(
        members[0],
        width_m=9.0,
        depth_m=18.0,
        height_m=10.0,
        qty=2,
    )
    signoff = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="sig2")

    boq_result, report, out_signoff = run_verified_calculation_loop(
        raw_rows, [mismatched_col], mix_config, signoff, max_recalc_passes=2
    )

    assert report.passed is True
    assert 1 <= report.recalc_passes <= 2
    applied_rules = {p.rule for p in report.patches_applied}
    assert "ft_in_unit_mismatch" in applied_rules
    assert "qty_double_count" in applied_rules
    assert out_signoff.is_valid is False
    assert out_signoff.invalidated_reason
    assert report.stage5_unlocked is False
    assert boq_result.net_wet_m3 == 0.3186


def test_unresolvable_over_max_passes_halts_and_locks_stage5() -> None:
    raw_rows, members, mix_config, _ = _build_case_inputs("case_12")
    # Unresolvable discrepancy: raw_row claims 9" x 18" x 10', member has completely unrelated 2.5m width
    # that is not a unit-conversion factor and cannot be fixed by whitelisted rules (or exceeds max_recalc_passes=0/2)
    unresolvable_col = dataclasses.replace(members[0], width_m=2.5)
    signoff = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="sig3")

    boq_result, report, out_signoff = run_verified_calculation_loop(
        raw_rows, [unresolvable_col], mix_config, signoff, max_recalc_passes=2
    )

    assert report.passed is False
    assert report.stage5_unlocked is False
    assert out_signoff.is_valid is False
    assert out_signoff.invalidated_reason

    # With max_recalc_passes=0 on a patchable failure, loop must halt without resolving
    raw15, mem15, mix15, _ = _build_case_inputs("case_15")
    broken_beam = dataclasses.replace(mem15[1], stirrup_spacing_m=150.0)
    signoff2 = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="sig4")
    _, report2, out_signoff2 = run_verified_calculation_loop(
        raw15, [mem15[0], broken_beam, mem15[2]], mix15, signoff2, max_recalc_passes=0
    )
    assert report2.passed is False
    assert report2.stage5_unlocked is False
    assert out_signoff2.is_valid is False


def test_multipass_cascade_passes_at_2_and_fails_at_1_or_over_cap() -> None:
    raw12, mem12, mix12, _ = _build_case_inputs("case_12")
    # Pass 1 swaps tie_dia_mm=100.0 & tie_conf_spacing_m=0.008 -> (8, 0.1)
    # Pass 2 converts tie_unconf_spacing_m=200.0 -> 0.2
    cascading_col = dataclasses.replace(
        mem12[0],
        tie_dia_mm=100.0,
        tie_conf_spacing_m=0.008,
        tie_unconf_spacing_m=200.0,
    )

    # max_recalc_passes=1 stops after pass 1 while s_unconf=200.0 still fails
    signoff_1 = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="c1")
    _, rep_1, out_1 = run_verified_calculation_loop(
        raw12, [cascading_col], mix12, signoff_1, max_recalc_passes=1
    )
    assert rep_1.passed is False
    assert rep_1.recalc_passes == 1
    assert rep_1.stage5_unlocked is False
    assert out_1.is_valid is False

    # max_recalc_passes=2 resolves both passes cleanly
    signoff_2 = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="c2")
    boq_2, rep_2, out_2 = run_verified_calculation_loop(
        raw12, [cascading_col], mix12, signoff_2, max_recalc_passes=2
    )
    assert rep_2.passed is True
    assert rep_2.recalc_passes == 2
    assert rep_2.stage5_unlocked is False
    assert out_2.is_valid is False
    assert len(rep_2.patches_applied) == 2
    assert boq_2.total_net_steel_kg == 46.81

    # Exceeding max_recalc_passes=2 cap when an unresolvable discrepancy remains
    over_cap_col = dataclasses.replace(cascading_col, width_m=2.5)
    signoff_cap = SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="c3")
    _, rep_cap, out_cap = run_verified_calculation_loop(
        raw12, [over_cap_col], mix12, signoff_cap, max_recalc_passes=2
    )
    assert rep_cap.passed is False
    assert rep_cap.recalc_passes == 2
    assert rep_cap.stage5_unlocked is False
    assert out_cap.is_valid is False


def test_raw_rebar_spec_crosscheck_and_edge_checks() -> None:
    # 1. Column main_rebar_spec count/dia mismatch
    raw12, mem12, mix12, _ = _build_case_inputs("case_12")
    bad_col_row = dataclasses.replace(raw12[0], main_rebar_spec="8-20mm")
    rep_col = verify_baseline_bounds([bad_col_row], mem12, mix12, calculate_project_boq(mem12, mix12))
    assert rep_col.passed is False
    assert any(v.code == "RAW_REBAR_MISMATCH" for v in rep_col.violations)

    # 2. Beam 2L-8mm hyphenated variant passes, 4L vs 2L mismatch fails
    raw13, mem13, mix13, _ = _build_case_inputs("case_13")
    hyphen_rows = [dataclasses.replace(raw13[0], stirrup_or_tie_spec="2L-8mm @ 150mm"), raw13[1]]
    rep_hyphen = verify_baseline_bounds(hyphen_rows, mem13, mix13, calculate_project_boq(mem13, mix13))
    assert rep_hyphen.passed is True

    bad_legs_rows = [dataclasses.replace(raw13[0], stirrup_or_tie_spec="4L-8mm @ 150mm"), raw13[1]]
    rep_legs = verify_baseline_bounds(bad_legs_rows, mem13, mix13, calculate_project_boq(mem13, mix13))
    assert rep_legs.passed is False
    assert any(v.code == "RAW_REBAR_MISMATCH" for v in rep_legs.violations)

    # 3. Slab both ways & Shear wall "(2 curtains)" variant pass cleanly; mismatched spacing fails
    raw14, mem14, mix14, _ = _build_case_inputs("case_14")
    both_ways_row = dataclasses.replace(raw14[0], main_rebar_spec="8mm @ 200mm both ways", dist_or_sec_rebar_spec="")
    assert verify_baseline_bounds([both_ways_row], mem14, mix14, calculate_project_boq(mem14, mix14)).passed is True

    raw18, mem18, mix18, _ = _build_case_inputs("case_18")
    curtain_row = dataclasses.replace(raw18[0], main_rebar_spec="12mm @ 150mm (2 curtains)")
    assert verify_baseline_bounds([curtain_row], mem18, mix18, calculate_project_boq(mem18, mix18)).passed is True

    # 4. Raw-mm dia/spacing swap (dia=150, sp=8) is caught and autopatched
    swapped_beam = dataclasses.replace(mem13[0], stirrup_dia_mm=150, stirrup_spacing_m=8)
    _, rep_swap, out_swap = run_verified_calculation_loop(
        raw13,
        [swapped_beam, mem13[1]],
        mix13,
        SignOffState(is_valid=True, signed_by="eng@civilquant.local", snapshot_sha256="s_raw"),
        max_recalc_passes=2,
    )
    assert rep_swap.passed is True
    assert any(p.rule == "mm_in_stirrup_swap" for p in rep_swap.patches_applied)
    assert out_swap.is_valid is False

    # 5. Unmatched raw row + duplicate member id + duplicate raw mark
    extra_row = dataclasses.replace(raw12[0], row_id="R_EXTRA", mark="MISSING_MEM")
    dup_row = dataclasses.replace(raw12[0], row_id="R_DUP")
    rep_dups = verify_baseline_bounds(
        [raw12[0], dup_row, extra_row],
        [mem12[0], mem12[0]],
        mix12,
        calculate_project_boq(mem12, mix12),
    )
    codes = {v.code for v in rep_dups.violations}
    assert "UNMATCHED_RAW_ROW" in codes
    assert "DUPLICATE_RAW_ROW_MARK" in codes
    assert "DUPLICATE_MEMBER_ID" in codes

    # 6. Verifier IEEE-754 bar/stirrup count epsilon (0.6 / 0.1 -> 7 stirrups)
    eps_beam = dataclasses.replace(mem13[0], id="B_EPS", length_m=0.6, stirrup_spacing_m=0.1)
    eps_row = dataclasses.replace(
        raw13[0],
        mark="B_EPS",
        span_or_length="0.6m",
        stirrup_or_tie_spec="2L 8mm @ 100mm",
    )
    rep_eps = verify_baseline_bounds([eps_row], [eps_beam], mix13, calculate_project_boq([eps_beam], mix13))
    assert rep_eps.passed is True

    # 7. Verifier ROUND_HALF_UP (0.02665 -> 0.0267, not Python round()'s 0.0266)
    mid_slab = dataclasses.replace(
        mem14[0],
        id="S_MID_RHU",
        lx_m=0.5,
        ly_m=0.533,
        thickness_m=0.1,
    )
    mid_rep = verify_baseline_bounds([], [mid_slab], mix14, calculate_project_boq([mid_slab], mix14))
    assert mid_rep.baseline_volumes_m3["S_MID_RHU"] == 0.0267
