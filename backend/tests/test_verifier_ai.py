from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extractor_vlm import AllAiSlotsFailedError  # noqa: E402
from app.models import (  # noqa: E402
    BBoxPx,
    ElementType,
    InternalRowState,
    NormalizedPage,
    PageKind,
    SheetRole,
    StatusFlag,
)
from app.validator import ValidationIssue, ValidationResult  # noqa: E402
from app.verifier_ai import (  # noqa: E402
    FieldPatch,
    VerificationReport,
    crop_row_region_png,
    load_stage2_prompt,
    verify_rows_stage2b,
)


def _write_test_page(
    tmp_path: Path,
    name: str = "S101.png",
    width_px: int = 1200,
    height_px: int = 900,
    mark_box: tuple[int, int, int, int] | None = None,
) -> Path:
    img = np.full((height_px, width_px, 3), 255, dtype=np.uint8)
    if mark_box is not None:
        x0, y0, x1, y1 = mark_box
        cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), thickness=3)
    out = tmp_path / name
    assert cv2.imwrite(str(out), img)
    return out


def _make_page(
    tmp_path: Path,
    source_file: str = "schedules.pdf",
    page_number: int = 1,
    width_px: int = 1200,
    height_px: int = 900,
    mark_box: tuple[int, int, int, int] | None = None,
) -> NormalizedPage:
    img_path = _write_test_page(
        tmp_path,
        name=f"{Path(source_file).stem}_p{page_number}.png",
        width_px=width_px,
        height_px=height_px,
        mark_box=mark_box,
    )
    return NormalizedPage(
        source_file=source_file,
        page_number=page_number,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=width_px,
        height_px=height_px,
    )


def _make_row(**overrides: object) -> InternalRowState:
    base: dict[str, object] = {
        "row_id": "r1",
        "source_file": "schedules.pdf",
        "page_number": 1,
        "sheet_role": SheetRole.SCHEDULE,
        "element_type": ElementType.BEAM,
        "mark": "B1",
        "width": "230mm",
        "depth_or_thick": "450mm",
        "span_or_length": "4.5 m",
        "concrete_grade": "M25",
        "steel_grade": "Fe500",
        "source_unit": "mm",
        "status_flag": StatusFlag.OK,
        "manual_review_status": "READY_FOR_REVIEW",
        "bbox_px": BBoxPx(x0=100.0, y0=100.0, x1=260.0, y1=180.0),
    }
    base.update(overrides)
    return InternalRowState(**base)


def _make_validation(
    rows: list[InternalRowState],
    flagged_row_ids: list[str] | None = None,
    is_code_warnings: list[str] | None = None,
    issues: list[ValidationIssue] | None = None,
) -> ValidationResult:
    if flagged_row_ids is None:
        flagged_row_ids = [r.row_id for r in rows if r.status_flag != StatusFlag.OK]
    return ValidationResult(
        rows=rows,
        issues=issues or [],
        flagged_row_ids=flagged_row_ids,
        is_code_warnings=is_code_warnings or [],
        summary={"total_rows": len(rows), "flagged_rows": len(flagged_row_ids)},
    )


