from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import cv2
import ezdxf
import numpy as np
import pytest
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import run_pipeline  # noqa: E402
from app.models import CSV_COLUMNS  # noqa: E402


def _write_sample_dxf(path: Path, line_text: str = "B1 230x450mm M25 Fe500 2-16mm 2L-8mm@150mm") -> Path:
    """Create a real DXF file with a schedule table grid and MTEXT/TEXT entries."""
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    # Draw a 2x4 schedule table grid in DXF coordinates (Y-up)
    x_cols = [0.0, 200.0, 400.0, 600.0, 800.0]
    y_rows = [200.0, 260.0, 320.0]
    for y in y_rows:
        msp.add_line((x_cols[0], y), (x_cols[-1], y))
    for x in x_cols:
        msp.add_line((x, y_rows[0]), (x, y_rows[-1]))

    msp.add_text("BEAM SCHEDULE", dxfattribs={"insert": (20.0, 345.0), "height": 14.0})
    msp.add_text(
        "ALL DIMENSIONS IN MM. CONCRETE M25, STEEL Fe500",
        dxfattribs={"insert": (20.0, 380.0), "height": 10.0},
    )
    msp.add_text(line_text, dxfattribs={"insert": (20.0, 225.0), "height": 12.0})
    # Framing plan tag outside the table
    msp.add_text("B1", dxfattribs={"insert": (200.0, 80.0), "height": 12.0})
    msp.add_line((50.0, 50.0), (500.0, 50.0))
    msp.add_line((50.0, 120.0), (500.0, 120.0))

    stream = io.StringIO()
    doc.write(stream)
    path.write_bytes(stream.getvalue().encode("utf-8"))
    return path


def _write_sample_png(path: Path) -> Path:
    img = np.full((800, 800, 3), 255, dtype=np.uint8)
    for coord in range(120, 681, 80):
        cv2.line(img, (120, coord), (680, coord), (0, 0, 0), 2)
        cv2.line(img, (coord, 120), (coord, 680), (0, 0, 0), 2)
    pil_img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    pil_img.save(path, format="PNG", dpi=(300, 300))
    return path


class TestPauseForReviewCLI:
    def test_pause_for_review_creates_20col_csv_and_checkpoint_from_dxf_png_packet(
        self, tmp_path: Path
    ) -> None:
        in_dir = tmp_path / "drawings"
        in_dir.mkdir()
        _write_sample_dxf(in_dir / "beam_packet.dxf")
        _write_sample_png(in_dir / "framing_scan.png")

        out_dir = tmp_path / "pause_out"
        rc = run_pipeline.main(
            ["--pause-for-review", str(in_dir), "--output-dir", str(out_dir)]
        )
        assert rc == 0

        review_csv = out_dir / "takeoff_review.csv"
        ckpt_path = out_dir / "stage2_checkpoint.json"
        assert review_csv.is_file()
        assert ckpt_path.is_file()

        with review_csv.open("r", encoding="utf-8", newline="") as f:
            reader = list(csv.DictReader(f))
            f.seek(0)
            header = next(csv.reader(f))
        assert tuple(header) == CSV_COLUMNS
        assert len(reader) >= 1
        assert any(r["mark"] == "B1" for r in reader)

        ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
        assert ckpt["status"] == "AWAITING_MANUAL_VERIFICATION"
        assert len(ckpt["rows"]) == len(reader)
        assert len(ckpt["pages"]) >= 2
        assert "is_code_warnings" in ckpt


