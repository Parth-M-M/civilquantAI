from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import MemberInput, MixConfig, calculate_project_boq  # noqa: E402
from app.calc_verifier import BaselineVerificationReport, run_verified_calculation_loop  # noqa: E402
from app.calculator_ai import AdvisoryReport, generate_advisory_report  # noqa: E402
from app.exporter import (  # noqa: E402
    Stage5ExportBlockedError,
    assert_stage5_unlocked,
    build_cqoffline_bundle,
    export_stage5_bundle,
    render_audit_overlays,
    render_bbs_csv,
    render_boq_csv,
    render_boq_pdf,
)
from app.manual_review import (  # noqa: E402
    ManualEditAuditEntry,
    ManualSignOffRecord,
    edit_row_fields,
    invalidate_sign_off,
    sign_off_review,
    sync_signoff_from_calc_verifier,
    to_calc_signoff_state,
)
from app.models import (  # noqa: E402
    CSV_COLUMNS,
    BBoxPx,
    ElementType,
    InternalRowState,
    NormalizedPage,
    PageKind,
    SheetRole,
    StatusFlag,
)
from app.rebar_parser import parse_verified_rows_to_members  # noqa: E402


def _make_verified_six_type_rows() -> list[InternalRowState]:
    return [
        InternalRowState(
            row_id="r_slab",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.SLAB,
            mark="S1",
            zone_or_level="L1",
            depth_or_thick="150mm",
            span_or_length="4.0m",
            breadth="5.0m",
            plan_count="1",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="10mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            source_unit="mm",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=40.0, y0=40.0, x1=260.0, y1=110.0),
        ),
        InternalRowState(
            row_id="r_beam",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.BEAM,
            mark="B1",
            zone_or_level="L1",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.5m",
            breadth="150mm",
            plan_count="2",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="2-16mm top, 3-16mm bot",
            stirrup_or_tie_spec="2L 8mm @ 150mm",
            source_unit="mm",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=40.0, y0=130.0, x1=260.0, y1=200.0),
        ),
        InternalRowState(
            row_id="r_col",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.COLUMN,
            mark="C1",
            zone_or_level="L1",
            width="300mm",
            depth_or_thick="450mm",
            span_or_length="3.2m",
            plan_count="4",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="8-16mm",
            stirrup_or_tie_spec="8mm @ 100/150mm",
            source_unit="mm",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=40.0, y0=220.0, x1=260.0, y1=290.0),
        ),
        InternalRowState(
            row_id="r_foot",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.FOUNDATION_PLAN,
            element_type=ElementType.FOOTING,
            mark="F1",
            zone_or_level="FDN",
            depth_or_thick="0.25m/0.55m",
            span_or_length="2.0m",
            breadth="2.0m",
            plan_count="4",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="12mm @ 150mm both ways",
            dist_or_sec_rebar_spec="8-16mm starters",
            source_unit="m",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=300.0, y0=40.0, x1=520.0, y1=110.0),
            raw_metadata={"col_width_m": 0.3, "col_depth_m": 0.45},
        ),
        InternalRowState(
            row_id="r_stair",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.STAIRCASE_DETAIL,
            element_type=ElementType.STAIRCASE,
            mark="ST1",
            zone_or_level="CORE",
            width="1.2m",
            depth_or_thick="175mm",
            span_or_length="3.0m",
            breadth="1.6m",
            plan_count="1",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="12mm @ 150mm",
            dist_or_sec_rebar_spec="8mm @ 200mm",
            source_unit="m",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=300.0, y0=130.0, x1=520.0, y1=200.0),
            raw_metadata={
                "tread_m": 0.30,
                "riser_m": 0.16,
                "num_steps": 10,
                "landing_length_m": 1.2,
                "num_landings": 1,
                "landing_bar_dia_mm": 12,
                "landing_spacing_m": 0.15,
            },
        ),
        InternalRowState(
            row_id="r_sw",
            source_file="packet.dxf",
            page_number=1,
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.SHEAR_WALL,
            mark="SW1",
            zone_or_level="CORE",
            width="250mm",
            depth_or_thick="3.2m",
            span_or_length="3.0m",
            plan_count="1",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="2-curtain 12mm @ 150mm",
            dist_or_sec_rebar_spec="2-curtain 10mm @ 150mm",
            stirrup_or_tie_spec="8mm @ 100mm BE ties",
            source_unit="mm",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=BBoxPx(x0=300.0, y0=220.0, x1=520.0, y1=290.0),
            raw_metadata={
                "boundary_zone_length_m": 0.45,
                "boundary_bar_count": 6,
                "boundary_bar_dia_mm": 16,
            },
        ),
    ]