class _RecordingVerifierGateway:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def call_vision_json(
        self,
        prompt: str,
        image_bytes: bytes,
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        assert len(image_bytes) > 0
        self.calls.append(
            {
                "prompt": prompt,
                "image_bytes": image_bytes,
                "schema_name": schema_name,
                "metadata": metadata,
            }
        )
        return self._handler(prompt, image_bytes, schema_name, metadata)


def test_load_stage2_prompt_valid_and_traversal_guard() -> None:
    content = load_stage2_prompt("stage2_verifier_audit")
    assert "field_patches" in content
    assert "is_code_warnings" in content
    assert "json" in content.lower()
    assert load_stage2_prompt("stage2_verifier_audit.txt") == content

    with pytest.raises((FileNotFoundError, ValueError)):
        load_stage2_prompt("missing_stage2_prompt")
    with pytest.raises(ValueError):
        load_stage2_prompt("../stage1_beam_schedule")


class TestZoomedCropHelper:
    def test_crop_around_bbox_upscales_to_target_min_edge(self, tmp_path: Path) -> None:
        page = _make_page(
            tmp_path,
            width_px=1200,
            height_px=900,
            mark_box=(200, 150, 320, 210),
        )
        row = _make_row(
            bbox_px=BBoxPx(x0=200.0, y0=150.0, x1=320.0, y1=210.0),
        )

        png_bytes = crop_row_region_png(row, page, pad_px=48, target_min_edge=512)
        arr = np.frombuffer(png_bytes, dtype=np.uint8)
        decoded = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        assert decoded is not None
        h, w = decoded.shape[:2]
        assert min(h, w) >= 512
        # Aspect ratio of padded crop (216 x 156) should remain wider than tall
        assert w > h
        # Red border drawn inside bbox should be visible inside the zoomed crop
        assert np.any(decoded[:, :, 2] > decoded[:, :, 0])

    def test_crop_fallbacks_when_bbox_or_page_missing_or_oob(self, tmp_path: Path) -> None:
        page = _make_page(tmp_path, width_px=1200, height_px=900)

        row_no_bbox = _make_row(bbox_px=None)
        bytes_no_bbox = crop_row_region_png(row_no_bbox, page, pad_px=48, target_min_edge=512)
        img_no_bbox = cv2.imdecode(np.frombuffer(bytes_no_bbox, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_no_bbox is not None
        assert min(img_no_bbox.shape[:2]) >= 512

        row_oob = _make_row(bbox_px=BBoxPx(x0=5000.0, y0=5000.0, x1=5200.0, y1=5100.0))
        bytes_oob = crop_row_region_png(row_oob, page, pad_px=48, target_min_edge=512)
        img_oob = cv2.imdecode(np.frombuffer(bytes_oob, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_oob is not None
        assert min(img_oob.shape[:2]) >= 512

        bytes_no_page = crop_row_region_png(row_no_bbox, None, pad_px=48, target_min_edge=512)
        img_no_page = cv2.imdecode(np.frombuffer(bytes_no_page, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_no_page is not None
        assert min(img_no_page.shape[:2]) >= 512

        missing_page = NormalizedPage(
            source_file="missing.pdf",
            page_number=1,
            page_kind=PageKind.IMAGE,
            sheet_role=SheetRole.SCHEDULE,
            image_path=str(tmp_path / "does_not_exist.png"),
            width_px=800,
            height_px=600,
        )
        bytes_missing_file = crop_row_region_png(_make_row(), missing_page, pad_px=48, target_min_edge=512)
        img_missing = cv2.imdecode(np.frombuffer(bytes_missing_file, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_missing is not None
        assert min(img_missing.shape[:2]) >= 512

    def test_crop_oob_within_pad_margin_falls_back_to_full_page(self, tmp_path: Path) -> None:
        page = _make_page(
            tmp_path,
            width_px=1200,
            height_px=900,
            mark_box=(100, 100, 200, 200),
        )
        # Outside [0, 1200] on the right, yet within pad_px=48 of x=1200
        row_oob_right = _make_row(bbox_px=BBoxPx(x0=1210.0, y0=100.0, x1=1300.0, y1=180.0))
        bytes_right = crop_row_region_png(row_oob_right, page, pad_px=48, target_min_edge=512)
        img_right = cv2.imdecode(np.frombuffer(bytes_right, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_right is not None
        assert img_right.shape[:2] == (900, 1200)
        # Full page includes the red rectangle at (100, 100, 200, 200)
        assert np.any(img_right[:, :, 2] > img_right[:, :, 0])

        # Outside [0, 900] at the top, yet within pad_px=48 of y=0
        row_oob_top = _make_row(bbox_px=BBoxPx(x0=100.0, y0=-100.0, x1=200.0, y1=-10.0))
        bytes_top = crop_row_region_png(row_oob_top, page, pad_px=48, target_min_edge=512)
        img_top = cv2.imdecode(np.frombuffer(bytes_top, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img_top is not None
        assert img_top.shape[:2] == (900, 1200)


class TestAuditSelectionAndPatching:
    def test_audits_all_flagged_types_plus_deterministic_ok_sample(self, tmp_path: Path) -> None:
        page = _make_page(tmp_path)
        flagged_rows = [
            _make_row(row_id="f_dim", status_flag=StatusFlag.REVIEW_DIMENSION, width="2300mm"),
            _make_row(row_id="f_unit", status_flag=StatusFlag.REVIEW_UNIT, width="9"),
            _make_row(row_id="f_grade", status_flag=StatusFlag.REVIEW_GRADE, concrete_grade="M15"),
            _make_row(row_id="f_plan", status_flag=StatusFlag.PLAN_TAG_ONLY),
            _make_row(row_id="f_sched", status_flag=StatusFlag.SCHEDULE_ONLY),
            _make_row(row_id="f_offline", status_flag=StatusFlag.EXTRACTED_OFFLINE_FALLBACK),
            _make_row(row_id="f_typ", status_flag=StatusFlag.TYPICAL_TAG_MULTIPLIER),
        ]
        ok_rows = [_make_row(row_id=f"ok_{i:02d}", status_flag=StatusFlag.OK) for i in range(10)]
        all_rows = flagged_rows + ok_rows
        validation = _make_validation(all_rows)
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            assert schema_name == "stage2_verifier_audit"
            return {"row_status": "VERIFIED", "field_patches": [], "is_code_warnings": []}

        gw1 = _RecordingVerifierGateway(handler)
        gw2 = _RecordingVerifierGateway(handler)

        out1, rep1 = verify_rows_stage2b(
            all_rows, validation, pages, vlm_gateway=gw1, sample_rate=0.15
        )
        out2, rep2 = verify_rows_stage2b(
            all_rows, validation, pages, vlm_gateway=gw2, sample_rate=0.15
        )

        assert isinstance(rep1, VerificationReport)
        assert rep1.verifier_status == "COMPLETED"
        assert rep1.audit_sample_size == math.ceil(10 * 0.15)
        assert rep1.audit_sample_size >= 1
        assert set(r.row_id for r in flagged_rows).issubset(set(rep1.audited_row_ids))
        assert len(rep1.audited_row_ids) == len(flagged_rows) + rep1.audit_sample_size
        # Deterministic selection across runs
        assert rep1.audited_row_ids == rep2.audited_row_ids
        assert len(out1) == len(all_rows)
        assert len(out2) == len(all_rows)

    def test_high_confidence_patch_applies_and_stores_reversible_metadata(
        self, tmp_path: Path
    ) -> None:
        page = _make_page(tmp_path)
        flagged = _make_row(
            row_id="beam_err",
            width="2300mm",
            status_flag=StatusFlag.REVIEW_DIMENSION,
            manual_review_status="NEEDS_HUMAN_REVIEW",
        )
        ok_row = _make_row(row_id="beam_ok", status_flag=StatusFlag.OK)
        rows = [flagged, ok_row]
        snapshot = [r.model_copy(deep=True) for r in rows]
        validation = _make_validation(rows)
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            if metadata["row_id"] == "beam_err":
                return {
                    "row_status": "PATCHED",
                    "field_patches": [
                        {
                            "field_name": "width",
                            "old_value": "2300mm",
                            "new_value": "230mm",
                            "reason": "OCR extra zero on beam width; crop reads 230mm.",
                            "confidence": 0.92,
                        }
                    ],
                    "is_code_warnings": ["Check stirrup spacing on B1"],
                }
            return {"row_status": "VERIFIED", "field_patches": [], "is_code_warnings": []}

        gw = _RecordingVerifierGateway(handler)
        out_rows, report = verify_rows_stage2b(rows, validation, pages, vlm_gateway=gw)

        # Caller input must not be mutated
        assert rows == snapshot

        patched_row = out_rows[0]
        assert patched_row.width == "230mm"
        assert patched_row.source_unit == "mm"
        assert patched_row.verifier_status == "PATCHED"
        assert "ai_patches" in patched_row.raw_metadata
        ai_patches = patched_row.raw_metadata["ai_patches"]
        assert len(ai_patches) == 1
        assert ai_patches[0]["field_name"] == "width"
        assert ai_patches[0]["old_value"] == "2300mm"
        assert ai_patches[0]["new_value"] == "230mm"
        assert ai_patches[0]["reason"] == "OCR extra zero on beam width; crop reads 230mm."
        assert ai_patches[0]["confidence"] == pytest.approx(0.92)
        assert ai_patches[0]["applied"] is True

        assert len(report.field_patches) == 1
        fp = report.field_patches[0]
        assert isinstance(fp, FieldPatch)
        assert fp.applied is True
        assert fp.old_value == "2300mm"
        assert fp.new_value == "230mm"
        assert "Check stirrup spacing on B1" in report.is_code_warnings

    def test_low_confidence_unknown_and_protected_patches_never_applied(
        self, tmp_path: Path
    ) -> None:
        """Review Focus #4: low confidence, unknown fields, and protected IDs are never applied."""
        page = _make_page(tmp_path)
        row = _make_row(
            row_id="r_rf4",
            source_file="schedules.pdf",
            page_number=1,
            width="2300mm",
            status_flag=StatusFlag.REVIEW_DIMENSION,
            bbox_px=None,
        )
        validation = _make_validation([row])
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            return {
                "field_patches": [
                    {
                        "field_name": "width",
                        "old_value": "2300mm",
                        "new_value": "250mm",
                        "reason": "Blurry text",
                        "confidence": 0.50,
                    },
                    {
                        "field_name": "unknown_column",
                        "old_value": "",
                        "new_value": "foo",
                        "reason": "Hallucinated field",
                        "confidence": 0.99,
                    },
                    {
                        "field_name": "row_id",
                        "old_value": "r_rf4",
                        "new_value": "tampered_id",
                        "reason": "Should never apply",
                        "confidence": 0.99,
                    },
                    {
                        "field_name": "source_file",
                        "old_value": "schedules.pdf",
                        "new_value": "other.pdf",
                        "reason": "Should never apply",
                        "confidence": 0.99,
                    },
                    {
                        "field_name": "page_number",
                        "old_value": "1",
                        "new_value": "99",
                        "reason": "Should never apply",
                        "confidence": 0.99,
                    },
                ],
                "is_code_warnings": [],
            }

        gw = _RecordingVerifierGateway(handler)
        out_rows, report = verify_rows_stage2b(
            [row], validation, pages, vlm_gateway=gw, min_patch_confidence=0.75
        )

        out = out_rows[0]
        assert out.row_id == "r_rf4"
        assert out.source_file == "schedules.pdf"
        assert out.page_number == 1
        assert out.width == "2300mm"
        assert out.verifier_status != "PATCHED"
        assert len(report.field_patches) == 5
        assert all(p.applied is False for p in report.field_patches)

    def test_hallucinated_method_name_does_not_leak_bound_method_repr(
        self, tmp_path: Path
    ) -> None:
        page = _make_page(tmp_path)
        row = _make_row(row_id="r_method_leak", status_flag=StatusFlag.REVIEW_DIMENSION)
        validation = _make_validation([row])
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            return {
                "field_patches": [
                    {
                        "field_name": "to_csv_dict",
                        "old_value": "",
                        "new_value": "bad",
                        "reason": "Hallucinated method name",
                        "confidence": 0.99,
                    },
                    {
                        "field_name": "model_dump",
                        "old_value": "fallback_old",
                        "new_value": "bad2",
                        "reason": "Hallucinated method name 2",
                        "confidence": 0.99,
                    },
                ],
                "is_code_warnings": [],
            }

        gw = _RecordingVerifierGateway(handler)
        out_rows, report = verify_rows_stage2b([row], validation, pages, vlm_gateway=gw)

        assert len(report.field_patches) == 2
        for fp in report.field_patches:
            assert fp.applied is False
            assert "<bound method" not in fp.old_value
        assert report.field_patches[0].old_value == ""
        assert report.field_patches[1].old_value == "fallback_old"
        for stored in out_rows[0].raw_metadata["ai_patches"]:
            assert "<bound method" not in stored["old_value"]


class TestOfflineAndFailureDegradation:
    def test_offline_skipped_when_gateway_is_none_preserves_warnings(
        self, tmp_path: Path
    ) -> None:
        """Review Focus #5a: vlm_gateway=None returns OFFLINE_SKIPPED and preserves IS-code warnings."""
        page = _make_page(tmp_path)
        row = _make_row(
            row_id="r_m15",
            concrete_grade="M15",
            status_flag=StatusFlag.REVIEW_GRADE,
            raw_metadata={"cross_file_dim_conflict": True},
        )
        warnings = ["IS 456: Minimum RCC grade is M20; M15 is PCC-only"]
        validation = _make_validation([row], is_code_warnings=warnings)
        pages = {("schedules.pdf", 1): page}

        out_rows, report = verify_rows_stage2b([row], validation, pages, vlm_gateway=None)

        assert report.verifier_status == "OFFLINE_SKIPPED"
        assert report.is_code_warnings == warnings
        assert report.audited_row_ids == []
        assert report.field_patches == []
        assert len(report.cross_file_mismatches) == 1
        assert out_rows[0].verifier_status == "OFFLINE_SKIPPED"
        assert out_rows[0].concrete_grade == "M15"

    def test_mid_stage2b_all_ai_slots_failed_keeps_first_row_and_degrades_rest(
        self, tmp_path: Path
    ) -> None:
        """Review Focus #5b: AllAiSlotsFailedError on 2nd row keeps row 1 work and degrades rest."""
        page = _make_page(tmp_path)
        row1 = _make_row(row_id="r1", width="2300mm", status_flag=StatusFlag.REVIEW_DIMENSION)
        row2 = _make_row(row_id="r2", width="120mm", status_flag=StatusFlag.REVIEW_DIMENSION)
        row3 = _make_row(row_id="r3", status_flag=StatusFlag.OK)
        rows = [row1, row2, row3]
        validation = _make_validation(
            rows,
            flagged_row_ids=["r1", "r2"],
            is_code_warnings=["IS 456: Minimum RCC grade is M20; M15 is PCC-only"],
        )
        pages = {("schedules.pdf", 1): page}

        call_count = 0

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {
                    "field_patches": [
                        {
                            "field_name": "width",
                            "old_value": "2300mm",
                            "new_value": "230mm",
                            "reason": "Fixed width from crop",
                            "confidence": 0.90,
                        }
                    ],
                    "is_code_warnings": [],
                }
            raise AllAiSlotsFailedError("All provider slots exhausted")

        gw = _RecordingVerifierGateway(handler)
        out_rows, report = verify_rows_stage2b(rows, validation, pages, vlm_gateway=gw)

        assert report.verifier_status == "OFFLINE_SKIPPED"
        assert report.audited_row_ids == ["r1"]
        assert len(report.field_patches) == 1
        assert report.field_patches[0].applied is True
        assert any("AllAiSlotsFailedError" in d or "OFFLINE_SKIPPED" in d for d in report.diagnostics)
        assert "IS 456: Minimum RCC grade is M20; M15 is PCC-only" in report.is_code_warnings

        # Row 1 retains its audited patch & status
        assert out_rows[0].width == "230mm"
        assert out_rows[0].verifier_status == "PATCHED"
        assert len(out_rows[0].raw_metadata["ai_patches"]) == 1

        # Remaining rows degrade cleanly
        assert out_rows[1].width == "120mm"
        assert out_rows[1].verifier_status == "OFFLINE_SKIPPED"
        assert out_rows[2].verifier_status == "OFFLINE_SKIPPED"

    def test_suggest_only_mode_and_native_unit_preservation_and_empty_rows(
        self, tmp_path: Path
    ) -> None:
        page = _make_page(tmp_path)
        imp_row = _make_row(
            row_id="r_imp",
            width="9\"",
            depth_or_thick="1'-6\"",
            source_unit="ft_in",
            status_flag=StatusFlag.REVIEW_DIMENSION,
        )
        validation = _make_validation([imp_row])
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            return {
                "field_patches": [
                    {
                        "field_name": "depth_or_thick",
                        "old_value": "1'-6\"",
                        "new_value": "1'-4\"",
                        "reason": "Zoomed crop reads 1'-4\"",
                        "confidence": 0.95,
                    }
                ],
                "is_code_warnings": [],
                "cross_file_mismatches": ["B1 depth differs between S101 and S102"],
            }

        gw = _RecordingVerifierGateway(handler)
        out_suggest, rep_suggest = verify_rows_stage2b(
            [imp_row],
            validation,
            pages,
            vlm_gateway=gw,
            apply_high_confidence_patches=False,
        )
        assert out_suggest[0].depth_or_thick == "1'-6\""
        assert out_suggest[0].source_unit == "ft_in"
        assert out_suggest[0].verifier_status == "VERIFIED"
        assert len(rep_suggest.field_patches) == 1
        assert rep_suggest.field_patches[0].applied is False
        assert rep_suggest.cross_file_mismatches == ["B1 depth differs between S101 and S102"]

        empty_val = _make_validation([], flagged_row_ids=[], is_code_warnings=["IS 456 note"])
        empty_rows, empty_rep = verify_rows_stage2b([], empty_val, pages, vlm_gateway=gw)
        assert empty_rows == []
        assert empty_rep.verifier_status == "COMPLETED"
        assert empty_rep.is_code_warnings == ["IS 456 note"]
        assert empty_rep.audit_sample_size == 0

    def test_unsampled_ok_rows_keep_pending_across_mid_run_failure(
        self, tmp_path: Path
    ) -> None:
        page = _make_page(tmp_path)
        ok_before = _make_row(row_id="ok_before", status_flag=StatusFlag.OK)
        flagged_fail = _make_row(row_id="flagged_fail", status_flag=StatusFlag.REVIEW_DIMENSION)
        ok_after = _make_row(row_id="ok_after", status_flag=StatusFlag.OK)
        rows = [ok_before, flagged_fail, ok_after]
        validation = _make_validation(rows, flagged_row_ids=["flagged_fail"])
        pages = {("schedules.pdf", 1): page}

        def handler(
            prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
        ) -> dict[str, Any]:
            raise AllAiSlotsFailedError("Down")

        gw = _RecordingVerifierGateway(handler)
        out_rows, report = verify_rows_stage2b(
            rows, validation, pages, vlm_gateway=gw, sample_rate=0.0
        )
        assert report.verifier_status == "OFFLINE_SKIPPED"
        assert out_rows[0].verifier_status == "PENDING"
        assert out_rows[1].verifier_status == "OFFLINE_SKIPPED"
        assert out_rows[2].verifier_status == "PENDING"