class TestResumeFromCsvCLI:
    def test_resume_rejects_missing_or_blank_user(self, tmp_path: Path) -> None:
        in_dir = tmp_path / "drawings"
        in_dir.mkdir()
        _write_sample_dxf(in_dir / "beam_packet.dxf")
        pause_dir = tmp_path / "pause_out"
        assert run_pipeline.main(["--pause-for-review", str(in_dir), "--output-dir", str(pause_dir)]) == 0

        csv_path = pause_dir / "takeoff_review.csv"
        out_no_user = tmp_path / "resume_no_user"
        rc_missing = run_pipeline.main(
            ["--resume-from-csv", str(csv_path), "--output-dir", str(out_no_user)]
        )
        assert rc_missing != 0
        assert not (out_no_user / "boq_report.pdf").exists()

        out_blank_user = tmp_path / "resume_blank_user"
        rc_blank = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "   ",
                "--output-dir",
                str(out_blank_user),
            ]
        )
        assert rc_blank != 0
        assert not (out_blank_user / "boq_report.pdf").exists()

    def test_resume_rejects_unresolved_rows_without_emitting_stage5(self, tmp_path: Path) -> None:
        in_dir = tmp_path / "drawings"
        in_dir.mkdir()
        _write_sample_dxf(in_dir / "beam_packet.dxf")
        pause_dir = tmp_path / "pause_out"
        assert run_pipeline.main(["--pause-for-review", str(in_dir), "--output-dir", str(pause_dir)]) == 0

        # Takeoff rows from offline fallback start with NEEDS_HUMAN_REVIEW
        out_dir = tmp_path / "resume_unverified"
        rc = run_pipeline.main(
            [
                "--resume-from-csv",
                str(pause_dir / "takeoff_review.csv"),
                "--user",
                "engineer@example.com",
                "--output-dir",
                str(out_dir),
            ]
        )
        assert rc != 0
        assert not (out_dir / "boq_report.pdf").exists()
        assert not (out_dir / "bbs.csv").exists()
        assert not list(out_dir.glob("*.cqoffline.json"))

    def test_resume_end_to_end_after_manual_csv_verification_with_checkpoint_preservation(
        self, tmp_path: Path
    ) -> None:
        in_dir = tmp_path / "drawings"
        in_dir.mkdir()
        _write_sample_dxf(in_dir / "beam_packet.dxf")
        pause_dir = tmp_path / "pause_out"
        assert run_pipeline.main(["--pause-for-review", str(in_dir), "--output-dir", str(pause_dir)]) == 0

        csv_path = pause_dir / "takeoff_review.csv"
        ckpt_path = pause_dir / "stage2_checkpoint.json"

        # Simulate human engineer reviewing & completing the CSV row(s)
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) >= 1
        for idx, row in enumerate(rows):
            if idx == 0:
                row["width"] = "230mm"
                row["depth_or_thick"] = "450mm"
                row["span_or_length"] = "4.5m"
                row["breadth"] = "150mm"
                row["plan_count"] = "2"
                row["concrete_grade"] = "M25"
                row["steel_grade"] = "Fe500"
                row["main_rebar_spec"] = "2-16mm top, 3-16mm bot"
                row["stirrup_or_tie_spec"] = "2L 8mm @ 150mm"
                row["status_flag"] = "OK"
                row["manual_review_status"] = "VERIFIED"
            else:
                row["manual_review_status"] = "EXCLUDED"

        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

        stage5_dir = tmp_path / "stage5_out"
        rc = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--checkpoint",
                str(ckpt_path),
                "--concrete-grade",
                "M25",
                "--steel-grade",
                "Fe500",
                "--output-dir",
                str(stage5_dir),
            ]
        )
        assert rc == 0

        assert (stage5_dir / "takeoff_verified.csv").is_file()
        assert (stage5_dir / "bbs.csv").is_file()
        assert (stage5_dir / "boq.csv").is_file()
        assert (stage5_dir / "boq_report.pdf").read_bytes().startswith(b"%PDF-")
        assert (stage5_dir / "audit.json").is_file()
        assert (stage5_dir / "baseline_report.json").is_file()
        assert (stage5_dir / "advisory.md").is_file()
        offline_files = list(stage5_dir.glob("*.cqoffline.json"))
        assert len(offline_files) == 1
        offline = json.loads(offline_files[0].read_text(encoding="utf-8"))
        assert offline["requires_web_resignoff"] is False
        assert offline["signed_by"] == "engineer@example.com"

        # Checkpoint pages & bbox_px preserved -> overlay PNG emitted with drawn annotations
        overlays = list((stage5_dir / "audit_overlays").glob("*.png"))
        assert len(overlays) >= 1
        ckpt_data = json.loads(ckpt_path.read_text(encoding="utf-8"))
        orig_img = cv2.imread(ckpt_data["pages"][0]["image_path"], cv2.IMREAD_COLOR)
        overlay_img = cv2.imread(str(overlays[0]), cv2.IMREAD_COLOR)
        assert orig_img is not None and overlay_img is not None
        assert not np.array_equal(orig_img, overlay_img)

        baseline = json.loads((stage5_dir / "baseline_report.json").read_text(encoding="utf-8"))
        assert baseline["passed"] is True
        assert baseline["stage5_unlocked"] is True

    def test_resume_honors_checkpoint_required_warnings_and_subprocess_cli(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "takeoff_review.csv"
        row = {
            "row_id": "r1",
            "source_file": "sheet.dxf",
            "page_number": "1",
            "sheet_role": "SCHEDULE",
            "element_type": "BEAM",
            "mark": "B1",
            "zone_or_level": "L1",
            "width": "230mm",
            "depth_or_thick": "450mm",
            "span_or_length": "4.5m",
            "breadth": "150mm",
            "plan_count": "1",
            "concrete_grade": "M25",
            "steel_grade": "Fe500",
            "main_rebar_spec": "2-16mm top, 3-16mm bot",
            "dist_or_sec_rebar_spec": "",
            "stirrup_or_tie_spec": "2L 8mm @ 150mm",
            "source_unit": "mm",
            "status_flag": "OK",
            "manual_review_status": "VERIFIED",
        }
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerow(row)

        ckpt_path = tmp_path / "stage2_checkpoint.json"
        ckpt_path.write_text(
            json.dumps(
                {
                    "packet_id": "pkt-warn",
                    "status": "AWAITING_MANUAL_VERIFICATION",
                    "rows": [],
                    "pages": [],
                    "is_code_warnings": ["IS 456: Verify lap splice zone"],
                }
            ),
            encoding="utf-8",
        )

        blocked_dir = tmp_path / "blocked_warn"
        rc_blocked = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--output-dir",
                str(blocked_dir),
            ]
        )
        assert rc_blocked != 0
        assert not (blocked_dir / "boq_report.pdf").exists()

        ok_dir = tmp_path / "ok_warn"
        proc = subprocess.run(
            [
                sys.executable,
                str(BACKEND_DIR / "run_pipeline.py"),
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--acknowledge-warning",
                "IS 456: Verify lap splice zone",
                "--concrete-grade",
                "M25",
                "--steel-grade",
                "Fe500",
                "--output-dir",
                str(ok_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert (ok_dir / "boq_report.pdf").is_file()
        assert (ok_dir / "pkt-warn.cqoffline.json").is_file()

    def test_resume_blocks_when_review_flag_unacknowledged_and_allows_with_flag(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "flagged_review.csv"
        row = {
            "row_id": "r1",
            "source_file": "sheet.dxf",
            "page_number": "1",
            "sheet_role": "SCHEDULE",
            "element_type": "BEAM",
            "mark": "B1",
            "zone_or_level": "L1",
            "width": "230mm",
            "depth_or_thick": "450mm",
            "span_or_length": "4.5m",
            "breadth": "150mm",
            "plan_count": "1",
            "concrete_grade": "M25",
            "steel_grade": "Fe500",
            "main_rebar_spec": "2-16mm top, 3-16mm bot",
            "dist_or_sec_rebar_spec": "",
            "stirrup_or_tie_spec": "2L 8mm @ 150mm",
            "source_unit": "mm",
            "status_flag": "REVIEW_DIMENSION",
            "manual_review_status": "VERIFIED",
        }
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerow(row)

        out_blocked = tmp_path / "blocked"
        rc_blocked = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--output-dir",
                str(out_blocked),
            ]
        )
        assert rc_blocked != 0
        assert not (out_blocked / "boq_report.pdf").exists()

        out_allowed = tmp_path / "allowed"
        rc_allowed = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--allow-review-ack",
                "--concrete-grade",
                "M25",
                "--steel-grade",
                "Fe500",
                "--output-dir",
                str(out_allowed),
            ]
        )
        assert rc_allowed == 0
        assert (out_allowed / "boq_report.pdf").is_file()

    def test_resume_blocks_stage5_if_stage4c_fails_on_m15_rcc(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "m15_verified.csv"
        row = {
            "row_id": "r_m15",
            "source_file": "sheet.dxf",
            "page_number": "1",
            "sheet_role": "SCHEDULE",
            "element_type": "BEAM",
            "mark": "B1",
            "zone_or_level": "L1",
            "width": "230mm",
            "depth_or_thick": "450mm",
            "span_or_length": "4.5m",
            "breadth": "150mm",
            "plan_count": "1",
            "concrete_grade": "M15",
            "steel_grade": "Fe500",
            "main_rebar_spec": "2-16mm top, 3-16mm bot",
            "dist_or_sec_rebar_spec": "",
            "stirrup_or_tie_spec": "2L 8mm @ 150mm",
            "source_unit": "mm",
            "status_flag": "OK",
            "manual_review_status": "VERIFIED",
        }
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerow(row)

        out_dir = tmp_path / "m15_out"
        rc = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "engineer@example.com",
                "--output-dir",
                str(out_dir),
            ]
        )
        assert rc != 0
        assert not (out_dir / "boq_report.pdf").exists()
        assert not (out_dir / "bbs.csv").exists()
        assert not list(out_dir.glob("*.cqoffline.json"))

    def test_resume_blocks_forged_ok_verified_csv_with_bad_missing_or_bare_dims(
        self, tmp_path: Path
    ) -> None:
        cases = [
            ("bad_dim", {"width": "bad_dim", "source_unit": "mm"}),
            ("blank_width", {"width": "", "source_unit": "mm"}),
            ("bare_no_unit", {"width": "250", "source_unit": ""}),
        ]
        for label, overrides in cases:
            csv_path = tmp_path / f"{label}.csv"
            row = {
                "row_id": f"r_{label}",
                "source_file": "sheet.dxf",
                "page_number": "1",
                "sheet_role": "SCHEDULE",
                "element_type": "BEAM",
                "mark": "B1",
                "zone_or_level": "L1",
                "width": "230mm",
                "depth_or_thick": "450mm",
                "span_or_length": "4.5m",
                "breadth": "150mm",
                "plan_count": "1",
                "concrete_grade": "M25",
                "steel_grade": "Fe500",
                "main_rebar_spec": "2-16mm top, 3-16mm bot",
                "dist_or_sec_rebar_spec": "",
                "stirrup_or_tie_spec": "2L 8mm @ 150mm",
                "source_unit": "mm",
                "status_flag": "OK",
                "manual_review_status": "VERIFIED",
            }
            row.update(overrides)
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
                writer.writeheader()
                writer.writerow(row)

            out_dir = tmp_path / f"out_{label}"
            rc = run_pipeline.main(
                [
                    "--resume-from-csv",
                    str(csv_path),
                    "--user",
                    "engineer@example.com",
                    "--output-dir",
                    str(out_dir),
                ]
            )
            assert rc != 0
            assert not (out_dir / "boq_report.pdf").exists()
            assert not (out_dir / "bbs.csv").exists()
            assert not list(out_dir.glob("*.cqoffline.json"))

    def test_resume_records_csv_edit_diffs_in_audit_json(self, tmp_path: Path) -> None:
        in_dir = tmp_path / "drawings"
        in_dir.mkdir()
        _write_sample_dxf(in_dir / "beam_packet.dxf")
        pause_dir = tmp_path / "pause_out"
        assert run_pipeline.main(["--pause-for-review", str(in_dir), "--output-dir", str(pause_dir)]) == 0

        csv_path = pause_dir / "takeoff_review.csv"
        ckpt_path = pause_dir / "stage2_checkpoint.json"
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) >= 1

        orig_row0 = dict(rows[0])
        rows[0]["width"] = "300mm"
        rows[0]["depth_or_thick"] = "500mm"
        rows[0]["span_or_length"] = "5.0m"
        rows[0]["breadth"] = "150mm"
        rows[0]["plan_count"] = "2"
        rows[0]["concrete_grade"] = "M25"
        rows[0]["steel_grade"] = "Fe500"
        rows[0]["main_rebar_spec"] = "2-16mm top, 3-16mm bot"
        rows[0]["stirrup_or_tie_spec"] = "2L 8mm @ 150mm"
        rows[0]["status_flag"] = "OK"
        rows[0]["manual_review_status"] = "VERIFIED"
        for r in rows[1:]:
            r["manual_review_status"] = "EXCLUDED"

        # Add a manual CSV row as well
        rows.append(
            {
                "row_id": "manual_extra_1",
                "source_file": orig_row0["source_file"],
                "page_number": "1",
                "sheet_role": "SCHEDULE",
                "element_type": "BEAM",
                "mark": "B_ADD",
                "zone_or_level": "L1",
                "width": "230mm",
                "depth_or_thick": "450mm",
                "span_or_length": "4.0m",
                "breadth": "150mm",
                "plan_count": "1",
                "concrete_grade": "M25",
                "steel_grade": "Fe500",
                "main_rebar_spec": "2-16mm top, 3-16mm bot",
                "dist_or_sec_rebar_spec": "",
                "stirrup_or_tie_spec": "2L 8mm @ 150mm",
                "source_unit": "mm",
                "status_flag": "OK",
                "manual_review_status": "VERIFIED",
            }
        )

        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

        stage5_dir = tmp_path / "stage5_diff"
        rc = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "auditor@example.com",
                "--checkpoint",
                str(ckpt_path),
                "--output-dir",
                str(stage5_dir),
            ]
        )
        assert rc == 0
        audit = json.loads((stage5_dir / "audit.json").read_text(encoding="utf-8"))
        entries = audit["edit_audit_entries"]
        assert len(entries) >= 2
        assert any(
            e["row_id"] == orig_row0["row_id"]
            and e["field_name"] == "width"
            and e["new_val"] == "300mm"
            and e["edited_by"] == "auditor@example.com"
            for e in entries
        )
        assert any(
            e["row_id"] == "manual_extra_1"
            and e["field_name"] == "__row_added__"
            and e["edited_by"] == "auditor@example.com"
            for e in entries
        )

    def test_pause_disambiguates_duplicate_basenames_and_cli_exposes_mix_options(
        self, tmp_path: Path
    ) -> None:
        # 1. Nested duplicate basenames across subdirectories
        sub_a = tmp_path / "pkt" / "tower_a"
        sub_b = tmp_path / "pkt" / "tower_b"
        sub_a.mkdir(parents=True)
        sub_b.mkdir(parents=True)
        _write_sample_dxf(sub_a / "beam.dxf", "B1 230x450mm M25 Fe500 2-16mm 2L-8mm@150mm")
        _write_sample_dxf(sub_b / "beam.dxf", "B2 300x500mm M25 Fe500 2-16mm 2L-8mm@150mm")

        pause_dir = tmp_path / "pause_nested"
        rc_pause = run_pipeline.main(
            ["--pause-for-review", str(tmp_path / "pkt"), "--output-dir", str(pause_dir)]
        )
        assert rc_pause == 0
        ckpt = json.loads((pause_dir / "stage2_checkpoint.json").read_text(encoding="utf-8"))
        source_files = {p["source_file"] for p in ckpt["pages"]}
        assert len(source_files) == 2
        assert any("tower_a" in sf for sf in source_files)
        assert any("tower_b" in sf for sf in source_files)

        # 2. --mix-mode design & --cement-kg-per-m3 CLI options
        csv_path = tmp_path / "mix_cli.csv"
        row = {
            "row_id": "r_mix",
            "source_file": "sheet.dxf",
            "page_number": "1",
            "sheet_role": "SCHEDULE",
            "element_type": "BEAM",
            "mark": "B1",
            "zone_or_level": "L1",
            "width": "230mm",
            "depth_or_thick": "450mm",
            "span_or_length": "4.5m",
            "breadth": "150mm",
            "plan_count": "1",
            "concrete_grade": "M25",
            "steel_grade": "Fe500",
            "main_rebar_spec": "2-16mm top, 3-16mm bot",
            "dist_or_sec_rebar_spec": "",
            "stirrup_or_tie_spec": "2L 8mm @ 150mm",
            "source_unit": "mm",
            "status_flag": "OK",
            "manual_review_status": "VERIFIED",
        }
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerow(row)

        out_design = tmp_path / "out_design"
        rc_design = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "eng@example.com",
                "--mix-mode",
                "design",
                "--cement-kg-per-m3",
                "380",
                "--output-dir",
                str(out_design),
            ]
        )
        assert rc_design == 0
        cq = json.loads(next(out_design.glob("*.cqoffline.json")).read_text(encoding="utf-8"))
        assert cq["mix_config"]["mode"] == "design"
        assert cq["mix_config"]["cement_kg_per_m3"] == pytest.approx(380.0)

        out_custom = tmp_path / "out_custom"
        rc_custom = run_pipeline.main(
            [
                "--resume-from-csv",
                str(csv_path),
                "--user",
                "eng@example.com",
                "--mix-mode",
                "custom",
                "--bags-per-m3",
                "8.5",
                "--output-dir",
                str(out_custom),
            ]
        )
        assert rc_custom == 0
        cq_c = json.loads(next(out_custom.glob("*.cqoffline.json")).read_text(encoding="utf-8"))
        assert cq_c["mix_config"]["mode"] == "custom"
        assert cq_c["mix_config"]["bags_per_m3"] == pytest.approx(8.5)

