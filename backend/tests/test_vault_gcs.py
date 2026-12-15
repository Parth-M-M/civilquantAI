"""Tests for Phase 5 envelope-encrypted BYOK vault and bucket-scoped GCS sync."""

from __future__ import annotations

import base64
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import signup_user  # noqa: E402
from app.cloud_sync import (  # noqa: E402
    CloudStorageClientProtocol,
    GcsConfigError,
    delete_job_from_gcs,
    get_gcs_config_summary,
    import_cqoffline_from_gcs,
    save_gcs_config,
    sync_job_to_gcs,
    test_gcs_connection,
    validate_bucket_name,
)
from app.db import (  # noqa: E402
    ApiVaultSlot,
    GcsConfig,
    Job,
    SignOffRecordModel,
    create_db_engine,
    init_db,
    make_session_factory,
)
from app.user_vault import (  # noqa: E402
    UnsafeBaseUrlError,
    VaultSecurityError,
    decrypt_secret,
    delete_vault_slot,
    encrypt_secret,
    get_active_decrypted_slots,
    get_user_token_usage_summary,
    list_vault_slots,
    mask_secret,
    record_token_usage,
    resolve_master_kek,
    upsert_vault_slot,
    validate_provider_base_url,
)


class FakeGcsClient(CloudStorageClientProtocol):
    """In-memory fake implementing CloudStorageClientProtocol for tests."""

    def __init__(self, *, allow_access: bool = True) -> None:
        self.allow_access = allow_access
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    def check_bucket_access(self, bucket_name: str, prefix: str = "") -> bool:
        return self.allow_access

    def upload_bytes(
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        self.objects[(bucket_name, object_name)] = (data, content_type)
        return f"gs://{bucket_name}/{object_name}"

    def download_bytes(self, bucket_name: str, object_name: str) -> bytes:
        key = (bucket_name, object_name)
        if key not in self.objects:
            raise FileNotFoundError(f"Object not found: gs://{bucket_name}/{object_name}")
        return self.objects[key][0]

    def list_prefix(self, bucket_name: str, prefix: str) -> list[str]:
        return sorted(
            obj_name
            for (b, obj_name) in self.objects
            if b == bucket_name and obj_name.startswith(prefix)
        )

    def delete_prefix(self, bucket_name: str, prefix: str) -> int:
        to_delete = [
            key
            for key in self.objects
            if key[0] == bucket_name and key[1].startswith(prefix)
        ]
        for key in to_delete:
            del self.objects[key]
        return len(to_delete)


@pytest.fixture()
def db_env(tmp_path: Path):
    db_file = tmp_path / "vault_gcs_test.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    SessionLocal = make_session_factory(engine)
    session = SessionLocal()
    try:
        yield session, tmp_path
    finally:
        session.close()
        engine.dispose()


def test_resolve_master_kek_variants_and_prod_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    hex_kek = "01" * 32
    resolved_hex = resolve_master_kek(hex_kek)
    assert isinstance(resolved_hex, bytes)
    assert len(resolved_hex) == 32
    assert resolved_hex == bytes.fromhex(hex_kek)

    raw_bytes = bytes(range(32))
    b64_kek = base64.b64encode(raw_bytes).decode("ascii")
    assert resolve_master_kek(b64_kek) == raw_bytes

    passphrase_kek = resolve_master_kek("ephemeral-test-passphrase")
    assert len(passphrase_kek) == 32
    assert passphrase_kek == resolve_master_kek("ephemeral-test-passphrase")

    monkeypatch.delenv("CIVILQUANT_MASTER_KEK", raising=False)
    monkeypatch.delenv("CIVILQUANT_ENV", raising=False)
    dev_kek_1 = resolve_master_kek()
    dev_kek_2 = resolve_master_kek()
    assert len(dev_kek_1) == 32
    assert dev_kek_1 == dev_kek_2

    monkeypatch.setenv("CIVILQUANT_ENV", "production")
    with pytest.raises(VaultSecurityError):
        resolve_master_kek()


def test_envelope_encryption_distinct_deks_roundtrip_and_tamper_rejection() -> None:
    kek = resolve_master_kek("test-kek-for-envelope-encryption")
    wrong_kek = resolve_master_kek("different-kek-for-tamper-test")
    plaintext = "sk-test-synthetic-not-a-real-key-1234567890"

    enc_dek_1, enc_secret_1, nonce_1 = encrypt_secret(plaintext, kek)
    enc_dek_2, enc_secret_2, nonce_2 = encrypt_secret(plaintext, kek)

    assert enc_dek_1 != enc_dek_2
    assert enc_secret_1 != enc_secret_2
    assert nonce_1 != nonce_2

    assert decrypt_secret(enc_dek_1, enc_secret_1, nonce_1, kek) == plaintext
    assert decrypt_secret(enc_dek_2, enc_secret_2, nonce_2, kek) == plaintext

    with pytest.raises(VaultSecurityError):
        decrypt_secret(enc_dek_1, enc_secret_1, nonce_1, wrong_kek)

    tampered_secret = base64.b64encode(
        bytes([b ^ 0xFF if i == 0 else b for i, b in enumerate(base64.b64decode(enc_secret_1))])
    ).decode("ascii")
    with pytest.raises(VaultSecurityError):
        decrypt_secret(enc_dek_1, tampered_secret, nonce_1, kek)

    tampered_dek = base64.b64encode(
        bytes([b ^ 0xFF if i == 15 else b for i, b in enumerate(base64.b64decode(enc_dek_1))])
    ).decode("ascii")
    with pytest.raises(VaultSecurityError):
        decrypt_secret(tampered_dek, enc_secret_1, nonce_1, kek)


def test_mask_secret_previews() -> None:
    assert mask_secret("AIzaSySyntheticDemoKey9xQp") == "AIza••••9xQp"
    assert mask_secret("sk-or-v1-synthetic579b") == "sk-o••••579b"
    assert mask_secret("short") == "••••"
    assert mask_secret("123456789") == "••••"
    assert mask_secret("") == "••••"


def test_ssrf_guard_hosted_vs_self_hosted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CIVILQUANT_DEPLOYMENT_MODE", raising=False)

    assert validate_provider_base_url("openai", None) is None
    assert (
        validate_provider_base_url("openai", "https://api.openai.com/v1/")
        == "https://api.openai.com/v1"
    )

    blocked_hosted = [
        "http://api.openai.com/v1",
        "http://127.0.0.1:11434/v1",
        "https://127.0.0.1:11434/v1",
        "http://localhost:11434",
        "https://[::1]:11434/v1",
        "https://10.0.0.5/v1",
        "https://172.16.0.10/v1",
        "https://192.168.1.50/v1",
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254/latest/meta-data",
        "https://[fe80::1]/v1",
        "https://0.0.0.0:8000",
        "https://llm.local/v1",
        "https://proxy.internal/v1",
        "https://metadata.google.internal/computeMetadata/v1",
        "https://user:pass@api.openai.com/v1",
        "ftp://api.openai.com/v1",
    ]
    for bad_url in blocked_hosted:
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url("openai", bad_url)

    # self_hosted allows local Ollama loopback/private URLs
    assert (
        validate_provider_base_url(
            "ollama",
            "http://127.0.0.1:11434/v1",
            deployment_mode="self_hosted",
        )
        == "http://127.0.0.1:11434/v1"
    )
    assert (
        validate_provider_base_url(
            "ollama",
            "http://localhost:11434",
            deployment_mode="self_hosted",
        )
        == "http://localhost:11434"
    )

    monkeypatch.setenv("CIVILQUANT_DEPLOYMENT_MODE", "self_hosted")
    assert validate_provider_base_url("ollama", "http://ollama:11434/v1") == "http://ollama:11434/v1"

    # Cloud metadata & link-local remain blocked even in self_hosted mode
    for always_blocked in [
        "http://169.254.169.254/latest/meta-data",
        "http://[fe80::1]/",
        "http://metadata.google.internal/",
        "http://0.0.0.0:11434",
    ]:
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url("ollama", always_blocked, deployment_mode="self_hosted")


def test_vault_slot_crud_and_cross_tenant_isolation(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("vault-tenant-isolation-kek")
    user_a, _ = signup_user(db, "alice@example.com", "StrongPass123!")
    user_b, _ = signup_user(db, "bob@example.com", "StrongPass123!")

    raw_key_1 = "AIzaSyntheticAlicePrimary9xQp"
    raw_key_2 = "sk-or-v1-SyntheticAliceFallback579b"

    slot_2 = upsert_vault_slot(
        db,
        user_a.id,
        "openrouter",
        raw_key_2,
        kek=kek,
        priority=2,
        model_chain=["qwen/qwen2.5-vl-72b-instruct"],
        base_url="https://openrouter.ai/api/v1",
        is_active=True,
    )
    slot_1 = upsert_vault_slot(
        db,
        user_a.id,
        "gemini",
        raw_key_1,
        kek=kek,
        priority=1,
        model_chain=["gemini-2.5-pro", "gemini-2.5-flash"],
        is_active=True,
    )
    inactive_slot = upsert_vault_slot(
        db,
        user_a.id,
        "openai",
        "sk-synthetic-inactive-9999",
        kek=kek,
        priority=3,
        is_active=False,
    )

    # Upsert returns masked key, never raw key or encrypted blobs
    assert slot_1["masked_key"] == "AIza••••9xQp"
    assert raw_key_1 not in json.dumps(slot_1)
    assert "enc_dek" not in slot_1
    assert "enc_api_key" not in slot_1

    # DB rows have distinct enc_dek values
    db_slots = db.query(ApiVaultSlot).filter(ApiVaultSlot.user_id == user_a.id).all()
    assert len({s.enc_dek for s in db_slots}) == 3

    listed_a = list_vault_slots(db, user_a.id, kek=kek)
    assert [item["id"] for item in listed_a] == [slot_1["id"], slot_2["id"], inactive_slot["id"]]
    assert raw_key_1 not in json.dumps(listed_a)
    assert raw_key_2 not in json.dumps(listed_a)

    active_a = get_active_decrypted_slots(db, user_a.id, kek)
    assert [item["id"] for item in active_a] == [slot_1["id"], slot_2["id"]]
    assert active_a[0]["api_key"] == raw_key_1
    assert active_a[1]["api_key"] == raw_key_2

    # Cross-tenant isolation: User B sees nothing and cannot modify or delete User A's slots
    assert list_vault_slots(db, user_b.id, kek=kek) == []
    assert get_active_decrypted_slots(db, user_b.id, kek) == []
    assert delete_vault_slot(db, user_b.id, slot_1["id"]) is False
    with pytest.raises(VaultSecurityError):
        upsert_vault_slot(
            db,
            user_b.id,
            "gemini",
            "AIzaSyntheticHijackAttempt0000",
            kek=kek,
            slot_id=slot_1["id"],
        )

    assert delete_vault_slot(db, user_a.id, slot_2["id"]) is True
    assert [item["id"] for item in get_active_decrypted_slots(db, user_a.id, kek)] == [slot_1["id"]]


def test_token_usage_ledger_tenant_scoped_rollup(db_env) -> None:
    db, _ = db_env
    user_a, _ = signup_user(db, "ledger_a@example.com", "StrongPass123!")
    user_b, _ = signup_user(db, "ledger_b@example.com", "StrongPass123!")

    record_token_usage(
        db,
        user_a.id,
        provider="gemini",
        model="gemini-2.5-pro",
        stage="STAGE_1_EXTRACT",
        input_tokens=1200,
        output_tokens=300,
        job_id="job_a1",
        slot_id="slot_1",
    )
    record_token_usage(
        db,
        user_a.id,
        provider="openai",
        model="gpt-4o",
        stage="STAGE_4D_ADVISORY",
        input_tokens=500,
        output_tokens=150,
        job_id="job_a1",
        slot_id="slot_2",
    )
    record_token_usage(
        db,
        user_b.id,
        provider="gemini",
        model="gemini-2.5-flash",
        stage="STAGE_1_EXTRACT",
        input_tokens=9999,
        output_tokens=1111,
        job_id="job_b1",
        slot_id="slot_b",
    )

    summary_a = get_user_token_usage_summary(db, user_a.id)
    assert summary_a["total_input_tokens"] == 1700
    assert summary_a["total_output_tokens"] == 450
    assert summary_a["total_tokens"] == 2150
    assert summary_a["call_count"] == 2
    assert summary_a["by_provider"]["gemini"]["total_tokens"] == 1500
    assert summary_a["by_provider"]["openai"]["total_tokens"] == 650
    assert summary_a["by_stage"]["STAGE_1_EXTRACT"]["calls"] == 1
    assert summary_a["by_job"]["job_a1"]["total_tokens"] == 2150

    summary_b = get_user_token_usage_summary(db, user_b.id)
    assert summary_b["total_tokens"] == 11110
    assert summary_b["call_count"] == 1


def test_gcs_bucket_and_prefix_validation() -> None:
    assert validate_bucket_name("civilquant-prod-01") == "civilquant-prod-01"
    assert validate_bucket_name("my.bucket_name-2") == "my.bucket_name-2"

    invalid_buckets = [
        "",
        "gs://my-bucket",
        "my/bucket",
        "../evil",
        "my..bucket",
        "ab",
        "UpperCaseBucket",
        "192.168.1.1",
        "-badstart",
        "badend-",
    ]
    for bucket in invalid_buckets:
        with pytest.raises(GcsConfigError):
            validate_bucket_name(bucket)


def test_gcs_config_encryption_masking_and_connection_test(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("gcs-config-kek")
    user_a, _ = signup_user(db, "gcs_a@example.com", "StrongPass123!")

    sa_payload = json.dumps(
        {
            "type": "service_account",
            "project_id": "civilquant-demo",
            "client_email": "cq-sync@civilquant-demo.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\nSYNTHETIC_DUMMY_KEY\n-----END PRIVATE KEY-----\n",
        }
    )

    with pytest.raises(GcsConfigError):
        save_gcs_config(
            db,
            user_a.id,
            "civilquant-site-bucket",
            prefix="../escape",
            auth_mode="service_account",
            service_account_json=sa_payload,
            kek=kek,
        )

    summary = save_gcs_config(
        db,
        user_a.id,
        "civilquant-site-bucket",
        prefix="/projects/site-a/",
        auth_mode="service_account",
        service_account_json=sa_payload,
        kek=kek,
    )
    assert summary["bucket_name"] == "civilquant-site-bucket"
    assert summary["prefix"] == "projects/site-a"
    assert summary["has_credentials"] is True
    assert "SYNTHETIC_DUMMY_KEY" not in json.dumps(summary)
    assert "roles/storage.objectUser" in summary["least_privilege_note"]
    assert summary["verified_at"] is None

    raw_row = db.get(GcsConfig, user_a.id)
    assert raw_row is not None
    assert raw_row.enc_sa_json is not None
    assert "SYNTHETIC_DUMMY_KEY" not in raw_row.enc_sa_json

    failing_client = FakeGcsClient(allow_access=False)
    with pytest.raises(GcsConfigError):
        test_gcs_connection(db, user_a.id, kek, client_factory=lambda _creds: failing_client)
    assert get_gcs_config_summary(db, user_a.id, kek=kek)["verified_at"] is None

    passing_client = FakeGcsClient(allow_access=True)
    result = test_gcs_connection(db, user_a.id, kek, client_factory=lambda _creds: passing_client)
    assert result["ok"] is True
    assert result["verified_at"] is not None

    # OAuth refresh token mode also supported cleanly
    oauth_summary = save_gcs_config(
        db,
        user_a.id,
        "civilquant-site-bucket",
        prefix="oauth-folder",
        auth_mode="oauth_refresh",
        oauth_refresh_token="1//synthetic-oauth-refresh-token-9876",
        kek=kek,
    )
    assert oauth_summary["auth_mode"] == "oauth_refresh"
    assert oauth_summary["verified_at"] is None
    assert "synthetic-oauth-refresh-token" not in json.dumps(oauth_summary)


def test_sync_job_to_gcs_and_delete_job_from_gcs(db_env) -> None:
    db, tmp_path = db_env
    kek = resolve_master_kek("gcs-sync-kek")
    user_a, _ = signup_user(db, "sync_a@example.com", "StrongPass123!")
    user_b, _ = signup_user(db, "sync_b@example.com", "StrongPass123!")

    sa_payload = json.dumps(
        {
            "type": "service_account",
            "client_email": "cq@demo.iam.gserviceaccount.com",
            "private_key": "synthetic-key",
        }
    )
    save_gcs_config(
        db,
        user_a.id,
        "civilquant-artifacts",
        prefix="tenant-a",
        auth_mode="service_account",
        service_account_json=sa_payload,
        kek=kek,
    )

    job = Job(
        id="job_sync_1",
        user_id=user_a.id,
        status="READY_FOR_EXPORT",
        active_stage="EXPORT",
        verifier_status="PASSED",
        baseline_status="PASSED",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(job)
    db.commit()

    out_dir = tmp_path / "job_out"
    overlays_dir = out_dir / "audit_overlays"
    overlays_dir.mkdir(parents=True)
    boq_pdf = out_dir / "boq_report.pdf"
    boq_pdf.write_bytes(b"%PDF-1.4 synthetic")
    cqoffline = out_dir / "project.cqoffline.json"
    cqoffline.write_text(json.dumps({"job_id": job.id, "requires_web_resignoff": False}), encoding="utf-8")
    overlay_png = overlays_dir / "sheet_p1_audit.png"
    overlay_png.write_bytes(b"\x89PNG\r\n\x1a\n")

    fake_gcs = FakeGcsClient()
    sync_result = sync_job_to_gcs(
        db,
        user_a.id,
        job.id,
        {
            "boq_pdf": boq_pdf,
            "cqoffline_json": cqoffline,
            "overlays_dir": overlays_dir,
        },
        kek,
        client_factory=lambda _creds: fake_gcs,
    )

    assert sync_result["count"] == 3
    assert "gs://civilquant-artifacts/tenant-a/job_sync_1/boq_report.pdf" in sync_result["uploaded_objects"]
    assert "gs://civilquant-artifacts/tenant-a/job_sync_1/project.cqoffline.json" in sync_result["uploaded_objects"]
    assert "gs://civilquant-artifacts/tenant-a/job_sync_1/overlays/sheet_p1_audit.png" in sync_result["uploaded_objects"]

    with pytest.raises(GcsConfigError):
        sync_job_to_gcs(
            db,
            user_b.id,
            job.id,
            {"boq_pdf": boq_pdf},
            kek,
            client_factory=lambda _creds: fake_gcs,
        )

    with pytest.raises(GcsConfigError):
        delete_job_from_gcs(db, user_b.id, job.id, kek, client_factory=lambda _creds: fake_gcs)

    deleted = delete_job_from_gcs(db, user_a.id, job.id, kek, client_factory=lambda _creds: fake_gcs)
    assert deleted == 3
    assert fake_gcs.objects == {}


def test_import_cqoffline_from_gcs_invalidates_signoff_on_resignoff_or_sha_mismatch(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("gcs-import-kek")
    user_a, _ = signup_user(db, "import_a@example.com", "StrongPass123!")
    user_b, _ = signup_user(db, "import_b@example.com", "StrongPass123!")

    sa_payload = json.dumps({"type": "service_account", "client_email": "cq@demo.iam.gserviceaccount.com"})
    save_gcs_config(
        db,
        user_a.id,
        "civilquant-sync",
        prefix="site-1",
        auth_mode="service_account",
        service_account_json=sa_payload,
        kek=kek,
    )

    job = Job(
        id="job_offline_1",
        user_id=user_a.id,
        status="READY_FOR_EXPORT",
        active_stage="EXPORT",
        verifier_status="PASSED",
        baseline_status="PASSED",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(job)
    signoff_1 = SignOffRecordModel(
        id="so_1",
        job_id=job.id,
        signed_by=user_a.email,
        snapshot_sha256="sha_v1",
        acknowledged_warnings_json="[]",
        is_valid=True,
    )
    signoff_2 = SignOffRecordModel(
        id="so_2",
        job_id=job.id,
        signed_by=user_a.email,
        snapshot_sha256="sha_v1",
        acknowledged_warnings_json="[]",
        is_valid=True,
    )
    db.add_all([signoff_1, signoff_2])
    db.commit()

    fake_gcs = FakeGcsClient()
    obj_path = "site-1/job_offline_1/project.cqoffline.json"

    # 1. Clean unmodified bundle keeps signoff valid
    fake_gcs.upload_bytes(
        "civilquant-sync",
        obj_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job.id,
                "source_snapshot_sha256": "sha_v1",
                "requires_web_resignoff": False,
                "members": [],
            }
        ).encode("utf-8"),
    )
    res_clean = import_cqoffline_from_gcs(db, user_a.id, job.id, kek, client_factory=lambda _c: fake_gcs)
    assert res_clean["signoff_invalidated"] is False
    db.refresh(signoff_1)
    db.refresh(job)
    assert signoff_1.is_valid is True
    assert job.status == "READY_FOR_EXPORT"

    # 2. Android offline edit flips requires_web_resignoff=True -> invalidates ALL signoffs
    fake_gcs.upload_bytes(
        "civilquant-sync",
        obj_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job.id,
                "source_snapshot_sha256": "sha_v1",
                "requires_web_resignoff": True,
                "members": [{"mark": "B1", "width_m": 0.3}],
            }
        ).encode("utf-8"),
    )
    res_edited = import_cqoffline_from_gcs(db, user_a.id, job.id, kek, client_factory=lambda _c: fake_gcs)
    assert res_edited["signoff_invalidated"] is True
    db.refresh(signoff_1)
    db.refresh(signoff_2)
    db.refresh(job)
    assert signoff_1.is_valid is False
    assert signoff_1.invalidated_reason == "ANDROID_OFFLINE_EDIT"
    assert signoff_2.is_valid is False
    assert signoff_2.invalidated_reason == "ANDROID_OFFLINE_EDIT"
    assert job.status == "AWAITING_MANUAL_VERIFICATION"

    # 3. Re-sign in Stage 3, then pull bundle with stale source_snapshot_sha256 -> also invalidates
    signoff_3 = SignOffRecordModel(
        id="so_3",
        job_id=job.id,
        signed_by=user_a.email,
        snapshot_sha256="sha_v2",
        acknowledged_warnings_json="[]",
        is_valid=True,
    )
    job.status = "READY_FOR_EXPORT"
    db.add(signoff_3)
    db.commit()

    fake_gcs.upload_bytes(
        "civilquant-sync",
        obj_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job.id,
                "source_snapshot_sha256": "sha_v1",
                "requires_web_resignoff": False,
                "members": [],
            }
        ).encode("utf-8"),
    )
    res_stale = import_cqoffline_from_gcs(db, user_a.id, job.id, kek, client_factory=lambda _c: fake_gcs)
    assert res_stale["signoff_invalidated"] is True
    db.refresh(signoff_3)
    db.refresh(job)
    assert signoff_3.is_valid is False
    assert signoff_3.invalidated_reason == "ANDROID_OFFLINE_EDIT"
    assert job.status == "AWAITING_MANUAL_VERIFICATION"

    # 4. Cross-tenant import blocked
    with pytest.raises(GcsConfigError):
        import_cqoffline_from_gcs(db, user_b.id, job.id, kek, client_factory=lambda _c: fake_gcs)



