"""Hardened Argon2id, PyJWT jti-revoked session, CSRF double-submit, lockout, and DPDP account lifecycle."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import shutil
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import jwt
from argon2 import PasswordHasher, Type as Argon2Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import (
    ApiVaultSlot,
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
)

MAX_FAILED_LOGIN_ATTEMPTS: int = 5
LOCKOUT_DURATION: timedelta = timedelta(minutes=15)
_PASSWORD_RESET_CUTOFF_PREFIX: str = "__pw_reset_cutoff__:"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PASSWORD_HASHER = PasswordHasher(type=Argon2Type.ID)
_DUMMY_PASSWORD_HASH: str = _PASSWORD_HASHER.hash("civilquant-timing-dummy-password-not-used")
_EPHEMERAL_DEV_JWT_SECRET: str = secrets.token_urlsafe(32)
_DEFAULT_RESET_CUTOFF_TTL_HOURS: int = 24


class AuthError(ValueError):
    """Base authentication and authorization error."""


class AccountLockedError(AuthError):
    """Raised when an account exceeds failed login attempts and enters cooldown."""


class TokenRevokedError(AuthError):
    """Raised when a JWT has been revoked, invalidated by password reset, or belongs to a deleted user."""


class CsrfError(AuthError):
    """Raised when double-submit CSRF cookie and header tokens are missing or mismatched."""


def resolve_jwt_secret(secret: str | None = None) -> str:
    """Resolve explicit JWT secret, env var CIVILQUANT_JWT_SECRET, or an ephemeral dev secret."""
    if secret and secret.strip():
        return secret.strip()
    env_secret = os.environ.get("CIVILQUANT_JWT_SECRET", "").strip()
    if env_secret:
        return env_secret
    env_name = os.environ.get("CIVILQUANT_ENV", "").strip().lower()
    if env_name in {"prod", "production"}:
        raise AuthError("CIVILQUANT_JWT_SECRET must be configured in production.")
    return _EPHEMERAL_DEV_JWT_SECRET


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise AuthError("Email must be a string.")
    normalized = email.strip().lower()
    if not normalized or not _EMAIL_RE.match(normalized):
        raise AuthError("Invalid email address.")
    return normalized


def _validate_new_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 6:
        raise AuthError("Password must be at least 6 characters.")
    return password


def hash_password(password: str) -> str:
    """Hash a password using Argon2id."""
    if not isinstance(password, str) or not password:
        raise AuthError("Password must be a non-empty string.")
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    if not password or not password_hash:
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _require_secret(secret: str) -> str:
    if not isinstance(secret, str) or not secret.strip():
        raise AuthError("JWT signing secret must not be empty.")
    return secret


def _issue_jwt_token(
    user_id: str,
    email: str,
    secret: str,
    *,
    purpose: str,
    expires_minutes: int,
    now: datetime | None = None,
) -> tuple[str, str, datetime]:
    _require_secret(secret)
    issued_at = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=expires_minutes)
    jti = uuid4().hex
    payload = {
        "sub": user_id,
        "email": _normalize_email(email),
        "jti": jti,
        "purpose": purpose,
        "iat": int(issued_at.timestamp()),
        "iat_us": int(issued_at.timestamp() * 1_000_000),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    return token, jti, expires_at


def issue_access_token(
    user_id: str,
    email: str,
    secret: str,
    expires_minutes: int = 60,
    *,
    now: datetime | None = None,
) -> tuple[str, str, datetime]:
    """Issue a signed HS256 JWT access token with unique jti and purpose='access'."""
    return _issue_jwt_token(
        user_id=user_id,
        email=email,
        secret=secret,
        purpose="access",
        expires_minutes=expires_minutes,
        now=now,
    )


def revoke_token(db: Session, jti: str, user_id: str, expires_at: datetime) -> None:
    """Persist a revoked token jti in revoked_tokens idempotently."""
    if not jti:
        raise AuthError("Cannot revoke token without jti.")
    existing = db.get(RevokedToken, jti)
    normalized_exp = _ensure_utc(expires_at)
    if existing is None:
        db.add(RevokedToken(jti=jti, user_id=user_id, expires_at=normalized_exp))
    else:
        existing.expires_at = normalized_exp
    db.commit()


def _upsert_password_reset_cutoff(
    db: Session,
    user_id: str,
    cutoff_at: datetime,
    max_ttl_hours: int = _DEFAULT_RESET_CUTOFF_TTL_HOURS,
) -> None:
    normalized_cutoff = _ensure_utc(cutoff_at)
    cutoff_us = int(normalized_cutoff.timestamp() * 1_000_000)
    prefix = f"{_PASSWORD_RESET_CUTOFF_PREFIX}{user_id}:"
    legacy_jti = f"{_PASSWORD_RESET_CUTOFF_PREFIX}{user_id}"

    db.execute(
        delete(RevokedToken).where(
            RevokedToken.user_id == user_id,
            (RevokedToken.jti.like(f"{prefix}%")) | (RevokedToken.jti == legacy_jti),
        )
    )
    db.add(
        RevokedToken(
            jti=f"{prefix}{cutoff_us}",
            user_id=user_id,
            expires_at=normalized_cutoff + timedelta(hours=max_ttl_hours),
        )
    )


def decode_and_verify_token(
    db: Session,
    token: str,
    secret: str,
    *,
    expected_purpose: str | None = "access",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Decode and validate JWT signature, expiry, purpose, jti blocklist, and user existence."""
    _require_secret(secret)
    if not isinstance(token, str) or not token.strip():
        raise AuthError("Authentication token is missing.")
    try:
        decode_options: dict[str, Any] = {
            "require": ["sub", "jti", "exp", "iat", "purpose"],
            "verify_exp": now is None,
        }
        claims: dict[str, Any] = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options=decode_options,
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid authentication token.") from exc

    if now is not None:
        now_ts = int(_ensure_utc(now).timestamp())
        if int(claims["exp"]) <= now_ts:
            raise AuthError("Token has expired.")

    if expected_purpose is not None and claims.get("purpose") != expected_purpose:
        raise AuthError(f"Invalid token purpose: expected {expected_purpose}.")

    jti = str(claims["jti"])
    user_id = str(claims["sub"])

    if db.get(RevokedToken, jti) is not None:
        raise TokenRevokedError("Token has been revoked.")

    cutoff_prefix = f"{_PASSWORD_RESET_CUTOFF_PREFIX}{user_id}:"
    cutoff_rows = list(
        db.scalars(
            select(RevokedToken).where(
                RevokedToken.user_id == user_id,
                RevokedToken.jti.like(f"{cutoff_prefix}%"),
            )
        ).all()
    )
    if cutoff_rows:
        token_iat_us = int(claims.get("iat_us", int(claims["iat"]) * 1_000_000))
        latest_cutoff_us = max(int(row.jti.rsplit(":", 1)[1]) for row in cutoff_rows)
        if token_iat_us < latest_cutoff_us:
            raise TokenRevokedError("Token invalidated by password reset.")

    if db.get(User, user_id) is None:
        raise TokenRevokedError("User account no longer exists.")

    return claims


