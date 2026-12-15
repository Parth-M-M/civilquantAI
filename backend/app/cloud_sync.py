"""Per-user bucket-scoped Google Cloud Storage connector, sync, and .cqoffline.json re-import."""

from __future__ import annotations

import json
import mimetypes
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import GcsConfig, Job, SignOffRecordModel, User
from app.user_vault import (
    VaultSecurityError,
    decrypt_secret,
    encrypt_secret,
    mask_secret,
    resolve_master_kek,
)

_BUCKET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$")
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

LEAST_PRIVILEGE_ADVISORY: str = (
    "Grant only roles/storage.objectUser on this single bucket/prefix "
    "(never project-wide Storage Admin)."
)
_SUPPORTED_AUTH_MODES: frozenset[str] = frozenset({"service_account", "oauth_refresh"})


class GcsConfigError(ValueError):
    """Raised when GCS configuration, bucket validation, tenant scoping, or sync fails."""


@runtime_checkable
class CloudStorageClientProtocol(Protocol):
    """Pluggable storage client interface for bucket-scoped GCS operations."""

    def check_bucket_access(self, bucket_name: str, prefix: str = "") -> bool: ...

    def upload_bytes(
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str: ...

    def download_bytes(self, bucket_name: str, object_name: str) -> bytes: ...

    def list_prefix(self, bucket_name: str, prefix: str) -> list[str]: ...

    def delete_prefix(self, bucket_name: str, prefix: str) -> int: ...


class _GoogleCloudStorageAdapter:
    """Default CloudStorageClientProtocol adapter backed by google-cloud-storage."""

    def __init__(self, creds_payload: dict[str, Any]) -> None:
        from google.cloud import storage  # type: ignore[import-untyped]
        from google.oauth2 import credentials as oauth_credentials
        from google.oauth2 import service_account

        auth_mode = creds_payload["auth_mode"]
        secret_text = creds_payload["secret"]
        if auth_mode == "service_account":
            info = json.loads(secret_text)
            creds = service_account.Credentials.from_service_account_info(info)
            project_id = info.get("project_id")
            self._client = storage.Client(project=project_id, credentials=creds)
        elif auth_mode == "oauth_refresh":
            try:
                parsed = json.loads(secret_text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict) and parsed.get("refresh_token"):
                creds = oauth_credentials.Credentials(
                    token=None,
                    refresh_token=str(parsed["refresh_token"]),
                    token_uri=str(parsed.get("token_uri") or "https://oauth2.googleapis.com/token"),
                    client_id=parsed.get("client_id") or os.environ.get("GOOGLE_CLIENT_ID"),
                    client_secret=parsed.get("client_secret") or os.environ.get("GOOGLE_CLIENT_SECRET"),
                )
            else:
                creds = oauth_credentials.Credentials(
                    token=None,
                    refresh_token=secret_text,
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id=os.environ.get("GOOGLE_CLIENT_ID"),
                    client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
                )
            self._client = storage.Client(credentials=creds)
        else:
            raise GcsConfigError(f"Unsupported GCS auth_mode: {auth_mode}")

    def check_bucket_access(self, bucket_name: str, prefix: str = "") -> bool:
        try:
            list(self._client.list_blobs(bucket_name, prefix=prefix or None, max_results=1))
            return True
        except Exception:
            return False

    def upload_bytes(
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        bucket = self._client.bucket(bucket_name)
        blob = bucket.blob(object_name)
        blob.upload_from_string(data, content_type=content_type)
        return f"gs://{bucket_name}/{object_name}"

    def download_bytes(self, bucket_name: str, object_name: str) -> bytes:
        bucket = self._client.bucket(bucket_name)
        blob = bucket.blob(object_name)
        return bytes(blob.download_as_bytes())

    def list_prefix(self, bucket_name: str, prefix: str) -> list[str]:
        return sorted(blob.name for blob in self._client.list_blobs(bucket_name, prefix=prefix))

    def delete_prefix(self, bucket_name: str, prefix: str) -> int:
        bucket = self._client.bucket(bucket_name)
        blobs = list(self._client.list_blobs(bucket_name, prefix=prefix))
        for blob in blobs:
            blob.delete()
        return len(blobs)


def validate_bucket_name(bucket: str) -> str:
    """Validate GCS bucket naming rules and reject path/scheme injections."""
    if not isinstance(bucket, str):
        raise GcsConfigError("GCS bucket name must be a string.")
    cleaned = bucket.strip()
    if not cleaned:
        raise GcsConfigError("GCS bucket name must not be empty.")
    if "gs://" in cleaned.lower() or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise GcsConfigError("Invalid GCS bucket name: path separators, '..', or 'gs://' are forbidden.")
    if not _BUCKET_NAME_RE.fullmatch(cleaned):
        raise GcsConfigError(
            "Invalid GCS bucket name: must be 3-63 lowercase chars [a-z0-9._-] starting/ending with alphanumeric."
        )
    if ".-" in cleaned or "-." in cleaned or _IPV4_RE.fullmatch(cleaned):
        raise GcsConfigError("Invalid GCS bucket name format.")
    return cleaned


def sanitize_gcs_prefix(prefix: str | None) -> str:
    """Normalize optional GCS prefix and reject traversal or scheme injection."""
    if prefix is None:
        return ""
    if not isinstance(prefix, str):
        raise GcsConfigError("GCS prefix must be a string.")
    raw = prefix.strip()
    if not raw:
        return ""
    if "gs://" in raw.lower() or "\\" in raw or "\x00" in raw:
        raise GcsConfigError("Invalid GCS prefix: scheme or backslash characters are forbidden.")
    segments = [seg for seg in raw.strip("/").split("/") if seg]
    for seg in segments:
        if seg in {".", ".."} or ".." in seg:
            raise GcsConfigError("Invalid GCS prefix: path traversal is forbidden.")
    return "/".join(segments)


def _pack_encrypted_blob(plaintext: str, kek: bytes) -> str:
    enc_dek_b64, enc_secret_b64, nonce_b64 = encrypt_secret(plaintext, kek)
    return json.dumps(
        {
            "enc_dek": enc_dek_b64,
            "enc_secret": enc_secret_b64,
            "nonce": nonce_b64,
        },
        separators=(",", ":"),
    )


def _unpack_encrypted_blob(blob_json: str, kek: bytes) -> str:
    try:
        payload = json.loads(blob_json)
        enc_dek = str(payload["enc_dek"])
        enc_secret = str(payload["enc_secret"])
        nonce = str(payload["nonce"])
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise GcsConfigError("Malformed encrypted GCS credential payload.") from exc
    try:
        return decrypt_secret(enc_dek, enc_secret, nonce, kek)
    except VaultSecurityError as exc:
        raise GcsConfigError(f"Unable to decrypt GCS credentials: {exc}") from exc


def _mask_gcs_credential(config: GcsConfig, kek: bytes | None) -> str:
    blob = config.enc_sa_json if config.auth_mode == "service_account" else config.enc_oauth_refresh
    if not blob:
        return "••••"
    effective_kek = kek
    if effective_kek is None:
        try:
            effective_kek = resolve_master_kek()
        except VaultSecurityError:
            return "••••"
    try:
        plaintext = _unpack_encrypted_blob(blob, effective_kek)
    except GcsConfigError:
        return "••••"

    if config.auth_mode == "service_account":
        try:
            sa_obj = json.loads(plaintext)
            client_email = str(sa_obj.get("client_email") or "").strip()
            if client_email:
                return mask_secret(client_email)
        except json.JSONDecodeError:
            pass
    return mask_secret(plaintext)


def _summary_from_config(config: GcsConfig, masked_credential: str) -> dict[str, Any]:
    return {
        "user_id": config.user_id,
        "bucket_name": config.bucket_name,
        "prefix": config.prefix,
        "auth_mode": config.auth_mode,
        "has_credentials": bool(config.enc_sa_json or config.enc_oauth_refresh),
        "masked_credential": masked_credential,
        "verified_at": config.verified_at.isoformat() if config.verified_at else None,
        "least_privilege_note": LEAST_PRIVILEGE_ADVISORY,
    }


def save_gcs_config(
    db: Session,
    user_id: str,
    bucket_name: str,
    *,
    prefix: str = "",
    auth_mode: str = "service_account",
    service_account_json: str | dict[str, Any] | None = None,
    oauth_refresh_token: str | None = None,
    kek: bytes | None = None,
) -> dict[str, Any]:
    """Save or update a user's encrypted bucket-scoped GCS configuration."""
    if db.get(User, user_id) is None:
        raise GcsConfigError("User account not found.")

    clean_bucket = validate_bucket_name(bucket_name)
    clean_prefix = sanitize_gcs_prefix(prefix)
    mode = (auth_mode or "").strip().lower()
    if mode not in _SUPPORTED_AUTH_MODES:
        raise GcsConfigError(f"Unsupported auth_mode '{auth_mode}'. Expected service_account or oauth_refresh.")

    effective_kek = kek if kek is not None else resolve_master_kek()
    existing = db.get(GcsConfig, user_id)

    enc_sa_json: str | None = None
    enc_oauth_refresh: str | None = None
    masked_preview = "••••"

    if mode == "service_account":
        is_blank_sa = service_account_json is None or (
            isinstance(service_account_json, str) and not service_account_json.strip()
        )
        if not is_blank_sa:
            if isinstance(service_account_json, dict):
                if not service_account_json:
                    raise GcsConfigError("service_account_json must be a non-empty JSON object.")
                sa_obj = service_account_json
                sa_text = json.dumps(sa_obj)
            elif isinstance(service_account_json, str):
                sa_text = service_account_json.strip()
                try:
                    sa_obj = json.loads(sa_text)
                except json.JSONDecodeError as exc:
                    raise GcsConfigError("service_account_json must be valid JSON.") from exc
                if not isinstance(sa_obj, dict) or not sa_obj:
                    raise GcsConfigError("service_account_json must be a non-empty JSON object.")
            else:
                raise GcsConfigError("service_account_json must be a non-empty JSON object.")
            enc_sa_json = _pack_encrypted_blob(sa_text, effective_kek)
            client_email = str(sa_obj.get("client_email") or "").strip()
            masked_preview = mask_secret(client_email) if client_email else mask_secret(sa_text)
        elif existing is not None and existing.enc_sa_json:
            enc_sa_json = existing.enc_sa_json
            masked_preview = _mask_gcs_credential(existing, effective_kek)
        else:
            raise GcsConfigError("service_account_json is required for service_account auth_mode.")
    else:
        if oauth_refresh_token is not None and oauth_refresh_token.strip():
            token_text = oauth_refresh_token.strip()
            enc_oauth_refresh = _pack_encrypted_blob(token_text, effective_kek)
            masked_preview = mask_secret(token_text)
        elif existing is not None and existing.enc_oauth_refresh:
            enc_oauth_refresh = existing.enc_oauth_refresh
            masked_preview = _mask_gcs_credential(existing, effective_kek)
        else:
            raise GcsConfigError("oauth_refresh_token is required for oauth_refresh auth_mode.")

    if existing is None:
        config = GcsConfig(
            user_id=user_id,
            bucket_name=clean_bucket,
            prefix=clean_prefix,
            auth_mode=mode,
            enc_sa_json=enc_sa_json,
            enc_oauth_refresh=enc_oauth_refresh,
            verified_at=None,
        )
        db.add(config)
    else:
        config = existing
        config.bucket_name = clean_bucket
        config.prefix = clean_prefix
        config.auth_mode = mode
        config.enc_sa_json = enc_sa_json
        config.enc_oauth_refresh = enc_oauth_refresh
        config.verified_at = None

    db.commit()
    db.refresh(config)
    return _summary_from_config(config, masked_preview)


def get_gcs_config_summary(
    db: Session,
    user_id: str,
    kek: bytes | None = None,
) -> dict[str, Any] | None:
    """Return masked GCS config summary for user_id without exposing credentials."""
    config = db.get(GcsConfig, user_id)
    if config is None:
        return None
    masked = _mask_gcs_credential(config, kek)
    return _summary_from_config(config, masked)


def _resolve_gcs_client(
    db: Session,
    user_id: str,
    kek: bytes,
    client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> tuple[GcsConfig, CloudStorageClientProtocol]:
    config = db.get(GcsConfig, user_id)
    if config is None:
        raise GcsConfigError("GCS configuration is not set up for this user.")

    blob = config.enc_sa_json if config.auth_mode == "service_account" else config.enc_oauth_refresh
    if not blob:
        raise GcsConfigError("GCS credentials are missing for this configuration.")

    secret = _unpack_encrypted_blob(blob, kek)
    creds_payload = {
        "auth_mode": config.auth_mode,
        "bucket_name": config.bucket_name,
        "prefix": config.prefix,
        "secret": secret,
    }
    try:
        if client_factory is not None:
            client = client_factory(creds_payload)
        else:
            client = _GoogleCloudStorageAdapter(creds_payload)
    except GcsConfigError:
        raise
    except Exception as exc:
        raise GcsConfigError(f"Failed to initialize GCS client: {exc}") from exc
    return config, client


def test_gcs_connection(
    db: Session,
    user_id: str,
    kek: bytes,
    client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> dict[str, Any]:
    """Verify bucket-scoped read/write access and persist verified_at timestamp on success."""
    config, client = _resolve_gcs_client(db, user_id, kek, client_factory=client_factory)
    try:
        accessible = client.check_bucket_access(config.bucket_name, config.prefix)
    except Exception as exc:
        raise GcsConfigError(f"GCS connection check failed: {exc}") from exc

    if not accessible:
        raise GcsConfigError(f"Bucket '{config.bucket_name}' is not accessible with the supplied credentials.")

    config.verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(config)
    summary = _summary_from_config(config, _mask_gcs_credential(config, kek))
    summary["ok"] = True
    return summary


test_gcs_connection.__test__ = False  # type: ignore[attr-defined]


def _require_user_job(db: Session, user_id: str, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise GcsConfigError(f"Job '{job_id}' not found.")
    if job.user_id != user_id:
        raise GcsConfigError("Job does not belong to the authenticated user.")
    return job


def _job_gcs_prefix(config: GcsConfig, job_id: str) -> str:
    clean_job_id = sanitize_gcs_prefix(job_id)
    if not clean_job_id or "/" in clean_job_id:
        raise GcsConfigError("Invalid job_id for GCS prefix.")
    return f"{config.prefix}/{clean_job_id}" if config.prefix else clean_job_id


def _guess_content_type(filename: str) -> str:
    guessed, _ = mimetypes.guess_type(filename)
    if guessed:
        return guessed
    if filename.lower().endswith(".md"):
        return "text/markdown"
    return "application/octet-stream"


def _safe_rel_object_path(rel: str) -> str:
    cleaned = sanitize_gcs_prefix(rel)
    if not cleaned:
        raise GcsConfigError("Artifact object name must not be empty.")
    return cleaned


def _upload_object_bytes(
    client: CloudStorageClientProtocol,
    bucket_name: str,
    object_name: str,
    data: bytes,
    content_type: str,
) -> str:
    try:
        return client.upload_bytes(
            bucket_name,
            object_name,
            data,
            content_type=content_type,
        )
    except GcsConfigError:
        raise
    except Exception as exc:
        raise GcsConfigError(f"GCS upload failed for '{object_name}': {exc}") from exc


def sync_job_to_gcs(
    db: Session,
    user_id: str,
    job_id: str,
    artifacts: dict[str, Path],
    kek: bytes,
    client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> dict[str, Any]:
    """Upload a job's Stage 5 artifacts and audit overlays to the user's configured GCS bucket."""
    _require_user_job(db, user_id, job_id)
    config, client = _resolve_gcs_client(db, user_id, kek, client_factory=client_factory)
    base_prefix = _job_gcs_prefix(config, job_id)

    uploaded_uris: list[str] = []
    for artifact_key, artifact_path in artifacts.items():
        path_obj = Path(artifact_path)
        if not path_obj.exists():
            continue
        if path_obj.is_dir():
            for child in sorted(path_obj.rglob("*")):
                if not child.is_file():
                    continue
                rel = child.relative_to(path_obj).as_posix()
                safe_rel = _safe_rel_object_path(rel)
                object_name = f"{base_prefix}/overlays/{safe_rel}"
                uri = _upload_object_bytes(
                    client,
                    config.bucket_name,
                    object_name,
                    child.read_bytes(),
                    _guess_content_type(child.name),
                )
                uploaded_uris.append(uri)
        else:
            key_norm = str(artifact_key).replace("\\", "/").strip("/")
            if key_norm.startswith("overlays/"):
                safe_rel = _safe_rel_object_path(key_norm)
                object_name = f"{base_prefix}/{safe_rel}"
            else:
                safe_name = _safe_rel_object_path(path_obj.name)
                object_name = f"{base_prefix}/{safe_name}"
            uri = _upload_object_bytes(
                client,
                config.bucket_name,
                object_name,
                path_obj.read_bytes(),
                _guess_content_type(path_obj.name),
            )
            uploaded_uris.append(uri)

    return {
        "job_id": job_id,
        "bucket_name": config.bucket_name,
        "prefix": base_prefix,
        "uploaded_objects": uploaded_uris,
        "count": len(uploaded_uris),
    }


def _find_cqoffline_object_name(
    client: CloudStorageClientProtocol,
    bucket_name: str,
    base_prefix: str,
    job_id: str,
) -> tuple[str, bytes]:
    candidates = [
        f"{base_prefix}/project.cqoffline.json",
        f"{base_prefix}/{job_id}.cqoffline.json",
    ]
    for candidate in candidates:
        try:
            data = client.download_bytes(bucket_name, candidate)
            return candidate, data
        except Exception:
            continue

    try:
        listed = client.list_prefix(bucket_name, f"{base_prefix}/")
    except GcsConfigError:
        raise
    except Exception as exc:
        raise GcsConfigError(f"GCS list_prefix failed for '{base_prefix}/': {exc}") from exc

    for obj_name in listed:
        if obj_name.endswith(".cqoffline.json"):
            try:
                data = client.download_bytes(bucket_name, obj_name)
            except GcsConfigError:
                raise
            except Exception as exc:
                raise GcsConfigError(f"GCS download failed for '{obj_name}': {exc}") from exc
            return obj_name, data

    raise GcsConfigError(f"No .cqoffline.json bundle found in gs://{bucket_name}/{base_prefix}/")


def import_cqoffline_from_gcs(
    db: Session,
    user_id: str,
    job_id: str,
    kek: bytes,
    client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> dict[str, Any]:
    """Pull .cqoffline.json from GCS and invalidate Stage 3 sign-offs if edited offline."""
    job = _require_user_job(db, user_id, job_id)
    config, client = _resolve_gcs_client(db, user_id, kek, client_factory=client_factory)
    base_prefix = _job_gcs_prefix(config, job_id)

    object_name, raw_bytes = _find_cqoffline_object_name(
        client,
        config.bucket_name,
        base_prefix,
        job_id,
    )
    try:
        bundle = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GcsConfigError("Downloaded .cqoffline.json is not valid UTF-8 JSON.") from exc

    if not isinstance(bundle, dict):
        raise GcsConfigError("Downloaded .cqoffline.json must be a JSON object.")

    bundle_job_id = bundle.get("job_id")
    if bundle_job_id is not None and str(bundle_job_id) != str(job_id):
        raise GcsConfigError(
            f"Bundle job_id '{bundle_job_id}' does not match target job '{job_id}'."
        )

    signoff_rows = list(
        db.scalars(
            select(SignOffRecordModel).where(SignOffRecordModel.job_id == job_id)
        ).all()
    )
    valid_signoffs = [row for row in signoff_rows if row.is_valid]
    raw_sha = bundle.get("source_snapshot_sha256")
    bundle_sha = raw_sha.strip() if isinstance(raw_sha, str) else ""
    sha_mismatch = bool(
        valid_signoffs
        and (not bundle_sha or any(bundle_sha != row.snapshot_sha256 for row in valid_signoffs))
    )
    requires_resignoff = bool(bundle.get("requires_web_resignoff") is True) or sha_mismatch
    should_invalidate = requires_resignoff

    if should_invalidate:
        for row in valid_signoffs:
            row.is_valid = False
            row.invalidated_reason = "ANDROID_OFFLINE_EDIT"
        job.status = "AWAITING_MANUAL_VERIFICATION"
        db.commit()
        db.refresh(job)

    return {
        "job_id": job_id,
        "object_uri": f"gs://{config.bucket_name}/{object_name}",
        "requires_web_resignoff": requires_resignoff,
        "signoff_invalidated": should_invalidate,
        "job_status": job.status,
        "bundle": bundle,
    }


def delete_job_from_gcs(
    db: Session,
    user_id: str,
    job_id: str,
    kek: bytes,
    client_factory: Callable[[dict[str, Any]], CloudStorageClientProtocol] | None = None,
) -> int:
    """Delete all GCS objects under a user job's prefix; return deleted object count."""
    job = db.get(Job, job_id)
    if job is not None and job.user_id != user_id:
        raise GcsConfigError("Job does not belong to the authenticated user.")

    config = db.get(GcsConfig, user_id)
    if config is None:
        return 0

    _, client = _resolve_gcs_client(db, user_id, kek, client_factory=client_factory)
    base_prefix = _job_gcs_prefix(config, job_id)
    try:
        return int(client.delete_prefix(config.bucket_name, f"{base_prefix}/"))
    except GcsConfigError:
        raise
    except Exception as exc:
        raise GcsConfigError(f"GCS delete failed for '{base_prefix}/': {exc}") from exc
