from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import ElementType, InternalRowState, SheetRole, StatusFlag  # noqa: E402
from app.validator import (  # noqa: E402
    ELEMENT_DIMENSION_BOUNDS_MM,
    ValidationIssue,
    ValidationResult,
    validate_stage2a_rows,
)


def _make_row(**overrides: object) -> InternalRowState:
    base: dict[str, object] = {
        "row_id": "r1",
        "source_file": "schedules.pdf",
        "page_number": 1,
        "sheet_role": SheetRole.SCHEDULE,
        "element_type": ElementType.SLAB,
        "mark": "S1",
        "depth_or_thick": "150mm",
        "span_or_length": "4200mm",
        "breadth": "3500mm",
        "concrete_grade": "M25",
        "steel_grade": "Fe500",
        "source_unit": "mm",
    }
    base.update(overrides)
    return InternalRowState(**base)


class TestValidRowsAcrossAllElementTypes:
    def test_valid_rows_resolve_ok_and_ready_for_review(self) -> None:
        rows = [
            _make_row(
                row_id="slab_1",
                element_type=ElementType.SLAB,
                mark="S1",
                depth_or_thick="150mm",
                span_or_length="4.2 m",
                breadth="3.5 m",
            ),
            _make_row(
                row_id="beam_1",
                element_type=ElementType.BEAM,
                mark="B1",
                width="230mm",
                depth_or_thick="450mm",
                span_or_length="5.0 m",
                breadth="150mm",
            ),
            _make_row(
                row_id="col_1",
                element_type=ElementType.COLUMN,
                mark="C1",
                width="300mm",
                depth_or_thick="450mm",
                span_or_length="3.2 m",
                breadth="",
            ),
            _make_row(
                row_id="ftg_1",
                element_type=ElementType.FOOTING,
                mark="F1",
                width="1800mm",
                depth_or_thick="450mm",
                span_or_length="1800mm",
                breadth="1500mm",
            ),
            _make_row(
                row_id="stair_1",
                element_type=ElementType.STAIRCASE,
                mark="ST1",
                width="1200mm",
                depth_or_thick="150mm",
                span_or_length="3600mm",
                breadth="300mm tread / 150mm riser",
            ),
            _make_row(
                row_id="sw_1",
                element_type=ElementType.SHEAR_WALL,
                mark="SW1",
                width="250mm",
                depth_or_thick="250mm",
                span_or_length="4000mm",
                breadth="3200mm",
                concrete_grade="M30",
            ),
        ]
        snapshot = [r.model_copy(deep=True) for r in rows]

        result = validate_stage2a_rows(rows)

        # Must not mutate caller rows
        assert rows == snapshot
        assert isinstance(result, ValidationResult)
        assert len(result.rows) == 6
        assert result.issues == []
        assert result.flagged_row_ids == []
        assert result.is_code_warnings == []
        for out_row in result.rows:
            assert out_row.status_flag == StatusFlag.OK
            assert out_row.manual_review_status == "READY_FOR_REVIEW"

        # Verify bounds constant covers all 6 ElementType members
        assert set(ELEMENT_DIMENSION_BOUNDS_MM.keys()) == set(ElementType)


class TestConcreteGradeValidation:
    @pytest.mark.parametrize(
        "element_type,extra_fields",
        [
            (ElementType.SLAB, {"depth_or_thick": "150mm"}),
            (ElementType.BEAM, {"width": "230mm", "depth_or_thick": "450mm"}),
            (ElementType.COLUMN, {"width": "300mm", "depth_or_thick": "450mm"}),
            (ElementType.FOOTING, {"width": "1500mm", "depth_or_thick": "450mm"}),
            (ElementType.STAIRCASE, {"width": "1200mm", "depth_or_thick": "150mm"}),
            (ElementType.SHEAR_WALL, {"width": "250mm", "depth_or_thick": "250mm"}),
        ],
    )
    def test_m15_on_any_rcc_member_flags_review_grade(
        self, element_type: ElementType, extra_fields: dict[str, str]
    ) -> None:
        row = _make_row(
            row_id=f"r_{element_type.value}",
            element_type=element_type,
            concrete_grade="M15",
            span_or_length="",
            breadth="",
            **extra_fields,
        )
        result = validate_stage2a_rows([row])

        assert len(result.rows) == 1
        out = result.rows[0]
        assert out.status_flag == StatusFlag.REVIEW_GRADE
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert "IS 456: Minimum RCC grade is M20; M15 is PCC-only" in result.is_code_warnings
        assert out.row_id in result.flagged_row_ids
        assert any(
            isinstance(iss, ValidationIssue) and iss.field_name == "concrete_grade"
            for iss in result.issues
        )