def generate_csrf_token() -> str:
    """Generate a high-entropy CSRF token for double-submit cookie protection."""
    return secrets.token_urlsafe(32)


def verify_csrf_double_submit(cookie_token: str | None, header_token: str | None) -> None:
    """Verify double-submit CSRF cookie and X-CSRF-Token header match in constant time."""
    if not cookie_token or not header_token:
        raise CsrfError("CSRF token is missing.")
    if not hmac.compare_digest(cookie_token, header_token):
        raise CsrfError("CSRF token mismatch.")


def _clear_login_attempts(db: Session, email: str, now: datetime | None = None) -> None:
    attempt = db.get(LoginAttempt, email)
    if attempt is not None:
        attempt.failed_count = 0
        attempt.locked_until = None
        if now is not None:
            attempt.last_attempt_at = _ensure_utc(now)


def signup_user(
    db: Session,
    email: str,
    password: str,
    secret: str | None = None,
) -> tuple[User, str]:
    """Register a new unverified user with Argon2id hash and return (user, verify_email_token)."""
    normalized_email = _normalize_email(email)
    _validate_new_password(password)

    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise AuthError("An account with this email already exists.")

    user = User(
        id=uuid4().hex,
        email=normalized_email,
        password_hash=hash_password(password),
        email_verified=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    signing_secret = resolve_jwt_secret(secret)
    verify_token, _, _ = _issue_jwt_token(
        user_id=user.id,
        email=user.email,
        secret=signing_secret,
        purpose="verify_email",
        expires_minutes=60 * 24,
    )
    return user, verify_token


def verify_email_with_token(db: Session, token: str, secret: str) -> User:
    """Verify a user's email address from a single-use verify_email token."""
    claims = decode_and_verify_token(db, token, secret, expected_purpose="verify_email")
    user = db.get(User, str(claims["sub"]))
    if user is None:
        raise AuthError("User account not found.")

    user.email_verified = True
    exp_dt = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
    db.add(RevokedToken(jti=str(claims["jti"]), user_id=user.id, expires_at=exp_dt))
    db.commit()
    db.refresh(user)
    return user


def login_user(
    db: Session,
    email: str,
    password: str,
    secret: str,
    now: datetime | None = None,
) -> tuple[User, str, str, str]:
    """Authenticate email/password with 5-attempt / 15-min lockout and return (user, jwt, csrf, jti)."""
    normalized_email = _normalize_email(email)
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)

    attempt = db.get(LoginAttempt, normalized_email)
    if attempt is not None and attempt.locked_until is not None:
        locked_until = _ensure_utc(attempt.locked_until)
        if current_time < locked_until:
            raise AccountLockedError(
                f"Account temporarily locked due to failed logins. Try again after {locked_until.isoformat()}."
            )
        attempt.failed_count = 0
        attempt.locked_until = None

    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or user.password_hash is None:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        valid = False
    else:
        valid = verify_password(password, user.password_hash)

    if not valid:
        if attempt is None:
            attempt = LoginAttempt(email=normalized_email, failed_count=0)
            db.add(attempt)
        attempt.failed_count += 1
        attempt.last_attempt_at = current_time
        if attempt.failed_count >= MAX_FAILED_LOGIN_ATTEMPTS:
            attempt.locked_until = current_time + LOCKOUT_DURATION
            db.commit()
            raise AccountLockedError(
                f"Account locked for 15 minutes after {MAX_FAILED_LOGIN_ATTEMPTS} consecutive failed logins."
            )
        db.commit()
        raise AuthError("Invalid email or password.")

    _clear_login_attempts(db, normalized_email, now=current_time)
    access_token, jti, _ = issue_access_token(
        user_id=user.id,
        email=user.email,
        secret=secret,
        now=current_time,
    )
    csrf_token = generate_csrf_token()
    db.commit()
    db.refresh(user)
    return user, access_token, csrf_token, jti


