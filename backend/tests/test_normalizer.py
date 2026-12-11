from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import ElementType, SheetRole, StatusFlag, InternalRowState  # noqa: E402
from app.normalizer import (  # noqa: E402
    detect_document_unit,
    expand_grouped_marks,
    link_cross_document_rows,
    normalize_stage2a,
    resolve_conditional_and_dual_units,
    split_bay_sizes,
)


def _make_row(**overrides: object) -> InternalRowState:
    base: dict[str, object] = {
        "row_id": "r1",
        "source_file": "schedules.pdf",
        "page_number": 1,
        "sheet_role": SheetRole.SCHEDULE,
        "element_type": ElementType.BEAM,
        "mark": "B1",
    }
    base.update(overrides)
    return InternalRowState(**base)


class TestDetectDocumentUnit:
    def test_per_file_and_packet_voting(self) -> None:
        rows = [
            _make_row(row_id="p1", source_file="plan.pdf", sheet_role=SheetRole.FRAMING_PLAN, span_or_length="12'-0\"", breadth="10'-6\"", source_unit="ft_in"),
            _make_row(row_id="p2", source_file="plan.pdf", sheet_role=SheetRole.FRAMING_PLAN, span_or_length="14'-0\"", breadth="11'-0\"", source_unit="ft_in"),
            _make_row(row_id="s1", source_file="schedules.pdf", width="230mm", depth_or_thick="450mm", source_unit="mm"),
            _make_row(row_id="s2", source_file="schedules.pdf", width="300mm", depth_or_thick="600mm", source_unit="mm"),
            _make_row(row_id="s3", source_file="schedules.pdf", width="250mm", depth_or_thick="500mm", source_unit="mm"),
        ]
        votes = detect_document_unit(rows)
        assert votes["plan.pdf"] == "ft_in"
        assert votes["schedules.pdf"] == "mm"
        assert votes["__packet__"] == "mm"

    def test_fallback_to_sheet_defaults_for_bare_dims_and_empty_rows(self) -> None:
        bare_rows = [
            _make_row(row_id="b1", source_file="imperial.pdf", page_number=1, width="9", depth_or_thick="18"),
        ]
        defaults = {("imperial.pdf", 1): {"default_unit": "ft_in"}}
        votes = detect_document_unit(bare_rows, sheet_defaults=defaults)
        assert votes["imperial.pdf"] == "ft_in"
        assert votes["__packet__"] == "ft_in"

        empty_votes = detect_document_unit([], sheet_defaults={("a.pdf", 1): {"default_unit": "cm"}})
        assert empty_votes["a.pdf"] == "cm"
        assert empty_votes["__packet__"] == "cm"

        bare_empty = detect_document_unit([])
        assert bare_empty["__packet__"] == "mm"

    def test_dual_unit_cell_votes_primary_unit(self) -> None:
        rows = [
            _make_row(row_id="d1", source_file="dual.pdf", width='230x450 (9"x18")'),
        ]
        votes = detect_document_unit(rows)
        assert votes["dual.pdf"] == "mm"
        assert votes["__packet__"] == "mm"


