from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import cv2
import ezdxf
import numpy as np
import pytest
from PIL import Image
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import signup_user  # noqa: E402
from app.boq_engine import MixConfig  # noqa: E402
from app.cloud_sync import GcsConfigError, save_gcs_config  # noqa: E402
from app.manual_review import SignOffGateError  # noqa: E402
from app.db import (  # noqa: E402
    ExtractedRow,
    Job,
    JobFile,
    ManualEditAudit,
    SignOffRecordModel,
    create_db_engine,
    init_db,
    make_session_factory,
)
from app.exporter import Stage5ExportBlockedError  # noqa: E402
from app.llm_gateway import ProviderCallError, ProviderResponse  # noqa: E402
from app.models import ElementType, InternalRowState, SheetRole, StatusFlag  # noqa: E402
from app.pipeline import (  # noqa: E402
    JobNotFoundError,
    JobTenantError,
    JobUploadValidationError,
    add_stage3_row,
    apply_stage3_edit,
    approve_stage3_row,
    bulk_approve_stage3_rows,
    create_job_packet,
    exclude_stage3_row,
    execute_job_to_stage3_pause,
    hard_delete_job,
    purge_expired_jobs,
    resume_job_from_checkpoints,
    run_job_calculation_and_verification,
    sign_off_stage3_job,
    split_stage3_bay,
)
from app.user_vault import upsert_vault_slot  # noqa: E402


def _make_db_session():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)()


