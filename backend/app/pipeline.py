"""DB-backed, disk-checkpointed multi-file job orchestrator across Stages 0-5 and DPDP lifecycle."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import shutil
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.boq_engine import MixConfig
from app.calc_verifier import run_verified_calculation_loop
from app.calculator_ai import generate_advisory_report
from app.classifier import detect_table_regions, resolve_sheet_defaults
from app.cloud_sync import CloudStorageClientProtocol, delete_job_from_gcs
from app.db import (
    ExtractedRow,
    GcsConfig,
    Job,
    JobFile,
    ManualEditAudit,
    SignOffRecordModel,
    User,
)
from app.exporter import Stage5ExportBlockedError, export_stage5_bundle
from app.extractor_vlm import extract_packet_stage1
from app.ingest import (
    MAX_FILE_BYTES,
    MAX_PACKET_BYTES,
    MAX_PACKET_FILES,
    IngestError,
    PathTraversalError,
    _ALLOWED_EXTS,
    _disambiguate_filename,
    ingest_packet,
    sanitize_upload_filename,
)
from app.llm_gateway import (
    AIFailsafeGateway,
    CircuitBreakerRegistry,
    ProviderTransportProtocol,
)
from app.manual_review import (
    ManualEditAuditEntry,
    ManualSignOffRecord,
    add_missing_row,
    approve_row,
    bulk_approve_rows,
    edit_row_fields,
    exclude_row,
    export_review_csv,
    sign_off_review,
    split_bay_row,
    sync_signoff_from_calc_verifier,
    to_calc_signoff_state,
    verify_signoff_gate,
)
from app.models import (
    IngestPacketResult,
    InternalRowState,
    NormalizedPage,
    SheetRole,
    StatusFlag,
    TableRegion,
)
from app.normalizer import normalize_stage2a
from app.rebar_parser import parse_verified_rows_to_members
from app.user_vault import get_active_decrypted_slots, resolve_master_kek
from app.validator import ValidationResult, validate_stage2a_rows
from app.verifier_ai import VerificationReport, verify_rows_stage2b


class JobNotFoundError(LookupError):
    """Raised when a requested job ID does not exist."""


class JobTenantError(PermissionError):
    """Raised when an authenticated user attempts to access another user's job."""