class TestExpandGroupedMarks:
    def test_comma_and_range_expansion_with_deterministic_ids(self) -> None:
        rows = [
            _make_row(row_id="r_comma", mark="B1, B2, B3", plan_count="2"),
            _make_row(row_id="r_hyphen", element_type=ElementType.COLUMN, mark="C1-C4", plan_count="1"),
            _make_row(row_id="r_to", element_type=ElementType.FOOTING, mark="F1 to F3", plan_count="1"),
            _make_row(row_id="r_mixed", mark="B1-B3, B5", plan_count="3"),
        ]
        expanded = expand_grouped_marks(rows)
        by_orig: dict[str, list[InternalRowState]] = {}
        for r in expanded:
            orig = r.raw_metadata.get("expanded_from", "")
            by_orig.setdefault(orig, []).append(r)

        assert [r.mark for r in by_orig["B1, B2, B3"]] == ["B1", "B2", "B3"]
        assert [r.row_id for r in by_orig["B1, B2, B3"]] == ["r_comma__exp_1", "r_comma__exp_2", "r_comma__exp_3"]
        assert all(r.plan_count == "2" for r in by_orig["B1, B2, B3"])

        assert [r.mark for r in by_orig["C1-C4"]] == ["C1", "C2", "C3", "C4"]
        assert [r.row_id for r in by_orig["C1-C4"]] == ["r_hyphen__exp_1", "r_hyphen__exp_2", "r_hyphen__exp_3", "r_hyphen__exp_4"]

        assert [r.mark for r in by_orig["F1 to F3"]] == ["F1", "F2", "F3"]
        assert [r.mark for r in by_orig["B1-B3, B5"]] == ["B1", "B2", "B3", "B5"]
        assert all(r.plan_count == "3" for r in by_orig["B1-B3, B5"])
        assert len({r.row_id for r in expanded}) == len(expanded)

    def test_dimensions_and_single_typical_marks_never_expanded(self) -> None:
        rows = [
            _make_row(row_id="r_dim1", mark="150-200mm", plan_count="1"),
            _make_row(row_id="r_dim2", mark="1'-6\"", plan_count="1"),
            _make_row(row_id="r_single", mark="B-1", plan_count="2"),
            _make_row(row_id="r_typ", mark="B1 (typ.)", plan_count="6", status_flag=StatusFlag.TYPICAL_TAG_MULTIPLIER),
        ]
        out = expand_grouped_marks(rows)
        assert len(out) == 4
        assert [(r.row_id, r.mark, r.plan_count) for r in out] == [
            ("r_dim1", "150-200mm", "1"),
            ("r_dim2", "1'-6\"", "1"),
            ("r_single", "B-1", "2"),
            ("r_typ", "B1 (typ.)", "6"),
        ]
        assert all("expanded_from" not in r.raw_metadata for r in out)


class TestSplitBaySizes:
    def test_splits_bay_prefix_and_imperial_pair_in_span_or_length(self) -> None:
        rows = [
            _make_row(
                row_id="s1",
                element_type=ElementType.SLAB,
                mark="S1",
                span_or_length="Bay: 4.5m x 3.2m",
                breadth="",
                source_unit="m",
            ),
            _make_row(
                row_id="s2",
                element_type=ElementType.SLAB,
                mark="S2",
                span_or_length="12'-0\" x 10'-6\"",
                breadth="",
                source_unit="ft_in",
            ),
            _make_row(
                row_id="s3",
                element_type=ElementType.SLAB,
                mark="S3",
                span_or_length="4.5 x 3.2 m",
                breadth="",
                source_unit="m",
            ),
        ]
        out = split_bay_sizes(rows)
        assert out[0].span_or_length == "4.5m"
        assert out[0].breadth == "3.2m"
        assert out[1].span_or_length == "12'-0\""
        assert out[1].breadth == "10'-6\""
        assert out[2].span_or_length == "4.5 m"
        assert out[2].breadth == "3.2 m"

    def test_splits_packed_width_for_beam_and_column(self) -> None:
        rows = [
            _make_row(row_id="b1", element_type=ElementType.BEAM, width="230 x 450 mm", depth_or_thick=""),
            _make_row(row_id="c1", element_type=ElementType.COLUMN, width='9" x 18"', depth_or_thick="", source_unit="ft_in"),
            _make_row(row_id="b_keep", element_type=ElementType.BEAM, width="230x450mm", depth_or_thick="500mm"),
        ]
        out = split_bay_sizes(rows)
        assert out[0].width == "230 mm"
        assert out[0].depth_or_thick == "450 mm"
        assert out[1].width == '9"'
        assert out[1].depth_or_thick == '18"'
        assert out[2].width == "230x450mm"
        assert out[2].depth_or_thick == "500mm"

    def test_splits_per_part_dual_unit_bay_and_trailing_feet_primes(self) -> None:
        rows = [
            _make_row(
                row_id="dual_bay",
                element_type=ElementType.SLAB,
                mark="S_DUAL",
                span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
                breadth="",
                source_unit="m",
            ),
            _make_row(
                row_id="ft_trailing",
                element_type=ElementType.SLAB,
                mark="S_FT",
                span_or_length="12 x 10'",
                breadth="",
                source_unit="ft_in",
            ),
            _make_row(
                row_id="unicode_primes",
                element_type=ElementType.SLAB,
                mark="S_PRIME",
                span_or_length="12 x 10\u2032",
                breadth="",
                source_unit="ft_in",
            ),
            _make_row(
                row_id="unicode_inches",
                element_type=ElementType.BEAM,
                mark="B_PRIME",
                width="9 x 18\u2033",
                depth_or_thick="",
                source_unit="ft_in",
            ),
        ]
        out = split_bay_sizes(rows)

        assert out[0].span_or_length == "4.5m (14'-9\")"
        assert out[0].breadth == "3.2m (10'-6\")"

        assert out[1].span_or_length == "12'"
        assert out[1].breadth == "10'"

        assert out[2].span_or_length == "12'"
        assert out[2].breadth == "10'"

        assert out[3].width == '9"'
        assert out[3].depth_or_thick == '18"'