def _sample_dxf_bytes(line_text: str = "B1 230x450mm M25 Fe500 2-16mm 2L-8mm@150mm") -> bytes:
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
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
    msp.add_text("B1", dxfattribs={"insert": (200.0, 80.0), "height": 12.0})
    msp.add_line((50.0, 50.0), (500.0, 50.0))
    msp.add_line((50.0, 120.0), (500.0, 120.0))

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _sample_png_bytes() -> bytes:
    img = np.full((600, 600, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (80, 80), (520, 520), (0, 0, 0), 2)
    pil_img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG", dpi=(300, 300))
    return buf.getvalue()


class _FakeGcsClient:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.deleted_prefixes: list[tuple[str, str]] = []

    def check_bucket_access(self, bucket_name: str, prefix: str = "") -> bool:
        return True

    def upload_bytes(
        self, bucket_name: str, object_name: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> str:
        self.objects[(bucket_name, object_name)] = data
        return f"gs://{bucket_name}/{object_name}"

    def download_bytes(self, bucket_name: str, object_name: str) -> bytes:
        return self.objects[(bucket_name, object_name)]

    def list_prefix(self, bucket_name: str, prefix: str) -> list[str]:
        return sorted(k for (b, k) in self.objects if b == bucket_name and k.startswith(prefix))

    def delete_prefix(self, bucket_name: str, prefix: str) -> int:
        self.deleted_prefixes.append((bucket_name, prefix))
        keys = [k for (b, k) in self.objects if b == bucket_name and k.startswith(prefix)]
        for k in keys:
            del self.objects[(bucket_name, k)]
        return len(keys)


def test_create_job_packet_upload_limits_dwg_and_path_traversal(tmp_path: Path) -> None:
    db = _make_db_session()
    user, _ = signup_user(db, "upload@example.com", "StrongPass#123")
    data_root = tmp_path / "data"

    # .dwg rejected with clear .dxf guidance
    with pytest.raises(JobUploadValidationError, match=r"\.dxf"):
        create_job_packet(db, user.id, [("plan.dwg", b"AC1027")], data_root)

    # Path traversal rejected
    for bad_name in ("../escape.dxf", "sub/dir.dxf", "..\\escape.dxf", "C:drive.dxf"):
        with pytest.raises(JobUploadValidationError):
            create_job_packet(db, user.id, [(bad_name, b"0\nEOF\n")], data_root)

    # > 25 files rejected
    too_many = [(f"sheet_{i}.png", b"png") for i in range(26)]
    with pytest.raises(JobUploadValidationError):
        create_job_packet(db, user.id, too_many, data_root)

    # > 50 MB single file rejected
    oversize_file = b"x" * (50 * 1024 * 1024 + 1)
    with pytest.raises(JobUploadValidationError):
        create_job_packet(db, user.id, [("big.png", oversize_file)], data_root)

    # > 200 MB total packet rejected (5 x 45 MB = 225 MB)
    chunk_45mb = b"x" * (45 * 1024 * 1024)
    with pytest.raises(JobUploadValidationError):
        create_job_packet(
            db,
            user.id,
            [(f"part_{i}.png", chunk_45mb) for i in range(5)],
            data_root,
        )

    # Valid upload creates inputs + manifest + DB Job/JobFile with 30-day TTL
    dxf_bytes = _sample_dxf_bytes()
    job = create_job_packet(
        db,
        user.id,
        [("beam_schedule.dxf", dxf_bytes, SheetRole.SCHEDULE)],
        data_root,
        ttl_days=30,
    )
    assert job.user_id == user.id
    assert job.status == "CREATED"
    delta = job.expires_at.replace(tzinfo=timezone.utc) - job.created_at.replace(tzinfo=timezone.utc)
    assert timedelta(days=29, hours=23) <= delta <= timedelta(days=30, minutes=1)

    inputs_dir = data_root / "jobs" / job.id / "inputs"
    assert (inputs_dir / "beam_schedule.dxf").is_file()
    assert (inputs_dir / "manifest.json").is_file()
    job_files = db.scalars(select(JobFile).where(JobFile.job_id == job.id)).all()
    assert len(job_files) == 1
    assert job_files[0].source_file == "beam_schedule.dxf"


def test_tenant_isolation_not_found_and_cross_user_errors(tmp_path: Path) -> None:
    db = _make_db_session()
    kek = b"m" * 32
    data_root = tmp_path / "data"
    user_a, _ = signup_user(db, "owner@example.com", "StrongPass#123")
    user_b, _ = signup_user(db, "intruder@example.com", "StrongPass#123")

    job = create_job_packet(db, user_a.id, [("beam.dxf", _sample_dxf_bytes())], data_root)

    with pytest.raises(JobNotFoundError):
        execute_job_to_stage3_pause(db, user_a.id, "nonexistent-job", data_root, kek)

    with pytest.raises(JobTenantError):
        execute_job_to_stage3_pause(db, user_b.id, job.id, data_root, kek)

    with pytest.raises(JobTenantError):
        resume_job_from_checkpoints(db, user_b.id, job.id, data_root, kek)

    with pytest.raises(JobTenantError):
        apply_stage3_edit(db, user_b.id, job.id, "row-1", {"width": "300mm"})

    with pytest.raises(JobTenantError):
        sign_off_stage3_job(db, user_b.id, job.id)

    with pytest.raises(JobTenantError):
        run_job_calculation_and_verification(db, user_b.id, job.id, data_root, MixConfig(), kek)

    with pytest.raises(JobTenantError):
        hard_delete_job(db, user_b.id, job.id, data_root, kek=kek)


def test_execute_to_stage3_pause_and_resume_reuses_checkpoints(tmp_path: Path) -> None:
    db = _make_db_session()
    kek = b"r" * 32
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "ckpt@example.com", "StrongPass#123")
    upsert_vault_slot(
        db,
        user.id,
        "openai",
        "sk-test-vlm-1234",
        kek=kek,
        priority=1,
        model_chain=["gpt-4o"],
    )

    class _CountingVlmTransport:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, **kwargs: Any) -> ProviderResponse:
            self.calls += 1
            schema = kwargs.get("schema_name", "")
            if schema == "stage1_beam_schedule":
                return ProviderResponse(
                    data={
                        "rows": [
                            {
                                "mark": "B1",
                                "element_type": "BEAM",
                                "width": "230mm",
                                "depth_or_thick": "450mm",
                                "span_or_length": "4000mm",
                                "concrete_grade": "M25",
                                "steel_grade": "Fe500",
                                "main_rebar_spec": "2-16mm top; 3-16mm bot",
                                "stirrup_or_tie_spec": "2L-8mm@150mm",
                                "source_unit": "mm",
                            }
                        ]
                    },
                    input_tokens=50,
                    output_tokens=30,
                )
            if schema == "stage2_verifier_audit":
                return ProviderResponse(
                    data={"field_patches": [], "is_code_warnings": []},
                    input_tokens=20,
                    output_tokens=10,
                )
            return ProviderResponse(data={"regions": []}, input_tokens=10, output_tokens=5)

    transport = _CountingVlmTransport()
    job = create_job_packet(
        db,
        user.id,
        [("beam_plan.dxf", _sample_dxf_bytes()), ("scan.png", _sample_png_bytes())],
        data_root,
    )

    paused = execute_job_to_stage3_pause(
        db, user.id, job.id, data_root, kek, transport=transport
    )
    assert paused["status"] == "AWAITING_MANUAL_VERIFICATION"
    assert paused["row_count"] >= 1
    first_calls = transport.calls
    assert first_calls >= 1

    ckpt_dir = data_root / "jobs" / job.id / "checkpoints"
    assert (ckpt_dir / "stage0_ingest.json").is_file()
    assert (ckpt_dir / "stage1_extract.json").is_file()
    assert (ckpt_dir / "stage2a_normalized.json").is_file()
    assert (ckpt_dir / "stage2_checkpoint.json").is_file()

    # Resume when stage2_checkpoint.json is present -> 0 new VLM calls
    resumed_full = resume_job_from_checkpoints(
        db, user.id, job.id, data_root, kek, transport=transport
    )
    assert resumed_full["status"] == "AWAITING_MANUAL_VERIFICATION"
    assert transport.calls == first_calls

    # Delete stage2 checkpoints so resume runs Stage 2A+2B from stage1_extract.json (Stage 1 VLM not re-run)
    (ckpt_dir / "stage2_checkpoint.json").unlink()
    (ckpt_dir / "stage2a_normalized.json").unlink()
    resumed_s1 = resume_job_from_checkpoints(
        db, user.id, job.id, data_root, kek, transport=transport
    )
    assert resumed_s1["status"] == "AWAITING_MANUAL_VERIFICATION"
    assert resumed_s1["row_count"] >= 1


