from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import MemberInput, MixConfig, calculate_project_boq  # noqa: E402
from app.calc_verifier import (  # noqa: E402
    RawStage3Row,
    independent_parse_dim_m,
    verify_baseline_bounds,
)
from app.extractor_vlm import AllAiSlotsFailedError  # noqa: E402
from app.models import ElementType, InternalRowState, SheetRole, StatusFlag  # noqa: E402
from app.rebar_parser import (  # noqa: E402
    ParsedRebarBridgeResult,
    load_stage4_prompt,
    parse_rebar_row,
    parse_verified_rows_to_members,
    row_to_raw_stage3_row,
)


def _make_row(
    row_id: str,
    element_type: ElementType,
    mark: str,
    *,
    width: str = "",
    depth_or_thick: str = "",
    span_or_length: str = "",
    breadth: str = "",
    plan_count: str = "1",
    concrete_grade: str = "M25",
    steel_grade: str = "Fe500",
    main_rebar_spec: str = "",
    dist_or_sec_rebar_spec: str = "",
    stirrup_or_tie_spec: str = "",
    source_unit: str = "mm",
    zone_or_level: str = "",
    status_flag: StatusFlag = StatusFlag.OK,
    manual_review_status: str = "VERIFIED",
    raw_metadata: dict[str, Any] | None = None,
) -> InternalRowState:
    return InternalRowState(
        row_id=row_id,
        source_file="structural_dwg.pdf",
        page_number=1,
        sheet_role=SheetRole.SCHEDULE,
        element_type=element_type,
        mark=mark,
        zone_or_level=zone_or_level,
        width=width,
        depth_or_thick=depth_or_thick,
        span_or_length=span_or_length,
        breadth=breadth,
        plan_count=plan_count,
        concrete_grade=concrete_grade,
        steel_grade=steel_grade,
        main_rebar_spec=main_rebar_spec,
        dist_or_sec_rebar_spec=dist_or_sec_rebar_spec,
        stirrup_or_tie_spec=stirrup_or_tie_spec,
        source_unit=source_unit,
        status_flag=status_flag,
        manual_review_status=manual_review_status,
        raw_metadata=raw_metadata or {},
    )


class _MockTextJsonGateway:
    def __init__(self, response: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self.response = response or {}
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    def call_text_json(
        self,
        prompt: str,
        payload: dict[str, Any],
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "prompt": prompt,
                "payload": payload,
                "schema_name": schema_name,
                "metadata": metadata,
            }
        )
        if self.exc is not None:
            raise self.exc
        return self.response


def test_load_stage4_prompt_and_traversal_guard() -> None:
    prompt_text = load_stage4_prompt()
    assert "Stage 4A" in prompt_text
    assert "JSON" in prompt_text
    assert "ZERO" in prompt_text

    for bad_name in ("", "  ", "../stage2_verifier_audit", "sub/prompt", "sub\\prompt", "bad\x00name"):
        with pytest.raises(ValueError):
            load_stage4_prompt(bad_name)

    with pytest.raises(FileNotFoundError):
        load_stage4_prompt("nonexistent_stage4_prompt")