class TestDimensionBoundsValidation:
    @pytest.mark.parametrize(
        "label,kwargs",
        [
            (
                "slab_too_thin",
                {"element_type": ElementType.SLAB, "depth_or_thick": "50mm", "span_or_length": "4000mm", "breadth": "3500mm"},
            ),
            (
                "column_too_narrow",
                {"element_type": ElementType.COLUMN, "width": "100mm", "depth_or_thick": "300mm", "span_or_length": "", "breadth": ""},
            ),
            (
                "beam_too_narrow",
                {"element_type": ElementType.BEAM, "width": "120mm", "depth_or_thick": "450mm", "span_or_length": "", "breadth": ""},
            ),
            (
                "footing_too_shallow",
                {"element_type": ElementType.FOOTING, "width": "1500mm", "depth_or_thick": "100mm", "span_or_length": "1500mm", "breadth": "1500mm"},
            ),
            (
                "zero_dimension",
                {"element_type": ElementType.SLAB, "depth_or_thick": "0mm", "span_or_length": "4000mm", "breadth": "3500mm"},
            ),
            (
                "missing_required_slab_thickness",
                {"element_type": ElementType.SLAB, "depth_or_thick": "", "span_or_length": "4000mm", "breadth": "3500mm"},
            ),
            (
                "missing_required_beam_depth",
                {"element_type": ElementType.BEAM, "width": "230mm", "depth_or_thick": "", "span_or_length": "", "breadth": ""},
            ),
        ],
    )
    def test_out_of_bounds_or_missing_dimensions_flag_review_dimension(
        self, label: str, kwargs: dict[str, object]
    ) -> None:
        row = _make_row(row_id=label, **kwargs)
        result = validate_stage2a_rows([row])

        out = result.rows[0]
        assert out.status_flag == StatusFlag.REVIEW_DIMENSION
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert label in result.flagged_row_ids
        assert len(result.issues) >= 1


class TestUnitAndDualUnitValidation:
    def test_dual_unit_conflict_metadata_flags_review_unit(self) -> None:
        row = _make_row(
            row_id="dual_meta",
            element_type=ElementType.BEAM,
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="",
            breadth="",
            raw_metadata={"dual_unit_conflict": True},
        )
        result = validate_stage2a_rows([row])
        assert result.rows[0].status_flag == StatusFlag.REVIEW_UNIT
        assert result.rows[0].manual_review_status == "NEEDS_HUMAN_REVIEW"

    def test_conflicting_dual_unit_cell_flags_review_unit(self) -> None:
        row = _make_row(
            row_id="dual_cell",
            element_type=ElementType.BEAM,
            width='230mm (12")',
            depth_or_thick="450mm",
            span_or_length="",
            breadth="",
        )
        result = validate_stage2a_rows([row])
        assert result.rows[0].status_flag == StatusFlag.REVIEW_UNIT
        assert result.rows[0].manual_review_status == "NEEDS_HUMAN_REVIEW"

    def test_bare_dimension_with_missing_or_unknown_source_unit_flags_review_unit(self) -> None:
        row_missing = _make_row(
            row_id="bare_missing",
            element_type=ElementType.SLAB,
            depth_or_thick="150",
            span_or_length="",
            breadth="",
            source_unit="",
        )
        row_unknown = _make_row(
            row_id="bare_unknown",
            element_type=ElementType.SLAB,
            depth_or_thick="150",
            span_or_length="",
            breadth="",
            source_unit="unknown",
        )
        result = validate_stage2a_rows([row_missing, row_unknown])
        assert [r.status_flag for r in result.rows] == [
            StatusFlag.REVIEW_UNIT,
            StatusFlag.REVIEW_UNIT,
        ]
        assert all(r.manual_review_status == "NEEDS_HUMAN_REVIEW" for r in result.rows)