def test_review_focus_4_full_lifecycle_stage3_stage4c_invalidation_resign_export(
    tmp_path: Path,
) -> None:
    db = _make_db_session()
    kek = b"l" * 32
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "engineer@example.com", "StrongPass#123")

    # Configure a vault slot that always fails with 401 -> clean offline degradation
    upsert_vault_slot(
        db,
        user.id,
        "gemini",
        "AIzaFailingOfflineTestKey",
        kek=kek,
        priority=1,
        model_chain=["gemini-2.5-flash"],
    )

    class _Always401Transport:
        def send(self, **_kwargs: Any) -> ProviderResponse:
            raise ProviderCallError(401, "Invalid key")

    job = create_job_packet(
        db,
        user.id,
        [("beam_packet.dxf", _sample_dxf_bytes())],
        data_root,
    )
    paused = execute_job_to_stage3_pause(
        db, user.id, job.id, data_root, kek, transport=_Always401Transport()
    )
    assert paused["status"] == "AWAITING_MANUAL_VERIFICATION"
    db_rows = db.scalars(select(ExtractedRow).where(ExtractedRow.job_id == job.id)).all()
    assert len(db_rows) >= 1

    # Stage 3 edits: pick B1 row, add span_or_length, and test add / split / exclude / bulk approve
    b1_row = next(
        r for r in paused["rows"] if r.mark == "B1" and r.element_type == ElementType.BEAM
    )
    # Intentionally enter a stirrup spacing unit swap ("2L-8mm@150m") to trigger Stage 4C auto-patch!
    edit_res = apply_stage3_edit(
        db,
        user.id,
        job.id,
        b1_row.row_id,
        {
            "span_or_length": "4500mm",
            "main_rebar_spec": "2-16mm top; 3-16mm bot",
            "stirrup_or_tie_spec": "2L-8mm@150m",
        },
        edited_by=user.email,
    )
    assert edit_res["audit_count"] >= 1

    # Exercise add_stage3_row + split_stage3_bay + exclude_stage3_row
    extra_row = InternalRowState(
        row_id="manual_slab_1",
        source_file="beam_packet.dxf",
        page_number=1,
        sheet_role=SheetRole.SCHEDULE,
        element_type=ElementType.SLAB,
        mark="S1",
        width="4000mm",
        depth_or_thick="150mm",
        span_or_length="5000mm",
        breadth="4000mm",
        concrete_grade="M25",
        steel_grade="Fe500",
        main_rebar_spec="10mm@150mm",
        dist_or_sec_rebar_spec="8mm@200mm",
        source_unit="mm",
        status_flag=StatusFlag.OK,
        manual_review_status="READY_FOR_REVIEW",
    )
    add_stage3_row(db, user.id, job.id, extra_row, edited_by=user.email)
    split_stage3_bay(
        db,
        user.id,
        job.id,
        "manual_slab_1",
        [{"row_id": "manual_slab_1a", "mark": "S1A"}, {"row_id": "manual_slab_1b", "mark": "S1B"}],
        edited_by=user.email,
    )
    exclude_stage3_row(db, user.id, job.id, "manual_slab_1b", "Duplicate bay", edited_by=user.email)

    # Exclude plan-tag-only rows that have no independent dimensions
    for r in paused["rows"]:
        if ":plan:" in r.row_id:
            exclude_stage3_row(
                db, user.id, job.id, r.row_id, "Plan tag represented by B1 schedule", edited_by=user.email
            )

    # Approve all OK rows and any remaining flagged rows
    bulk_approve_stage3_rows(db, user.id, job.id, edited_by=user.email)
    current_rows = db.scalars(select(ExtractedRow).where(ExtractedRow.job_id == job.id)).all()
    for db_r in current_rows:
        if db_r.manual_review_status not in {"VERIFIED", "EXCLUDED"}:
            approve_stage3_row(
                db, user.id, job.id, db_r.row_id, edited_by=user.email, acknowledge_review_flag=True
            )

    audits = db.scalars(select(ManualEditAudit).where(ManualEditAudit.job_id == job.id)).all()
    assert len(audits) >= 5

    # Sign off Stage 3
    signoff1 = sign_off_stage3_job(
        db,
        user.id,
        job.id,
        signed_by=user.email,
        acknowledged_warnings=paused["is_code_warnings"],
        allow_review_ack=True,
        data_root=data_root,
    )
    assert signoff1.is_valid is True
    assert len(signoff1.snapshot_sha256) == 64

    # Stage 4 calculation -> Stage 4C detects mm_in_stirrup_swap, invalidates DB sign-off, blocks Stage 5!
    mix = MixConfig(mode="nominal_m20", concrete_grade="M25", steel_grade="Fe500")
    calc1 = run_job_calculation_and_verification(
        db, user.id, job.id, data_root, mix, kek, transport=_Always401Transport()
    )
    assert calc1["stage5_unlocked"] is False
    assert calc1["signoff_invalidated"] is True
    assert calc1["artifacts"] == {}
    assert any(p.rule == "mm_in_stirrup_swap" for p in calc1["baseline_report"].patches_applied)

    db_signoff1 = db.get(SignOffRecordModel, signoff1.signoff_id)
    assert db_signoff1 is not None
    assert db_signoff1.is_valid is False
    assert "mm_in_stirrup_swap" in (db_signoff1.invalidated_reason or "")

    # Subsequent calculation without re-signoff must raise Stage5ExportBlockedError
    with pytest.raises(Stage5ExportBlockedError):
        run_job_calculation_and_verification(db, user.id, job.id, data_root, mix, kek)

    # Fix stirrup spec in Stage 3 -> approve -> re-signoff -> run Stage 4+5 -> all artifacts exported!
    apply_stage3_edit(
        db,
        user.id,
        job.id,
        b1_row.row_id,
        {"stirrup_or_tie_spec": "2L-8mm@150mm"},
        edited_by=user.email,
    )
    approve_stage3_row(db, user.id, job.id, b1_row.row_id, edited_by=user.email, acknowledge_review_flag=True)
    signoff2 = sign_off_stage3_job(
        db,
        user.id,
        job.id,
        signed_by=user.email,
        acknowledged_warnings=paused["is_code_warnings"],
        allow_review_ack=True,
        data_root=data_root,
    )
    assert signoff2.is_valid is True

    calc2 = run_job_calculation_and_verification(
        db, user.id, job.id, data_root, mix, kek, transport=_Always401Transport()
    )
    assert calc2["stage5_unlocked"] is True
    assert calc2["signoff_invalidated"] is False
    assert calc2["status"] == "COMPLETED"
    assert calc2["advisory_report"].ai_status == "OFFLINE_DETERMINISTIC"
    for key in (
        "takeoff_csv",
        "bbs_csv",
        "boq_csv",
        "boq_pdf",
        "audit_json",
        "baseline_report_json",
        "advisory_md",
        "cqoffline_json",
    ):
        assert Path(calc2["artifacts"][key]).is_file()
    assert Path(calc2["artifacts"]["overlays_dir"]).is_dir()

    refreshed_job = db.get(Job, job.id)
    assert refreshed_job is not None
    assert refreshed_job.status == "COMPLETED"
    assert refreshed_job.baseline_status == "PASSED"