def _make_sample_page(tmp_path: Path, source_file: str = "packet.dxf", page_number: int = 1) -> NormalizedPage:
    img_path = tmp_path / f"{source_file}_p{page_number}.png"
    canvas = np.full((360, 600, 3), 255, dtype=np.uint8)
    cv2.rectangle(canvas, (30, 30), (540, 310), (0, 0, 0), 2)
    ok = cv2.imwrite(str(img_path), canvas)
    assert ok
    return NormalizedPage(
        source_file=source_file,
        page_number=page_number,
        page_kind=PageKind.DXF_SHEET,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=600,
        height_px=360,
        dpi=300,
    )


def _run_verified_stage4_pipeline(
    tmp_path: Path,
    rows: list[InternalRowState] | None = None,
    acknowledged_warnings: list[str] | None = None,
) -> dict[str, Any]:
    active_rows = rows if rows is not None else _make_verified_six_type_rows()
    mix_config = MixConfig(mode="design", concrete_grade="M25", steel_grade="Fe500", cement_kg_per_m3=360.0)
    signoff = sign_off_review(
        active_rows,
        signed_by="structural.lead@example.com",
        job_id="job-101",
        acknowledged_warnings=acknowledged_warnings,
    )
    bridge = parse_verified_rows_to_members(active_rows)
    calc_signoff = to_calc_signoff_state(signoff)
    boq_result, baseline_report, updated_calc_signoff = run_verified_calculation_loop(
        bridge.raw_rows, bridge.members, mix_config, calc_signoff
    )
    signoff = sync_signoff_from_calc_verifier(signoff, updated_calc_signoff)
    advisory = generate_advisory_report(bridge.members, mix_config, boq_result, baseline_report)
    page = _make_sample_page(tmp_path)
    return {
        "rows": active_rows,
        "members": bridge.members,
        "mix_config": mix_config,
        "boq_result": boq_result,
        "signoff": signoff,
        "baseline_report": baseline_report,
        "advisory": advisory,
        "pages_by_key": {(page.source_file, page.page_number): page},
    }


