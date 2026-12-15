"""FastAPI REST API for CivilQuant auth, BYOK vault, GCS sync, pipeline, and Stage 3-5 UI."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import threading
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    AccountLockedError,
    AuthError,
    CsrfError,
    TokenRevokedError,
    create_password_reset_token,
    decode_and_verify_token,
    delete_user_account,
    login_or_link_google_oauth,
    login_user,
    logout_user,
    reset_password_with_token,
    resolve_jwt_secret,
    signup_user,
    verify_csrf_double_submit,
    verify_email_with_token,
)
from app.boq_engine import MixConfig
from app.cloud_sync import (
    LEAST_PRIVILEGE_ADVISORY,
    GcsConfigError,
    delete_job_from_gcs,
    get_gcs_config_summary,
    import_cqoffline_from_gcs,
    save_gcs_config,
    sync_job_to_gcs,
    test_gcs_connection,
)
from app.db import (
    ApiVaultSlot,
    GcsConfig,
    Job,
    JobFile,
    ManualEditAudit,
    SignOffRecordModel,
    User,
    create_db_engine,
    init_db,
    make_session_factory,
)
from app.exporter import Stage5ExportBlockedError
from app.ingest import (
    MAX_FILE_BYTES,
    MAX_PACKET_BYTES,
    MAX_PACKET_FILES,
    PathTraversalError,
    _ALLOWED_EXTS,
    sanitize_upload_filename,
)
from app.llm_gateway import (
    AIFailsafeGateway,
    ProviderTransportProtocol,
    load_model_chains_config,
)
from app.manual_review import (
    SignOffGateError,
    accept_ai_patch,
    revert_ai_patch,
    verify_signoff_gate,
)
from app.models import InternalRowState, NormalizedPage, SheetRole
from app.pipeline import (
    JobNotFoundError,
    JobTenantError,
    JobUploadValidationError,
    _apply_stage3_mutation,
    _db_signoff_to_record,
    _job_dir,
    _load_job_rows,
    _load_pages_by_key_from_checkpoints,
    _load_required_stage2_warnings,
    _require_user_job,
    add_stage3_row,
    apply_stage3_edit,
    approve_stage3_row,
    bulk_approve_stage3_rows,
    create_job_packet,
    exclude_stage3_row,
    execute_job_to_stage3_pause,
    hard_delete_job,
    resume_job_from_checkpoints,
    run_job_calculation_and_verification,
    sign_off_stage3_job,
    split_stage3_bay,
)
from app.user_vault import (
    UnsafeBaseUrlError,
    VaultSecurityError,
    delete_vault_slot,
    get_user_token_usage_summary,
    list_vault_slots,
    resolve_master_kek,
    upsert_vault_slot,
)
from app.validator import validate_stage2a_rows
from app.verifier_ai import crop_row_region_png

_ACCESS_COOKIE_NAME: str = "cq_access_token"
_CSRF_COOKIE_NAME: str = "cq_csrf_token"
_UPLOAD_CHUNK_BYTES: int = 1024 * 1024
_UI_INDEX_PATH: Path = Path(__file__).resolve().parent / "ui" / "index.html"

_STREAM_MAX_PACKET_FILES: int = MAX_PACKET_FILES
_STREAM_MAX_FILE_BYTES: int = MAX_FILE_BYTES
_STREAM_MAX_PACKET_BYTES: int = MAX_PACKET_BYTES

_EXPORT_ARTIFACT_SPECS: dict[str, tuple[str, str]] = {
    "takeoff_csv": ("takeoff_verified.csv", "text/csv; charset=utf-8"),
    "bbs_csv": ("bbs.csv", "text/csv; charset=utf-8"),
    "boq_csv": ("boq.csv", "text/csv; charset=utf-8"),
    "boq_pdf": ("boq_report.pdf", "application/pdf"),
    "audit_json": ("audit.json", "application/json"),
    "baseline_report_json": ("baseline_report.json", "application/json"),
    "advisory_md": ("advisory.md", "text/markdown; charset=utf-8"),
}


class _EmailPasswordRequest(BaseModel):
    email: str
    password: str


class _VerifyEmailRequest(BaseModel):
    token: str


class _ForgotPasswordRequest(BaseModel):
    email: str


class _ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


class _GoogleAuthRequest(BaseModel):
    id_token: str | None = None
    credential: str | None = None


class _VaultSlotRequest(BaseModel):
    slot_id: str | None = None
    provider: str
    api_key: str | None = None
    priority: int = 1
    model_chain: list[str] = Field(default_factory=list)
    base_url: str | None = None
    is_active: bool = True


class _VaultSlotTestRequest(BaseModel):
    slot_id: str


class _GcsSettingsRequest(BaseModel):
    bucket_name: str
    prefix: str = ""
    auth_mode: str = "service_account"
    service_account_json: str | dict[str, Any] | None = None
    oauth_refresh_token: str | None = None


def _is_non_prod_env() -> bool:
    return os.environ.get("CIVILQUANT_ENV", "").strip().lower() not in {"prod", "production"}


def _is_secure_cookie() -> bool:
    raw = os.environ.get("CIVILQUANT_COOKIE_SECURE", "").strip().lower()
    if raw in {"1", "true", "yes"}:
        return True
    if raw in {"0", "false", "no"}:
        return False
    return not _is_non_prod_env()


def _set_auth_cookies(response: Response, access_token: str, csrf_token: str) -> None:
    secure = _is_secure_cookie()
    response.set_cookie(
        key=_ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        key=_CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=_ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=_CSRF_COOKIE_NAME, path="/")


def _serialize_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "email_verified": bool(user.email_verified),
        "has_google_link": bool(user.google_sub),
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _serialize_job(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "user_id": job.user_id,
        "status": job.status,
        "active_stage": job.active_stage,
        "verifier_status": job.verifier_status,
        "baseline_status": job.baseline_status,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "expires_at": job.expires_at.isoformat() if job.expires_at else None,
    }


def _serialize_job_file(jf: JobFile) -> dict[str, Any]:
    return {
        "id": jf.id,
        "source_file": jf.source_file,
        "mime_type": jf.mime_type,
        "sha256": jf.sha256,
        "page_count": jf.page_count,
        "sheet_role": jf.sheet_role,
    }


def _serialize_page_summary(page: NormalizedPage) -> dict[str, Any]:
    return {
        "source_file": page.source_file,
        "page_number": page.page_number,
        "page_kind": page.page_kind.value,
        "sheet_role": page.sheet_role.value,
        "width_px": page.width_px,
        "height_px": page.height_px,
        "dpi": page.dpi,
        "warnings": list(page.warnings),
    }


def _serialize_signoff(model: SignOffRecordModel | None) -> dict[str, Any] | None:
    if model is None:
        return None
    return _db_signoff_to_record(model).model_dump(mode="json")


def _serialize_audit(entry: ManualEditAudit) -> dict[str, Any]:
    return {
        "audit_id": entry.id,
        "job_id": entry.job_id,
        "row_id": entry.row_id,
        "field_name": entry.field_name,
        "old_val": entry.old_val,
        "new_val": entry.new_val,
        "edited_by": entry.edited_by,
        "edited_at": entry.edited_at.isoformat() if entry.edited_at else None,
    }


def _serialize_calc_result(res: dict[str, Any]) -> dict[str, Any]:
    boq = res.get("boq_result")
    baseline = res.get("baseline_report")
    advisory = res.get("advisory_report")
    signoff = res.get("signoff")
    artifacts = res.get("artifacts") or {}
    return {
        "job_id": res["job_id"],
        "status": res["status"],
        "baseline_status": res["baseline_status"],
        "stage5_unlocked": bool(res["stage5_unlocked"]),
        "signoff_invalidated": bool(res["signoff_invalidated"]),
        "signoff": signoff.model_dump(mode="json") if signoff is not None else None,
        "baseline_report": dataclasses.asdict(baseline) if baseline is not None else None,
        "boq_result": dataclasses.asdict(boq) if boq is not None else None,
        "advisory_report": dataclasses.asdict(advisory) if advisory is not None else None,
        "artifacts": {k: Path(v).name for k, v in artifacts.items()},
        "rebar_warnings": list(res.get("rebar_warnings") or []),
    }


async def _optional_json_dict(request: Request) -> dict[str, Any]:
    raw_body = await request.body()
    if not raw_body or not raw_body.strip():
        return {}
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON request body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
    return parsed


def _parse_sheet_roles(raw: str | None) -> list[SheetRole | str | None]:
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x) if x is not None else None for x in parsed]
        except json.JSONDecodeError:
            pass
    return [part.strip() or None for part in text.split(",")]


def _parse_bool_flag(raw: Any, default: bool = True) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _build_mix_config(raw: dict[str, Any]) -> MixConfig:
    cfg = dict(raw or {})
    allowed_fields = {f.name for f in dataclasses.fields(MixConfig)}
    kwargs: dict[str, Any] = {}
    for key in allowed_fields:
        if key not in cfg or cfg[key] is None or cfg[key] == "":
            continue
        val = cfg[key]
        if key in {"mode", "concrete_grade", "steel_grade"}:
            kwargs[key] = str(val).strip()
        else:
            try:
                kwargs[key] = float(val)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400, detail=f"Invalid numeric MixConfig field {key!r}: {val!r}"
                ) from exc
    return MixConfig(**kwargs)


def _assert_job_stage5_export_ready(
    db: Session,
    job: Job,
    job_dir: Path,
) -> tuple[Path, dict[str, Any]]:
    latest_signoff = db.scalar(
        select(SignOffRecordModel)
        .where(SignOffRecordModel.job_id == job.id)
        .order_by(SignOffRecordModel.signed_at.desc(), SignOffRecordModel.id.desc())
    )
    if latest_signoff is None:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: missing Stage 3 manual sign-off record."
        )

    signoff = _db_signoff_to_record(latest_signoff)
    rows = _load_job_rows(db, job.id)
    gate_ok, gate_reason = verify_signoff_gate(rows, signoff)
    if not gate_ok:
        raise Stage5ExportBlockedError(
            f"Stage 5 export blocked: Stage 3 sign-off gate invalid ({gate_reason})."
        )

    if job.status != "COMPLETED" or job.baseline_status != "PASSED":
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: Stage 4 calculation and baseline verification must pass first."
        )

    exports_dir = job_dir / "exports"
    baseline_path = exports_dir / "baseline_report.json"
    if not baseline_path.is_file():
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: Stage 5 export bundle has not been generated."
        )

    try:
        baseline_data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise Stage5ExportBlockedError(
            f"Stage 5 export blocked: corrupted baseline report ({exc})."
        ) from exc

    if not baseline_data.get("passed") or not baseline_data.get("stage5_unlocked"):
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: Stage 4C baseline verification has not unlocked Stage 5."
        )

    return exports_dir, baseline_data


def _collect_export_artifacts(exports_dir: Path) -> dict[str, Path]:
    artifacts: dict[str, Path] = {}
    for key, (filename, _media) in _EXPORT_ARTIFACT_SPECS.items():
        path = exports_dir / filename
        if path.is_file():
            artifacts[key] = path
    cqoffline_path = next(iter(sorted(exports_dir.glob("*.cqoffline.json"))), None)
    if cqoffline_path is not None and cqoffline_path.is_file():
        artifacts["cqoffline_json"] = cqoffline_path
    overlays_dir = exports_dir / "audit_overlays"
    if overlays_dir.is_dir():
        artifacts["overlays_dir"] = overlays_dir
    return artifacts


def _map_job_error(exc: Exception) -> HTTPException:
    if isinstance(exc, JobNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, JobTenantError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (Stage5ExportBlockedError,)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (SignOffGateError, JobUploadValidationError, GcsConfigError, ValueError)):
        msg = str(exc)
        if "not found" in msg.lower():
            return HTTPException(status_code=404, detail=msg)
        return HTTPException(status_code=400, detail=msg)
    return HTTPException(status_code=500, detail=str(exc))


def create_app(
    db_url: str | None = None,
    data_root: Path | None = None,
    jwt_secret: str | None = None,
    master_kek: str | bytes | None = None,
    transport: ProviderTransportProtocol | None = None,
    gcs_client_factory: Any = None,
    google_verifier: Callable[[str], dict[str, Any]] | None = None,
) -> FastAPI:
    """Create and configure the CivilQuant FastAPI application."""
    resolved_data_root = Path(
        data_root
        if data_root is not None
        else os.environ.get("CIVILQUANT_DATA_ROOT", Path(__file__).resolve().parents[1] / "data")
    )

    resolved_db_url = (
        db_url
        if db_url is not None
        else os.environ.get(
            "CIVILQUANT_DB_URL",
            f"sqlite:///{(resolved_data_root / 'civilquant.db').as_posix()}",
        )
    )
    resolved_jwt_secret = resolve_jwt_secret(jwt_secret)
    resolved_kek = resolve_master_kek(master_kek)

    db_lock = threading.Lock()
    db_state: dict[str, Any] = {"engine": None, "session_factory": None}

    def _ensure_db_ready() -> Any:
        factory = db_state["session_factory"]
        if factory is not None:
            return factory
        with db_lock:
            factory = db_state["session_factory"]
            if factory is None:
                resolved_data_root.mkdir(parents=True, exist_ok=True)
                engine = create_db_engine(resolved_db_url)
                init_db(engine)
                factory = make_session_factory(engine)
                db_state["engine"] = engine
                db_state["session_factory"] = factory
            return factory

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        _ensure_db_ready()
        yield

    app = FastAPI(title="CivilQuant API", version="1.0.0", lifespan=_lifespan)

    def get_db() -> Generator[Session, None, None]:
        session_factory = _ensure_db_ready()
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def require_auth(
        request: Request, db: Session = Depends(get_db)
    ) -> tuple[User, str]:
        token = request.cookies.get(_ACCESS_COOKIE_NAME)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication cookie missing.")
        try:
            claims = decode_and_verify_token(
                db, token, resolved_jwt_secret, expected_purpose="access"
            )
        except (TokenRevokedError, AuthError) as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        user = db.get(User, str(claims["sub"]))
        if user is None:
            raise HTTPException(status_code=401, detail="User account no longer exists.")
        return user, token

    def require_auth_csrf(
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth),
    ) -> tuple[User, str]:
        try:
            verify_csrf_double_submit(
                request.cookies.get(_CSRF_COOKIE_NAME),
                request.headers.get("X-CSRF-Token"),
            )
        except CsrfError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return auth_ctx

    def _gcs_cleanup_for_user(db: Session, user_id: str) -> None:
        if db.get(GcsConfig, user_id) is None:
            return
        job_ids = list(db.scalars(select(Job.id).where(Job.user_id == user_id)).all())
        for jid in job_ids:
            delete_job_from_gcs(
                db,
                user_id,
                jid,
                resolved_kek,
                client_factory=gcs_client_factory,
            )

    # ------------------------------------------------------------------
    # UI Route
    # ------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def serve_dashboard() -> HTMLResponse:
        if not _UI_INDEX_PATH.is_file():
            raise HTTPException(status_code=404, detail="Dashboard UI file not found.")
        return HTMLResponse(content=_UI_INDEX_PATH.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Auth Routes
    # ------------------------------------------------------------------
    @app.post("/api/auth/signup", status_code=201)
    def auth_signup(
        payload: _EmailPasswordRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        try:
            user, verify_token = signup_user(
                db, payload.email, payload.password, secret=resolved_jwt_secret
            )
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        body: dict[str, Any] = {"user": _serialize_user(user)}
        if _is_non_prod_env():
            body["verify_email_token"] = verify_token
        return body

    @app.post("/api/auth/verify-email")
    def auth_verify_email(
        payload: _VerifyEmailRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        try:
            user = verify_email_with_token(db, payload.token, resolved_jwt_secret)
        except TokenRevokedError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"verified": True, "user": _serialize_user(user)}

    @app.post("/api/auth/login")
    def auth_login(
        payload: _EmailPasswordRequest,
        response: Response,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            user, access_token, csrf_token, _jti = login_user(
                db, payload.email, payload.password, resolved_jwt_secret
            )
        except AccountLockedError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        _set_auth_cookies(response, access_token, csrf_token)
        return {"user": _serialize_user(user), "csrf_token": csrf_token}

    @app.post("/api/auth/logout")
    def auth_logout(
        response: Response,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        _user, access_token = auth_ctx
        try:
            logout_user(db, access_token, resolved_jwt_secret)
        except TokenRevokedError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        _clear_auth_cookies(response)
        return {"ok": True}

    @app.post("/api/auth/forgot-password")
    def auth_forgot_password(
        payload: _ForgotPasswordRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": True,
            "message": "If an account exists for that email, a reset token has been generated.",
        }
        try:
            token = create_password_reset_token(db, payload.email, resolved_jwt_secret)
            if _is_non_prod_env():
                out["reset_token"] = token
        except AuthError as exc:
            if "invalid email" in str(exc).lower():
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out

    @app.post("/api/auth/reset-password")
    def auth_reset_password(
        payload: _ResetPasswordRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        try:
            user = reset_password_with_token(
                db, payload.token, payload.new_password, resolved_jwt_secret
            )
        except TokenRevokedError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "user": _serialize_user(user)}

    @app.post("/api/auth/google")
    def auth_google(
        payload: _GoogleAuthRequest,
        response: Response,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        raw_token = (payload.id_token or payload.credential or "").strip()
        try:
            user, access_token, csrf_token, _jti = login_or_link_google_oauth(
                db,
                raw_token,
                resolved_jwt_secret,
                verifier=google_verifier,
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        _set_auth_cookies(response, access_token, csrf_token)
        return {"user": _serialize_user(user), "csrf_token": csrf_token}

    @app.get("/api/auth/me")
    def auth_me(
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        return {
            "user": _serialize_user(user),
            "csrf_token": request.cookies.get(_CSRF_COOKIE_NAME),
            "token_usage": get_user_token_usage_summary(db, user.id),
        }

    @app.delete("/api/auth/account")
    def auth_delete_account(
        response: Response,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            delete_user_account(
                db,
                user.id,
                data_root=resolved_data_root,
                gcs_cleanup_fn=lambda uid: _gcs_cleanup_for_user(db, uid),
            )
        except (GcsConfigError, AuthError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _clear_auth_cookies(response)
        return {"ok": True, "deleted": True}

    # ------------------------------------------------------------------
    # Settings Routes (BYOK Vault & GCS)
    # ------------------------------------------------------------------
    @app.get("/api/settings/api-keys")
    def settings_list_api_keys(
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        slots = list_vault_slots(db, user.id, kek=resolved_kek)
        providers_cfg = load_model_chains_config().get("providers", {})
        return {"slots": slots, "providers": providers_cfg}

    @app.post("/api/settings/api-keys")
    def settings_upsert_api_key(
        payload: _VaultSlotRequest,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            slot = upsert_vault_slot(
                db,
                user.id,
                payload.provider,
                payload.api_key,
                kek=resolved_kek,
                slot_id=payload.slot_id,
                priority=payload.priority,
                model_chain=payload.model_chain,
                base_url=payload.base_url,
                is_active=payload.is_active,
            )
        except UnsafeBaseUrlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VaultSecurityError as exc:
            msg = str(exc)
            if "does not belong" in msg.lower():
                raise HTTPException(status_code=403, detail=msg) from exc
            if "not found" in msg.lower():
                raise HTTPException(status_code=404, detail=msg) from exc
            raise HTTPException(status_code=400, detail=msg) from exc
        return {"slot": slot}

    @app.delete("/api/settings/api-keys/{slot_id}")
    def settings_delete_api_key(
        slot_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        existing = db.get(ApiVaultSlot, slot_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Vault slot '{slot_id}' not found.")
        if existing.user_id != user.id:
            raise HTTPException(
                status_code=403, detail="Vault slot does not belong to the authenticated user."
            )
        delete_vault_slot(db, user.id, slot_id)
        return {"ok": True, "deleted": True, "slot_id": slot_id}

    @app.post("/api/settings/api-keys/test")
    def settings_test_api_key(
        payload: _VaultSlotTestRequest,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        existing = db.get(ApiVaultSlot, payload.slot_id)
        if existing is None:
            raise HTTPException(
                status_code=404, detail=f"Vault slot '{payload.slot_id}' not found."
            )
        if existing.user_id != user.id:
            raise HTTPException(
                status_code=403, detail="Vault slot does not belong to the authenticated user."
            )
        gw = AIFailsafeGateway(
            db=db,
            user_id=user.id,
            kek=resolved_kek,
            stage="PING",
            transport=transport,
        )
        try:
            return gw.ping_slot(payload.slot_id)
        except UnsafeBaseUrlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VaultSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/settings/gcs")
    def settings_get_gcs(
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        summary = get_gcs_config_summary(db, user.id, kek=resolved_kek)
        return {"config": summary, "least_privilege_note": LEAST_PRIVILEGE_ADVISORY}

    @app.post("/api/settings/gcs")
    def settings_save_gcs(
        payload: _GcsSettingsRequest,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            summary = save_gcs_config(
                db,
                user.id,
                payload.bucket_name,
                prefix=payload.prefix,
                auth_mode=payload.auth_mode,
                service_account_json=payload.service_account_json,
                oauth_refresh_token=payload.oauth_refresh_token,
                kek=resolved_kek,
            )
        except GcsConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"config": summary}

    @app.post("/api/settings/gcs/test")
    def settings_test_gcs(
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            return test_gcs_connection(
                db, user.id, resolved_kek, client_factory=gcs_client_factory
            )
        except GcsConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Jobs & Pipeline Routes
    # ------------------------------------------------------------------
    def _build_job_detail(db: Session, user_id: str, job_id: str) -> dict[str, Any]:
        job = _require_user_job(db, user_id, job_id)
        job_dir = _job_dir(resolved_data_root, job.id)
        job_files = list(
            db.scalars(
                select(JobFile).where(JobFile.job_id == job.id).order_by(JobFile.source_file.asc())
            ).all()
        )
        rows = _load_job_rows(db, job.id)
        pages_by_key = _load_pages_by_key_from_checkpoints(job_dir)
        pages = [pages_by_key[k] for k in sorted(pages_by_key.keys())]

        active_rows = [r for r in rows if r.manual_review_status.strip().upper() != "EXCLUDED"]
        row_warnings = validate_stage2a_rows(active_rows).is_code_warnings if active_rows else []
        ckpt_warnings = _load_required_stage2_warnings(job_dir)
        is_code_warnings = list(dict.fromkeys([*ckpt_warnings, *row_warnings]))

        latest_signoff = db.scalar(
            select(SignOffRecordModel)
            .where(SignOffRecordModel.job_id == job.id)
            .order_by(SignOffRecordModel.signed_at.desc(), SignOffRecordModel.id.desc())
        )
        audit_entries = list(
            db.scalars(
                select(ManualEditAudit)
                .where(ManualEditAudit.job_id == job.id)
                .order_by(ManualEditAudit.edited_at.asc(), ManualEditAudit.id.asc())
            ).all()
        )

        stage5_unlocked = False
        baseline_data: dict[str, Any] | None = None
        boq_summary: dict[str, Any] | None = None
        advisory_md: str | None = None
        overlay_files: list[str] = []

        try:
            exports_dir, baseline_data = _assert_job_stage5_export_ready(db, job, job_dir)
            stage5_unlocked = True
            cq_path = next(iter(sorted(exports_dir.glob("*.cqoffline.json"))), None)
            if cq_path is not None and cq_path.is_file():
                cq_obj = json.loads(cq_path.read_text(encoding="utf-8"))
                boq_summary = cq_obj.get("boq_summary")
            adv_path = exports_dir / "advisory.md"
            if adv_path.is_file():
                advisory_md = adv_path.read_text(encoding="utf-8")
            ov_dir = exports_dir / "audit_overlays"
            if ov_dir.is_dir():
                overlay_files = sorted(p.name for p in ov_dir.glob("*.png") if p.is_file())
        except Stage5ExportBlockedError:
            stage5_unlocked = False

        return {
            "job": _serialize_job(job),
            "files": [_serialize_job_file(jf) for jf in job_files],
            "pages": [_serialize_page_summary(p) for p in pages],
            "rows": [r.model_dump(mode="json") for r in rows],
            "is_code_warnings": is_code_warnings,
            "signoff": _serialize_signoff(latest_signoff),
            "audit_trail": [_serialize_audit(a) for a in audit_entries],
            "stage5_unlocked": stage5_unlocked,
            "overlay_files": overlay_files,
            "baseline_report": baseline_data,
            "boq_summary": boq_summary,
            "advisory_markdown": advisory_md,
        }

    @app.get("/api/jobs")
    def list_jobs(
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        jobs = list(
            db.scalars(
                select(Job).where(Job.user_id == user.id).order_by(Job.created_at.desc())
            ).all()
        )
        return {"jobs": [_serialize_job(j) for j in jobs]}

    @app.post("/api/jobs", status_code=201)
    async def create_job(
        request: Request,
        files: list[UploadFile] = File(...),
        auto_run: str | None = Form(default=None),
        sheet_roles: str | None = Form(default=None),
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        raw_auto = request.query_params.get("auto_run")
        if raw_auto is None:
            raw_auto = auto_run
        should_auto_run = _parse_bool_flag(raw_auto, default=True)
        parsed_roles = _parse_sheet_roles(sheet_roles)

        if not files:
            raise HTTPException(status_code=400, detail="At least one drawing file must be uploaded.")
        if len(files) > _STREAM_MAX_PACKET_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"Packet contains {len(files)} files, exceeding MAX_PACKET_FILES ({_STREAM_MAX_PACKET_FILES}).",
            )

        streamed_files: list[tuple[str, bytes, SheetRole | str | None]] = []
        total_bytes = 0

        try:
            for idx, upload in enumerate(files):
                raw_name = upload.filename or ""
                try:
                    safe_name = sanitize_upload_filename(raw_name)
                except PathTraversalError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

                ext = Path(safe_name).suffix.lower()
                if ext == ".dwg":
                    raise HTTPException(
                        status_code=400,
                        detail=f"Native .dwg file {safe_name!r} is not supported. Please export your drawing to .dxf and re-upload.",
                    )
                if ext not in _ALLOWED_EXTS:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Unsupported file type {ext!r} for {safe_name!r}. Allowed: PDF, DXF, PNG/JPG/TIFF/BMP/WEBP.",
                    )

                chunks: list[bytes] = []
                file_bytes = 0
                while True:
                    chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    file_bytes += len(chunk)
                    total_bytes += len(chunk)
                    if file_bytes > _STREAM_MAX_FILE_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"File {safe_name!r} exceeds MAX_FILE_BYTES ({_STREAM_MAX_FILE_BYTES}).",
                        )
                    if total_bytes > _STREAM_MAX_PACKET_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"Total packet size exceeds MAX_PACKET_BYTES ({_STREAM_MAX_PACKET_BYTES}).",
                        )
                    chunks.append(chunk)

                role = parsed_roles[idx] if idx < len(parsed_roles) else SheetRole.UNKNOWN
                streamed_files.append((safe_name, b"".join(chunks), role))
        finally:
            for upload in files:
                await upload.close()

        try:
            job = create_job_packet(db, user.id, streamed_files, resolved_data_root)
            if should_auto_run:
                execute_job_to_stage3_pause(
                    db,
                    user.id,
                    job.id,
                    resolved_data_root,
                    kek=resolved_kek,
                    transport=transport,
                )
        except Exception as exc:
            raise _map_job_error(exc) from exc

        return _build_job_detail(db, user.id, job.id)

    @app.get("/api/jobs/{job_id}")
    def get_job_detail(
        job_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            return _build_job_detail(db, user.id, job_id)
        except Exception as exc:
            raise _map_job_error(exc) from exc

    @app.delete("/api/jobs/{job_id}")
    def delete_job(
        job_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            hard_delete_job(
                db,
                user.id,
                job_id,
                resolved_data_root,
                kek=resolved_kek,
                gcs_client_factory=gcs_client_factory,
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {"ok": True, "deleted": True, "job_id": job_id}

    @app.post("/api/jobs/{job_id}/resume")
    def resume_job(
        job_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            res = resume_job_from_checkpoints(
                db,
                user.id,
                job_id,
                resolved_data_root,
                kek=resolved_kek,
                transport=transport,
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "active_stage": res["active_stage"],
            "verifier_status": res["verifier_status"],
            "row_count": res["row_count"],
            "flagged_count": res["flagged_count"],
            "is_code_warnings": res["is_code_warnings"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
            "pages": [_serialize_page_summary(p) for p in res["pages"]],
            "resumed_from_checkpoint": res.get("resumed_from_checkpoint"),
        }

    @app.get("/api/jobs/{job_id}/pages/image")
    def get_page_image(
        job_id: str,
        source_file: str | None = Query(default=None),
        page_number: int = Query(default=1, ge=1),
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> Response:
        user, _ = auth_ctx
        try:
            _require_user_job(db, user.id, job_id)
        except Exception as exc:
            raise _map_job_error(exc) from exc

        job_dir = _job_dir(resolved_data_root, job_id)
        pages_by_key = _load_pages_by_key_from_checkpoints(job_dir)
        page: NormalizedPage | None = None
        if source_file:
            page = pages_by_key.get((source_file, page_number))
        elif pages_by_key:
            for (src, pnum), candidate in sorted(pages_by_key.items()):
                if pnum == page_number:
                    page = candidate
                    break
                if page is None:
                    page = candidate

        if page is None or not page.image_path:
            raise HTTPException(status_code=404, detail="Page image not found.")
        img_path = Path(page.image_path).resolve()
        if not img_path.is_relative_to(job_dir.resolve()) or not img_path.is_file():
            raise HTTPException(status_code=404, detail="Page image file unavailable.")
        return Response(content=img_path.read_bytes(), media_type="image/png")

    @app.get("/api/jobs/{job_id}/crops/{row_id}")
    def get_row_crop(
        job_id: str,
        row_id: str,
        zoom: int = Query(default=100, ge=25, le=400),
        pad_px: int = Query(default=48, ge=0, le=512),
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> Response:
        user, _ = auth_ctx
        try:
            _require_user_job(db, user.id, job_id)
        except Exception as exc:
            raise _map_job_error(exc) from exc

        rows = _load_job_rows(db, job_id)
        target = next((r for r in rows if r.row_id == row_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Row '{row_id}' not found.")

        job_dir = _job_dir(resolved_data_root, job_id)
        pages_by_key = _load_pages_by_key_from_checkpoints(job_dir)
        page = pages_by_key.get((target.source_file, target.page_number))
        target_min_edge = max(128, int(round(512 * (zoom / 100.0))))
        png_bytes = crop_row_region_png(
            target, page, pad_px=pad_px, target_min_edge=target_min_edge
        )
        return Response(content=png_bytes, media_type="image/png")

    @app.get("/api/jobs/{job_id}/rows")
    def get_job_rows(
        job_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            _require_user_job(db, user.id, job_id)
        except Exception as exc:
            raise _map_job_error(exc) from exc
        rows = _load_job_rows(db, job_id)
        return {"job_id": job_id, "rows": [r.model_dump(mode="json") for r in rows]}

    @app.post("/api/jobs/{job_id}/rows", status_code=201)
    async def create_job_row(
        job_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        try:
            _require_user_job(db, user.id, job_id)
            row_payload = dict(body.get("row")) if isinstance(body.get("row"), dict) else dict(body)
            if not str(row_payload.get("row_id") or "").strip():
                row_payload["row_id"] = f"manual_{uuid4().hex[:8]}"
            if not str(row_payload.get("source_file") or "").strip():
                first_file = db.scalar(
                    select(JobFile).where(JobFile.job_id == job_id).order_by(JobFile.id.asc())
                )
                row_payload["source_file"] = first_file.source_file if first_file else "manual.dxf"
            row_payload.setdefault("page_number", 1)

            row_obj = InternalRowState.model_validate(row_payload)
            res = add_stage3_row(db, user.id, job_id, row_obj, edited_by=user.email)
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.patch("/api/jobs/{job_id}/rows/{row_id}")
    async def patch_job_row(
        job_id: str,
        row_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        ai_action = str(body.get("ai_patch_action") or "").strip().lower()

        try:
            if ai_action:
                field_name = str(body.get("field_name") or "").strip()
                if not field_name:
                    raise ValueError("field_name is required when ai_patch_action is specified.")
                if ai_action == "accept":
                    res = _apply_stage3_mutation(
                        db,
                        user.id,
                        job_id,
                        user.email,
                        lambda rows, actor: accept_ai_patch(
                            rows, row_id, field_name, edited_by=actor, job_id=job_id
                        ),
                    )
                elif ai_action == "revert":
                    res = _apply_stage3_mutation(
                        db,
                        user.id,
                        job_id,
                        user.email,
                        lambda rows, actor: revert_ai_patch(
                            rows, row_id, field_name, edited_by=actor, job_id=job_id
                        ),
                    )
                else:
                    raise ValueError(
                        f"Unsupported ai_patch_action {ai_action!r}; expected 'accept' or 'revert'."
                    )
            else:
                if isinstance(body.get("updates"), dict):
                    raw_updates = body["updates"]
                else:
                    raw_updates = {
                        k: v
                        for k, v in body.items()
                        if k not in {"ai_patch_action", "field_name"}
                    }
                updates = {str(k): ("" if v is None else str(v)) for k, v in raw_updates.items()}
                res = apply_stage3_edit(
                    db, user.id, job_id, row_id, updates, edited_by=user.email
                )
        except Exception as exc:
            raise _map_job_error(exc) from exc

        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.post("/api/jobs/{job_id}/rows/{row_id}/split")
    async def split_job_row(
        job_id: str,
        row_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        split_specs = body.get("split_specs") or body.get("splits") or []
        try:
            res = split_stage3_bay(
                db, user.id, job_id, row_id, split_specs, edited_by=user.email
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.post("/api/jobs/{job_id}/rows/{row_id}/exclude")
    async def exclude_job_row(
        job_id: str,
        row_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        reason = str(body.get("reason") or "")
        try:
            res = exclude_stage3_row(db, user.id, job_id, row_id, reason, edited_by=user.email)
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.post("/api/jobs/{job_id}/rows/{row_id}/approve")
    async def approve_job_row(
        job_id: str,
        row_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        ack_flag = _parse_bool_flag(body.get("acknowledge_review_flag"), default=False)
        try:
            res = approve_stage3_row(
                db,
                user.id,
                job_id,
                row_id,
                edited_by=user.email,
                acknowledge_review_flag=ack_flag,
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.post("/api/jobs/{job_id}/bulk-approve")
    def bulk_approve_job_rows(
        job_id: str,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        try:
            res = bulk_approve_stage3_rows(db, user.id, job_id, edited_by=user.email)
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {
            "job_id": res["job_id"],
            "status": res["status"],
            "row_count": res["row_count"],
            "audit_count": res["audit_count"],
            "skipped_row_ids": res.get("skipped_row_ids", []),
            "rows": [r.model_dump(mode="json") for r in res["rows"]],
        }

    @app.post("/api/jobs/{job_id}/signoff")
    async def signoff_job(
        job_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        raw_ack = body.get("acknowledged_warnings")
        ack_warnings = (
            [str(w) for w in raw_ack if w is not None] if isinstance(raw_ack, list) else []
        )
        allow_review_ack = _parse_bool_flag(body.get("allow_review_ack"), default=False)
        try:
            signoff = sign_off_stage3_job(
                db,
                user.id,
                job_id,
                signed_by=user.email,
                acknowledged_warnings=ack_warnings,
                allow_review_ack=allow_review_ack,
                data_root=resolved_data_root,
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return {"status": "SIGNED_OFF", "signoff": signoff.model_dump(mode="json")}

    @app.post("/api/jobs/{job_id}/calculate")
    async def calculate_job(
        job_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        raw_mix = body.get("mix_config") if isinstance(body.get("mix_config"), dict) else body
        mix_cfg = _build_mix_config(raw_mix)
        project_name = (
            str(body.get("project_name")).strip()
            if body.get("project_name") is not None
            else None
        )
        try:
            res = run_job_calculation_and_verification(
                db,
                user.id,
                job_id,
                resolved_data_root,
                mix_config=mix_cfg,
                kek=resolved_kek,
                transport=transport,
                project_name=project_name,
            )
        except Exception as exc:
            raise _map_job_error(exc) from exc
        return _serialize_calc_result(res)

    @app.post("/api/jobs/{job_id}/sync-gcs")
    async def sync_job_gcs(
        job_id: str,
        request: Request,
        auth_ctx: tuple[User, str] = Depends(require_auth_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        user, _ = auth_ctx
        body = await _optional_json_dict(request)
        action = str(body.get("action") or "push").strip().lower()
        if action not in {"push", "pull"}:
            raise HTTPException(
                status_code=400, detail=f"Invalid sync action {action!r}; expected 'push' or 'pull'."
            )
        try:
            job = _require_user_job(db, user.id, job_id)
            job_dir = _job_dir(resolved_data_root, job.id)
            if action == "push":
                exports_dir, _baseline = _assert_job_stage5_export_ready(db, job, job_dir)
                artifacts = _collect_export_artifacts(exports_dir)
                return sync_job_to_gcs(
                    db,
                    user.id,
                    job.id,
                    artifacts,
                    resolved_kek,
                    client_factory=gcs_client_factory,
                )

            pull_res = import_cqoffline_from_gcs(
                db,
                user.id,
                job.id,
                resolved_kek,
                client_factory=gcs_client_factory,
            )
            if pull_res.get("signoff_invalidated"):
                exports_dir = job_dir / "exports"
                if exports_dir.exists():
                    shutil.rmtree(exports_dir, ignore_errors=True)
            return pull_res
        except Exception as exc:
            raise _map_job_error(exc) from exc

    @app.get("/api/jobs/{job_id}/export/{artifact:path}")
    def export_job_artifact(
        job_id: str,
        artifact: str,
        auth_ctx: tuple[User, str] = Depends(require_auth),
        db: Session = Depends(get_db),
    ) -> FileResponse:
        user, _ = auth_ctx
        try:
            job = _require_user_job(db, user.id, job_id)
            job_dir = _job_dir(resolved_data_root, job.id)
            exports_dir, _baseline = _assert_job_stage5_export_ready(db, job, job_dir)
        except Exception as exc:
            raise _map_job_error(exc) from exc

        cleaned = artifact.strip().lstrip("/")
        if cleaned.startswith("audit/"):
            rel_name = cleaned[len("audit/") :]
            try:
                safe_name = sanitize_upload_filename(rel_name)
            except PathTraversalError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            overlays_dir = (exports_dir / "audit_overlays").resolve()
            target = (overlays_dir / safe_name).resolve()
            if not target.is_relative_to(overlays_dir) or target.parent != overlays_dir:
                raise HTTPException(status_code=400, detail="Unsafe audit overlay path.")
            if not target.is_file():
                raise HTTPException(status_code=404, detail=f"Overlay '{safe_name}' not found.")
            return FileResponse(path=target, media_type="image/png", filename=target.name)

        if cleaned == "cqoffline_json":
            cq_path = next(iter(sorted(exports_dir.glob("*.cqoffline.json"))), None)
            if cq_path is None or not cq_path.is_file():
                raise HTTPException(status_code=404, detail="cqoffline_json artifact not found.")
            return FileResponse(
                path=cq_path, media_type="application/json", filename=cq_path.name
            )

        spec = _EXPORT_ARTIFACT_SPECS.get(cleaned)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"Unknown export artifact '{artifact}'.")
        filename, media_type = spec
        target = exports_dir / filename
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Artifact '{filename}' not found.")
        return FileResponse(path=target, media_type=media_type, filename=filename)

    return app


app = create_app()