def test_dpdp_hard_delete_job_and_30_day_ttl_purge(tmp_path: Path) -> None:
    db = _make_db_session()
    kek = b"d" * 32
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "dpdp@example.com", "StrongPass#123")
    fake_gcs = _FakeGcsClient()
    save_gcs_config(
        db,
        user.id,
        "civilquant-dpdp-bucket",
        prefix="users/dpdp",
        auth_mode="service_account",
        service_account_json={"type": "service_account", "client_email": "sa@proj.iam.gserviceaccount.com"},
        kek=kek,
    )

    job1 = create_job_packet(db, user.id, [("a.dxf", _sample_dxf_bytes())], data_root, ttl_days=30)
    job2 = create_job_packet(db, user.id, [("b.dxf", _sample_dxf_bytes())], data_root, ttl_days=30)
    job3 = create_job_packet(db, user.id, [("c.dxf", _sample_dxf_bytes())], data_root, ttl_days=30)

    fake_gcs.upload_bytes("civilquant-dpdp-bucket", f"users/dpdp/{job1.id}/boq.csv", b"csv")
    fake_gcs.upload_bytes("civilquant-dpdp-bucket", f"users/dpdp/{job2.id}/boq.csv", b"csv")

    # Explicit DPDP hard delete of job1
    hard_delete_job(
        db, user.id, job1.id, data_root, kek=kek, gcs_client_factory=lambda _c: fake_gcs
    )
    assert db.get(Job, job1.id) is None
    assert not (data_root / "jobs" / job1.id).exists()
    assert ("civilquant-dpdp-bucket", f"users/dpdp/{job1.id}/boq.csv") not in fake_gcs.objects

    # Age job2 past 30 days, keep job3 fresh
    job2_db = db.get(Job, job2.id)
    assert job2_db is not None
    job2_db.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()

    purged = purge_expired_jobs(
        db,
        data_root,
        now=datetime.now(timezone.utc),
        kek=kek,
        gcs_client_factory=lambda _c: fake_gcs,
    )
    assert purged == [job2.id]
    assert db.get(Job, job2.id) is None
    assert not (data_root / "jobs" / job2.id).exists()
    assert ("civilquant-dpdp-bucket", f"users/dpdp/{job2.id}/boq.csv") not in fake_gcs.objects
    assert db.get(Job, job3.id) is not None
    assert (data_root / "jobs" / job3.id).exists()