class TestStage5ExportGateReviewFocus1:
    def test_blocks_when_signoff_missing_or_invalid(self, tmp_path: Path) -> None:
        ctx = _run_verified_stage4_pipeline(tmp_path)
        out_missing = tmp_path / "out_missing"
        with pytest.raises(Stage5ExportBlockedError):
            export_stage5_bundle(
                job_id="job-101",
                rows=ctx["rows"],
                members=ctx["members"],
                mix_config=ctx["mix_config"],
                boq_result=ctx["boq_result"],
                signoff=None,
                baseline_report=ctx["baseline_report"],
                advisory_report=ctx["advisory"],
                output_dir=out_missing,
            )
        assert not (out_missing / "boq_report.pdf").exists()
        assert not (out_missing / "bbs.csv").exists()

        invalid_signoff = invalidate_sign_off(ctx["signoff"], "MANUAL_EDIT_AFTER_SIGNOFF")
        out_invalid = tmp_path / "out_invalid"
        with pytest.raises(Stage5ExportBlockedError):
            export_stage5_bundle(
                job_id="job-101",
                rows=ctx["rows"],
                members=ctx["members"],
                mix_config=ctx["mix_config"],
                boq_result=ctx["boq_result"],
                signoff=invalid_signoff,
                baseline_report=ctx["baseline_report"],
                advisory_report=ctx["advisory"],
                output_dir=out_invalid,
            )
        assert not (out_invalid / "boq_report.pdf").exists()
        assert not list(out_invalid.glob("*.cqoffline.json"))

    def test_blocks_when_baseline_report_missing_or_locked(self, tmp_path: Path) -> None:
        ctx = _run_verified_stage4_pipeline(tmp_path)
        with pytest.raises(Stage5ExportBlockedError):
            assert_stage5_unlocked(ctx["rows"], ctx["signoff"], None)

        locked_report = BaselineVerificationReport(passed=True, stage5_unlocked=False)
        out_dir = tmp_path / "out_locked"
        with pytest.raises(Stage5ExportBlockedError):
            export_stage5_bundle(
                job_id="job-101",
                rows=ctx["rows"],
                members=ctx["members"],
                mix_config=ctx["mix_config"],
                boq_result=ctx["boq_result"],
                signoff=ctx["signoff"],
                baseline_report=locked_report,
                advisory_report=ctx["advisory"],
                output_dir=out_dir,
            )
        assert not (out_dir / "boq.csv").exists()
        assert not (out_dir / "bbs.csv").exists()

    def test_blocks_on_post_signoff_row_edit_hash_drift(self, tmp_path: Path) -> None:
        ctx = _run_verified_stage4_pipeline(tmp_path)
        edited_rows, _ = edit_row_fields(
            ctx["rows"],
            row_id="r_beam",
            updates={"span_or_length": "5.0m"},
            edited_by="engineer@example.com",
            job_id="job-101",
        )
        out_dir = tmp_path / "out_drift"
        with pytest.raises(Stage5ExportBlockedError, match="SNAPSHOT_HASH_MISMATCH"):
            export_stage5_bundle(
                job_id="job-101",
                rows=edited_rows,
                members=ctx["members"],
                mix_config=ctx["mix_config"],
                boq_result=ctx["boq_result"],
                signoff=ctx["signoff"],
                baseline_report=ctx["baseline_report"],
                advisory_report=ctx["advisory"],
                output_dir=out_dir,
            )
        assert not out_dir.exists() or not any(out_dir.iterdir())

    def test_blocks_when_calc_verifier_auto_patches_invalidate_signoff(self, tmp_path: Path) -> None:
        rows = _make_verified_six_type_rows()
        signoff = sign_off_review(rows, signed_by="lead@example.com", job_id="job-auto")
        bridge = parse_verified_rows_to_members(rows)
        # Simulate double-counted qty in MemberInput (Stage 4C triggers qty_double_count auto-patch)
        corrupted_members = list(bridge.members)
        corrupted_members[1] = MemberInput(
            **{**corrupted_members[1].__dict__, "qty": 4}  # raw plan_count is 2
        )
        mix_config = MixConfig(mode="design", concrete_grade="M25", steel_grade="Fe500", cement_kg_per_m3=360.0)
        calc_signoff = to_calc_signoff_state(signoff)
        boq_result, baseline_report, updated_calc = run_verified_calculation_loop(
            bridge.raw_rows, corrupted_members, mix_config, calc_signoff
        )
        synced_signoff = sync_signoff_from_calc_verifier(signoff, updated_calc)
        advisory = generate_advisory_report(corrupted_members, mix_config, boq_result, baseline_report)

        assert baseline_report.patches_applied
        assert synced_signoff.is_valid is False
        assert baseline_report.stage5_unlocked is False

        out_dir = tmp_path / "out_autopatch"
        with pytest.raises(Stage5ExportBlockedError):
            export_stage5_bundle(
                job_id="job-auto",
                rows=rows,
                members=corrupted_members,
                mix_config=mix_config,
                boq_result=boq_result,
                signoff=synced_signoff,
                baseline_report=baseline_report,
                advisory_report=advisory,
                output_dir=out_dir,
            )
        assert not (out_dir / "boq_report.pdf").exists()