def test_review_focus_3_bare_numeric_dims_attach_unit_on_raw_row_and_metric_on_member() -> None:
    beam_mm = _make_row(
        "R_BEAM_MM",
        ElementType.BEAM,
        "B1",
        width="230",
        depth_or_thick="450",
        span_or_length="4000",
        breadth="150",
        source_unit="mm",
        main_rebar_spec="2-16mm top + 3-16mm bot",
        stirrup_or_tie_spec="2L 8mm @ 150mm",
    )
    raw = row_to_raw_stage3_row(beam_mm)
    assert isinstance(raw, RawStage3Row)
    assert raw.width == "230mm"
    assert raw.depth_or_thick == "450mm"
    assert raw.span_or_length == "4000mm"
    assert raw.breadth == "150mm"
    assert independent_parse_dim_m(raw.width) == pytest.approx(0.23, abs=1e-6)
    assert independent_parse_dim_m(raw.depth_or_thick) == pytest.approx(0.45, abs=1e-6)
    assert independent_parse_dim_m(raw.span_or_length) == pytest.approx(4.0, abs=1e-6)
    assert independent_parse_dim_m(raw.breadth) == pytest.approx(0.15, abs=1e-6)

    member, raw_out, warnings, ai_mapped = parse_rebar_row(beam_mm)
    assert ai_mapped is False
    assert warnings == []
    assert isinstance(member, MemberInput)
    assert member.width_m == pytest.approx(0.23, abs=1e-6)
    assert member.depth_m == pytest.approx(0.45, abs=1e-6)
    assert member.length_m == pytest.approx(4.0, abs=1e-6)
    assert member.slab_thickness_m == pytest.approx(0.15, abs=1e-6)
    assert raw_out == raw

    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")
    boq = calculate_project_boq([member], mix)
    report = verify_baseline_bounds([raw_out], [member], mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_3_cm_m_ft_in_and_explicit_unicode_preservation() -> None:
    col_cm = _make_row(
        "R_COL_CM",
        ElementType.COLUMN,
        "C_CM",
        width="30",
        depth_or_thick="45",
        span_or_length="320",
        source_unit="cm",
        main_rebar_spec="6-16mm",
        stirrup_or_tie_spec="8mm @ 100/200mm",
    )
    raw_cm = row_to_raw_stage3_row(col_cm)
    assert raw_cm.width == "30cm"
    assert raw_cm.depth_or_thick == "45cm"
    assert raw_cm.span_or_length == "320cm"
    mem_cm, _, _, _ = parse_rebar_row(col_cm)
    assert mem_cm.width_m == pytest.approx(0.30, abs=1e-6)
    assert mem_cm.depth_m == pytest.approx(0.45, abs=1e-6)
    assert mem_cm.height_m == pytest.approx(3.20, abs=1e-6)

    # Bare imperial in ft_in (inches) and explicit Unicode primes preserved verbatim
    col_imp = _make_row(
        "R_COL_IMP",
        ElementType.COLUMN,
        "C1_BASE",
        width="9",
        depth_or_thick="18\u2033",
        span_or_length="10\u2032",
        source_unit="ft_in",
        main_rebar_spec="6-16mm",
        stirrup_or_tie_spec="8mm @ 100/200mm",
    )
    raw_imp = row_to_raw_stage3_row(col_imp)
    assert raw_imp.width == '9"'
    assert raw_imp.depth_or_thick == "18\u2033"
    assert raw_imp.span_or_length == "10\u2032"
    mem_imp, _, _, _ = parse_rebar_row(col_imp)
    assert mem_imp.width_m == pytest.approx(0.2286, abs=1e-6)
    assert mem_imp.depth_m == pytest.approx(0.4572, abs=1e-6)
    assert mem_imp.height_m == pytest.approx(3.048, abs=1e-6)

    # Bare footing sloped depth with mm source_unit -> "250mm/550mm"
    ftg_bare = _make_row(
        "R_FTG_BARE",
        ElementType.FOOTING,
        "F_BARE",
        width="2000",
        depth_or_thick="250/550",
        span_or_length="2000",
        breadth="2000",
        source_unit="mm",
        main_rebar_spec="12mm @ 150mm both ways",
        dist_or_sec_rebar_spec="6-16mm starters",
    )
    raw_ftg = row_to_raw_stage3_row(ftg_bare)
    assert raw_ftg.depth_or_thick == "250mm/550mm"
    mem_ftg, _, _, _ = parse_rebar_row(ftg_bare)
    assert mem_ftg.edge_depth_m == pytest.approx(0.25, abs=1e-6)
    assert mem_ftg.total_depth_m == pytest.approx(0.55, abs=1e-6)


def test_review_focus_4_slab_variants_end_to_end() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Two-way slab with "both ways" & optional top_extra metadata
        _make_row(
            "R_S_2WAY",
            ElementType.SLAB,
            "S_TWO_WAY",
            depth_or_thick="150mm",
            span_or_length="4.0m",
            breadth="3.0m",
            source_unit="m",
            main_rebar_spec="8mm @ 200mm both ways",
            raw_metadata={
                "subtype": "two_way",
                "top_extra_sides": 2,
                "top_extra": "10mm @ 150mm",
            },
        ),
        # One-way slab
        _make_row(
            "R_S_1WAY",
            ElementType.SLAB,
            "S_ONE_WAY",
            zone_or_level="One-Way Gallery",
            depth_or_thick="150mm",
            span_or_length="6.0m",
            breadth="2.5m",
            source_unit="m",
            main_rebar_spec="10mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
        ),
        # Cantilever slab (matches case_04 geometry)
        _make_row(
            "R_S_CANT",
            ElementType.SLAB,
            "S_CANT_1",
            zone_or_level="Cantilever Balcony",
            depth_or_thick="150mm",
            span_or_length="4.0m",
            breadth="1.5m",
            source_unit="m",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
        ),
        # Sunk slab (matches case_03 geometry + M25/Fe500)
        _make_row(
            "R_S_SUNK",
            ElementType.SLAB,
            "S_SUNK_1",
            zone_or_level="Sunk Toilet Slab",
            depth_or_thick="125mm",
            span_or_length="3.0m",
            breadth="2.0m",
            source_unit="m",
            main_rebar_spec="8mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            raw_metadata={
                "drop_depth": "300mm",
                "wall_thick": "150mm",
                "chair_dia_mm": 12,
                "chair_rate_per_m2": 1.0,
            },
        ),
    ]

    parsed = parse_verified_rows_to_members(rows)
    assert isinstance(parsed, ParsedRebarBridgeResult)
    assert len(parsed.members) == 4
    assert parsed.members[0].subtype == "two_way"
    assert parsed.members[0].dist_bar_dia_mm == 8
    assert parsed.members[0].dist_spacing_m == pytest.approx(0.2, abs=1e-6)
    assert parsed.members[0].top_extra_sides == 2
    assert parsed.members[0].top_extra_dia_mm == 10
    assert parsed.members[0].top_extra_spacing_m == pytest.approx(0.15, abs=1e-6)

    assert parsed.members[1].subtype == "one_way"
    assert parsed.members[2].subtype == "cantilever"
    assert parsed.members[3].subtype == "sunk"
    assert parsed.members[3].drop_depth_m == pytest.approx(0.3, abs=1e-6)
    assert parsed.members[3].wall_thick_m == pytest.approx(0.15, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_4_beam_variants_and_slab_thickness_fallback() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Top + Bot + Extra + 4L dual-spacing stirrups + explicit slab thickness
        _make_row(
            "R_B1",
            ElementType.BEAM,
            "B1_FULL",
            width="300mm",
            depth_or_thick="600mm",
            span_or_length="5.0m",
            breadth="150mm",
            plan_count="2",
            main_rebar_spec="2-16mm top + 3-16mm bot",
            dist_or_sec_rebar_spec="2-12mm extra",
            stirrup_or_tie_spec="4L 8mm @ 100/200mm",
        ),
        # "4-16mm thru" + single spacing stirrup + blank breadth falling back to default_slab_thickness_m
        _make_row(
            "R_B2",
            ElementType.BEAM,
            "B2_THRU",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.0m",
            breadth="",
            plan_count="1",
            main_rebar_spec="4-16mm thru",
            stirrup_or_tie_spec="8mm @ 150mm c/c",
        ),
    ]

    parsed = parse_verified_rows_to_members(rows, default_slab_thickness_m=0.15)
    assert len(parsed.members) == 2

    b1, b2 = parsed.members
    assert b1.qty == 2
    assert b1.top_bar_count == 2 and b1.top_bar_dia_mm == 16
    assert b1.bottom_bar_count == 3 and b1.bottom_bar_dia_mm == 16
    assert b1.extra_bar_count == 2 and b1.extra_bar_dia_mm == 12
    assert b1.stirrup_legs == 4 and b1.stirrup_dia_mm == 8
    assert b1.stirrup_spacing_m == pytest.approx(0.10, abs=1e-6)
    assert b1.slab_thickness_m == pytest.approx(0.15, abs=1e-6)

    assert b2.top_bar_count + b2.bottom_bar_count == 4
    assert (b2.bottom_bar_dia_mm or b2.top_bar_dia_mm) == 16
    assert b2.stirrup_legs == 2 and b2.stirrup_dia_mm == 8
    assert b2.stirrup_spacing_m == pytest.approx(0.15, abs=1e-6)
    assert b2.slab_thickness_m == pytest.approx(0.15, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_4_column_primary_secondary_and_tie_spacings() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Primary + Secondary + confined/unconfined ties
        _make_row(
            "R_C1",
            ElementType.COLUMN,
            "C1_DUAL",
            width="300mm",
            depth_or_thick="450mm",
            span_or_length="3.2m",
            plan_count="2",
            main_rebar_spec="4-20mm + 4-16mm",
            stirrup_or_tie_spec="8mm @ 100/200mm",
        ),
        # Single tie spacing on tall column (must populate both conf and unconf spacing!)
        _make_row(
            "R_C2",
            ElementType.COLUMN,
            "C2_SINGLE_TIE",
            width="300mm",
            depth_or_thick="300mm",
            span_or_length="3.0m",
            plan_count="1",
            main_rebar_spec="4-16mm",
            dist_or_sec_rebar_spec="4-12mm",
            stirrup_or_tie_spec="8mm @ 150mm",
        ),
    ]

    parsed = parse_verified_rows_to_members(rows)
    c1, c2 = parsed.members
    assert c1.primary_bar_count == 4 and c1.primary_bar_dia_mm == 20
    assert c1.secondary_bar_count == 4 and c1.secondary_bar_dia_mm == 16
    assert c1.tie_dia_mm == 8
    assert c1.tie_conf_spacing_m == pytest.approx(0.10, abs=1e-6)
    assert c1.tie_unconf_spacing_m == pytest.approx(0.20, abs=1e-6)

    assert c2.primary_bar_count == 4 and c2.primary_bar_dia_mm == 16
    assert c2.secondary_bar_count == 4 and c2.secondary_bar_dia_mm == 12
    assert c2.tie_dia_mm == 8
    assert c2.tie_conf_spacing_m == pytest.approx(0.15, abs=1e-6)
    assert c2.tie_unconf_spacing_m == pytest.approx(0.15, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    assert boq.warnings == []
    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_4_footing_sloped_and_uniform_end_to_end() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Matches case_16 sloped footing
        _make_row(
            "R_F1",
            ElementType.FOOTING,
            "F1_SLOPED",
            width="2.0m",
            depth_or_thick="0.25m/0.55m",
            span_or_length="2.0m",
            breadth="2.0m",
            source_unit="m",
            main_rebar_spec="12mm @ 150mm both ways",
            dist_or_sec_rebar_spec="6-16mm starters",
            raw_metadata={"col_width_m": 0.3, "col_depth_m": 0.45},
        ),
        # Uniform footing with distinct X/Y mesh specs
        _make_row(
            "R_F2",
            ElementType.FOOTING,
            "F2_UNIFORM",
            width="1800mm",
            depth_or_thick="450mm",
            span_or_length="1800mm",
            breadth="1500mm",
            source_unit="mm",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="10mm @ 150mm",
        ),
    ]

    parsed = parse_verified_rows_to_members(rows)
    f1, f2 = parsed.members
    assert f1.edge_depth_m == pytest.approx(0.25, abs=1e-6)
    assert f1.total_depth_m == pytest.approx(0.55, abs=1e-6)
    assert f1.col_width_m == pytest.approx(0.3, abs=1e-6)
    assert f1.col_depth_m == pytest.approx(0.45, abs=1e-6)
    assert f1.bar_x_dia_mm == 12 and f1.bar_x_spacing_m == pytest.approx(0.15, abs=1e-6)
    assert f1.bar_y_dia_mm == 12 and f1.bar_y_spacing_m == pytest.approx(0.15, abs=1e-6)
    assert f1.starter_count == 6 and f1.starter_dia_mm == 16

    assert f2.edge_depth_m == pytest.approx(0.45, abs=1e-6)
    assert f2.total_depth_m == pytest.approx(0.45, abs=1e-6)
    assert f2.bar_x_dia_mm == 12 and f2.bar_x_spacing_m == pytest.approx(0.15, abs=1e-6)
    assert f2.bar_y_dia_mm == 10 and f2.bar_y_spacing_m == pytest.approx(0.15, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    assert boq.members[0].net_wet_m3 == pytest.approx(1.487, abs=1e-4)
    assert boq.members[0].steel_kg == pytest.approx(68.19, abs=0.05)

    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_4_staircase_metadata_and_breadth_notes_end_to_end() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Case 17 style with raw_metadata
        _make_row(
            "R_ST1",
            ElementType.STAIRCASE,
            "ST1_META",
            width="1.2m",
            depth_or_thick="0.15m",
            span_or_length="3.0m",
            breadth="1.65m",
            source_unit="m",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            stirrup_or_tie_spec="10mm @ 150mm",
            raw_metadata={
                "tread_m": 0.27,
                "riser_m": 0.15,
                "num_steps": 11,
                "landing_length_m": 1.2,
                "num_landings": 1,
            },
        ),
        # Breadth text notes style
        _make_row(
            "R_ST2",
            ElementType.STAIRCASE,
            "ST2_NOTES",
            width="1200",
            depth_or_thick="150",
            span_or_length="3000",
            breadth="rise 1.65m; 11 steps, tread 270mm, riser 150mm, 1 landing 1.2m",
            source_unit="mm",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            stirrup_or_tie_spec="10mm @ 150mm",
        ),
    ]

    parsed = parse_verified_rows_to_members(rows)
    for st in parsed.members:
        assert st.width_m == pytest.approx(1.2, abs=1e-6)
        assert st.waist_thickness_m == pytest.approx(0.15, abs=1e-6)
        assert st.run_m == pytest.approx(3.0, abs=1e-6)
        assert st.rise_m == pytest.approx(1.65, abs=1e-6)
        assert st.tread_m == pytest.approx(0.27, abs=1e-6)
        assert st.riser_m == pytest.approx(0.15, abs=1e-6)
        assert st.num_steps == 11
        assert st.landing_length_m == pytest.approx(1.2, abs=1e-6)
        assert st.num_landings == 1
        assert st.landing_bar_dia_mm == 10
        assert st.landing_spacing_m == pytest.approx(0.15, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    assert boq.members[0].net_wet_m3 == pytest.approx(1.0996, abs=1e-4)
    assert boq.members[0].steel_kg == pytest.approx(56.89, abs=0.05)
    assert boq.members[1].net_wet_m3 == pytest.approx(1.0996, abs=1e-4)
    assert boq.members[1].steel_kg == pytest.approx(56.89, abs=0.05)

    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_review_focus_4_shear_wall_curtains_and_boundary_zone_end_to_end() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")

    rows = [
        # Case 18 style with raw_metadata boundary element
        _make_row(
            "R_SW1",
            ElementType.SHEAR_WALL,
            "SW1_CORE",
            width="0.25m",
            depth_or_thick="3.0m",
            span_or_length="3.5m",
            source_unit="m",
            main_rebar_spec="2-curtain 12mm @ 150mm",
            dist_or_sec_rebar_spec="2-curtain 10mm @ 175mm",
            stirrup_or_tie_spec="8mm @ 100mm BE ties",
            raw_metadata={
                "boundary_zone_length_m": 0.5,
                "boundary_bar_count": 4,
                "boundary_bar_dia_mm": 16,
            },
        ),
        # Boundary zone + bars parsed directly from text
        _make_row(
            "R_SW2",
            ElementType.SHEAR_WALL,
            "SW2_TEXT_BE",
            width="250",
            depth_or_thick="3000",
            span_or_length="3500",
            source_unit="mm",
            main_rebar_spec="2-curtain 12mm @ 150mm",
            dist_or_sec_rebar_spec="2-curtain 10mm @ 175mm",
            stirrup_or_tie_spec="4-16mm, 8mm @ 100mm BE ties, BE 500mm",
        ),
    ]

    parsed = parse_verified_rows_to_members(rows)
    for sw in parsed.members:
        assert sw.thickness_m == pytest.approx(0.25, abs=1e-6)
        assert sw.height_m == pytest.approx(3.0, abs=1e-6)
        assert sw.length_m == pytest.approx(3.5, abs=1e-6)
        assert sw.vert_bar_dia_mm == 12
        assert sw.vert_spacing_m == pytest.approx(0.15, abs=1e-6)
        assert sw.horiz_bar_dia_mm == 10
        assert sw.horiz_spacing_m == pytest.approx(0.175, abs=1e-6)
        assert sw.boundary_zone_length_m == pytest.approx(0.5, abs=1e-6)
        assert sw.boundary_bar_count == 4
        assert sw.boundary_bar_dia_mm == 16
        assert sw.boundary_tie_dia_mm == 8
        assert sw.boundary_tie_spacing_m == pytest.approx(0.10, abs=1e-6)

    boq = calculate_project_boq(parsed.members, mix)
    assert boq.members[0].net_wet_m3 == pytest.approx(2.625, abs=1e-4)
    assert boq.members[0].steel_kg == pytest.approx(320.96, abs=0.05)

    report = verify_baseline_bounds(parsed.raw_rows, parsed.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.violations == []


def test_excluded_rows_skipped_and_full_6_type_project_verified() -> None:
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")
    rows = [
        _make_row(
            "R_EXCL",
            ElementType.BEAM,
            "B_OLD",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.0m",
            main_rebar_spec="2-16mm top + 3-16mm bot",
            stirrup_or_tie_spec="2L 8mm @ 150mm",
            manual_review_status="EXCLUDED",
        ),
        _make_row(
            "R_S",
            ElementType.SLAB,
            "S1",
            depth_or_thick="150mm",
            span_or_length="4.0m",
            breadth="3.0m",
            main_rebar_spec="8mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
        ),
        _make_row(
            "R_B",
            ElementType.BEAM,
            "B1",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.0m",
            breadth="150mm",
            main_rebar_spec="2-16mm top + 3-16mm bot",
            stirrup_or_tie_spec="2L 8mm @ 150mm",
        ),
        _make_row(
            "R_C",
            ElementType.COLUMN,
            "C1",
            width="300mm",
            depth_or_thick="450mm",
            span_or_length="3.2m",
            main_rebar_spec="6-16mm",
            stirrup_or_tie_spec="8mm @ 100/200mm",
        ),
        _make_row(
            "R_F",
            ElementType.FOOTING,
            "F1",
            width="2.0m",
            depth_or_thick="0.25m/0.55m",
            span_or_length="2.0m",
            breadth="2.0m",
            main_rebar_spec="12mm @ 150mm both ways",
            dist_or_sec_rebar_spec="6-16mm starters",
            raw_metadata={"col_width_m": 0.3, "col_depth_m": 0.45},
        ),
        _make_row(
            "R_ST",
            ElementType.STAIRCASE,
            "ST1",
            width="1.2m",
            depth_or_thick="0.15m",
            span_or_length="3.0m",
            breadth="1.65m",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            stirrup_or_tie_spec="10mm @ 150mm",
            raw_metadata={"tread_m": 0.27, "riser_m": 0.15, "num_steps": 11, "landing_length_m": 1.2, "num_landings": 1},
        ),
        _make_row(
            "R_SW",
            ElementType.SHEAR_WALL,
            "SW1",
            width="0.25m",
            depth_or_thick="3.0m",
            span_or_length="3.5m",
            main_rebar_spec="2-curtain 12mm @ 150mm",
            dist_or_sec_rebar_spec="2-curtain 10mm @ 175mm",
            stirrup_or_tie_spec="8mm @ 100mm BE ties",
            raw_metadata={"boundary_zone_length_m": 0.5, "boundary_bar_count": 4, "boundary_bar_dia_mm": 16},
        ),
    ]

    result = parse_verified_rows_to_members(rows)
    assert result.skipped_row_ids == ["R_EXCL"]
    assert [m.id for m in result.members] == ["S1", "B1", "C1", "F1", "ST1", "SW1"]
    assert len(result.raw_rows) == 6

    boq = calculate_project_boq(result.members, mix)
    report = verify_baseline_bounds(result.raw_rows, result.members, mix, boq)
    assert report.passed is True
    assert report.stage5_unlocked is True
    assert report.conservation_passed is True
    assert report.violations == []


def test_unparseable_rebar_invokes_ai_gateway_and_degrades_gracefully_without_or_on_failure() -> None:
    unusual_row = _make_row(
        "R_WEIRD",
        ElementType.BEAM,
        "B_WEIRD",
        width="230mm",
        depth_or_thick="450mm",
        span_or_length="4.0m",
        breadth="150mm",
        main_rebar_spec="TWO BARS 15 DIA TOP AND THREE BARS 16 DIA BOTTOM",
        stirrup_or_tie_spec="TWO LEGGED 7 DIA LINKS AT 150 CTRS",
    )

    # 1. With ai_gateway provided -> invokes call_text_json, snaps diameters (15->16, 7->8)
    gateway = _MockTextJsonGateway(
        response={
            "top": {"bar_count": 2, "dia_mm": 15},
            "bottom": {"bar_count": 3, "dia_mm": 16},
            "stirrup_or_tie": {"legs": 2, "dia_mm": 7, "spacing_m": 0.15},
        }
    )
    res_ai = parse_verified_rows_to_members([unusual_row], ai_gateway=gateway)
    assert len(gateway.calls) == 1
    assert gateway.calls[0]["schema_name"] == "stage4_rebar_mapper"
    assert res_ai.ai_mapped_row_ids == ["R_WEIRD"]
    mem = res_ai.members[0]
    assert mem.top_bar_count == 2 and mem.top_bar_dia_mm == 16
    assert mem.bottom_bar_count == 3 and mem.bottom_bar_dia_mm == 16
    assert mem.stirrup_legs == 2 and mem.stirrup_dia_mm == 8
    assert mem.stirrup_spacing_m == pytest.approx(0.15, abs=1e-6)

    # 2. Without ai_gateway -> degrades gracefully with warnings, ai_mapped=False
    mem_no_ai, _, warns_no_ai, ai_flag_no_ai = parse_rebar_row(unusual_row, ai_gateway=None)
    assert ai_flag_no_ai is False
    assert len(warns_no_ai) >= 1
    assert mem_no_ai.width_m == pytest.approx(0.23, abs=1e-6)

    # 3. When ai_gateway raises AllAiSlotsFailedError -> degrades gracefully with warning
    failing_gateway = _MockTextJsonGateway(exc=AllAiSlotsFailedError("all slots exhausted"))
    res_fail = parse_verified_rows_to_members([unusual_row], ai_gateway=failing_gateway)
    assert len(failing_gateway.calls) == 1
    assert res_fail.ai_mapped_row_ids == []
    assert any("AllAiSlotsFailedError" in w or "R_WEIRD" in w for w in res_fail.warnings)
    assert len(res_fail.members) == 1


def test_variant_notations_snapping_packed_dims_and_shear_wall_breadth_height() -> None:
    # Packed W x D x L bare dims in mm + T/Y/Ø variants + diameter snapping (15->16, 7->8)
    packed_beam = _make_row(
        "R_PACKED",
        ElementType.BEAM,
        "B_PACKED",
        width="230 x 450 x 4000",
        source_unit="mm",
        main_rebar_spec="top: 2-T15, bot: 3-Y16",
        stirrup_or_tie_spec="2L 7Ø @ 100mm/200mm",
    )
    mem, raw, warns, ai_used = parse_rebar_row(packed_beam)
    assert ai_used is False
    assert raw.width == "230mm x 450mm x 4000mm"
    assert mem.width_m == pytest.approx(0.23, abs=1e-6)
    assert mem.depth_m == pytest.approx(0.45, abs=1e-6)
    assert mem.length_m == pytest.approx(4.0, abs=1e-6)
    assert mem.top_bar_count == 2 and mem.top_bar_dia_mm == 16
    assert mem.bottom_bar_count == 3 and mem.bottom_bar_dia_mm == 16
    assert mem.stirrup_legs == 2 and mem.stirrup_dia_mm == 8
    assert mem.stirrup_spacing_m == pytest.approx(0.10, abs=1e-6)
    assert "SNAPPED_DIA_15_TO_16" in warns
    assert "SNAPPED_DIA_7_TO_8" in warns

    # Stage 1 Shear Wall schedule convention: width=250mm, depth_or_thick=250mm, span=3.6m, breadth=3.2m
    sw_sched = _make_row(
        "R_SW_SCHED",
        ElementType.SHEAR_WALL,
        "SW_SCHED",
        width="250mm",
        depth_or_thick="250mm",
        span_or_length="3.6m",
        breadth="3.2m",
        main_rebar_spec="2-curtain 12mm @ 150mm",
        dist_or_sec_rebar_spec="2-curtain 10mm @ 150mm",
        stirrup_or_tie_spec="8mm @ 100mm BE ties",
    )
    sw_mem, sw_raw, _, _ = parse_rebar_row(sw_sched)
    assert sw_raw.depth_or_thick == "3.2m"
    assert sw_raw.breadth == ""
    assert sw_mem.thickness_m == pytest.approx(0.25, abs=1e-6)
    assert sw_mem.height_m == pytest.approx(3.2, abs=1e-6)
    assert sw_mem.length_m == pytest.approx(3.6, abs=1e-6)
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")
    boq = calculate_project_boq([sw_mem], mix)
    rep = verify_baseline_bounds([sw_raw], [sw_mem], mix, boq)
    assert rep.passed is True
    assert rep.violations == []


def test_parse_rebar_row_prompt_and_gateway_errors_degrade_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.rebar_parser as rp

    unusual_row = _make_row(
        "R_ERR",
        ElementType.BEAM,
        "B_ERR",
        width="230mm",
        depth_or_thick="450mm",
        span_or_length="4.0m",
        main_rebar_spec="CUSTOM BAR NOTATION",
        stirrup_or_tie_spec="2L 8mm @ 150mm",
    )

    # 1. Prompt load failure inside try block degrades cleanly
    def _boom_prompt(_name: str = "stage4_rebar_mapper") -> str:
        raise FileNotFoundError("missing prompt")

    monkeypatch.setattr(rp, "load_stage4_prompt", _boom_prompt)
    gateway = _MockTextJsonGateway(response={"top": {"bar_count": 2, "dia_mm": 16}})
    mem, _, warns, ai_used = parse_rebar_row(unusual_row, ai_gateway=gateway)
    assert ai_used is False
    assert mem.width_m == pytest.approx(0.23, abs=1e-6)
    assert any("FileNotFoundError" in w for w in warns)

    # 2. Arbitrary gateway exception (TimeoutError) degrades cleanly
    monkeypatch.undo()
    timeout_gw = _MockTextJsonGateway(exc=TimeoutError("gateway timed out"))
    mem2, _, warns2, ai_used2 = parse_rebar_row(unusual_row, ai_gateway=timeout_gw)
    assert ai_used2 is False
    assert mem2.width_m == pytest.approx(0.23, abs=1e-6)
    assert any("TimeoutError" in w for w in warns2)


def test_rebar_parser_minor_fixes_metric_sw_equality_mixed_units_and_dup_beam_role() -> None:
    # 1. Shear wall metric equality when width="250mm" and depth_or_thick="0.25m"
    sw_row = _make_row(
        "R_SW_METRIC",
        ElementType.SHEAR_WALL,
        "SW_M",
        width="250mm",
        depth_or_thick="0.25m",
        span_or_length="3.6m",
        breadth="3.2m",
        main_rebar_spec="2-curtain 12mm @ 150mm",
        dist_or_sec_rebar_spec="2-curtain 10mm @ 150mm",
    )
    sw_raw = row_to_raw_stage3_row(sw_row)
    assert sw_raw.depth_or_thick == "3.2m"
    assert sw_raw.breadth == ""

    # 2. Mixed explicit/bare packed dims use source_unit consistently across raw & member
    mixed_beam = _make_row(
        "R_MIXED_CM",
        ElementType.BEAM,
        "B_MIX",
        width="25 x 450mm x 4.0m",
        source_unit="cm",
        main_rebar_spec="2-16mm top + 3-16mm bot",
        stirrup_or_tie_spec="2L 8mm @ 150mm",
    )
    mem_mix, raw_mix, _, _ = parse_rebar_row(mixed_beam)
    assert raw_mix.width == "25cm x 450mm x 4.0m"
    assert mem_mix.width_m == pytest.approx(0.25, abs=1e-6)
    assert mem_mix.depth_m == pytest.approx(0.45, abs=1e-6)
    assert mem_mix.length_m == pytest.approx(4.0, abs=1e-6)

    # 3. Duplicate same-role bar group emits warning instead of silent drop
    dup_beam = _make_row(
        "R_DUP_ROLE",
        ElementType.BEAM,
        "B_DUP",
        width="230mm",
        depth_or_thick="450mm",
        span_or_length="4.0m",
        main_rebar_spec="2-16mm top + 1-12mm top + 3-16mm bot",
        stirrup_or_tie_spec="2L 8mm @ 150mm",
    )
    mem_dup, _, warns_dup, _ = parse_rebar_row(dup_beam)
    assert mem_dup.top_bar_count == 2 and mem_dup.top_bar_dia_mm == 16
    assert any("IGNORED_DUPLICATE_ROLE_REBAR" in w and "top" in w for w in warns_dup)