def test_hard_delete_with_env_kek_cleans_gcs_and_fails_closed_on_wrong_kek(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _make_db_session()
    env_kek_hex = ("ab" * 32)
    env_kek = bytes.fromhex(env_kek_hex)
    wrong_kek_hex = ("cd" * 32)
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "dpdp-env-kek@example.com", "StrongPass#123")

    fake_gcs = _FakeGcsClient()
    save_gcs_config(
        db,
        user.id,
        "civilquant-env-kek-bucket",
        prefix="tenants/u1",
        auth_mode="service_account",
        service_account_json={"type": "service_account", "client_email": "sa@proj.iam.gserviceaccount.com"},
        kek=env_kek,
    )

    job = create_job_packet(db, user.id, [("plan.dxf", _sample_dxf_bytes())], data_root)
    fake_gcs.upload_bytes("civilquant-env-kek-bucket", f"tenants/u1/{job.id}/boq.csv", b"csv")

    # Wrong env KEK with kek=None must fail closed and preserve DB row, disk dir, and GCS object
    monkeypatch.setenv("CIVILQUANT_MASTER_KEK", wrong_kek_hex)
    with pytest.raises(GcsConfigError):
        hard_delete_job(
            db, user.id, job.id, data_root, kek=None, gcs_client_factory=lambda _c: fake_gcs
        )
    db.rollback()
    assert db.get(Job, job.id) is not None
    assert (data_root / "jobs" / job.id).is_dir()
    assert ("civilquant-env-kek-bucket", f"tenants/u1/{job.id}/boq.csv") in fake_gcs.objects

    # Correct env KEK with kek=None AND gcs_client_factory=None (default production call) cleans up GCS, disk, and DB
    monkeypatch.setenv("CIVILQUANT_MASTER_KEK", env_kek_hex)
    monkeypatch.setattr("app.cloud_sync._GoogleCloudStorageAdapter", lambda _creds: fake_gcs)
    hard_delete_job(db, user.id, job.id, data_root)
    assert db.get(Job, job.id) is None
    assert not (data_root / "jobs" / job.id).exists()
    assert ("civilquant-env-kek-bucket", f"tenants/u1/{job.id}/boq.csv") not in fake_gcs.objects