def logout_user(db: Session, token: str, secret: str) -> None:
    """Revoke the supplied JWT's jti so subsequent requests fail with TokenRevokedError."""
    _require_secret(secret)
    if not isinstance(token, str) or not token.strip():
        raise AuthError("Missing token.")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"require": ["sub", "jti", "exp"], "verify_exp": False},
        )
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid authentication token.") from exc

    user_id = str(claims["sub"])
    if db.get(User, user_id) is None:
        raise TokenRevokedError("User account no longer exists.")

    exp_dt = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
    revoke_token(db, str(claims["jti"]), user_id, exp_dt)


def create_password_reset_token(db: Session, email: str, secret: str, expires_minutes: int = 30) -> str:
    """Issue a short-lived password reset token (purpose='reset_password') for an existing account."""
    normalized_email = _normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None:
        raise AuthError("Account not found.")
    token, _, _ = _issue_jwt_token(
        user_id=user.id,
        email=user.email,
        secret=secret,
        purpose="reset_password",
        expires_minutes=expires_minutes,
    )
    return token


def reset_password_with_token(
    db: Session,
    token: str,
    new_password: str,
    secret: str,
) -> User:
    """Reset user password, consume reset token jti, clear lockouts, and invalidate prior access tokens."""
    claims = decode_and_verify_token(db, token, secret, expected_purpose="reset_password")
    _validate_new_password(new_password)

    user = db.get(User, str(claims["sub"]))
    if user is None:
        raise AuthError("User account not found.")

    user.password_hash = hash_password(new_password)
    _clear_login_attempts(db, user.email)

    exp_dt = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
    reset_jti = str(claims["jti"])
    if db.get(RevokedToken, reset_jti) is None:
        db.add(RevokedToken(jti=reset_jti, user_id=user.id, expires_at=exp_dt))

    _upsert_password_reset_cutoff(db, user.id, datetime.now(timezone.utc))
    db.commit()
    db.refresh(user)
    return user


