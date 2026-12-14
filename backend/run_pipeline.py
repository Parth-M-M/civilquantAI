"""CivilQuant CLI orchestrator for Stage 0-2 pause-for-review and Stage 3-5 resume-from-csv."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import MixConfig  # noqa: E402
from app.calc_verifier import run_verified_calculation_loop  # noqa: E402
from app.calculator_ai import generate_advisory_report  # noqa: E402
from app.classifier import detect_table_regions, resolve_sheet_defaults  # noqa: E402
from app.exporter import (  # noqa: E402
    Stage5ExportBlockedError,
    assert_stage5_unlocked,
    export_stage5_bundle,
)
from app.extractor_vlm import extract_packet_stage1  # noqa: E402
from app.ingest import IngestError, ingest_packet  # noqa: E402
from app.manual_review import (  # noqa: E402
    ManualEditAuditEntry,
    SignOffGateError,
    export_review_csv,
    import_review_csv,
    sign_off_review,
    sync_signoff_from_calc_verifier,
    to_calc_signoff_state,
)
from app.models import (  # noqa: E402
    CSV_COLUMNS,
    InternalRowState,
    NormalizedPage,
    SheetRole,
    StatusFlag,
)
from app.normalizer import normalize_stage2a  # noqa: E402
from app.rebar_parser import parse_verified_rows_to_members  # noqa: E402
from app.validator import validate_stage2a_rows  # noqa: E402
from app.verifier_ai import verify_rows_stage2b  # noqa: E402

_SUPPORTED_DIR_EXTS: frozenset[str] = frozenset(
    {".pdf", ".dxf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
)


def _collect_input_files(input_paths: list[Path]) -> list[Path]:
    collected: list[Path] = []
    for raw_path in input_paths:
        path = Path(raw_path)
        if not path.exists():
            raise FileNotFoundError(f"Input path does not exist: {path}")
        if path.is_dir():
            dir_files = sorted(
                p
                for p in path.rglob("*")
                if p.is_file() and p.suffix.lower() in _SUPPORTED_DIR_EXTS
            )
            collected.extend(dir_files)
        else:
            collected.append(path)
    if not collected:
        raise ValueError("No supported drawing files found in input paths.")
    return collected


def _disambiguate_source_names(
    file_paths: list[Path],
    input_paths: list[Path],
) -> list[str]:
    """Build collision-free single-segment source_file names for nested/duplicate inputs."""
    from collections import Counter

    name_counts = Counter(fp.name.lower() for fp in file_paths)
    dir_roots = [Path(p).resolve() for p in input_paths if Path(p).is_dir()]
    seen_lower: set[str] = set()
    resolved_names: list[str] = []

    for fp in file_paths:
        if name_counts[fp.name.lower()] == 1 and fp.name.lower() not in seen_lower:
            seen_lower.add(fp.name.lower())
            resolved_names.append(fp.name)
            continue

        fp_resolved = fp.resolve()
        candidate = fp.name
        for root in dir_roots:
            if fp_resolved.is_relative_to(root):
                rel_parts = fp_resolved.relative_to(root).parts
                if len(rel_parts) > 1:
                    candidate = "__".join(rel_parts)
                break
        if candidate == fp.name and fp.parent.name:
            candidate = f"{fp.parent.name}__{fp.name}"

        stem = Path(candidate).stem
        suffix = Path(candidate).suffix
        unique = candidate
        counter = 2
        while unique.lower() in seen_lower:
            unique = f"{stem}__{counter}{suffix}"
            counter += 1
        seen_lower.add(unique.lower())
        resolved_names.append(unique)

    return resolved_names


def _build_csv_edit_audit_entries(
    preserve_rows: list[InternalRowState],
    imported_rows: list[InternalRowState],
    edited_by: str,
    job_id: str,
) -> list[ManualEditAuditEntry]:
    """Diff imported CSV rows against Stage 2 checkpoint rows into audit entries."""
    if not preserve_rows:
        return []

    prev_by_id = {r.row_id: r for r in preserve_rows}
    curr_by_id = {r.row_id: r for r in imported_rows}
    entries: list[ManualEditAuditEntry] = []

    for row in imported_rows:
        prev = prev_by_id.get(row.row_id)
        if prev is None:
            entries.append(
                ManualEditAuditEntry(
                    job_id=job_id,
                    row_id=row.row_id,
                    field_name="__row_added__",
                    old_val="",
                    new_val=json.dumps(row.to_csv_dict(), sort_keys=True),
                    edited_by=edited_by,
                )
            )
            continue

        old_dict = prev.to_csv_dict()
        new_dict = row.to_csv_dict()
        for col in CSV_COLUMNS:
            if old_dict[col] != new_dict[col]:
                entries.append(
                    ManualEditAuditEntry(
                        job_id=job_id,
                        row_id=row.row_id,
                        field_name=col,
                        old_val=old_dict[col],
                        new_val=new_dict[col],
                        edited_by=edited_by,
                    )
                )

    for prev in preserve_rows:
        if prev.row_id not in curr_by_id:
            entries.append(
                ManualEditAuditEntry(
                    job_id=job_id,
                    row_id=prev.row_id,
                    field_name="__row_removed__",
                    old_val=json.dumps(prev.to_csv_dict(), sort_keys=True),
                    new_val="",
                    edited_by=edited_by,
                )
            )

    return entries


def run_pause_for_review(input_paths: list[Path], output_dir: Path) -> dict[str, Any]:
    """Run Stages 0-2 offline and emit takeoff_review.csv + stage2_checkpoint.json."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    file_paths = _collect_input_files(input_paths)
    source_names = _disambiguate_source_names(file_paths, input_paths)
    files_payload: list[tuple[str, bytes, SheetRole | None]] = [
        (src_name, fp.read_bytes(), None)
        for src_name, fp in zip(source_names, file_paths)
    ]

    packet = ingest_packet(files_payload, out_dir / "ingest_pages")
    pages_by_key: dict[tuple[str, int], NormalizedPage] = {
        (page.source_file, page.page_number): page for page in packet.pages
    }

    table_regions_by_page = {
        key: detect_table_regions(page) for key, page in pages_by_key.items()
    }
    sheet_defaults_by_page = {
        key: resolve_sheet_defaults(page) for key, page in pages_by_key.items()
    }

    stage1_rows, stage1_warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page=table_regions_by_page,
        vlm_gateway=None,
        checkpoint_dir=out_dir / "checkpoints",
    )
    norm_rows, unit_votes, norm_warnings = normalize_stage2a(
        stage1_rows,
        sheet_defaults=sheet_defaults_by_page,
    )
    validation = validate_stage2a_rows(norm_rows)
    verified_rows, verif_report = verify_rows_stage2b(
        validation.rows,
        validation,
        pages_by_key=pages_by_key,
        vlm_gateway=None,
    )

    review_csv_path = export_review_csv(verified_rows, out_dir / "takeoff_review.csv")
    checkpoint_path = out_dir / "stage2_checkpoint.json"
    checkpoint_payload = {
        "schema_version": "1.0",
        "status": "AWAITING_MANUAL_VERIFICATION",
        "packet_id": packet.packet_id,
        "rows": [row.model_dump(mode="json") for row in verified_rows],
        "pages": [page.model_dump(mode="json") for page in packet.pages],
        "is_code_warnings": list(verif_report.is_code_warnings),
        "unit_votes": unit_votes,
        "stage1_warnings": stage1_warnings,
        "stage2_warnings": norm_warnings,
        "verifier_report": verif_report.model_dump(mode="json"),
        "review_csv_path": str(review_csv_path),
    }
    checkpoint_path.write_text(json.dumps(checkpoint_payload, indent=2), encoding="utf-8")

    flagged_count = sum(
        1 for r in verified_rows if r.manual_review_status == "NEEDS_HUMAN_REVIEW"
    )
    return {
        "status": "AWAITING_MANUAL_VERIFICATION",
        "packet_id": packet.packet_id,
        "review_csv_path": str(review_csv_path),
        "checkpoint_path": str(checkpoint_path),
        "row_count": len(verified_rows),
        "flagged_count": flagged_count,
        "is_code_warnings": list(verif_report.is_code_warnings),
    }