def test_ssrf_noncanonical_ipv4_and_self_hosted_provider_scoping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CIVILQUANT_DEPLOYMENT_MODE", raising=False)

    non_canonical_and_mapped = [
        "https://[::ffff:169.254.169.254]/latest/meta-data",
        "https://[::ffff:127.0.0.1]/v1",
        "https://0251.0376.0251.0376/latest/meta-data",
        "https://0xa9.0xfe.0xa9.0xfe/latest/meta-data",
        "https://2852039166/latest/meta-data",
        "https://0177.0.0.1/v1",
        "https://0x7f000001/v1",
        "https://127.1/v1",
    ]
    for bad_url in non_canonical_and_mapped:
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url("openai", bad_url)

    # Even in self_hosted mode, non-canonical IPv4 and IPv4-mapped metadata remain blocked
    for still_blocked in [
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://0251.0376.0251.0376/latest/meta-data",
        "http://0xa9.0xfe.0xa9.0xfe/latest/meta-data",
        "http://2852039166/latest/meta-data",
        "http://127.1:11434/v1",
    ]:
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url("ollama", still_blocked, deployment_mode="self_hosted")

    # self_hosted allows http/loopback/private ONLY for ollama and openai_compatible
    assert (
        validate_provider_base_url(
            "openai_compatible",
            "http://192.168.1.25:8000/v1/",
            deployment_mode="self_hosted",
        )
        == "http://192.168.1.25:8000/v1"
    )
    assert (
        validate_provider_base_url(
            "ollama",
            "http://127.0.0.1:11434/v1",
            deployment_mode="self_hosted",
        )
        == "http://127.0.0.1:11434/v1"
    )

    # Hosted-only providers remain strict even in self_hosted mode
    for hosted_provider in ("gemini", "openai", "openrouter", "groq", "kimi", "mistral", "anthropic"):
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url(
                hosted_provider,
                "http://127.0.0.1:11434/v1",
                deployment_mode="self_hosted",
            )
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url(
                hosted_provider,
                "https://127.0.0.1:11434/v1",
                deployment_mode="self_hosted",
            )
        with pytest.raises(UnsafeBaseUrlError):
            validate_provider_base_url(
                hosted_provider,
                "http://api.openai.com/v1",
                deployment_mode="self_hosted",
            )