class TestStage5BundleAndArtifactFormats:
    def test_export_stage5_bundle_writes_all_valid_artifacts(self, tmp_path: Path) -> None:
        ctx = _run_verified_stage4_pipeline(
            tmp_path,
            acknowledged_warnings=["IS 456 Cl. 26.4.2.2: Footing cover 50mm verified"],
        )
        audit_entries = [
            ManualEditAuditEntry(
                job_id="job-101",
                row_id="r_beam",
                field_name="span_or_length",
                old_val="4500mm",
                new_val="4.5m",
                edited_by="structural.lead@example.com",
            )
        ]
        out_dir = tmp_path / "stage5_bundle"
        project_meta = {
            "project_name": "Tower A Structural Package",
            "client": "CivilQuant Demo",
            "location": "Pune",
            "is_code_warnings": ["IS 456: Verify development length at exterior beam-column joint"],
        }

        bundle = export_stage5_bundle(
            job_id="job-101",
            rows=ctx["rows"],
            members=ctx["members"],
            mix_config=ctx["mix_config"],
            boq_result=ctx["boq_result"],
            signoff=ctx["signoff"],
            baseline_report=ctx["baseline_report"],
            advisory_report=ctx["advisory"],
            output_dir=out_dir,
            project_meta=project_meta,
            audit_entries=audit_entries,
            pages_by_key=ctx["pages_by_key"],
        )

        expected_keys = {
            "takeoff_csv",
            "bbs_csv",
            "boq_csv",
            "boq_pdf",
            "audit_json",
            "baseline_report_json",
            "advisory_md",
            "cqoffline_json",
            "overlays_dir",
        }
        assert expected_keys <= set(bundle.keys())
        for key in expected_keys:
            assert bundle[key].exists(), f"Missing artifact for key {key}: {bundle[key]}"

        # 1. 20-col takeoff CSV
        with bundle["takeoff_csv"].open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader)
            rows_csv = list(reader)
        assert tuple(header) == CSV_COLUMNS
        assert len(rows_csv) == 6

        # 2. BBS CSV
        with bundle["bbs_csv"].open("r", encoding="utf-8", newline="") as f:
            bbs_rows = list(csv.DictReader(f))
        expected_bbs_count = sum(len(m.bbs_lines) for m in ctx["boq_result"].members)
        assert len(bbs_rows) == expected_bbs_count
        assert {"member_id", "bar_mark", "dia_mm", "bar_count", "cut_length_m", "total_length_m", "weight_kg"} <= set(
            bbs_rows[0].keys()
        )

        # 3. BOQ CSV
        boq_text = bundle["boq_csv"].read_text(encoding="utf-8")
        assert "Net Wet Concrete" in boq_text
        assert "Cement" in boq_text
        assert "Total Net Steel" in boq_text
        assert "B1" in boq_text and "SW1" in boq_text

        # 4. A4 PDF verification
        pdf_bytes = bundle["boq_pdf"].read_bytes()
        assert pdf_bytes.startswith(b"%PDF-")
        assert len(pdf_bytes) > 1500
        pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            assert pdf_doc.page_count >= 1
            rect = pdf_doc[0].rect
            assert rect.width == pytest.approx(595.27, abs=2.0)
            assert rect.height == pytest.approx(841.89, abs=2.0)
            full_pdf_text = "\n".join(p.get_text("text") for p in pdf_doc)
        finally:
            pdf_doc.close()
        assert "Tower A Structural Package" in full_pdf_text
        assert ctx["signoff"].snapshot_sha256[:16] in full_pdf_text
        assert "12m" in full_pdf_text
        assert "Bundle" in full_pdf_text or "Bundles" in full_pdf_text
        assert "IS 456" in full_pdf_text

        # 5. .cqoffline.json Spec §5.3.3 schema
        offline_data = json.loads(bundle["cqoffline_json"].read_text(encoding="utf-8"))
        assert offline_data["schema_version"]
        assert offline_data["job_id"] == "job-101"
        assert offline_data["source_snapshot_sha256"] == ctx["signoff"].snapshot_sha256
        assert offline_data["requires_web_resignoff"] is False
        assert offline_data["project_meta"]["project_name"] == "Tower A Structural Package"
        assert offline_data["mix_config"]["concrete_grade"] == "M25"
        assert len(offline_data["members"]) == 6
        member_types = {m["member_type"] for m in offline_data["members"]}
        assert member_types == {"SLAB", "BEAM", "COLUMN", "FOOTING", "STAIRCASE", "SHEAR_WALL"}
        for mem in offline_data["members"]:
            for key, val in mem.items():
                if key.endswith("_m") or key.endswith("_mm") or key.endswith("_m2"):
                    assert isinstance(val, (int, float)) and not isinstance(val, bool)
        assert offline_data["boq_summary"]["total_net_steel_kg"] == pytest.approx(
            ctx["boq_result"].total_net_steel_kg
        )

        # 6. audit.json, baseline_report.json, advisory.md
        audit_data = json.loads(bundle["audit_json"].read_text(encoding="utf-8"))
        assert audit_data["signoff"]["snapshot_sha256"] == ctx["signoff"].snapshot_sha256
        assert len(audit_data["edit_audit_entries"]) == 1

        baseline_data = json.loads(bundle["baseline_report_json"].read_text(encoding="utf-8"))
        assert baseline_data["passed"] is True
        assert baseline_data["stage5_unlocked"] is True

        advisory_text = bundle["advisory_md"].read_text(encoding="utf-8")
        assert "CivilQuant Stage 4D Advisory" in advisory_text

        # 7. Audit overlay PNGs
        overlay_pngs = list(bundle["overlays_dir"].glob("*.png"))
        assert len(overlay_pngs) == 1
        overlay_img = cv2.imread(str(overlay_pngs[0]), cv2.IMREAD_COLOR)
        assert overlay_img is not None
        assert overlay_img.shape[:2] == (360, 600)

    def test_standalone_renderers_and_cqoffline_coercion(self, tmp_path: Path) -> None:
        members = [
            MemberInput(
                id="S_STR",
                member_type="slab",
                qty=1,
                lx_m="4.0m",
                ly_m="5.0m",
                thickness_m="150mm",
                main_bar_dia_mm=10,
                main_spacing_m="150mm",
                dist_bar_dia_mm=8,
                dist_spacing_m="200mm",
            )
        ]
        mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")
        boq = calculate_project_boq(members, mix)
        signoff = ManualSignOffRecord(
            job_id="j2",
            signed_by="qa@example.com",
            snapshot_sha256="abc123" * 10 + "abcd",
        )

        bundle = build_cqoffline_bundle("j2", {"title": "Test"}, mix, members, boq, signoff)
        assert bundle["members"][0]["member_type"] == "SLAB"
        assert bundle["members"][0]["lx_m"] == pytest.approx(4.0)
        assert bundle["members"][0]["thickness_m"] == pytest.approx(0.15)
        assert bundle["members"][0]["main_spacing_m"] == pytest.approx(0.15)

        bbs_path = render_bbs_csv(boq, tmp_path / "standalone_bbs.csv")
        boq_path = render_boq_csv(boq, tmp_path / "standalone_boq.csv")
        pdf_path = render_boq_pdf(
            boq,
            {"project_name": "Standalone PDF"},
            signoff,
            BaselineVerificationReport(passed=True, stage5_unlocked=True, checked_members=1),
            tmp_path / "standalone.pdf",
        )
        assert bbs_path.is_file()
        assert boq_path.is_file()
        assert pdf_path.read_bytes().startswith(b"%PDF-")

        page = _make_sample_page(tmp_path, "sheet.png", 1)
        rows = [
            InternalRowState(
                row_id="ok1",
                source_file="sheet.png",
                page_number=1,
                element_type=ElementType.BEAM,
                mark="B1",
                manual_review_status="VERIFIED",
                status_flag=StatusFlag.OK,
                bbox_px=BBoxPx(x0=20.0, y0=20.0, x1=150.0, y1=80.0),
            ),
            InternalRowState(
                row_id="rev1",
                source_file="sheet.png",
                page_number=1,
                element_type=ElementType.COLUMN,
                mark="C1",
                manual_review_status="NEEDS_HUMAN_REVIEW",
                status_flag=StatusFlag.REVIEW_DIMENSION,
                bbox_px=BBoxPx(x0=180.0, y0=20.0, x1=320.0, y1=80.0),
            ),
            InternalRowState(
                row_id="exc1",
                source_file="sheet.png",
                page_number=1,
                element_type=ElementType.SLAB,
                mark="S1",
                manual_review_status="EXCLUDED",
                status_flag=StatusFlag.OK,
                bbox_px=BBoxPx(x0=350.0, y0=20.0, x1=490.0, y1=80.0),
            ),
        ]
        overlays = render_audit_overlays(rows, {("sheet.png", 1): page}, tmp_path / "overlays")
        assert len(overlays) == 1
        assert overlays[0].is_file()


