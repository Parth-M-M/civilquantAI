"""Tests for Phase 5 relational DB schema (11 tables) and hardened auth."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import (  # noqa: E402
    AccountLockedError,
    AuthError,
    CsrfError,
    TokenRevokedError,
    create_password_reset_token,
    decode_and_verify_token,
    delete_user_account,
    generate_csrf_token,
    hash_password,
    issue_access_token,
    login_or_link_google_oauth,
    login_user,
    logout_user,
    reset_password_with_token,
    resolve_jwt_secret,
    signup_user,
    verify_csrf_double_submit,
    verify_email_with_token,
    verify_password,
)
from app.db import (  # noqa: E402
    ApiVaultSlot,
    Base,
    ExtractedRow,
    GcsConfig,
    Job,
    JobFile,
    LoginAttempt,
    ManualEditAudit,
    RevokedToken,
    SignOffRecordModel,
    TokenUsageLedger,
    User,
    create_db_engine,
    init_db,
    make_session_factory,
)

TEST_JWT_SECRET = "unit-test-only-ephemeral-jwt-signing-key-32bytes"


@pytest.fixture()
def db_env(tmp_path: Path):
    db_file = tmp_path / "civilquant_test.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    SessionLocal = make_session_factory(engine)
    session = SessionLocal()
    try:
        yield engine, session, tmp_path
    finally:
        session.close()
        engine.dispose()


def test_init_db_creates_all_11_tables_with_exact_spec_columns(db_env) -> None:
    engine, session, _ = db_env
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "revoked_tokens",
        "login_attempts",
        "api_vault_slots",
        "gcs_configs",
        "jobs",
        "job_files",
        "extracted_rows",
        "manual_edit_audit",
        "signoff_records",
        "token_usage_ledger",
    }
    assert expected_tables.issubset(tables)
    assert len(tables) == 11

    expected_columns = {
        "users": {"id", "email", "password_hash", "email_verified", "google_sub", "created_at"},
        "revoked_tokens": {"jti", "user_id", "expires_at"},
        "login_attempts": {"email", "failed_count", "locked_until", "last_attempt_at"},
        "api_vault_slots": {
            "id",
            "user_id",
            "priority",
            "provider",
            "model_chain_json",
            "base_url",
            "enc_dek",
            "enc_api_key",
            "nonce",
            "is_active",
        },
        "gcs_configs": {
            "user_id",
            "bucket_name",
            "prefix",
            "auth_mode",
            "enc_sa_json",
            "enc_oauth_refresh",
            "verified_at",
        },
        "jobs": {
            "id",
            "user_id",
            "status",
            "active_stage",
            "verifier_status",
            "baseline_status",
            "created_at",
            "expires_at",
        },
        "job_files": {"id", "job_id", "source_file", "mime_type", "sha256", "page_count", "sheet_role"},
        "extracted_rows": {
            "row_id",
            "job_id",
            "page_number",
            "bbox_px_json",
            "source_unit",
            "status_flag",
            "verifier_status",
            "manual_review_status",
            "row_data_json",
        },
        "manual_edit_audit": {
            "id",
            "job_id",
            "row_id",
            "field_name",
            "old_val",
            "new_val",
            "edited_by",
            "edited_at",
        },
        "signoff_records": {
            "id",
            "job_id",
            "signed_by",
            "snapshot_sha256",
            "acknowledged_warnings_json",
            "is_valid",
            "invalidated_reason",
            "signed_at",
        },
        "token_usage_ledger": {
            "id",
            "user_id",
            "job_id",
            "stage",
            "slot_id",
            "provider",
            "model",
            "input_tokens",
            "output_tokens",
            "recorded_at",
        },
    }
    for table_name, cols in expected_columns.items():
        actual_cols = {c["name"] for c in inspector.get_columns(table_name)}
        assert actual_cols == cols, f"Column mismatch for {table_name}: {actual_cols} != {cols}"

    fk_status = session.execute(text("PRAGMA foreign_keys")).scalar()
    assert fk_status == 1


def test_extracted_rows_composite_pk_allows_same_row_id_across_distinct_jobs(db_env) -> None:
    _, session, _ = db_env
    user, _ = signup_user(session, "Engineer@Example.COM", "StrongPass#2026", secret=TEST_JWT_SECRET)
    assert user.email == "engineer@example.com"
    now = datetime.now(timezone.utc)
    job1 = Job(id="job-1", user_id=user.id, expires_at=now + timedelta(days=30))
    job2 = Job(id="job-2", user_id=user.id, expires_at=now + timedelta(days=30))
    session.add_all([job1, job2])
    session.flush()

    session.add(ExtractedRow(row_id="r1", job_id="job-1", row_data_json='{"mark":"B1"}'))
    session.add(ExtractedRow(row_id="r1", job_id="job-2", row_data_json='{"mark":"B2"}'))
    session.commit()

    rows = session.query(ExtractedRow).filter(ExtractedRow.row_id == "r1").all()
    assert len(rows) == 2


def test_argon2id_hashing_and_verification() -> None:
    pw_hash = hash_password("CorrectHorseBatteryStaple!9")
    assert pw_hash.startswith("$argon2id$")
    assert verify_password("CorrectHorseBatteryStaple!9", pw_hash) is True
    assert verify_password("wrong-password", pw_hash) is False
    assert verify_password("anything", "") is False


def test_signup_email_verification_and_single_use_token(db_env) -> None:
    _, session, _ = db_env
    user, verify_token = signup_user(session, "  Alice@CivilQuant.IO ", "SecurePass#123", secret=TEST_JWT_SECRET)
    assert user.email == "alice@civilquant.io"
    assert user.email_verified is False

    # Verify token cannot be used as an access session token (purpose enforcement)
    with pytest.raises(AuthError):
        decode_and_verify_token(session, verify_token, TEST_JWT_SECRET)

    verified_user = verify_email_with_token(session, verify_token, TEST_JWT_SECRET)
    assert verified_user.email_verified is True

    # Reusing the same verification token must fail as revoked
    with pytest.raises(TokenRevokedError):
        verify_email_with_token(session, verify_token, TEST_JWT_SECRET)

    # Duplicate email signup (case-insensitive) must fail
    with pytest.raises(AuthError):
        signup_user(session, "ALICE@civilquant.io", "AnotherPass#123", secret=TEST_JWT_SECRET)


def test_login_logout_jti_revocation_and_purpose_isolation(db_env) -> None:
    _, session, _ = db_env
    user, _ = signup_user(session, "bob@civilquant.io", "BuilderPass#99", secret=TEST_JWT_SECRET)

    logged_in_user, access_token, csrf_token, jti = login_user(
        session, "bob@civilquant.io", "BuilderPass#99", TEST_JWT_SECRET
    )
    assert logged_in_user.id == user.id
    assert csrf_token
    claims = decode_and_verify_token(session, access_token, TEST_JWT_SECRET)
    assert claims["sub"] == user.id
    assert claims["jti"] == jti
    assert claims["purpose"] == "access"

    logout_user(session, access_token, TEST_JWT_SECRET)
    with pytest.raises(TokenRevokedError):
        decode_and_verify_token(session, access_token, TEST_JWT_SECRET)


def test_five_failed_logins_lock_account_for_15_minutes(db_env) -> None:
    _, session, _ = db_env
    signup_user(session, "locktest@civilquant.io", "RightPass#2026", secret=TEST_JWT_SECRET)
    t0 = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

    for idx in range(4):
        with pytest.raises(AuthError) as exc_info:
            login_user(session, "locktest@civilquant.io", "WrongPass", TEST_JWT_SECRET, now=t0 + timedelta(seconds=idx))
        assert not isinstance(exc_info.value, AccountLockedError)

    # 5th failure locks for 15 minutes from t_lock (t0 + 10s -> locked until t0 + 15m10s)
    t_lock = t0 + timedelta(seconds=10)
    with pytest.raises(AccountLockedError):
        login_user(session, "locktest@civilquant.io", "WrongPass", TEST_JWT_SECRET, now=t_lock)

    # Even the correct password must be rejected while locked (< 15 min)
    with pytest.raises(AccountLockedError):
        login_user(
            session,
            "locktest@civilquant.io",
            "RightPass#2026",
            TEST_JWT_SECRET,
            now=t_lock + timedelta(minutes=14, seconds=59),
        )

    # After 15 minutes, correct password succeeds and resets failed_count
    t_unlock = t_lock + timedelta(minutes=15, seconds=1)
    user, token, _, _ = login_user(
        session,
        "locktest@civilquant.io",
        "RightPass#2026",
        TEST_JWT_SECRET,
        now=t_unlock,
    )
    assert user.email == "locktest@civilquant.io"
    assert decode_and_verify_token(session, token, TEST_JWT_SECRET, now=t_unlock)["sub"] == user.id
    attempt = session.get(LoginAttempt, "locktest@civilquant.io")
    assert attempt is not None
    assert attempt.failed_count == 0
    assert attempt.locked_until is None


def test_password_reset_invalidates_prior_access_tokens_and_rejects_purpose_confusion(db_env) -> None:
    _, session, _ = db_env
    user, _ = signup_user(session, "reset@civilquant.io", "OldPass#1234", secret=TEST_JWT_SECRET)
    _, old_access_token, _, _ = login_user(session, "reset@civilquant.io", "OldPass#1234", TEST_JWT_SECRET)
    assert decode_and_verify_token(session, old_access_token, TEST_JWT_SECRET)["sub"] == user.id

    reset_token = create_password_reset_token(session, "reset@civilquant.io", TEST_JWT_SECRET)

    # Reset token cannot be used as an access session token
    with pytest.raises(AuthError):
        decode_and_verify_token(session, reset_token, TEST_JWT_SECRET)

    updated = reset_password_with_token(session, reset_token, "NewPass#5678", TEST_JWT_SECRET)
    assert verify_password("NewPass#5678", updated.password_hash or "") is True

    # Reset token cannot be reused
    with pytest.raises(TokenRevokedError):
        reset_password_with_token(session, reset_token, "AnotherPass#999", TEST_JWT_SECRET)

    # Previously issued access token must be invalidated after password reset
    with pytest.raises(TokenRevokedError):
        decode_and_verify_token(session, old_access_token, TEST_JWT_SECRET)

    # New login works with new password and new access token verifies cleanly
    _, new_access_token, _, _ = login_user(session, "reset@civilquant.io", "NewPass#5678", TEST_JWT_SECRET)
    assert decode_and_verify_token(session, new_access_token, TEST_JWT_SECRET)["sub"] == user.id


def test_csrf_double_submit_validation() -> None:
    csrf = generate_csrf_token()
    assert len(csrf) >= 32
    verify_csrf_double_submit(csrf, csrf)

    with pytest.raises(CsrfError):
        verify_csrf_double_submit(csrf, "different-token")
    with pytest.raises(CsrfError):
        verify_csrf_double_submit(None, csrf)
    with pytest.raises(CsrfError):
        verify_csrf_double_submit(csrf, None)


def test_google_oauth_creates_and_links_verified_user(db_env) -> None:
    _, session, _ = db_env

    # Unverified Google email must be rejected
    with pytest.raises(AuthError):
        login_or_link_google_oauth(
            session,
            {"sub": "g-sub-0", "email": "unverified@gmail.com", "email_verified": False},
            TEST_JWT_SECRET,
        )

    # Provision new user via verifier callback
    def fake_verifier(raw_token: str) -> dict[str, object]:
        assert raw_token == "google-id-token-123"
        return {"sub": "g-sub-1", "email": "GUser@Gmail.com", "email_verified": True}

    g_user, access_token, csrf_token, _ = login_or_link_google_oauth(
        session, "google-id-token-123", TEST_JWT_SECRET, verifier=fake_verifier
    )
    assert g_user.email == "guser@gmail.com"
    assert g_user.google_sub == "g-sub-1"
    assert g_user.email_verified is True
    assert csrf_token
    assert decode_and_verify_token(session, access_token, TEST_JWT_SECRET)["sub"] == g_user.id

    # Link existing password user by email
    pw_user, _ = signup_user(session, "hybrid@civilquant.io", "HybridPass#123", secret=TEST_JWT_SECRET)
    assert pw_user.google_sub is None
    linked_user, _, _, _ = login_or_link_google_oauth(
        session,
        {"sub": "g-sub-2", "email": "hybrid@civilquant.io", "email_verified": True},
        TEST_JWT_SECRET,
    )
    assert linked_user.id == pw_user.id
    assert linked_user.google_sub == "g-sub-2"
    assert linked_user.email_verified is True


def test_dpdp_delete_user_account_wipes_db_disk_and_gcs(db_env) -> None:
    _, session, tmp_path = db_env
    user, access_token, _, _ = (
        lambda u: (u[0], *login_user(session, "dpdp@civilquant.io", "DeleteMe#2026", TEST_JWT_SECRET)[1:])
    )(signup_user(session, "dpdp@civilquant.io", "DeleteMe#2026", secret=TEST_JWT_SECRET))

    now = datetime.now(timezone.utc)
    job = Job(id="job-dpdp-1", user_id=user.id, expires_at=now + timedelta(days=30))
    session.add(job)
    session.flush()
    session.add(
        JobFile(
            id="jf-1",
            job_id=job.id,
            source_file="plan.pdf",
            mime_type="application/pdf",
            sha256="a" * 64,
            page_count=1,
            sheet_role="FRAMING_PLAN",
        )
    )
    session.add(ExtractedRow(row_id="r1", job_id=job.id, row_data_json="{}"))
    session.add(
        ManualEditAudit(
            id="aud-1",
            job_id=job.id,
            row_id="r1",
            field_name="width",
            old_val="230",
            new_val="300",
            edited_by=user.email,
        )
    )
    session.add(
        SignOffRecordModel(
            id="so-1",
            job_id=job.id,
            signed_by=user.email,
            snapshot_sha256="b" * 64,
            acknowledged_warnings_json="[]",
            is_valid=True,
        )
    )
    session.add(
        ApiVaultSlot(
            id="slot-1",
            user_id=user.id,
            priority=1,
            provider="gemini",
            model_chain_json='["gemini-2.5-flash"]',
            enc_dek="dek",
            enc_api_key="key",
            nonce="nonce",
            is_active=True,
        )
    )
    session.add(GcsConfig(user_id=user.id, bucket_name="cq-bucket", prefix="u1/", auth_mode="service_account"))
    session.add(
        TokenUsageLedger(
            id="tok-1",
            user_id=user.id,
            job_id=job.id,
            stage="STAGE1",
            slot_id="slot-1",
            provider="gemini",
            model="gemini-2.5-flash",
            input_tokens=100,
            output_tokens=50,
        )
    )
    session.commit()

    # Local files on disk for this job
    job_dir = tmp_path / "jobs" / job.id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "plan.pdf").write_bytes(b"%PDF-1.4")

    gcs_cleaned_users: list[str] = []
    delete_user_account(
        session,
        user.id,
        data_root=tmp_path,
        gcs_cleanup_fn=lambda uid: gcs_cleaned_users.append(uid),
    )

    assert gcs_cleaned_users == [user.id]
    assert not job_dir.exists()
    assert session.get(User, user.id) is None
    assert session.get(Job, job.id) is None
    assert session.query(JobFile).count() == 0
    assert session.query(ExtractedRow).count() == 0
    assert session.query(ManualEditAudit).count() == 0
    assert session.query(SignOffRecordModel).count() == 0
    assert session.query(ApiVaultSlot).count() == 0
    assert session.query(GcsConfig).count() == 0
    assert session.query(TokenUsageLedger).count() == 0
    assert session.get(LoginAttempt, "dpdp@civilquant.io") is None

    with pytest.raises(TokenRevokedError):
        decode_and_verify_token(session, access_token, TEST_JWT_SECRET)


def test_google_oauth_fails_closed_without_client_id(db_env, monkeypatch: pytest.MonkeyPatch) -> None:
    _, session, _ = db_env
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)

    with pytest.raises(AuthError, match="client_id"):
        login_or_link_google_oauth(session, "raw-google-id-token", TEST_JWT_SECRET)

    with pytest.raises(AuthError, match="client_id"):
        login_or_link_google_oauth(session, "raw-google-id-token", TEST_JWT_SECRET, client_id="   ")


def test_password_reset_cutoff_survives_revoked_token_ttl_purge(db_env) -> None:
    _, session, _ = db_env
    user, _ = signup_user(session, "purge@civilquant.io", "OldPass#1234", secret=TEST_JWT_SECRET)
    _, old_access_token, _, _ = login_user(session, "purge@civilquant.io", "OldPass#1234", TEST_JWT_SECRET)
    reset_token = create_password_reset_token(session, "purge@civilquant.io", TEST_JWT_SECRET)

    reset_password_with_token(session, reset_token, "NewPass#5678", TEST_JWT_SECRET)

    # Simulate a TTL purge running 2 hours later (after the 30-min reset token expired)
    purge_time = datetime.now(timezone.utc) + timedelta(hours=2)
    session.query(RevokedToken).filter(RevokedToken.expires_at < purge_time).delete(synchronize_session=False)
    session.commit()

    # The cutoff sentinel has a 24h TTL and encodes cutoff_us in jti, so pre-reset token stays revoked
    with pytest.raises(TokenRevokedError):
        decode_and_verify_token(session, old_access_token, TEST_JWT_SECRET)

    # And the cutoff sentinel row itself is still present with user_id scoped jti
    remaining = session.query(RevokedToken).filter(RevokedToken.user_id == user.id).all()
    assert len(remaining) == 1
    assert remaining[0].jti.startswith(f"__pw_reset_cutoff__:{user.id}:")


def test_empty_secret_exact_expiry_boundary_and_deleted_user_logout(db_env) -> None:
    _, session, _ = db_env
    user, _ = signup_user(session, "minors@civilquant.io", "MinorPass#123", secret=TEST_JWT_SECRET)
    t0 = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
    token, _, exp = issue_access_token(user.id, user.email, TEST_JWT_SECRET, expires_minutes=10, now=t0)

    # Empty / whitespace secret rejected on decode and logout
    for bad_secret in ("", "   "):
        with pytest.raises(AuthError):
            decode_and_verify_token(session, token, bad_secret, now=t0)
        with pytest.raises(AuthError):
            logout_user(session, token, bad_secret)

    # Explicit now == exp must treat token as expired (<= boundary)
    with pytest.raises(AuthError, match="expired"):
        decode_and_verify_token(session, token, TEST_JWT_SECRET, now=exp)

    # Deleting user first and then calling logout_user raises AuthError/TokenRevokedError cleanly (no IntegrityError)
    delete_user_account(session, user.id)
    with pytest.raises(TokenRevokedError):
        logout_user(session, token, TEST_JWT_SECRET)


def test_resolve_jwt_secret_fails_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CIVILQUANT_JWT_SECRET", raising=False)
    for env_val in ("prod", "production", "PRODUCTION"):
        monkeypatch.setenv("CIVILQUANT_ENV", env_val)
        with pytest.raises(AuthError, match="CIVILQUANT_JWT_SECRET"):
            resolve_jwt_secret()
        # Explicit secret argument overrides env requirement
        assert resolve_jwt_secret("explicit-prod-secret") == "explicit-prod-secret"

    monkeypatch.setenv("CIVILQUANT_JWT_SECRET", "env-prod-secret")
    assert resolve_jwt_secret() == "env-prod-secret"

    monkeypatch.delenv("CIVILQUANT_JWT_SECRET", raising=False)
    monkeypatch.setenv("CIVILQUANT_ENV", "development")
    assert len(resolve_jwt_secret()) >= 16


def test_google_oauth_rejects_non_boolean_email_verified_strings(db_env) -> None:
    _, session, _ = db_env
    for bad_verified in ("false", "true", "0", 1, None):
        with pytest.raises(AuthError, match="verified"):
            login_or_link_google_oauth(
                session,
                {
                    "sub": f"g-sub-bad-{bad_verified}",
                    "email": "strverify@gmail.com",
                    "email_verified": bad_verified,
                },
                TEST_JWT_SECRET,
            )