def _resolve_google_claims(
    id_token_or_claims: str | dict[str, Any],
    verifier: Callable[[str], dict[str, Any]] | None,
    client_id: str | None = None,
) -> dict[str, Any]:
    if isinstance(id_token_or_claims, dict):
        return id_token_or_claims
    if isinstance(id_token_or_claims, str):
        token_str = id_token_or_claims.strip()
        if not token_str:
            raise AuthError("Google ID token must not be empty.")
        if verifier is not None:
            return verifier(token_str)
        resolved_client_id = (
            client_id if client_id is not None else os.environ.get("GOOGLE_CLIENT_ID", "")
        ).strip()
        if not resolved_client_id:
            raise AuthError("Google OAuth client_id is not configured.")
        try:
            from google.auth.transport import requests as google_requests
            from google.oauth2 import id_token as google_id_token

            claims = google_id_token.verify_oauth2_token(
                token_str,
                google_requests.Request(),
                audience=resolved_client_id,
            )
            return dict(claims)
        except Exception as exc:
            raise AuthError(f"Google ID token verification failed: {exc}") from exc
    raise AuthError("Unsupported Google OAuth payload.")


def login_or_link_google_oauth(
    db: Session,
    id_token_or_claims: str | dict[str, Any],
    secret: str,
    verifier: Callable[[str], dict[str, Any]] | None = None,
    client_id: str | None = None,
) -> tuple[User, str, str, str]:
    """Authenticate or link a verified Google account and return (user, jwt, csrf, jti)."""
    claims = _resolve_google_claims(id_token_or_claims, verifier, client_id=client_id)
    google_sub = str(claims.get("sub") or "").strip()
    if not google_sub:
        raise AuthError("Google OAuth claims missing subject ('sub').")
    if claims.get("email_verified") is not True:
        raise AuthError("Google account email must be verified.")

    normalized_email = _normalize_email(str(claims.get("email") or ""))

    user = db.scalar(select(User).where(User.google_sub == google_sub))
    if user is None:
        user = db.scalar(select(User).where(User.email == normalized_email))
        if user is None:
            user = User(
                id=uuid4().hex,
                email=normalized_email,
                password_hash=None,
                email_verified=True,
                google_sub=google_sub,
            )
            db.add(user)
        else:
            user.google_sub = google_sub
            user.email_verified = True
    else:
        user.email_verified = True

    db.flush()
    access_token, jti, _ = issue_access_token(
        user_id=user.id,
        email=user.email,
        secret=secret,
    )
    csrf_token = generate_csrf_token()
    db.commit()
    db.refresh(user)
    return user, access_token, csrf_token, jti


def delete_user_account(
    db: Session,
    user_id: str,
    data_root: Path | None = None,
    gcs_cleanup_fn: Callable[[str], None] | None = None,
) -> None:
    """DPDP account deletion: purge optional GCS objects, local job directories, and all DB records."""
    user = db.get(User, user_id)
    if user is None:
        raise AuthError("User account not found.")

    if gcs_cleanup_fn is not None:
        gcs_cleanup_fn(user_id)

    job_ids = list(db.scalars(select(Job.id).where(Job.user_id == user_id)).all())

    if data_root is not None and job_ids:
        jobs_base = (Path(data_root) / "jobs").resolve()
        for job_id in job_ids:
            job_dir = (jobs_base / job_id).resolve()
            if job_dir.parent == jobs_base and job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)

    if job_ids:
        db.execute(delete(SignOffRecordModel).where(SignOffRecordModel.job_id.in_(job_ids)))
        db.execute(delete(ManualEditAudit).where(ManualEditAudit.job_id.in_(job_ids)))
        db.execute(delete(ExtractedRow).where(ExtractedRow.job_id.in_(job_ids)))
        db.execute(delete(JobFile).where(JobFile.job_id.in_(job_ids)))
        db.execute(delete(Job).where(Job.id.in_(job_ids)))

    db.execute(delete(TokenUsageLedger).where(TokenUsageLedger.user_id == user_id))
    db.execute(delete(ApiVaultSlot).where(ApiVaultSlot.user_id == user_id))
    db.execute(delete(GcsConfig).where(GcsConfig.user_id == user_id))
    db.execute(delete(RevokedToken).where(RevokedToken.user_id == user_id))
    db.execute(delete(LoginAttempt).where(LoginAttempt.email == user.email))
    db.execute(delete(User).where(User.id == user_id))
    db.commit()