def test_stage5_blocks_fatal_boq_warnings_and_allows_harmless_warnings(tmp_path: Path) -> None:
    ctx = _run_verified_stage4_pipeline(tmp_path)

    for fatal_code in ("INVALID_DIMENSION", "NON_POSITIVE_QTY", "INVALID_SPACING_OR_DIA"):
        bad_boq = calculate_project_boq(ctx["members"], ctx["mix_config"])
        bad_boq.warnings.append(fatal_code)
        with pytest.raises(Stage5ExportBlockedError, match=fatal_code):
            assert_stage5_unlocked(
                ctx["rows"], ctx["signoff"], ctx["baseline_report"], boq_result=bad_boq
            )
        out_dir = tmp_path / f"blocked_{fatal_code}"
        with pytest.raises(Stage5ExportBlockedError, match=fatal_code):
            export_stage5_bundle(
                job_id="job-fatal",
                rows=ctx["rows"],
                members=ctx["members"],
                mix_config=ctx["mix_config"],
                boq_result=bad_boq,
                signoff=ctx["signoff"],
                baseline_report=ctx["baseline_report"],
                advisory_report=ctx["advisory"],
                output_dir=out_dir,
            )
        assert not (out_dir / "boq_report.pdf").exists()

    # Harmless warnings such as SNAPPED_DIA_* and ZERO_NET_RIB_DEPTH must remain allowed
    ok_boq = calculate_project_boq(ctx["members"], ctx["mix_config"])
    ok_boq.warnings.extend(["SNAPPED_DIA_15_TO_16", "ZERO_NET_RIB_DEPTH"])
    assert_stage5_unlocked(
        ctx["rows"], ctx["signoff"], ctx["baseline_report"], boq_result=ok_boq
    )


def test_cqoffline_coerces_string_dia_mm_with_suffix() -> None:
    members = [
        MemberInput(
            id="B_STR",
            member_type="beam",
            qty=1,
            width_m="230mm",
            depth_m="450mm",
            length_m="4.0m",
            top_bar_count=2,
            top_bar_dia_mm="16 mm",
            bottom_bar_count=3,
            bottom_bar_dia_mm="15.5MM",
            stirrup_dia_mm="8mm",
            stirrup_spacing_m="150mm",
        )
    ]
    mix = MixConfig(concrete_grade="M25", steel_grade="Fe500")
    boq = calculate_project_boq(members, mix)
    signoff = ManualSignOffRecord(
        job_id="j_str",
        signed_by="qa@example.com",
        snapshot_sha256="a" * 64,
    )
    bundle = build_cqoffline_bundle("j_str", {"title": "DiaSuffix"}, mix, members, boq, signoff)
    assert bundle["members"][0]["top_bar_dia_mm"] == 16
    assert bundle["members"][0]["bottom_bar_dia_mm"] == 16
    assert bundle["members"][0]["stirrup_dia_mm"] == 8