class JobUploadValidationError(IngestError, ValueError):
    """Raised when uploaded files violate .dwg, path-traversal, count, size, or type rules."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _job_dir(data_root: Path, job_id: str) -> Path:
    jobs_base = (Path(data_root) / "jobs").resolve()
    candidate = (jobs_base / job_id).resolve()
    if not candidate.is_relative_to(jobs_base) or candidate == jobs_base:
        raise JobUploadValidationError("Invalid job_id directory path.")
    return candidate


def _require_user_job(db: Session, user_id: str, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise JobNotFoundError(f"Job '{job_id}' not found.")
    if job.user_id != user_id:
        raise JobTenantError("Job does not belong to the authenticated user.")
    return job


def _coerce_sheet_role(raw_role: SheetRole | str | None) -> SheetRole:
    if raw_role is None:
        return SheetRole.UNKNOWN
    if isinstance(raw_role, SheetRole):
        return raw_role
    cleaned = str(raw_role).strip().upper()
    if not cleaned:
        return SheetRole.UNKNOWN
    try:
        return SheetRole(cleaned)
    except ValueError:
        return SheetRole.UNKNOWN


def _guess_mime(filename: str) -> str:
    guessed, _ = mimetypes.guess_type(filename)
    if guessed:
        return guessed
    if filename.lower().endswith(".dxf"):
        return "application/dxf"
    return "application/octet-stream"


def _unpack_upload_item(
    item: tuple[str, bytes] | tuple[str, bytes, SheetRole | str | None],
) -> tuple[str, bytes, SheetRole]:
    if len(item) == 2:
        raw_name, data = item
        role = SheetRole.UNKNOWN
    elif len(item) == 3:
        raw_name, data, raw_role = item
        role = _coerce_sheet_role(raw_role)
    else:
        raise JobUploadValidationError("Each upload entry must be (filename, bytes[, sheet_role]).")
    if not isinstance(data, (bytes, bytearray)):
        raise JobUploadValidationError("Uploaded file content must be bytes.")
    return raw_name, bytes(data), role


def create_job_packet(
    db: Session,
    user_id: str,
    files: Sequence[tuple[str, bytes] | tuple[str, bytes, SheetRole | str | None]],
    data_root: Path,
    ttl_days: int = 30,
) -> Job:
    """Validate uploaded drawing files, write inputs/manifest to disk, and persist Job + JobFile rows."""
    if db.get(User, user_id) is None:
        raise ValueError("User account not found.")
    if not files:
        raise JobUploadValidationError("At least one drawing file must be uploaded.")
    if len(files) > MAX_PACKET_FILES:
        raise JobUploadValidationError(
            f"Packet contains {len(files)} files, exceeding MAX_PACKET_FILES ({MAX_PACKET_FILES})."
        )

    validated: list[tuple[str, bytes, SheetRole, str, str]] = []
    seen_names_lower: set[str] = set()
    total_bytes = 0

    for item in files:
        raw_name, data, role = _unpack_upload_item(item)
        try:
            safe_name = sanitize_upload_filename(raw_name)
        except PathTraversalError as exc:
            raise JobUploadValidationError(str(exc)) from exc

        ext = Path(safe_name).suffix.lower()
        if ext == ".dwg":
            raise JobUploadValidationError(
                f"Native .dwg file {safe_name!r} is not supported. Please export your drawing to .dxf and re-upload."
            )
        if ext not in _ALLOWED_EXTS:
            raise JobUploadValidationError(
                f"Unsupported file type {ext!r} for {safe_name!r}. Allowed: PDF, DXF, PNG/JPG/TIFF/BMP/WEBP."
            )
        file_size = len(data)
        if file_size > MAX_FILE_BYTES:
            raise JobUploadValidationError(
                f"File {safe_name!r} is {file_size} bytes, exceeding MAX_FILE_BYTES ({MAX_FILE_BYTES})."
            )
        total_bytes += file_size
        if total_bytes > MAX_PACKET_BYTES:
            raise JobUploadValidationError(
                f"Total packet size {total_bytes} bytes exceeds MAX_PACKET_BYTES ({MAX_PACKET_BYTES})."
            )

        unique_name = _disambiguate_filename(safe_name, seen_names_lower)
        sha256 = hashlib.sha256(data).hexdigest()
        validated.append((unique_name, data, role, _guess_mime(unique_name), sha256))

    job_id = uuid4().hex
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=int(ttl_days))

    job_dir = _job_dir(Path(data_root), job_id)
    inputs_dir = job_dir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)

    manifest_entries: list[dict[str, Any]] = []
    job = Job(
        id=job_id,
        user_id=user_id,
        status="CREATED",
        active_stage="INGEST",
        verifier_status="PENDING",
        baseline_status="PENDING",
        created_at=now,
        expires_at=expires_at,
    )
    db.add(job)

    for unique_name, data, role, mime_type, sha256 in validated:
        file_path = inputs_dir / unique_name
        file_path.write_bytes(data)
        manifest_entries.append(
            {
                "source_file": unique_name,
                "mime_type": mime_type,
                "sha256": sha256,
                "size_bytes": len(data),
                "sheet_role": role.value,
            }
        )
        db.add(
            JobFile(
                id=uuid4().hex,
                job_id=job_id,
                source_file=unique_name,
                mime_type=mime_type,
                sha256=sha256,
                page_count=1,
                sheet_role=role.value,
            )
        )

    (inputs_dir / "manifest.json").write_text(
        json.dumps({"job_id": job_id, "files": manifest_entries}, indent=2),
        encoding="utf-8",
    )
    db.commit()
    db.refresh(job)
    return job


def _load_job_inputs(db: Session, job_id: str, job_dir: Path) -> list[tuple[str, bytes, SheetRole | None]]:
    inputs_dir = job_dir / "inputs"
    manifest_path = inputs_dir / "manifest.json"
    files_payload: list[tuple[str, bytes, SheetRole | None]] = []

    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("files", []):
            src_name = sanitize_upload_filename(str(entry["source_file"]))
            file_path = inputs_dir / src_name
            if not file_path.is_file():
                raise FileNotFoundError(f"Uploaded job input missing on disk: {file_path}")
            files_payload.append((src_name, file_path.read_bytes(), _coerce_sheet_role(entry.get("sheet_role"))))
        return files_payload

    db_files = list(db.scalars(select(JobFile).where(JobFile.job_id == job_id)).all())
    for jf in db_files:
        src_name = sanitize_upload_filename(jf.source_file)
        file_path = inputs_dir / src_name
        if not file_path.is_file():
            raise FileNotFoundError(f"Uploaded job input missing on disk: {file_path}")
        files_payload.append((src_name, file_path.read_bytes(), _coerce_sheet_role(jf.sheet_role)))
    return files_payload


def _build_optional_gateway(
    db: Session,
    user_id: str,
    kek: bytes | None,
    *,
    job_id: str,
    stage: str,
    transport: ProviderTransportProtocol | None,
    breaker: CircuitBreakerRegistry | None,
    deployment_mode: str | None,
) -> AIFailsafeGateway | None:
    effective_kek = kek if kek is not None else resolve_master_kek()
    active_slots = get_active_decrypted_slots(db, user_id, effective_kek)
    if not active_slots:
        return None
    return AIFailsafeGateway(
        db=db,
        user_id=user_id,
        kek=effective_kek,
        job_id=job_id,
        stage=stage,
        transport=transport,
        breaker=breaker,
        deployment_mode=deployment_mode,
    )


def _sync_extracted_rows_to_db(db: Session, job_id: str, rows: list[InternalRowState]) -> None:
    existing_map = {
        row.row_id: row
        for row in db.scalars(select(ExtractedRow).where(ExtractedRow.job_id == job_id)).all()
    }
    incoming_ids = {r.row_id for r in rows}

    for stale_id, stale_row in existing_map.items():
        if stale_id not in incoming_ids:
            db.delete(stale_row)

    for r in rows:
        bbox_json = json.dumps(r.bbox_px.model_dump(mode="json")) if r.bbox_px is not None else None
        row_data_json = json.dumps(r.model_dump(mode="json"))
        existing = existing_map.get(r.row_id)
        if existing is None:
            db.add(
                ExtractedRow(
                    row_id=r.row_id,
                    job_id=job_id,
                    page_number=int(r.page_number),
                    bbox_px_json=bbox_json,
                    source_unit=r.source_unit,
                    status_flag=r.status_flag.value,
                    verifier_status=r.verifier_status,
                    manual_review_status=r.manual_review_status,
                    row_data_json=row_data_json,
                )
            )
        else:
            existing.page_number = int(r.page_number)
            existing.bbox_px_json = bbox_json
            existing.source_unit = r.source_unit
            existing.status_flag = r.status_flag.value
            existing.verifier_status = r.verifier_status
            existing.manual_review_status = r.manual_review_status
            existing.row_data_json = row_data_json


def _load_job_rows(db: Session, job_id: str) -> list[InternalRowState]:
    db_rows = list(
        db.scalars(
            select(ExtractedRow)
            .where(ExtractedRow.job_id == job_id)
            .order_by(ExtractedRow.page_number.asc(), ExtractedRow.row_id.asc())
        ).all()
    )
    out: list[InternalRowState] = []
    for db_row in db_rows:
        parsed = InternalRowState.model_validate_json(db_row.row_data_json)
        parsed.source_unit = db_row.source_unit
        parsed.status_flag = StatusFlag(db_row.status_flag)
        parsed.verifier_status = db_row.verifier_status
        parsed.manual_review_status = db_row.manual_review_status
        out.append(parsed)
    return out


def _invalidate_active_signoffs(db: Session, job: Job, reason: str) -> None:
    valid_signoffs = list(
        db.scalars(
            select(SignOffRecordModel).where(
                SignOffRecordModel.job_id == job.id,
                SignOffRecordModel.is_valid.is_(True),
            )
        ).all()
    )
    for rec in valid_signoffs:
        rec.is_valid = False
        rec.invalidated_reason = reason
    if valid_signoffs or job.status == "COMPLETED" or job.status == "SIGNED_OFF":
        job.status = "AWAITING_MANUAL_VERIFICATION"
        job.active_stage = "STAGE_3_REVIEW"


def _save_stage0_checkpoint(
    path: Path,
    packet: IngestPacketResult,
    table_regions_by_page: dict[tuple[str, int], list[TableRegion]],
    sheet_defaults_by_page: dict[tuple[str, int], dict[str, str]],
) -> None:
    payload = {
        "packet": packet.model_dump(mode="json"),
        "table_regions": [
            {
                "source_file": key[0],
                "page_number": key[1],
                "regions": [reg.model_dump(mode="json") for reg in regions],
            }
            for key, regions in table_regions_by_page.items()
        ],
        "sheet_defaults": [
            {
                "source_file": key[0],
                "page_number": key[1],
                "defaults": defaults,
            }
            for key, defaults in sheet_defaults_by_page.items()
        ],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _load_stage0_checkpoint(
    path: Path,
) -> tuple[
    IngestPacketResult,
    dict[tuple[str, int], list[TableRegion]],
    dict[tuple[str, int], dict[str, str]],
]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    packet = IngestPacketResult.model_validate(raw["packet"])
    table_regions_by_page = {
        (item["source_file"], int(item["page_number"])): [
            TableRegion.model_validate(r) for r in item["regions"]
        ]
        for item in raw.get("table_regions", [])
    }
    sheet_defaults_by_page = {
        (item["source_file"], int(item["page_number"])): dict(item["defaults"])
        for item in raw.get("sheet_defaults", [])
    }
    return packet, table_regions_by_page, sheet_defaults_by_page


def _finalize_stage3_pause(
    db: Session,
    job: Job,
    job_dir: Path,
    checkpoints_dir: Path,
    packet: IngestPacketResult,
    verified_rows: list[InternalRowState],
    verif_report: VerificationReport,
    unit_votes: dict[str, Any],
    stage1_warnings: list[str],
    norm_warnings: list[str],
    *,
    resumed_from: str | None = None,
    sync_db_rows: bool = True,
) -> dict[str, Any]:
    review_csv_path = export_review_csv(verified_rows, job_dir / "stage3" / "takeoff_review.csv")
    stage2_ckpt_path = checkpoints_dir / "stage2_checkpoint.json"
    if resumed_from != "stage2_checkpoint":
        checkpoint_payload = {
            "schema_version": "1.0",
            "status": "AWAITING_MANUAL_VERIFICATION",
            "job_id": job.id,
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
        stage2_ckpt_path.write_text(json.dumps(checkpoint_payload, indent=2), encoding="utf-8")

    if sync_db_rows:
        _sync_extracted_rows_to_db(db, job.id, verified_rows)
        _invalidate_active_signoffs(db, job, "STAGE2_REEXTRACTED")

    job.status = "AWAITING_MANUAL_VERIFICATION"
    job.active_stage = "STAGE_3_REVIEW"
    job.verifier_status = verif_report.verifier_status
    job.baseline_status = "PENDING"
    db.commit()
    db.refresh(job)

    flagged_count = sum(
        1 for r in verified_rows if r.manual_review_status.strip().upper() == "NEEDS_HUMAN_REVIEW"
    )
    return {
        "job_id": job.id,
        "status": job.status,
        "active_stage": job.active_stage,
        "verifier_status": job.verifier_status,
        "row_count": len(verified_rows),
        "flagged_count": flagged_count,
        "is_code_warnings": list(verif_report.is_code_warnings),
        "rows": verified_rows,
        "pages": packet.pages,
        "checkpoints_dir": str(checkpoints_dir),
        "review_csv_path": str(review_csv_path),
        "resumed_from_checkpoint": resumed_from,
    }


def _run_stages_to_pause(
    db: Session,
    user_id: str,
    job: Job,
    data_root: Path,
    kek: bytes | None,
    transport: ProviderTransportProtocol | None,
    breaker: CircuitBreakerRegistry | None,
    deployment_mode: str | None,
    *,
    use_checkpoints: bool,
) -> dict[str, Any]:
    job_dir = _job_dir(Path(data_root), job.id)
    checkpoints_dir = job_dir / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)

    stage0_path = checkpoints_dir / "stage0_ingest.json"
    stage1_path = checkpoints_dir / "stage1_extract.json"
    stage2a_path = checkpoints_dir / "stage2a_normalized.json"
    stage2_path = checkpoints_dir / "stage2_checkpoint.json"

    if use_checkpoints and stage2_path.is_file():
        raw2 = json.loads(stage2_path.read_text(encoding="utf-8"))
        pages = [NormalizedPage.model_validate(p) for p in raw2.get("pages", [])]
        packet = IngestPacketResult(packet_id=str(raw2.get("packet_id") or job.id), pages=pages)
        verif_report = VerificationReport.model_validate(raw2["verifier_report"])
        existing_db_rows = _load_job_rows(db, job.id)
        rows = existing_db_rows or [InternalRowState.model_validate(r) for r in raw2.get("rows", [])]
        return _finalize_stage3_pause(
            db,
            job,
            job_dir,
            checkpoints_dir,
            packet,
            rows,
            verif_report,
            dict(raw2.get("unit_votes") or {}),
            list(raw2.get("stage1_warnings") or []),
            list(raw2.get("stage2_warnings") or []),
            resumed_from="stage2_checkpoint",
            sync_db_rows=not bool(existing_db_rows),
        )

    resumed_from: str | None = None

    # Stage 0
    if use_checkpoints and stage0_path.is_file():
        packet, table_regions_by_page, sheet_defaults_by_page = _load_stage0_checkpoint(stage0_path)
        resumed_from = "stage0_ingest"
    else:
        files_payload = _load_job_inputs(db, job.id, job_dir)
        packet = ingest_packet(files_payload, job_dir / "ingest_pages")
        pages_by_key = {(p.source_file, p.page_number): p for p in packet.pages}
        table_regions_by_page = {key: detect_table_regions(page) for key, page in pages_by_key.items()}
        sheet_defaults_by_page = {key: resolve_sheet_defaults(page) for key, page in pages_by_key.items()}
        _save_stage0_checkpoint(stage0_path, packet, table_regions_by_page, sheet_defaults_by_page)
        manifests_by_name = {m["source_file"]: m for m in packet.file_manifests}
        for jf in db.scalars(select(JobFile).where(JobFile.job_id == job.id)).all():
            m = manifests_by_name.get(jf.source_file)
            if m:
                jf.page_count = int(m.get("page_count") or 1)
                jf.sheet_role = str(m.get("sheet_role") or jf.sheet_role)

    pages_by_key = {(page.source_file, page.page_number): page for page in packet.pages}

    # Stage 1
    if use_checkpoints and stage1_path.is_file():
        raw1 = json.loads(stage1_path.read_text(encoding="utf-8"))
        stage1_rows = [InternalRowState.model_validate(r) for r in raw1.get("rows", [])]
        stage1_warnings = [str(w) for w in raw1.get("warnings", [])]
        resumed_from = "stage1_extract"
    else:
        job.active_stage = "STAGE_1"
        db.commit()
        stage1_gw = _build_optional_gateway(
            db,
            user_id,
            kek,
            job_id=job.id,
            stage="STAGE_1",
            transport=transport,
            breaker=breaker,
            deployment_mode=deployment_mode,
        )
        stage1_rows, stage1_warnings = extract_packet_stage1(
            packet=packet,
            table_regions_by_page=table_regions_by_page,
            vlm_gateway=stage1_gw,
            checkpoint_dir=checkpoints_dir / "stage1_vlm",
        )
        stage1_path.write_text(
            json.dumps(
                {
                    "rows": [r.model_dump(mode="json") for r in stage1_rows],
                    "warnings": stage1_warnings,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    # Stage 2A
    if use_checkpoints and stage2a_path.is_file():
        raw2a = json.loads(stage2a_path.read_text(encoding="utf-8"))
        validation = ValidationResult.model_validate(raw2a["validation"])
        unit_votes = dict(raw2a.get("unit_votes") or {})
        norm_warnings = [str(w) for w in raw2a.get("norm_warnings", [])]
        resumed_from = "stage2a_normalized"
    else:
        job.active_stage = "STAGE_2A"
        db.commit()
        norm_rows, unit_votes, norm_warnings = normalize_stage2a(
            stage1_rows,
            sheet_defaults=sheet_defaults_by_page,
        )
        validation = validate_stage2a_rows(norm_rows)
        stage2a_path.write_text(
            json.dumps(
                {
                    "validation": validation.model_dump(mode="json"),
                    "unit_votes": unit_votes,
                    "norm_warnings": norm_warnings,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    # Stage 2B
    job.active_stage = "STAGE_2B"
    db.commit()
    stage2b_gw = _build_optional_gateway(
        db,
        user_id,
        kek,
        job_id=job.id,
        stage="STAGE_2B",
        transport=transport,
        breaker=breaker,
        deployment_mode=deployment_mode,
    )
    verified_rows, verif_report = verify_rows_stage2b(
        validation.rows,
        validation,
        pages_by_key=pages_by_key,
        vlm_gateway=stage2b_gw,
    )

    return _finalize_stage3_pause(
        db,
        job,
        job_dir,
        checkpoints_dir,
        packet,
        verified_rows,
        verif_report,
        unit_votes,
        stage1_warnings,
        norm_warnings,
        resumed_from=resumed_from,
        sync_db_rows=True,
    )


def execute_job_to_stage3_pause(
    db: Session,
    user_id: str,
    job_id: str,
    data_root: Path,
    kek: bytes | None = None,
    transport: ProviderTransportProtocol | None = None,
    breaker: CircuitBreakerRegistry | None = None,
    deployment_mode: str | None = None,
) -> dict[str, Any]:
    """Run Stages 0->1->2A->2B with disk checkpoints, DB sync, and Stage 3 review pause."""
    job = _require_user_job(db, user_id, job_id)
    return _run_stages_to_pause(
        db,
        user_id,
        job,
        Path(data_root),
        kek,
        transport,
        breaker,
        deployment_mode,
        use_checkpoints=False,
    )


def resume_job_from_checkpoints(
    db: Session,
    user_id: str,
    job_id: str,
    data_root: Path,
    kek: bytes | None = None,
    transport: ProviderTransportProtocol | None = None,
    breaker: CircuitBreakerRegistry | None = None,
    deployment_mode: str | None = None,
) -> dict[str, Any]:
    """Resume Stages 0->2B reusing any completed stage checkpoints on disk."""
    job = _require_user_job(db, user_id, job_id)
    return _run_stages_to_pause(
        db,
        user_id,
        job,
        Path(data_root),
        kek,
        transport,
        breaker,
        deployment_mode,
        use_checkpoints=True,
    )


def _resolve_actor_email(db: Session, user_id: str, actor: str | None) -> str:
    cleaned = (actor or "").strip()
    if cleaned:
        return cleaned
    user = db.get(User, user_id)
    if user is None:
        raise ValueError("User account not found.")
    return user.email


def _apply_stage3_mutation(
    db: Session,
    user_id: str,
    job_id: str,
    edited_by: str | None,
    mutator: Callable[[list[InternalRowState], str], tuple[list[InternalRowState], list[ManualEditAuditEntry]]],
) -> dict[str, Any]:
    job = _require_user_job(db, user_id, job_id)
    actor = _resolve_actor_email(db, user_id, edited_by)
    rows = _load_job_rows(db, job_id)
    updated_rows, entries = mutator(rows, actor)

    _sync_extracted_rows_to_db(db, job_id, updated_rows)
    for entry in entries:
        db.add(
            ManualEditAudit(
                id=entry.audit_id,
                job_id=job_id,
                row_id=entry.row_id,
                field_name=entry.field_name,
                old_val=entry.old_val,
                new_val=entry.new_val,
                edited_by=entry.edited_by,
                edited_at=entry.edited_at,
            )
        )
    if entries:
        _invalidate_active_signoffs(db, job, "STAGE3_ROW_EDITED")

    db.commit()
    return {
        "job_id": job_id,
        "status": job.status,
        "row_count": len(updated_rows),
        "audit_count": len(entries),
        "rows": updated_rows,
    }


def apply_stage3_edit(
    db: Session,
    user_id: str,
    job_id: str,
    row_id: str,
    updates: dict[str, str],
    edited_by: str | None = None,
) -> dict[str, Any]:
    """Update editable Stage 3 fields on a job row and persist immutable audit entries."""
    return _apply_stage3_mutation(
        db,
        user_id,
        job_id,
        edited_by,
        lambda rows, actor: edit_row_fields(rows, row_id, updates, edited_by=actor, job_id=job_id),
    )


def add_stage3_row(
    db: Session,
    user_id: str,
    job_id: str,
    new_row: InternalRowState | dict[str, Any],
    edited_by: str | None = None,
) -> dict[str, Any]:
    """Add a missing Stage 3 row and record its audit entry."""
    _require_user_job(db, user_id, job_id)
    row_obj = (
        new_row if isinstance(new_row, InternalRowState) else InternalRowState.model_validate(new_row)
    )
    return _apply_stage3_mutation(
        db,
        user_id,
        job_id,
        edited_by,
        lambda rows, actor: add_missing_row(rows, row_obj, edited_by=actor, job_id=job_id),
    )


def split_stage3_bay(
    db: Session,
    user_id: str,
    job_id: str,
    row_id: str,
    split_specs: list[dict[str, str]],
    edited_by: str | None = None,
) -> dict[str, Any]:
    """Split a typical/multi-bay row into child rows and exclude the parent row."""
    return _apply_stage3_mutation(
        db,
        user_id,
        job_id,
        edited_by,
        lambda rows, actor: split_bay_row(rows, row_id, split_specs, edited_by=actor, job_id=job_id),
    )


def exclude_stage3_row(
    db: Session,
    user_id: str,
    job_id: str,
    row_id: str,
    reason: str,
    edited_by: str | None = None,
) -> dict[str, Any]:
    """Mark a Stage 3 row EXCLUDED with an audited reason."""
    return _apply_stage3_mutation(
        db,
        user_id,
        job_id,
        edited_by,
        lambda rows, actor: exclude_row(rows, row_id, reason, edited_by=actor, job_id=job_id),
    )


def approve_stage3_row(
    db: Session,
    user_id: str,
    job_id: str,
    row_id: str,
    edited_by: str | None = None,
    acknowledge_review_flag: bool = False,
) -> dict[str, Any]:
    """Approve a single active Stage 3 row to VERIFIED status."""
    return _apply_stage3_mutation(
        db,
        user_id,
        job_id,
        edited_by,
        lambda rows, actor: approve_row(
            rows,
            row_id,
            edited_by=actor,
            acknowledge_review_flag=acknowledge_review_flag,
            job_id=job_id,
        ),
    )


def bulk_approve_stage3_rows(
    db: Session,
    user_id: str,
    job_id: str,
    edited_by: str | None = None,
) -> dict[str, Any]:
    """Bulk-approve all active StatusFlag.OK rows while skipping flagged rows."""
    skipped_holder: list[str] = []

    def _mutator(
        rows: list[InternalRowState], actor: str
    ) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
        updated, entries, skipped = bulk_approve_rows(rows, edited_by=actor, job_id=job_id)
        skipped_holder.extend(skipped)
        return updated, entries

    result = _apply_stage3_mutation(db, user_id, job_id, edited_by, _mutator)
    result["skipped_row_ids"] = skipped_holder
    return result


def _load_required_stage2_warnings(job_dir: Path) -> list[str]:
    ckpt_path = job_dir / "checkpoints" / "stage2_checkpoint.json"
    if not ckpt_path.is_file():
        return []
    raw = json.loads(ckpt_path.read_text(encoding="utf-8"))
    return [str(w).strip() for w in raw.get("is_code_warnings", []) if str(w).strip()]


def sign_off_stage3_job(
    db: Session,
    user_id: str,
    job_id: str,
    signed_by: str | None = None,
    acknowledged_warnings: list[str] | None = None,
    allow_review_ack: bool = False,
    data_root: Path | None = None,
) -> ManualSignOffRecord:
    """Enforce Stage 3 verification gate and persist a SHA-256 SignOffRecordModel."""
    job = _require_user_job(db, user_id, job_id)
    signer = _resolve_actor_email(db, user_id, signed_by)
    rows = _load_job_rows(db, job_id)

    effective_ack = [str(w).strip() for w in (acknowledged_warnings or []) if str(w).strip()]
    if allow_review_ack:
        for row in rows:
            if row.manual_review_status.strip().upper() == "VERIFIED" and row.status_flag != StatusFlag.OK:
                token = f"{row.row_id}:{row.status_flag.value}"
                if token not in effective_ack:
                    effective_ack.append(token)

    active_rows = [r for r in rows if r.manual_review_status.strip().upper() != "EXCLUDED"]
    row_warnings = validate_stage2a_rows(active_rows).is_code_warnings if active_rows else []
    if data_root is not None:
        ckpt_warnings = _load_required_stage2_warnings(_job_dir(Path(data_root), job_id))
        required_warnings = list(dict.fromkeys([*ckpt_warnings, *row_warnings]))
    else:
        required_warnings = list(row_warnings)
    signoff = sign_off_review(
        rows,
        signed_by=signer,
        job_id=job_id,
        acknowledged_warnings=effective_ack,
        required_warnings=required_warnings,
    )

    _invalidate_active_signoffs(db, job, "SUPERSEDED_BY_NEW_SIGNOFF")
    db.add(
        SignOffRecordModel(
            id=signoff.signoff_id,
            job_id=job_id,
            signed_by=signoff.signed_by,
            snapshot_sha256=signoff.snapshot_sha256,
            acknowledged_warnings_json=json.dumps(signoff.acknowledged_warnings),
            is_valid=True,
            invalidated_reason=None,
            signed_at=signoff.signed_at,
        )
    )
    job.status = "SIGNED_OFF"
    job.active_stage = "STAGE_3_SIGNED_OFF"
    db.commit()
    return signoff


def _db_signoff_to_record(model: SignOffRecordModel) -> ManualSignOffRecord:
    try:
        ack = json.loads(model.acknowledged_warnings_json)
        if not isinstance(ack, list):
            ack = []
    except json.JSONDecodeError:
        ack = []
    return ManualSignOffRecord(
        signoff_id=model.id,
        job_id=model.job_id,
        signed_by=model.signed_by,
        snapshot_sha256=model.snapshot_sha256,
        acknowledged_warnings=[str(w) for w in ack],
        is_valid=bool(model.is_valid),
        invalidated_reason=model.invalidated_reason,
        signed_at=_ensure_utc(model.signed_at),
    )


def _load_pages_by_key_from_checkpoints(job_dir: Path) -> dict[tuple[str, int], NormalizedPage]:
    stage2_path = job_dir / "checkpoints" / "stage2_checkpoint.json"
    if stage2_path.is_file():
        raw = json.loads(stage2_path.read_text(encoding="utf-8"))
        pages = [NormalizedPage.model_validate(p) for p in raw.get("pages", [])]
        return {(p.source_file, p.page_number): p for p in pages}
    stage0_path = job_dir / "checkpoints" / "stage0_ingest.json"
    if stage0_path.is_file():
        packet, _, _ = _load_stage0_checkpoint(stage0_path)
        return {(p.source_file, p.page_number): p for p in packet.pages}
    return {}


def run_job_calculation_and_verification(
    db: Session,
    user_id: str,
    job_id: str,
    data_root: Path,
    mix_config: MixConfig | None = None,
    kek: bytes | None = None,
    transport: ProviderTransportProtocol | None = None,
    breaker: CircuitBreakerRegistry | None = None,
    deployment_mode: str | None = None,
    project_name: str | None = None,
) -> dict[str, Any]:
    """Run Stages 4A->4B->4C; persist any signoff invalidation; run Stage 4D + 5 when unlocked."""
    job = _require_user_job(db, user_id, job_id)
    job_dir = _job_dir(Path(data_root), job_id)
    rows = _load_job_rows(db, job_id)

    latest_signoff_model = db.scalar(
        select(SignOffRecordModel)
        .where(SignOffRecordModel.job_id == job_id)
        .order_by(SignOffRecordModel.signed_at.desc(), SignOffRecordModel.id.desc())
    )
    if latest_signoff_model is None:
        raise Stage5ExportBlockedError("Stage 4/5 blocked: missing Stage 3 manual sign-off record.")

    signoff = _db_signoff_to_record(latest_signoff_model)
    gate_ok, gate_reason = verify_signoff_gate(rows, signoff)
    if not gate_ok:
        raise Stage5ExportBlockedError(f"Stage 4/5 blocked: Stage 3 sign-off gate invalid ({gate_reason}).")

    stage4a_gw = _build_optional_gateway(
        db,
        user_id,
        kek,
        job_id=job_id,
        stage="STAGE_4A",
        transport=transport,
        breaker=breaker,
        deployment_mode=deployment_mode,
    )
    bridge = parse_verified_rows_to_members(rows, ai_gateway=stage4a_gw)
    if not bridge.members:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: no active structural members parsed from verified rows."
        )

    effective_mix = mix_config if mix_config is not None else MixConfig()
    calc_signoff = to_calc_signoff_state(signoff)
    boq_result, baseline_report, updated_calc_signoff = run_verified_calculation_loop(
        bridge.raw_rows,
        bridge.members,
        effective_mix,
        calc_signoff,
    )
    updated_signoff = sync_signoff_from_calc_verifier(signoff, updated_calc_signoff)
    exports_dir = job_dir / "exports"

    if not updated_signoff.is_valid or not baseline_report.passed or not baseline_report.stage5_unlocked:
        latest_signoff_model.is_valid = False
        latest_signoff_model.invalidated_reason = (
            updated_signoff.invalidated_reason or "CALC_VERIFIER_INVALIDATED"
        )
        job.status = "AWAITING_MANUAL_VERIFICATION"
        job.active_stage = "STAGE_3_REVIEW"
        job.baseline_status = "INVALIDATED" if baseline_report.patches_applied else "FAILED"
        if exports_dir.exists():
            shutil.rmtree(exports_dir, ignore_errors=True)
        db.commit()
        db.refresh(job)
        return {
            "job_id": job_id,
            "status": job.status,
            "baseline_status": job.baseline_status,
            "stage5_unlocked": False,
            "signoff_invalidated": True,
            "signoff": updated_signoff,
            "baseline_report": baseline_report,
            "boq_result": boq_result,
            "advisory_report": None,
            "artifacts": {},
            "rebar_warnings": bridge.warnings,
        }

    stage4d_gw = _build_optional_gateway(
        db,
        user_id,
        kek,
        job_id=job_id,
        stage="STAGE_4D",
        transport=transport,
        breaker=breaker,
        deployment_mode=deployment_mode,
    )
    advisory_report = generate_advisory_report(
        bridge.members,
        effective_mix,
        boq_result,
        baseline_report,
        ai_gateway=stage4d_gw,
    )

    audit_models = list(
        db.scalars(
            select(ManualEditAudit)
            .where(ManualEditAudit.job_id == job_id)
            .order_by(ManualEditAudit.edited_at.asc(), ManualEditAudit.id.asc())
        ).all()
    )
    audit_entries = [
        ManualEditAuditEntry(
            audit_id=m.id,
            job_id=m.job_id,
            row_id=m.row_id,
            field_name=m.field_name,
            old_val=m.old_val,
            new_val=m.new_val,
            edited_by=m.edited_by,
            edited_at=_ensure_utc(m.edited_at),
        )
        for m in audit_models
    ]

    pages_by_key = _load_pages_by_key_from_checkpoints(job_dir)
    is_code_warnings = _load_required_stage2_warnings(job_dir)
    project_meta = {
        "project_name": (project_name or "").strip() or f"CivilQuant Job {job_id}",
        "job_id": job_id,
        "concrete_grade": effective_mix.concrete_grade,
        "steel_grade": effective_mix.steel_grade,
        "is_code_warnings": is_code_warnings,
    }

    artifacts = export_stage5_bundle(
        rows=rows,
        members=bridge.members,
        mix_config=effective_mix,
        boq_result=boq_result,
        signoff=updated_signoff,
        baseline_report=baseline_report,
        output_dir=exports_dir,
        job_id=job_id,
        advisory_report=advisory_report,
        project_meta=project_meta,
        audit_entries=audit_entries,
        pages_by_key=pages_by_key,
    )

    job.status = "COMPLETED"
    job.active_stage = "EXPORT"
    job.baseline_status = "PASSED"
    db.commit()
    db.refresh(job)

    return {
        "job_id": job_id,
        "status": job.status,
        "baseline_status": job.baseline_status,
        "stage5_unlocked": True,
        "signoff_invalidated": False,
        "signoff": updated_signoff,
        "baseline_report": baseline_report,
        "boq_result": boq_result,
        "advisory_report": advisory_report,
        "artifacts": artifacts,
        "rebar_warnings": bridge.warnings,
    }


def _cleanup_job_storage_and_row(
    db: Session,
    job: Job,
    data_root: Path,
    *,
    kek: bytes | None = None,
    gcs_client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> None:
    if db.get(GcsConfig, job.user_id) is not None:
        effective_kek = kek if kek is not None else resolve_master_kek()
        delete_job_from_gcs(
            db,
            job.user_id,
            job.id,
            effective_kek,
            client_factory=gcs_client_factory,
        )

    job_dir = _job_dir(Path(data_root), job.id)
    if job_dir.exists():
        shutil.rmtree(job_dir)
    db.delete(job)


def hard_delete_job(
    db: Session,
    user_id: str,
    job_id: str,
    data_root: Path,
    kek: bytes | None = None,
    gcs_client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> None:
    """DPDP-compliant hard deletion of a job across GCS, local disk, and DB cascade."""
    job = _require_user_job(db, user_id, job_id)
    _cleanup_job_storage_and_row(
        db,
        job,
        Path(data_root),
        kek=kek,
        gcs_client_factory=gcs_client_factory,
    )
    db.commit()


def purge_expired_jobs(
    db: Session,
    data_root: Path,
    now: datetime | None = None,
    kek: bytes | None = None,
    gcs_client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> list[str]:
    """Delete all jobs past their 30-day DPDP expires_at timestamp across disk, GCS, and DB."""
    cutoff = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    all_jobs = list(db.scalars(select(Job)).all())
    purged_ids: list[str] = []

    for job in all_jobs:
        if _ensure_utc(job.expires_at) <= cutoff:
            _cleanup_job_storage_and_row(
                db,
                job,
                Path(data_root),
                kek=kek,
                gcs_client_factory=gcs_client_factory,
            )
            purged_ids.append(job.id)

    if purged_ids:
        db.commit()
    return purged_ids