def test_execute_rerun_overwrites_stale_stage2_checkpoint(tmp_path: Path) -> None:
    db = _make_db_session()
    kek = b"o" * 32
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "overwrite-ckpt@example.com", "StrongPass#123")
    job = create_job_packet(db, user.id, [("beam.dxf", _sample_dxf_bytes())], data_root)

    first = execute_job_to_stage3_pause(db, user.id, job.id, data_root, kek)
    assert first["row_count"] >= 1
    ckpt_path = data_root / "jobs" / job.id / "checkpoints" / "stage2_checkpoint.json"
    assert ckpt_path.is_file()

    # Corrupt stage2_checkpoint.json with a stale marker row to prove execute_job_to_stage3_pause overwrites it
    stale_payload = json.loads(ckpt_path.read_text(encoding="utf-8"))
    stale_payload["rows"] = [
        {
            "row_id": "STALE_ROW_SHOULD_BE_OVERWRITTEN",
            "source_file": "stale.dxf",
            "page_number": 1,
            "sheet_role": "SCHEDULE",
            "element_type": "BEAM",
            "mark": "B_STALE",
        }
    ]
    ckpt_path.write_text(json.dumps(stale_payload), encoding="utf-8")

    execute_job_to_stage3_pause(db, user.id, job.id, data_root, kek)
    refreshed_payload = json.loads(ckpt_path.read_text(encoding="utf-8"))
    row_ids = {r["row_id"] for r in refreshed_payload["rows"]}
    assert "STALE_ROW_SHOULD_BE_OVERWRITTEN" not in row_ids
    assert any(r["mark"] == "B1" for r in refreshed_payload["rows"])

    # Clear DB rows so resume_job_from_checkpoints reads from stage2_checkpoint.json -> gets fresh rows, not stale
    for db_r in db.scalars(select(ExtractedRow).where(ExtractedRow.job_id == job.id)).all():
        db.delete(db_r)
    db.commit()
    resumed = resume_job_from_checkpoints(db, user.id, job.id, data_root, kek)
    assert all(r.row_id != "STALE_ROW_SHOULD_BE_OVERWRITTEN" for r in resumed["rows"])
    assert any(r.mark == "B1" for r in resumed["rows"])


