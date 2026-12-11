from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import ElementType, InternalRowState, SheetRole, StatusFlag  # noqa: E402
from app.normalizer import normalize_stage2a  # noqa: E402
from app.validator import validate_stage2a_rows  # noqa: E402
from app.verifier_ai import verify_rows_stage2b  # noqa: E402


def _make_row(**overrides: object) -> InternalRowState:
    base: dict[str, object] = {
        "row_id": "r1",
        "source_file": "schedules.pdf",
        "page_number": 1,
        "sheet_role": SheetRole.SCHEDULE,
        "element_type": ElementType.BEAM,
        "mark": "B1",
        "concrete_grade": "M25",
        "steel_grade": "Fe500",
    }
    base.update(overrides)
    return InternalRowState(**base)


class TestStage2EndToEndIntegration:
    def test_mixed_unit_plan_cm_and_schedule_mm_preserves_450cm_scale(self) -> None:
        raw_rows = [
            _make_row(
                row_id="sched_b1",
                source_file="schedules_mm.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B1",
                width="230",
                depth_or_thick="450",
                span_or_length="",
                source_unit="mm",
            ),
            _make_row(
                row_id="plan_b1",
                source_file="plan_cm.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B1",
                span_or_length="450",
                plan_count="2",
                source_unit="cm",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]

        normalized, unit_votes, _ = normalize_stage2a(
            raw_rows,
            sheet_defaults={
                ("schedules_mm.pdf", 1): {"default_unit": "mm"},
                ("plan_cm.pdf", 1): {"default_unit": "cm"},
            },
        )
        assert unit_votes["schedules_mm.pdf"] == "mm"
        assert unit_votes["plan_cm.pdf"] == "cm"

        validation = validate_stage2a_rows(normalized)
        verified, report = verify_rows_stage2b(
            validation.rows, validation, pages_by_key={}, vlm_gateway=None
        )

        assert len(verified) == 1
        row = verified[0]
        assert row.span_or_length == "450 cm"
        assert row.raw_metadata["normalized_m"]["span_or_length"] == pytest.approx(4.5, rel=1e-6)
        assert row.status_flag == StatusFlag.OK
        assert row.manual_review_status == "READY_FOR_REVIEW"
        assert report.verifier_status == "OFFLINE_SKIPPED"

    def test_cross_file_dim_conflict_survives_stage2a_and_offline_stage2b(self) -> None:
        raw_rows = [
            _make_row(
                row_id="sched_b2",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.BEAM,
                mark="B2",
                width="230mm",
                depth_or_thick="450mm",
                source_unit="mm",
            ),
            _make_row(
                row_id="plan_b2",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.BEAM,
                mark="B2",
                width="300mm",
                span_or_length="4.5m",
                plan_count="1",
                source_unit="mm",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]

        normalized, _, _ = normalize_stage2a(raw_rows)
        validation = validate_stage2a_rows(normalized)
        verified, report = verify_rows_stage2b(
            validation.rows, validation, pages_by_key={}, vlm_gateway=None
        )

        assert len(verified) == 1
        row = verified[0]
        assert row.status_flag == StatusFlag.REVIEW_DIMENSION
        assert row.manual_review_status == "NEEDS_HUMAN_REVIEW"
        assert row.row_id in validation.flagged_row_ids
        assert any(iss.code == "CROSS_FILE_DIM_CONFLICT" for iss in validation.issues)
        assert report.verifier_status == "OFFLINE_SKIPPED"
        assert len(report.cross_file_mismatches) == 1

    def test_per_part_dual_unit_bay_normalizes_and_validates_as_ok(self) -> None:
        raw_rows = [
            _make_row(
                row_id="slab_sched",
                source_file="schedules.pdf",
                sheet_role=SheetRole.SCHEDULE,
                element_type=ElementType.SLAB,
                mark="S1",
                depth_or_thick="150mm",
                source_unit="mm",
            ),
            _make_row(
                row_id="slab_plan_bay",
                source_file="plan.pdf",
                sheet_role=SheetRole.FRAMING_PLAN,
                element_type=ElementType.SLAB,
                mark="S1",
                span_or_length="4.5m (14'-9\") x 3.2m (10'-6\")",
                breadth="",
                plan_count="1",
                source_unit="m",
                status_flag=StatusFlag.PLAN_TAG_ONLY,
            ),
        ]

        normalized, _, _ = normalize_stage2a(raw_rows)
        validation = validate_stage2a_rows(normalized)
        verified, report = verify_rows_stage2b(
            validation.rows, validation, pages_by_key={}, vlm_gateway=None
        )

        assert len(verified) == 1
        row = verified[0]
        assert row.depth_or_thick == "150mm"
        assert row.span_or_length == "4.5m"
        assert row.breadth == "3.2m"
        assert not row.raw_metadata.get("dual_unit_conflict")
        assert not row.raw_metadata.get("cross_file_dim_conflict")
        assert row.status_flag == StatusFlag.OK
        assert row.manual_review_status == "READY_FOR_REVIEW"
        assert validation.issues == []
        assert report.verifier_status == "OFFLINE_SKIPPED"