def _load_checkpoint_context(
    csv_path: Path,
    checkpoint_path: Path | None,
) -> tuple[list[InternalRowState], dict[tuple[str, int], NormalizedPage], list[str], str]:
    resolved_ckpt: Path | None = None
    if checkpoint_path is not None:
        resolved_ckpt = Path(checkpoint_path)
        if not resolved_ckpt.is_file():
            raise FileNotFoundError(f"Checkpoint file not found: {resolved_ckpt}")
    else:
        default_ckpt = csv_path.parent / "stage2_checkpoint.json"
        if default_ckpt.is_file():
            resolved_ckpt = default_ckpt

    if resolved_ckpt is None:
        return [], {}, [], csv_path.stem

    data = json.loads(resolved_ckpt.read_text(encoding="utf-8"))
    preserve_rows = [InternalRowState.model_validate(r) for r in data.get("rows", [])]
    pages = [NormalizedPage.model_validate(p) for p in data.get("pages", [])]
    pages_by_key = {(p.source_file, p.page_number): p for p in pages}
    is_code_warnings = [
        str(w).strip() for w in data.get("is_code_warnings", []) if str(w).strip()
    ]
    job_id = str(data.get("packet_id") or csv_path.stem).strip() or csv_path.stem
    return preserve_rows, pages_by_key, is_code_warnings, job_id