class TestResolveConditionalAndDualUnits:
    def test_dual_unit_matching_and_conflict_flagging(self) -> None:
        rows = [
            _make_row(
                row_id="ok_dual",
                width='230x450 (9"x18")',
                depth_or_thick="",
                source_unit="ft_in",  # should keep primary native unit (mm)
            ),
            _make_row(
                row_id="bad_dual",
                width='230x450 (9"x24")',
                depth_or_thick="",
            ),
            _make_row(
                row_id="imp_primary",
                width='9" (230mm)',
                depth_or_thick='18" (450mm)',
            ),
        ]
        resolved, warnings = resolve_conditional_and_dual_units(rows)

        assert resolved[0].source_unit == "mm"
        assert not resolved[0].raw_metadata.get("dual_unit_conflict")
        assert resolved[0].raw_metadata["normalized_m"]["width"] == pytest.approx([0.23, 0.45], rel=1e-6)

        assert resolved[1].source_unit == "mm"
        assert resolved[1].raw_metadata.get("dual_unit_conflict") is True
        assert len(warnings) >= 1

    def test_per_part_dual_unit_bay_split_and_direct_resolve(self) -> None:
        bay_row = _make_row(
            row_id="bay_split",
            element_type=ElementType.SLAB,
            mark="S_BAY",
            depth_or_thick="150mm",
            span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
            breadth="",
            source_unit="m",
        )
        split_out = split_bay_sizes([bay_row])
        resolved_split, warnings_split = resolve_conditional_and_dual_units(split_out)
        assert resolved_split[0].span_or_length == "4.5m"
        assert resolved_split[0].breadth == "3.2m"
        assert resolved_split[0].source_unit == "m"
        assert not resolved_split[0].raw_metadata.get("dual_unit_conflict")
        assert resolved_split[0].raw_metadata["normalized_m"]["span_or_length"] == pytest.approx(4.5, rel=1e-6)
        assert resolved_split[0].raw_metadata["normalized_m"]["breadth"] == pytest.approx(3.2, rel=1e-6)
        assert warnings_split == []

        # Direct call without prior split_bay_sizes (e.g. when breadth is already populated)
        direct_row = _make_row(
            row_id="bay_direct",
            element_type=ElementType.SLAB,
            mark="S_DIRECT",
            depth_or_thick="150mm",
            span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
            breadth="3.2m",
            source_unit="m",
        )
        resolved_direct, warnings_direct = resolve_conditional_and_dual_units([direct_row])
        assert resolved_direct[0].span_or_length == "4.5m x 3.2m"
        assert resolved_direct[0].source_unit == "m"
        assert not resolved_direct[0].raw_metadata.get("dual_unit_conflict")
        assert resolved_direct[0].raw_metadata["normalized_m"]["span_or_length"] == pytest.approx([4.5, 3.2], rel=1e-6)
        assert warnings_direct == []

        assert resolved[2].source_unit == "ft_in"
        assert resolved[2].width == '9"'
        assert resolved[2].depth_or_thick == '18"'
        assert not resolved[2].raw_metadata.get("dual_unit_conflict")
        assert resolved[2].raw_metadata["normalized_m"]["width"] == pytest.approx(0.2286, rel=1e-6)

    def test_conditional_slab_thickness_and_grade_inheritance(self) -> None:
        rows = [
            _make_row(
                row_id="slab_l1",
                source_file="slab_sched.pdf",
                element_type=ElementType.SLAB,
                mark="S1",
                zone_or_level="L1",
                depth_or_thick="150mm",
                source_unit="mm",
            ),
            _make_row(
                row_id="slab_roof",
                source_file="slab_sched.pdf",
                element_type=ElementType.SLAB,
                mark="S2",
                zone_or_level="Roof",
                depth_or_thick="125mm",
                source_unit="mm",
            ),
            _make_row(
                row_id="beam_l1",
                source_file="beam_sched.pdf",
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="L1",
                width="230mm",
                depth_or_thick="450mm",
                breadth="AS PER SLAB",
                concrete_grade="",
                steel_grade="",
            ),
            _make_row(
                row_id="beam_blank",
                source_file="notes_only.pdf",
                element_type=ElementType.BEAM,
                mark="B2",
                zone_or_level="Mezzanine",
                width="230mm",
                depth_or_thick="450mm",
                breadth="",
            ),
        ]
        defaults = {
            ("beam_sched.pdf", 1): {"concrete_grade": "M25", "steel_grade": "Fe500"},
            ("notes_only.pdf", 1): {"slab_thickness": "175 mm", "concrete_grade": "M30"},
        }
        resolved, _ = resolve_conditional_and_dual_units(rows, sheet_defaults=defaults)

        beam_l1 = next(r for r in resolved if r.row_id == "beam_l1")
        assert beam_l1.breadth == "150mm"
        assert beam_l1.concrete_grade == "M25"
        assert beam_l1.steel_grade == "Fe500"
        assert beam_l1.raw_metadata["normalized_m"]["breadth"] == pytest.approx(0.15, rel=1e-6)

        beam_blank = next(r for r in resolved if r.row_id == "beam_blank")
        assert beam_blank.breadth == "175 mm"
        assert beam_blank.concrete_grade == "M30"
        assert beam_blank.raw_metadata["normalized_m"]["breadth"] == pytest.approx(0.175, rel=1e-6)

        # Standalone check for cross-file sheet_defaults["slab_thickness"] when no slab rows exist
        cross_defaults = {
            ("plan.pdf", 1): {"slab_thickness": "175 mm", "concrete_grade": "M30"},
        }
        beam_only = [
            _make_row(
                row_id="b_def",
                source_file="schedules.pdf",
                element_type=ElementType.BEAM,
                mark="B9",
                width="230mm",
                depth_or_thick="450mm",
                breadth="",
            )
        ]
        resolved_def, _ = resolve_conditional_and_dual_units(beam_only, sheet_defaults=cross_defaults)
        assert resolved_def[0].breadth == "175 mm"
        assert resolved_def[0].concrete_grade == "M30"
        assert resolved_def[0].raw_metadata["normalized_m"]["breadth"] == pytest.approx(0.175, rel=1e-6)

    def test_split_then_resolve_packed_dual_unit_cell(self) -> None:
        rows = [
            _make_row(
                row_id="dual_split",
                element_type=ElementType.BEAM,
                width='230x450 (9"x18")',
                depth_or_thick="",
            ),
            _make_row(
                row_id="dual_split_bad",
                element_type=ElementType.BEAM,
                width='230x450 (9"x24")',
                depth_or_thick="",
            ),
        ]
        split_rows = split_bay_sizes(rows)
        assert split_rows[0].width == '230 (9")'
        assert split_rows[0].depth_or_thick == '450 (18")'

        resolved, warnings = resolve_conditional_and_dual_units(split_rows)
        assert resolved[0].width == "230 mm"
        assert resolved[0].depth_or_thick == "450 mm"
        assert resolved[0].source_unit == "mm"
        assert not resolved[0].raw_metadata.get("dual_unit_conflict")
        assert resolved[0].raw_metadata["normalized_m"]["width"] == pytest.approx(0.23, rel=1e-6)
        assert resolved[0].raw_metadata["normalized_m"]["depth_or_thick"] == pytest.approx(0.45, rel=1e-6)

        assert resolved[1].raw_metadata.get("dual_unit_conflict") is True
        assert len(warnings) >= 1

    def test_per_part_dual_unit_bay_split_and_direct_resolve(self) -> None:
        bay_row = _make_row(
            row_id="bay_split",
            element_type=ElementType.SLAB,
            mark="S_BAY",
            depth_or_thick="150mm",
            span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
            breadth="",
            source_unit="m",
        )
        split_out = split_bay_sizes([bay_row])
        resolved_split, warnings_split = resolve_conditional_and_dual_units(split_out)
        assert resolved_split[0].span_or_length == "4.5m"
        assert resolved_split[0].breadth == "3.2m"
        assert resolved_split[0].source_unit == "m"
        assert not resolved_split[0].raw_metadata.get("dual_unit_conflict")
        assert resolved_split[0].raw_metadata["normalized_m"]["span_or_length"] == pytest.approx(4.5, rel=1e-6)
        assert resolved_split[0].raw_metadata["normalized_m"]["breadth"] == pytest.approx(3.2, rel=1e-6)
        assert warnings_split == []

        # Direct call without prior split_bay_sizes (e.g. when breadth is already populated)
        direct_row = _make_row(
            row_id="bay_direct",
            element_type=ElementType.SLAB,
            mark="S_DIRECT",
            depth_or_thick="150mm",
            span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
            breadth="3.2m",
            source_unit="m",
        )
        resolved_direct, warnings_direct = resolve_conditional_and_dual_units([direct_row])
        assert resolved_direct[0].span_or_length == "4.5m x 3.2m"
        assert resolved_direct[0].source_unit == "m"
        assert not resolved_direct[0].raw_metadata.get("dual_unit_conflict")
        assert resolved_direct[0].raw_metadata["normalized_m"]["span_or_length"] == pytest.approx([4.5, 3.2], rel=1e-6)
        assert warnings_direct == []