class TestPreserveExistingReviewFlagsAndPrecedence:
    @pytest.mark.parametrize(
        "flag",
        [
            StatusFlag.PLAN_TAG_ONLY,
            StatusFlag.SCHEDULE_ONLY,
            StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
            StatusFlag.TYPICAL_TAG_MULTIPLIER,
        ],
    )
    def test_preserves_stage1_and_stage2a_flags_with_needs_human_review(
        self, flag: StatusFlag
    ) -> None:
        kwargs: dict[str, object] = {
            "row_id": f"r_{flag.value}",
            "element_type": ElementType.BEAM,
            "status_flag": flag,
            "concrete_grade": "M25",
            "span_or_length": "",
            "breadth": "",
        }
        if flag == StatusFlag.PLAN_TAG_ONLY:
            # Plan-only tags frequently lack schedule cross-section dims
            kwargs["sheet_role"] = SheetRole.FRAMING_PLAN
            kwargs["width"] = ""
            kwargs["depth_or_thick"] = ""
        else:
            kwargs["width"] = "230mm"
            kwargs["depth_or_thick"] = "450mm"

        result = validate_stage2a_rows([_make_row(**kwargs)])
        out = result.rows[0]
        assert out.status_flag == flag
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert out.row_id in result.flagged_row_ids

    def test_review_focus_3_precedence_and_issue_preservation(self) -> None:
        row = _make_row(
            row_id="rf3_combo",
            element_type=ElementType.SLAB,
            mark="S_BAD",
            depth_or_thick="50mm",
            span_or_length="4000mm",
            breadth="3500mm",
            concrete_grade="M15",
            status_flag=StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
        )
        result = validate_stage2a_rows([row])

        assert len(result.rows) == 1
        out = result.rows[0]
        # Precedence: REVIEW_GRADE > REVIEW_UNIT > REVIEW_DIMENSION > EXTRACTED_OFFLINE_FALLBACK
        assert out.status_flag == StatusFlag.REVIEW_GRADE
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert "IS 456: Minimum RCC grade is M20; M15 is PCC-only" in result.is_code_warnings

        # All issues preserved in ValidationResult.issues and raw_metadata["review_reasons"]
        assert len(result.issues) >= 3
        fields_in_issues = {iss.field_name for iss in result.issues}
        assert "concrete_grade" in fields_in_issues
        assert "depth_or_thick" in fields_in_issues
        assert any(
            "EXTRACTED_OFFLINE_FALLBACK" in iss.code or "EXTRACTED_OFFLINE_FALLBACK" in iss.message
            for iss in result.issues
        )

        reasons = out.raw_metadata.get("review_reasons")
        assert isinstance(reasons, list)
        assert len(reasons) >= 3
        joined = " | ".join(str(r) for r in reasons)
        assert "M15" in joined
        assert "50" in joined or "depth_or_thick" in joined
        assert "EXTRACTED_OFFLINE_FALLBACK" in joined
        assert result.summary["total_rows"] == 1
        assert result.summary["REVIEW_GRADE"] == 1


