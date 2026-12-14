"""SQLAlchemy 2.x relational schema (Spec §5.3.1) and engine/session helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Engine,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)
from sqlalchemy.pool import StaticPool


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_uuid() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    """Declarative base for all CivilQuant relational tables."""


class User(Base):
    """Authenticated CivilQuant user account."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    revoked_tokens: Mapped[list[RevokedToken]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    vault_slots: Mapped[list[ApiVaultSlot]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    gcs_config: Mapped[GcsConfig | None] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )
    jobs: Mapped[list[Job]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    token_usage_entries: Mapped[list[TokenUsageLedger]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RevokedToken(Base):
    """JWT jti blocklist and per-user password-reset revocation markers."""

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped[User] = relationship(back_populates="revoked_tokens")


class LoginAttempt(Base):
    """DB-backed failed login counter and 15-minute lockout tracker."""

    __tablename__ = "login_attempts"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApiVaultSlot(Base):
    """Per-user BYOK AI provider slot protected via AES-256-GCM envelope encryption."""

    __tablename__ = "api_vault_slots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_chain_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    enc_dek: Mapped[str] = mapped_column(Text, nullable=False)
    enc_api_key: Mapped[str] = mapped_column(Text, nullable=False)
    nonce: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    user: Mapped[User] = relationship(back_populates="vault_slots")


class GcsConfig(Base):
    """Per-user bucket-scoped Google Cloud Storage configuration."""

    __tablename__ = "gcs_configs"

    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    bucket_name: Mapped[str] = mapped_column(String(255), nullable=False)
    prefix: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    auth_mode: Mapped[str] = mapped_column(String(64), nullable=False, default="service_account")
    enc_sa_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    enc_oauth_refresh: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="gcs_config")


class Job(Base):
    """Multi-sheet blueprint takeoff job with DPDP retention TTL."""

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="CREATED")
    active_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="INGEST")
    verifier_status: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING")
    baseline_status: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped[User] = relationship(back_populates="jobs")
    files: Mapped[list[JobFile]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    extracted_rows: Mapped[list[ExtractedRow]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    edit_audits: Mapped[list[ManualEditAudit]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    signoff_records: Mapped[list[SignOffRecordModel]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class JobFile(Base):
    """Uploaded drawing file metadata belonging to a job."""

    __tablename__ = "job_files"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_file: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sheet_role: Mapped[str] = mapped_column(String(64), nullable=False, default="UNKNOWN")

    job: Mapped[Job] = relationship(back_populates="files")


class ExtractedRow(Base):
    """Stage 1-3 structural row state scoped by composite PK (row_id, job_id)."""

    __tablename__ = "extracted_rows"

    row_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    bbox_px_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_unit: Mapped[str] = mapped_column(String(32), nullable=False, default="mm")
    status_flag: Mapped[str] = mapped_column(String(64), nullable=False, default="OK")
    verifier_status: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING")
    manual_review_status: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING")
    row_data_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    job: Mapped[Job] = relationship(back_populates="extracted_rows")


class ManualEditAudit(Base):
    """Immutable Stage 3 manual edit audit entry."""

    __tablename__ = "manual_edit_audit"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_id: Mapped[str] = mapped_column(String(64), nullable=False)
    field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    old_val: Mapped[str] = mapped_column(Text, nullable=False, default="")
    new_val: Mapped[str] = mapped_column(Text, nullable=False, default="")
    edited_by: Mapped[str] = mapped_column(String(320), nullable=False)
    edited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    job: Mapped[Job] = relationship(back_populates="edit_audits")


class SignOffRecordModel(Base):
    """Persisted SHA-256 Stage 3 sign-off gate record."""

    __tablename__ = "signoff_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    signed_by: Mapped[str] = mapped_column(String(320), nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    acknowledged_warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    invalidated_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    job: Mapped[Job] = relationship(back_populates="signoff_records")


class TokenUsageLedger(Base):
    """Per-user token consumption attribution across pipeline stages and BYOK slots."""

    __tablename__ = "token_usage_ledger"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    slot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="token_usage_entries")


def _enable_sqlite_foreign_keys(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def create_db_engine(db_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite (thread-safe + FKs) or PostgreSQL."""
    kwargs: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    is_sqlite = db_url.startswith("sqlite")
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
        if db_url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool

    engine = create_engine(db_url, **kwargs)
    if is_sqlite:
        _enable_sqlite_foreign_keys(engine)
    return engine


def init_db(engine: Engine) -> None:
    """Create all 11 relational tables if they do not already exist."""
    Base.metadata.create_all(bind=engine)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured SQLAlchemy Session factory."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