class TestLinkCrossDocumentRows:
    def test_links_schedule_and_plan_rows_and_flags_unmatched(self) -> None:
        rows = [
            _make_row(
                row_id="sched_b1",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B-1",
                zone_or_level="",
                width="230mm",
                depth_or_thick="450mm",
                main_rebar_spec="3-T16",
            ),
            _make_row(
                row_id="plan_b1_a",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1 (typ.)",
                zone_or_level="L1",
                span_or_length="4.5m",
                plan_count="2",
                status_flag=StatusFlag.TYPICAL_TAG_MULTIPLIER,
            ),
            _make_row(
                row_id="plan_b1_b",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="L1",
                plan_count="1",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
            _make_row(
                row_id="plan_orphan",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B99",
                zone_or_level="L1",
                status_flag=StatusFlag.OK,
            ),
            _make_row(
                row_id="sched_orphan",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.COLUMN,
                mark="C99",
                width="300mm",
                depth_or_thick="450mm",
                status_flag=StatusFlag.OK,
            ),
        ]
        linked, warnings = link_cross_document_rows(rows)

        b1_rows = [r for r in linked if r.mark in {"B-1", "B1"}]
        assert len(b1_rows) == 1
        merged = b1_rows[0]
        assert merged.zone_or_level == "L1"
        assert merged.plan_count == "3"
        assert merged.span_or_length == "4.5m"
        assert merged.width == "230mm"
        assert merged.status_flag == StatusFlag.TYPICAL_TAG_MULTIPLIER
        assert set(merged.raw_metadata["linked_sources"]) == {"schedules.pdf", "plan.pdf"}

        orphan_plan = next(r for r in linked if r.row_id == "plan_orphan")
        assert orphan_plan.status_flag == StatusFlag.PLAN_TAG_ONLY

        orphan_sched = next(r for r in linked if r.row_id == "sched_orphan")
        assert orphan_sched.status_flag == StatusFlag.SCHEDULE_ONLY
        assert len(warnings) >= 2

    def test_zone_disambiguation_keeps_conflicting_non_empty_zones_separate(self) -> None:
        # Subcase A: Blank-zone schedule links to BOTH L1 and Roof plans without collapsing them.
        rows_blank_sched = [
            _make_row(
                row_id="sched_b1",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="",
                width="230mm",
                depth_or_thick="450mm",
            ),
            _make_row(
                row_id="plan_b1_l1",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="L1",
                plan_count="2",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
            _make_row(
                row_id="plan_b1_roof",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="Roof",
                plan_count="3",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]
        linked_a, _ = link_cross_document_rows(rows_blank_sched)
        assert len(linked_a) == 2
        by_zone = {r.zone_or_level: r for r in linked_a}
        assert set(by_zone.keys()) == {"L1", "Roof"}
        assert by_zone["L1"].plan_count == "2"
        assert by_zone["Roof"].plan_count == "3"
        assert by_zone["L1"].width == "230mm"
        assert by_zone["Roof"].width == "230mm"
        assert by_zone["L1"].row_id != by_zone["Roof"].row_id
        assert by_zone["L1"].status_flag == StatusFlag.OK
        assert by_zone["Roof"].status_flag == StatusFlag.OK

        # Subcase B: Conflicting non-empty zones (L1 schedule vs Roof plan) NEVER link.
        rows_conflict = [
            _make_row(
                row_id="sched_l1",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="L1",
                width="230mm",
                depth_or_thick="450mm",
            ),
            _make_row(
                row_id="plan_roof",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="Roof",
                plan_count="2",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]
        linked_b, warnings_b = link_cross_document_rows(rows_conflict)
        assert len(linked_b) == 2
        s_out = next(r for r in linked_b if r.row_id == "sched_l1")
        p_out = next(r for r in linked_b if r.row_id == "plan_roof")
        assert s_out.status_flag == StatusFlag.SCHEDULE_ONLY
        assert p_out.status_flag == StatusFlag.PLAN_TAG_ONLY
        assert len(warnings_b) >= 1

    def test_mixed_unit_plan_to_schedule_merge_preserves_plan_unit_scale(self) -> None:
        sched = _make_row(
            row_id="sched_cm_mm",
            source_file="schedules.pdf",
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.BEAM,
            mark="B1",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="",
            source_unit="mm",
        )
        plan = _make_row(
            row_id="plan_cm",
            source_file="framing_cm.pdf",
            sheet_role=SheetRole.FRAMING_PLAN,
            element_type=ElementType.BEAM,
            mark="B1",
            span_or_length="450",
            source_unit="cm",
            plan_count="2",
            status_flag=StatusFlag.PLAN_TAG_ONLY,
        )
        linked, _ = link_cross_document_rows([sched, plan])
        assert len(linked) == 1
        merged = linked[0]
        assert merged.source_unit == "mm"
        assert merged.span_or_length == "450 cm"


class TestNormalizeStage2A:
    def test_full_stage2a_pipeline_end_to_end_and_non_mutating(self) -> None:
        raw_rows = [
            _make_row(
                row_id="slab_s1",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.SLAB,
                mark="S1",
                zone_or_level="L1",
                depth_or_thick="150mm",
                span_or_length="Bay: 4.5m x 3.2m",
            ),
            _make_row(
                row_id="beam_sched",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B1, B2",
                zone_or_level="",
                width="230 x 450 mm",
                depth_or_thick="",
                breadth="AS PER SLAB",
                main_rebar_spec="3-T16",
            ),
            _make_row(
                row_id="beam_plan_b1",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                zone_or_level="L1",
                span_or_length="4.5m",
                plan_count="2",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]
        snapshot = [r.model_copy(deep=True) for r in raw_rows]
        normalized, unit_votes, warnings = normalize_stage2a(
            raw_rows,
            sheet_defaults={("schedules.pdf", 1): {"concrete_grade": "M25", "steel_grade": "Fe500"}},
        )

        # Inputs remain untouched
        assert raw_rows == snapshot

        assert unit_votes["schedules.pdf"] == "mm"
        assert unit_votes["plan.pdf"] == "m"

        s1 = next(r for r in normalized if r.mark == "S1")
        assert s1.span_or_length == "4.5m"
        assert s1.breadth == "3.2m"
        assert s1.status_flag == StatusFlag.SCHEDULE_ONLY

        b1 = next(r for r in normalized if r.mark == "B1")
        assert b1.width == "230 mm"
        assert b1.depth_or_thick == "450 mm"
        assert b1.breadth == "150mm"
        assert b1.span_or_length == "4.5m"
        assert b1.plan_count == "2"
        assert b1.zone_or_level == "L1"
        assert b1.concrete_grade == "M25"
        assert b1.steel_grade == "Fe500"
        assert b1.status_flag == StatusFlag.OK
        assert set(b1.raw_metadata["linked_sources"]) == {"schedules.pdf", "plan.pdf"}

        b2 = next(r for r in normalized if r.mark == "B2")
        assert b2.status_flag == StatusFlag.SCHEDULE_ONLY
        assert b2.breadth == "150mm"
        assert b1.row_id != b2.row_id
        assert isinstance(warnings, list)