class TestAdditionalEdgeCasesAndPrecedence:
    def test_upper_bounds_imperial_units_and_consistent_dual_unit(self) -> None:
        valid_imperial = _make_row(
            row_id="imp_slab",
            element_type=ElementType.SLAB,
            depth_or_thick='6"',
            span_or_length='12\'-6"',
            breadth='10\'-0"',
            source_unit="ft_in",
        )
        valid_dual = _make_row(
            row_id="dual_beam",
            element_type=ElementType.BEAM,
            width='9" (230mm)',
            depth_or_thick="450mm",
            span_or_length="",
            breadth="",
            source_unit="mm",
        )
        too_thick_slab = _make_row(
            row_id="thick_slab",
            element_type=ElementType.SLAB,
            depth_or_thick="650mm",
            span_or_length="4000mm",
            breadth="3500mm",
        )
        too_tall_col = _make_row(
            row_id="tall_col",
            element_type=ElementType.COLUMN,
            width="300mm",
            depth_or_thick="450mm",
            span_or_length="15000mm",
            breadth="",
        )
        stair_bad_waist = _make_row(
            row_id="stair_bad",
            element_type=ElementType.STAIRCASE,
            width="1200mm",
            depth_or_thick="80mm",
            span_or_length="3000mm",
            breadth="300mm tread / 150mm riser",
        )
        sw_too_long = _make_row(
            row_id="sw_bad",
            element_type=ElementType.SHEAR_WALL,
            width="250mm",
            depth_or_thick="250mm",
            span_or_length="25000mm",
            breadth="3000mm",
        )

        result = validate_stage2a_rows(
            [valid_imperial, valid_dual, too_thick_slab, too_tall_col, stair_bad_waist, sw_too_long]
        )
        by_id = {r.row_id: r for r in result.rows}
        assert by_id["imp_slab"].status_flag == StatusFlag.OK
        assert by_id["imp_slab"].manual_review_status == "READY_FOR_REVIEW"
        assert by_id["dual_beam"].status_flag == StatusFlag.OK
        assert by_id["thick_slab"].status_flag == StatusFlag.REVIEW_DIMENSION
        assert by_id["tall_col"].status_flag == StatusFlag.REVIEW_DIMENSION
        assert by_id["stair_bad"].status_flag == StatusFlag.REVIEW_DIMENSION
        assert by_id["sw_bad"].status_flag == StatusFlag.REVIEW_DIMENSION

    def test_review_unit_outranks_review_dimension_and_empty_input(self) -> None:
        combo = _make_row(
            row_id="unit_and_dim",
            element_type=ElementType.BEAM,
            width="120mm",
            depth_or_thick="450",
            span_or_length="",
            breadth="",
            source_unit="",
        )
        result = validate_stage2a_rows([combo])
        assert result.rows[0].status_flag == StatusFlag.REVIEW_UNIT
        assert len(result.issues) == 2

        empty = validate_stage2a_rows([])
        assert empty.rows == []
        assert empty.issues == []
        assert empty.flagged_row_ids == []
        assert empty.is_code_warnings == []
        assert empty.summary["total_rows"] == 0

    def test_cross_file_dim_conflict_escalates_to_review_dimension(self) -> None:
        row = _make_row(
            row_id="xf_conflict",
            element_type=ElementType.BEAM,
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.5m",
            breadth="",
            status_flag=StatusFlag.OK,
            raw_metadata={"cross_file_dim_conflict": True},
        )
        result = validate_stage2a_rows([row])
        out = result.rows[0]
        assert out.status_flag == StatusFlag.REVIEW_DIMENSION
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert "xf_conflict" in result.flagged_row_ids
        assert any(
            iss.row_id == "xf_conflict"
            and iss.code == "CROSS_FILE_DIM_CONFLICT"
            and iss.severity == "WARNING"
            and iss.field_name == "dimension"
            for iss in result.issues
        )
        assert any("CROSS_FILE_DIM_CONFLICT" in r for r in out.raw_metadata["review_reasons"])

    @pytest.mark.parametrize("bad_dim", ["0'-0\"", "-1'-6\"", "-0'-0\""])
    def test_non_positive_compound_imperial_flags_review_dimension_not_unit(
        self, bad_dim: str
    ) -> None:
        row = _make_row(
            row_id="imp_nonpos",
            element_type=ElementType.SLAB,
            depth_or_thick='6"',
            span_or_length=bad_dim,
            breadth="10'-0\"",
            source_unit="ft_in",
        )
        result = validate_stage2a_rows([row])
        out = result.rows[0]
        assert out.status_flag == StatusFlag.REVIEW_DIMENSION
        assert any(iss.code == "DIMENSION_NON_POSITIVE" for iss in result.issues)
        assert not any(iss.code == "UNIT_UNPARSEABLE" for iss in result.issues)

    @pytest.mark.parametrize(
        "preflag",
        [StatusFlag.REVIEW_GRADE, StatusFlag.REVIEW_UNIT, StatusFlag.REVIEW_DIMENSION],
    )
    def test_preflagged_row_passing_bounds_synthesizes_issue_and_reason(
        self, preflag: StatusFlag
    ) -> None:
        row = _make_row(
            row_id=f"pre_{preflag.value}",
            element_type=ElementType.BEAM,
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4500mm",
            breadth="",
            concrete_grade="M25",
            status_flag=preflag,
        )
        result = validate_stage2a_rows([row])
        out = result.rows[0]
        assert out.status_flag == preflag
        assert out.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert out.row_id in result.flagged_row_ids
        assert any(iss.row_id == out.row_id for iss in result.issues)
        reasons = out.raw_metadata.get("review_reasons") or []
        assert len(reasons) >= 1