def test_signoff_without_data_root_still_enforces_m15_warning(tmp_path: Path) -> None:
    db = _make_db_session()
    kek = b"m" * 32
    data_root = tmp_path / "data"
    user, _ = signup_user(db, "m15-nodataroot@example.com", "StrongPass#123")
    job = create_job_packet(db, user.id, [("beam.dxf", _sample_dxf_bytes())], data_root)
    paused = execute_job_to_stage3_pause(db, user.id, job.id, data_root, kek)

    b1_row = next(r for r in paused["rows"] if r.mark == "B1" and r.element_type == ElementType.BEAM)
    apply_stage3_edit(
        db,
        user.id,
        job.id,
        b1_row.row_id,
        {"span_or_length": "4500mm", "concrete_grade": "M15"},
        edited_by=user.email,
    )
    for r in paused["rows"]:
        if ":plan:" in r.row_id:
            exclude_stage3_row(db, user.id, job.id, r.row_id, "Plan tag", edited_by=user.email)
    approve_stage3_row(
        db, user.id, job.id, b1_row.row_id, edited_by=user.email, acknowledge_review_flag=True
    )

    # Calling sign_off_stage3_job with data_root=None must still require IS 456 M15 warning acknowledgment
    with pytest.raises(SignOffGateError, match="M15"):
        sign_off_stage3_job(
            db,
            user.id,
            job.id,
            signed_by=user.email,
            acknowledged_warnings=[],
            allow_review_ack=True,
            data_root=None,
        )

    signoff = sign_off_stage3_job(
        db,
        user.id,
        job.id,
        signed_by=user.email,
        acknowledged_warnings=["IS 456: Minimum RCC grade is M20; M15 is PCC-only"],
        allow_review_ack=True,
        data_root=None,
    )
    assert signoff.is_valid is True


def test_add_stage3_row_checks_ownership_before_payload_validation(tmp_path: Path) -> None:
    db = _make_db_session()
    data_root = tmp_path / "data"
    owner, _ = signup_user(db, "owner-row@example.com", "StrongPass#123")
    intruder, _ = signup_user(db, "intruder-row@example.com", "StrongPass#123")
    job = create_job_packet(db, owner.id, [("beam.dxf", _sample_dxf_bytes())], data_root)

    invalid_row_payload = {"element_type": "NOT_A_VALID_ELEMENT_TYPE"}

    with pytest.raises(JobTenantError):
        add_stage3_row(db, intruder.id, job.id, invalid_row_payload, edited_by=intruder.email)

    with pytest.raises(JobNotFoundError):
        add_stage3_row(db, owner.id, "nonexistent-job-id", invalid_row_payload, edited_by=owner.email)