def test_upsert_vault_slot_update_preserves_or_rotates_key_and_fails_on_wrong_kek(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("slot-update-kek-1")
    wrong_kek = resolve_master_kek("slot-update-kek-2")
    user, _ = signup_user(db, "update_slot@example.com", "StrongPass123!")

    created = upsert_vault_slot(
        db,
        user.id,
        "gemini",
        "AIzaSyntheticOriginal9xQp",
        kek=kek,
        priority=1,
        model_chain=["gemini-2.5-flash"],
    )

    # Updating metadata with api_key=None and wrong_kek must fail instead of masking as ••••
    with pytest.raises(VaultSecurityError):
        upsert_vault_slot(
            db,
            user.id,
            "gemini",
            None,
            kek=wrong_kek,
            slot_id=created["id"],
            priority=2,
            model_chain=["gemini-2.5-pro"],
        )

    # Updating metadata with api_key=None and correct kek preserves existing secret
    updated_meta = upsert_vault_slot(
        db,
        user.id,
        "gemini",
        None,
        kek=kek,
        slot_id=created["id"],
        priority=2,
        model_chain=["gemini-2.5-pro"],
    )
    assert updated_meta["priority"] == 2
    assert updated_meta["model_chain"] == ["gemini-2.5-pro"]
    assert updated_meta["masked_key"] == "AIza••••9xQp"
    active = get_active_decrypted_slots(db, user.id, kek)
    assert active[0]["api_key"] == "AIzaSyntheticOriginal9xQp"

    # Providing a new api_key rotates the encrypted secret
    rotated = upsert_vault_slot(
        db,
        user.id,
        "gemini",
        "AIzaSyntheticRotated7zKm",
        kek=kek,
        slot_id=created["id"],
        priority=1,
        model_chain=["gemini-2.5-pro"],
    )
    assert rotated["masked_key"] == "AIza••••7zKm"
    active_after = get_active_decrypted_slots(db, user.id, kek)
    assert active_after[0]["api_key"] == "AIzaSyntheticRotated7zKm"


def test_gcs_empty_dict_rejected_and_missing_sha_invalidates_only_valid_signoffs(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("gcs-edge-cases-kek")
    user, _ = signup_user(db, "gcs_edge@example.com", "StrongPass123!")

    with pytest.raises(GcsConfigError):
        save_gcs_config(
            db,
            user.id,
            "civilquant-edge-bucket",
            auth_mode="service_account",
            service_account_json={},
            kek=kek,
        )

    with pytest.raises(GcsConfigError):
        save_gcs_config(
            db,
            user.id,
            "civilquant-edge-bucket",
            auth_mode="service_account",
            service_account_json="{}",
            kek=kek,
        )

    save_gcs_config(
        db,
        user.id,
        "civilquant-edge-bucket",
        prefix="edge",
        auth_mode="service_account",
        service_account_json={"type": "service_account", "client_email": "cq@demo.iam.gserviceaccount.com"},
        kek=kek,
    )

    job = Job(
        id="job_edge_1",
        user_id=user.id,
        status="READY_FOR_EXPORT",
        active_stage="EXPORT",
        verifier_status="PASSED",
        baseline_status="PASSED",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(job)
    prior_invalid = SignOffRecordModel(
        id="so_prior_invalid",
        job_id=job.id,
        signed_by=user.email,
        snapshot_sha256="sha_old",
        acknowledged_warnings_json="[]",
        is_valid=False,
        invalidated_reason="CALC_AUTO_PATCH",
    )
    current_valid = SignOffRecordModel(
        id="so_current_valid",
        job_id=job.id,
        signed_by=user.email,
        snapshot_sha256="sha_current",
        acknowledged_warnings_json="[]",
        is_valid=True,
    )
    db.add_all([prior_invalid, current_valid])
    db.commit()

    fake_gcs = FakeGcsClient()
    obj_path = "edge/job_edge_1/project.cqoffline.json"

    # Missing source_snapshot_sha256 when valid_signoffs exists -> invalidates ONLY valid signoffs
    fake_gcs.upload_bytes(
        "civilquant-edge-bucket",
        obj_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job.id,
                "requires_web_resignoff": False,
                "members": [],
            }
        ).encode("utf-8"),
    )
    res_missing_sha = import_cqoffline_from_gcs(db, user.id, job.id, kek, client_factory=lambda _c: fake_gcs)
    assert res_missing_sha["signoff_invalidated"] is True
    assert res_missing_sha["requires_web_resignoff"] is True

    db.refresh(prior_invalid)
    db.refresh(current_valid)
    db.refresh(job)
    assert prior_invalid.is_valid is False
    assert prior_invalid.invalidated_reason == "CALC_AUTO_PATCH"
    assert current_valid.is_valid is False
    assert current_valid.invalidated_reason == "ANDROID_OFFLINE_EDIT"
    assert job.status == "AWAITING_MANUAL_VERIFICATION"

    # Blank source_snapshot_sha256 also triggers invalidation
    current_valid_2 = SignOffRecordModel(
        id="so_current_valid_2",
        job_id=job.id,
        signed_by=user.email,
        snapshot_sha256="sha_current_2",
        acknowledged_warnings_json="[]",
        is_valid=True,
    )
    job.status = "READY_FOR_EXPORT"
    db.add(current_valid_2)
    db.commit()

    fake_gcs.upload_bytes(
        "civilquant-edge-bucket",
        obj_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job.id,
                "source_snapshot_sha256": "   ",
                "requires_web_resignoff": False,
                "members": [],
            }
        ).encode("utf-8"),
    )
    res_blank_sha = import_cqoffline_from_gcs(db, user.id, job.id, kek, client_factory=lambda _c: fake_gcs)
    assert res_blank_sha["signoff_invalidated"] is True
    db.refresh(current_valid_2)
    assert current_valid_2.is_valid is False
    assert current_valid_2.invalidated_reason == "ANDROID_OFFLINE_EDIT"