def run_resume_from_csv(
    csv_path: Path,
    user_email: str,
    output_dir: Path,
    checkpoint_path: Path | None = None,
    acknowledged_warnings: list[str] | None = None,
    mix_config: MixConfig | None = None,
    allow_review_ack: bool = False,
    job_id: str | None = None,
    project_name: str | None = None,
) -> dict[str, Any]:
    """Resume from a verified 20-column CSV, enforce Stage 3+4C gates, and export Stage 5 bundle."""
    signer = user_email.strip() if isinstance(user_email, str) else ""
    if not signer:
        raise ValueError("A non-empty --user email is required for --resume-from-csv.")

    csv_file = Path(csv_path)
    if not csv_file.is_file():
        raise FileNotFoundError(f"Review CSV file not found: {csv_file}")

    preserve_rows, pages_by_key, required_warnings, ckpt_job_id = _load_checkpoint_context(
        csv_file, checkpoint_path
    )
    resolved_job_id = (job_id or "").strip() or ckpt_job_id or "job"

    rows = import_review_csv(csv_file, preserve_rows=preserve_rows)
    effective_ack = [str(w).strip() for w in (acknowledged_warnings or []) if str(w).strip()]
    if allow_review_ack:
        for row in rows:
            if row.manual_review_status.strip().upper() == "VERIFIED" and row.status_flag != StatusFlag.OK:
                token = f"{row.row_id}:{row.status_flag.value}"
                if token not in effective_ack:
                    effective_ack.append(token)

    signoff = sign_off_review(
        rows,
        signed_by=signer,
        job_id=resolved_job_id,
        acknowledged_warnings=effective_ack,
        required_warnings=required_warnings,
    )

    bridge = parse_verified_rows_to_members(rows)
    if not bridge.members:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: no active structural members parsed from verified CSV."
        )

    effective_mix = mix_config if mix_config is not None else MixConfig()
    calc_signoff = to_calc_signoff_state(signoff)
    boq_result, baseline_report, updated_calc_signoff = run_verified_calculation_loop(
        bridge.raw_rows,
        bridge.members,
        effective_mix,
        calc_signoff,
    )
    signoff = sync_signoff_from_calc_verifier(signoff, updated_calc_signoff)
    assert_stage5_unlocked(rows, signoff, baseline_report, boq_result=boq_result)

    audit_entries = _build_csv_edit_audit_entries(
        preserve_rows, rows, edited_by=signer, job_id=resolved_job_id
    )

    advisory_report = generate_advisory_report(
        bridge.members,
        effective_mix,
        boq_result,
        baseline_report,
        ai_gateway=None,
    )
    project_meta: dict[str, Any] = {
        "project_name": (project_name or "").strip() or f"CivilQuant Job {resolved_job_id}",
        "job_id": resolved_job_id,
        "concrete_grade": effective_mix.concrete_grade,
        "steel_grade": effective_mix.steel_grade,
        "is_code_warnings": list(required_warnings),
    }

    artifacts = export_stage5_bundle(
        rows=rows,
        members=bridge.members,
        mix_config=effective_mix,
        boq_result=boq_result,
        signoff=signoff,
        baseline_report=baseline_report,
        output_dir=Path(output_dir),
        job_id=resolved_job_id,
        advisory_report=advisory_report,
        project_meta=project_meta,
        audit_entries=audit_entries,
        pages_by_key=pages_by_key,
    )

    return {
        "status": "COMPLETED",
        "job_id": resolved_job_id,
        "signoff": signoff,
        "baseline_report": baseline_report,
        "boq_result": boq_result,
        "advisory_report": advisory_report,
        "artifacts": artifacts,
        "rebar_warnings": bridge.warnings,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description="CivilQuant offline blueprint-to-BOQ pause/resume CLI.",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--pause-for-review",
        nargs="+",
        type=Path,
        metavar="PATH",
        help="Drawing files or directories to ingest and stop at Stage 3 review CSV.",
    )
    mode_group.add_argument(
        "--resume-from-csv",
        type=Path,
        metavar="CSV_PATH",
        help="Verified 20-column CSV path to sign off and run Stage 4-5 exports.",
    )
    parser.add_argument(
        "--user",
        type=str,
        default="",
        help="Reviewer email required for --resume-from-csv Stage 3 sign-off.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("civilquant_output"),
        help="Output directory for Stage 2 checkpoint/CSV or Stage 5 bundle.",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Optional stage2_checkpoint.json path to preserve bbox_px, metadata, and pages.",
    )
    parser.add_argument(
        "--acknowledge-warning",
        action="append",
        default=[],
        help="Warning text or row_id:STATUS_FLAG token to acknowledge during sign-off.",
    )
    parser.add_argument(
        "--allow-review-ack",
        action="store_true",
        help="Acknowledge blocking REVIEW_* flags on rows explicitly marked VERIFIED in CSV.",
    )
    parser.add_argument(
        "--mix-mode",
        type=str,
        default="nominal_m20",
        help="Concrete mix mode: nominal_m20, design, or custom (default: nominal_m20).",
    )
    parser.add_argument(
        "--cement-kg-per-m3",
        type=float,
        default=None,
        help="Cement dosage (kg/m3) used when --mix-mode is design.",
    )
    parser.add_argument(
        "--bags-per-m3",
        type=float,
        default=None,
        help="Cement bags per m3 used when --mix-mode is custom.",
    )
    parser.add_argument(
        "--concrete-grade",
        type=str,
        default="M20",
        help="Default concrete grade for MixConfig (default: M20).",
    )
    parser.add_argument(
        "--steel-grade",
        type=str,
        default="Fe415",
        help="Default steel grade for MixConfig (default: Fe415).",
    )
    parser.add_argument(
        "--wastage-percent",
        type=float,
        default=0.0,
        help="Concrete wastage percentage (default: 0.0).",
    )
    parser.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Optional job identifier for Stage 5 exports.",
    )
    parser.add_argument(
        "--project-name",
        type=str,
        default=None,
        help="Optional project name shown in PDF and .cqoffline.json.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.pause_for_review is not None:
            result = run_pause_for_review(
                input_paths=list(args.pause_for_review),
                output_dir=args.output_dir,
            )
            print(json.dumps(result, indent=2))
            return 0

        if not (args.user or "").strip():
            print(
                "Error: --user <email> is required and must be non-empty when using --resume-from-csv.",
                file=sys.stderr,
            )
            return 2

        mix_config = MixConfig(
            mode=args.mix_mode,
            concrete_grade=args.concrete_grade,
            steel_grade=args.steel_grade,
            wastage_percent=args.wastage_percent,
            cement_kg_per_m3=args.cement_kg_per_m3,
            bags_per_m3=args.bags_per_m3,
        )
        result = run_resume_from_csv(
            csv_path=args.resume_from_csv,
            user_email=args.user,
            output_dir=args.output_dir,
            checkpoint_path=args.checkpoint,
            acknowledged_warnings=list(args.acknowledge_warning),
            mix_config=mix_config,
            allow_review_ack=bool(args.allow_review_ack),
            job_id=args.job_id,
            project_name=args.project_name,
        )
        summary = {
            "status": result["status"],
            "job_id": result["job_id"],
            "snapshot_sha256": result["signoff"].snapshot_sha256,
            "stage5_unlocked": result["baseline_report"].stage5_unlocked,
            "net_wet_m3": result["boq_result"].materials.net_wet_m3,
            "total_net_steel_kg": result["boq_result"].total_net_steel_kg,
            "artifacts": {k: str(v) for k, v in result["artifacts"].items()},
        }
        print(json.dumps(summary, indent=2))
        return 0

    except (
        ValueError,
        FileNotFoundError,
        IngestError,
        SignOffGateError,
        Stage5ExportBlockedError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