def test_save_gcs_config_blank_sa_json_preserves_existing_and_rejects_initial(db_env) -> None:
    db, _ = db_env
    kek = resolve_master_kek("gcs-blank-sa-kek")
    user, _ = signup_user(db, "gcs_blank_sa@example.com", "StrongPass123!")

    # Initial creation with blank / None / empty JSON must fail
    for bad_sa in (None, "", "   ", {}, "{}"):
        with pytest.raises(GcsConfigError):
            save_gcs_config(
                db,
                user.id,
                "civilquant-blank-bucket",
                prefix="p1",
                auth_mode="service_account",
                service_account_json=bad_sa,
                kek=kek,
            )

    # Save valid service account config first
    sa_payload = json.dumps(
        {
            "type": "service_account",
            "client_email": "preserve-sa@demo.iam.gserviceaccount.com",
            "private_key": "synthetic-private-key-preserve",
        }
    )
    created = save_gcs_config(
        db,
        user.id,
        "civilquant-blank-bucket",
        prefix="p1",
        auth_mode="service_account",
        service_account_json=sa_payload,
        kek=kek,
    )
    orig_row = db.get(GcsConfig, user.id)
    assert orig_row is not None
    orig_enc_sa = orig_row.enc_sa_json
    assert orig_enc_sa is not None
    assert created["masked_credential"].startswith("pres")

    # Updating bucket/prefix with blank string or None preserves existing encrypted SA JSON
    for blank_update in ("", "   ", None):
        updated = save_gcs_config(
            db,
            user.id,
            "civilquant-renamed-bucket",
            prefix="p2",
            auth_mode="service_account",
            service_account_json=blank_update,
            kek=kek,
        )
        assert updated["bucket_name"] == "civilquant-renamed-bucket"
        assert updated["prefix"] == "p2"
        assert updated["has_credentials"] is True
        assert updated["masked_credential"] == created["masked_credential"]
        db.refresh(orig_row)
        assert orig_row.enc_sa_json == orig_enc_sa

    # Empty JSON object {} or "{}" must still be rejected even when updating
    for empty_obj in ({}, "{}"):
        with pytest.raises(GcsConfigError):
            save_gcs_config(
                db,
                user.id,
                "civilquant-renamed-bucket",
                prefix="p2",
                auth_mode="service_account",
                service_account_json=empty_obj,
                kek=kek,
            )


def test_gcs_sdk_runtime_errors_wrapped_in_gcs_config_error(db_env) -> None:
    db, tmp_path = db_env
    kek = resolve_master_kek("gcs-sdk-error-kek")
    user, _ = signup_user(db, "gcs_sdk_err@example.com", "StrongPass123!")
    save_gcs_config(
        db,
        user.id,
        "civilquant-err-bucket",
        prefix="err-prefix",
        auth_mode="service_account",
        service_account_json={"type": "service_account", "client_email": "err@demo.iam.gserviceaccount.com"},
        kek=kek,
    )
    job = Job(
        id="job_sdk_err_1",
        user_id=user.id,
        status="COMPLETED",
        active_stage="EXPORT",
        verifier_status="PASSED",
        baseline_status="PASSED",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(job)
    db.commit()

    boq_pdf = tmp_path / "boq_report.pdf"
    boq_pdf.write_bytes(b"%PDF-1.4")

    class _FailingUploadClient(FakeGcsClient):
        def upload_bytes(self, bucket_name, object_name, data, content_type="application/octet-stream"):
            raise RuntimeError("503 Service Unavailable")

    with pytest.raises(GcsConfigError, match="503 Service Unavailable"):
        sync_job_to_gcs(
            db,
            user.id,
            job.id,
            {"boq_pdf": boq_pdf},
            kek,
            client_factory=lambda _c: _FailingUploadClient(),
        )

    class _FailingListClient(FakeGcsClient):
        def list_prefix(self, bucket_name, prefix):
            raise ConnectionError("GCS network unreachable")

    with pytest.raises(GcsConfigError, match="GCS network unreachable"):
        import_cqoffline_from_gcs(
            db,
            user.id,
            job.id,
            kek,
            client_factory=lambda _c: _FailingListClient(),
        )

    class _FailingDownloadAfterListClient(FakeGcsClient):
        def list_prefix(self, bucket_name, prefix):
            return [f"{prefix}custom.cqoffline.json"]

        def download_bytes(self, bucket_name, object_name):
            raise TimeoutError("Read timed out")

    with pytest.raises(GcsConfigError, match="Read timed out"):
        import_cqoffline_from_gcs(
            db,
            user.id,
            job.id,
            kek,
            client_factory=lambda _c: _FailingDownloadAfterListClient(),
        )

    class _FailingDeleteClient(FakeGcsClient):
        def delete_prefix(self, bucket_name, prefix):
            raise PermissionError("IAM storage.objects.delete denied")

    with pytest.raises(GcsConfigError, match="IAM storage.objects.delete denied"):
        delete_job_from_gcs(
            db,
            user.id,
            job.id,
            kek,
            client_factory=lambda _c: _FailingDeleteClient(),
        )

