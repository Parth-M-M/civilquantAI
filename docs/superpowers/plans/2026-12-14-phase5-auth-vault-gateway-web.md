# CivilQuant Phase 5: Auth, BYOK Vault, GCS Sync, Failsafe Gateway & FastAPI Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build CivilQuant's multi-tenant persistence (`db.py`), hardened authentication (`auth.py`), AES-256-GCM BYOK key vault (`user_vault.py`), bucket-scoped GCS sync (`cloud_sync.py`), provider-agnostic failsafe AI gateway (`config/models.yaml` + `llm_gateway.py`), checkpointed job orchestrator (`pipeline.py`), and FastAPI REST + 6-stage split-pane web UI (`web_api.py` + `ui/index.html`).

**Architecture:** SQLAlchemy 2.x backs all 11 relational tables across auth, vault slots, GCS config, job checkpoints, Stage 3 edits, SHA-256 sign-off records, and token attribution. `AIFailsafeGateway(user_id)` reads only the authenticated user's decrypted vault slots, implements Stage 1/2B `VlmGatewayProtocol` and Stage 4A/4D `TextJsonGatewayProtocol` with SSRF checks and circuit breaking, and hands off seamlessly to Phase 2–4 offline fallbacks on `AllAiSlotsFailedError`; FastAPI exposes all `/api/*` endpoints behind JWT cookies, CSRF double-submit verification, and strict Stage 3/4C sign-off gating.

**Tech Stack:** Python 3.15 (`SQLAlchemy 2.1`, `argon2-cffi 25.1`, `PyJWT 2.15`, `cryptography 51.0`, `fastapi 0.165`, `httpx 0.28`, `PyYAML 6.0`, `python-multipart 0.0.34`, `google-cloud-storage 3.4`, `pytest 9.2`).

**Spec:** [2026-12-10-civilquant-design.md](file:///e:/aiapp/docs/superpowers/specs/2026-12-10-civilquant-design.md)

## Global Constraints

- **Zero Secrets in Git:** Never hardcode, log, or commit real API keys, service account JSONs, JWT secrets, or Master KEKs anywhere in the repo; add `.env` / `.env.*` (except `.env.example`) to `.gitignore`.
- **`calc_verifier.py` Isolation:** `backend/app/calc_verifier.py` remains untouched and strictly non-circular (`test_non_circular_ast_imports_guard`).
- **BYOK Tenant Isolation:** Every AI call resolves slots exclusively for the authenticated `user_id`; vault/GCS responses only return masked previews (never decrypted secrets).
- **SSRF Protection (`Spec §6.3`):** `llm_gateway.py` blocks private/loopback/link-local `base_url` targets unless `CIVILQUANT_DEPLOYMENT_MODE=self_hosted` is explicitly set.
- **Stage 5 & Re-Import Integrity (`Spec §2 / §5.3.3`):** Post-calc auto-patches (`calc_verifier`), unverified rows, or re-imported Android `.cqoffline.json` packets with `requires_web_resignoff=True` invalidate `signoff_records.is_valid = False` and block Stage 5 HTTP `409 Conflict` until Stage 3 re-sign-off.
- **DPDP Compliance:** Blueprint packets default to a 30-day TTL (`expires_at`); `DELETE /api/jobs/{id}` and `DELETE /api/auth/account` hard-delete local files, DB rows, and optional GCS objects.

## Review Focus

1. **Cross-Tenant Authorization & CSRF Bypass Guard:** User B must get `403`/`404` when reading/editing/signing/exporting/deleting User A's jobs, crops, or vault slots, and state-changing authenticated `/api/*` requests without matching `X-CSRF-Token` header + CSRF cookie must fail `403` (tested in Tasks 2 & 4).
2. **Gateway Failover Classification (`401/403` vs `400/404` vs `429/5xx` & Circuit Breaker):** `401/403` must skip retries and immediately jump to the next vault `slot_id`; `400/404` must advance `model_chain` within the same slot without tripping the slot's circuit breaker; `429`/`5xx` must retry with backoff and open the `(user_id, slot_id, model_name)` breaker after `3` consecutive failures within `60s` for `120s`, raising `AllAiSlotsFailedError` when exhausted (tested in Task 3).
3. **SSRF Guard in Hosted vs `self_hosted` Mode:** Loopback/RFC1918/metadata `base_url` values (`http://127.0.0.1:11434`, `http://169.254.169.254`, `http://10.0.0.5`) must be rejected on vault save/call in hosted mode and permitted for local Ollama only when `CIVILQUANT_DEPLOYMENT_MODE=self_hosted` (tested in Tasks 2 & 3).
4. **Stage 4C Auto-Patch & Android `.cqoffline.json` Re-Sign-Off Invalidation:** Triggering `/api/jobs/{id}/calculate` when `calc_verifier` applies an auto-patch, OR pulling a modified `.cqoffline.json` (`requires_web_resignoff=True`), must persist `signoff_records.is_valid = False` in DB and block `/export/boq_pdf` with HTTP `409` until the user signs off again at `/signoff` (tested in Tasks 2, 3 & 4).
5. **Account Lockout, `jti` Revocation & `.dwg`/Multipart Upload Limits:** `5` failed logins lock the account for `15 min`; logout or password reset revokes the JWT `jti`; `.dwg` uploads fail cleanly at `POST /api/jobs` with a prompt to export `.dxf`, and `>25` files or path-traversal filenames are rejected cleanly (tested in Tasks 1 & 4).

---

### Task 1: Relational Database Schema, Gitignore & Security Auth (`db.py` + `auth.py`)

**Files:**
- Modify: `e:\aiapp\.gitignore` (append `.env` / `.env.*` exclusions keeping `!.env.example`)
- Create: `e:\aiapp\backend\requirements.txt`
- Create: `e:\aiapp\backend\app\db.py`
- Create: `e:\aiapp\backend\app\auth.py`
- Test: `e:\aiapp\backend\tests\test_auth_db.py`

**Interfaces:**
- Produces in `db.py`:
  - Declarative `Base`, ORM models matching Spec §5.3.1: `User`, `RevokedToken`, `LoginAttempt`, `ApiVaultSlot`, `GcsConfig`, `Job`, `JobFile`, `ExtractedRow`, `ManualEditAudit`, `SignOffRecordModel`, `TokenUsageLedger`
  - Engine/session helpers: `create_db_engine(db_url: str)`, `init_db(engine)`, `make_session_factory(engine)`
- Produces in `auth.py`:
  - Config/Exceptions: `AuthError(ValueError)`, `AccountLockedError(AuthError)`, `TokenRevokedError(AuthError)`, `CsrfError(AuthError)`
  - Password & Token helpers: `hash_password(password: str) -> str` (Argon2id), `verify_password(password: str, password_hash: str) -> bool`, `issue_access_token(user_id: str, email: str, secret: str, expires_minutes: int = 60) -> tuple[str, str, datetime]`, `decode_and_verify_token(db: Session, token: str, secret: str) -> dict[str, Any]`, `revoke_token(db: Session, jti: str, user_id: str, expires_at: datetime) -> None`, `generate_csrf_token() -> str`, `verify_csrf_double_submit(cookie_token: str | None, header_token: str | None) -> None`
  - Lifecycle functions: `signup_user(db: Session, email: str, password: str) -> tuple[User, str]`, `verify_email_with_token(db: Session, token: str, secret: str) -> User`, `login_user(db: Session, email: str, password: str, secret: str, now: datetime | None = None) -> tuple[User, str, str, str]`, `logout_user(db: Session, token: str, secret: str) -> None`, `create_password_reset_token(db: Session, email: str, secret: str) -> str`, `reset_password_with_token(db: Session, token: str, new_password: str, secret: str) -> User`, `login_or_link_google_oauth(db: Session, id_token_or_claims: str | dict[str, Any], secret: str, verifier: Callable[[str], dict[str, Any]] | None = None) -> tuple[User, str, str, str]`, `delete_user_account(db: Session, user_id: str, data_root: Path | None = None, gcs_cleanup_fn: Callable[[str], None] | None = None) -> None`

- [ ] **Step 1: Update `.gitignore`, create `backend/requirements.txt`, and write failing tests in `backend/tests/test_auth_db.py`**
  - Verify all 11 tables exist after `init_db`; Argon2id hashing (`$argon2id$`); email verification & password reset token rotation invalidating old `jti`; 5-attempt / 15-min lockout; CSRF double-submit mismatch rejection; Google OAuth user provisioning; DPDP account deletion removing DB records and local files.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest backend/tests/test_auth_db.py -v`
  - Expected: `ModuleNotFoundError: No module named 'app.db'`.

- [ ] **Step 3: Implement `backend/app/db.py` and `backend/app/auth.py`**

- [ ] **Step 4: Run tests to verify pass**
  - Run: `python -m pytest backend/tests/test_auth_db.py -v`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - Commit: `feat(phase5): implement 11-table relational schema and hardened Argon2id/JWT/CSRF auth`

---

### Task 2: Envelope-Encrypted BYOK Vault & Bucket-Scoped GCS Sync (`user_vault.py` + `cloud_sync.py`)

**Files:**
- Create: `e:\aiapp\backend\app\user_vault.py`
- Create: `e:\aiapp\backend\app\cloud_sync.py`
- Test: `e:\aiapp\backend\tests\test_vault_gcs.py`

**Interfaces:**
- Consumes: `db.py` ORM models (`ApiVaultSlot`, `GcsConfig`, `TokenUsageLedger`, `SignOffRecordModel`, `Job`)
- Produces in `user_vault.py`:
  - `VaultSecurityError(ValueError)`, `UnsafeBaseUrlError(VaultSecurityError)`
  - `resolve_master_kek(kek_raw: str | None = None) -> bytes` (strict 32-byte AES-256 key from `CIVILQUANT_MASTER_KEK` or base64/hex/ephemeral dev helper)
  - `encrypt_secret(plaintext: str, kek: bytes) -> tuple[str, str, str]` (`enc_dek_b64`, `enc_secret_b64`, `nonce_b64` via `AESGCM`), `decrypt_secret(enc_dek_b64: str, enc_secret_b64: str, nonce_b64: str, kek: bytes) -> str`, `mask_secret(secret: str) -> str`
  - `validate_provider_base_url(provider: str, base_url: str | None, deployment_mode: str | None = None) -> str | None` (Review Focus #3 SSRF guard)
  - `upsert_vault_slot(...) -> dict[str, Any]`, `list_vault_slots(db, user_id) -> list[dict[str, Any]]`, `get_active_decrypted_slots(db, user_id, kek) -> list[dict[str, Any]]`, `delete_vault_slot(db, user_id, slot_id) -> bool`, `record_token_usage(...)`, `get_user_token_usage_summary(db, user_id) -> dict[str, Any]`
- Produces in `cloud_sync.py`:
  - `GcsConfigError(ValueError)`, `CloudStorageClientProtocol(Protocol)`
  - `validate_bucket_name(bucket: str) -> str`, `save_gcs_config(...) -> dict[str, Any]`, `get_gcs_config_summary(db, user_id) -> dict[str, Any] | None`, `test_gcs_connection(db, user_id, kek, client_factory=None) -> dict[str, Any]`
  - `sync_job_to_gcs(db, user_id, job_id, artifacts: dict[str, Path], kek, client_factory=None) -> dict[str, Any]`
  - `import_cqoffline_from_gcs(db, user_id, job_id, kek, client_factory=None) -> dict[str, Any]` (Review Focus #4: if imported bundle has `requires_web_resignoff=True`, marks `SignOffRecordModel.is_valid = False`, `invalidated_reason = "ANDROID_OFFLINE_EDIT"`)
  - `delete_job_from_gcs(db, user_id, job_id, kek, client_factory=None) -> int`

- [ ] **Step 1: Write failing tests in `backend/tests/test_vault_gcs.py`**
  - Envelope AES-256-GCM round-trip with distinct DEKs per slot, masked previews (`••••`), SSRF check rejecting loopback/private/link-local URLs in hosted mode and allowing loopback Ollama in `self_hosted` mode, cross-user vault slot isolation, token ledger summary, mocked GCS read/write test & artifact upload, and `.cqoffline.json` `requires_web_resignoff=True` DB sign-off invalidation.

- [ ] **Step 2: Run tests to verify failure** (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `backend/app/user_vault.py` and `backend/app/cloud_sync.py`**.
- [ ] **Step 4: Run tests to verify pass** (`python -m pytest backend/tests/test_vault_gcs.py -v`).
- [ ] **Step 5: Commit** (`feat(phase5): implement AES-256-GCM BYOK vault and bucket-scoped GCS sync`).

---

### Task 3: Failsafe AI Gateway, Model Chain Config & Job Orchestrator (`config/models.yaml` + `llm_gateway.py` + `pipeline.py`)

**Files:**
- Create: `e:\aiapp\backend\config\models.yaml`
- Create: `e:\aiapp\backend\app\llm_gateway.py`
- Create: `e:\aiapp\backend\app\pipeline.py`
- Test: `e:\aiapp\backend\tests\test_llm_gateway.py`
- Test: `e:\aiapp\backend\tests\test_pipeline.py`

**Interfaces:**
- Consumes: `db.py`, `user_vault.py`, `cloud_sync.py`, `extractor_vlm.py` (`VlmGatewayProtocol`, `AllAiSlotsFailedError`), `rebar_parser.py` (`TextJsonGatewayProtocol`), Stages 0–5 (`ingest`, `classifier`, `extractor_vlm`, `normalizer`, `validator`, `verifier_ai`, `manual_review`, `rebar_parser`, `boq_engine`, `calc_verifier`, `calculator_ai`, `exporter`)
- Produces in `llm_gateway.py`:
  - `load_model_chains_config(config_path: Path | None = None) -> dict[str, Any]` (covering `gemini`, `openai`, `openrouter`, `groq`, `kimi`, `mistral`, `anthropic`, `ollama`)
  - `CircuitBreakerRegistry` (keyed on `(user_id, slot_id, model_name)`: `3` consecutive failures within `60s` opens for `120s`)
  - `ProviderCallError(status_code: int, message: str)` & `ProviderTransportProtocol` (abstracting live `httpx` dispatch vs injectable test transports)
  - `AIFailsafeGateway(db, user_id, kek, job_id="", stage="", transport=None, breaker=None, sleep_fn=time.sleep, deployment_mode=None)`: implements `call_vision_json(...)` and `call_text_json(...)` + `ping_slot(slot_id)`
- Produces in `pipeline.py`:
  - `JobNotFoundError`, `JobTenantError`
  - `create_job_packet(db, user_id, files, data_root, ttl_days=30) -> Job` (enforcing `.dwg` rejection, 25 files, 50MB/file, 200MB/packet, path-traversal guard)
  - `execute_job_to_stage3_pause(db, user_id, job_id, data_root, kek, transport=None) -> dict[str, Any]` (runs Stage 0->1->2A->2B with disk checkpoints; degrades cleanly offline if all AI slots fail; sets `status="AWAITING_MANUAL_VERIFICATION"`)
  - `resume_job_from_checkpoints(db, user_id, job_id, data_root, kek, transport=None) -> dict[str, Any]`
  - `apply_stage3_edit`, `add_stage3_row`, `split_stage3_bay`, `exclude_stage3_row`, `approve_stage3_row`, `bulk_approve_stage3_rows`, `sign_off_stage3_job`
  - `run_job_calculation_and_verification(db, user_id, job_id, data_root, mix_config, kek, transport=None) -> dict[str, Any]` (runs Stage 4A->4B->4C; persists auto-patch invalidation to `signoff_records` on DB if triggered; runs Stage 4D advisory + Stage 5 `export_stage5_bundle` when unlocked)
  - `hard_delete_job(db, user_id, job_id, data_root, kek=None, gcs_client_factory=None) -> None`
  - `purge_expired_jobs(db, data_root, now=None) -> list[str]`

- [ ] **Step 1: Create `backend/config/models.yaml` and write failing tests in `backend/tests/test_llm_gateway.py` & `backend/tests/test_pipeline.py`**
  - Cover Review Focus #2 (401/403 immediate failover, 400/404 model_chain advance without tripping breaker, 429/5xx backoff + 3-failure/60s -> 120s breaker + `AllAiSlotsFailedError`), Review Focus #3 (SSRF checks), token ledger recording, and Review Focus #4 (full end-to-end DB-backed job lifecycle including offline DXF extraction -> Stage 3 edits & SHA-256 signoff -> Stage 4 calc -> Stage 4C auto-patch invalidation blocking export -> re-signoff -> Stage 5 export -> 30-day TTL purge & DPDP delete).

- [ ] **Step 2: Run tests to verify failure** (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `backend/app/llm_gateway.py` and `backend/app/pipeline.py`**.
- [ ] **Step 4: Run tests to verify pass** (`python -m pytest backend/tests/test_llm_gateway.py backend/tests/test_pipeline.py -v`).
- [ ] **Step 5: Commit** (`feat(phase5): implement multi-provider AIFailsafeGateway, models.yaml, and DB checkpointed pipeline`).

---

### Task 4: FastAPI REST API & 6-Stage Split-Pane Web UI (`web_api.py` + `ui/index.html`)

**Files:**
- Create: `e:\aiapp\backend\app\web_api.py`
- Create: `e:\aiapp\backend\app\ui\index.html`
- Test: `e:\aiapp\backend\tests\test_web_api_e2e.py`

**Interfaces:**
- Consumes: `db.py`, `auth.py`, `user_vault.py`, `cloud_sync.py`, `llm_gateway.py`, `pipeline.py`, `verifier_ai.py` (`crop_row_region_png`), `boq_engine.py` (`MixConfig`), `exporter.py` (`Stage5ExportBlockedError`)
- Produces:
  - `create_app(db_url: str | None = None, data_root: Path | None = None, jwt_secret: str | None = None, master_kek: str | None = None, transport: ProviderTransportProtocol | None = None, gcs_client_factory: Any = None, google_verifier: Callable[[str], dict[str, Any]] | None = None) -> FastAPI`
  - Module-level `app` singleton (`create_app()` reading safe dev env defaults if unset) for `uvicorn app.web_api:app`
  - Complete Spec §5.3.4 / §8.2 `/api/auth/*`, `/api/settings/*`, `/api/jobs/*`, and `GET /` (`ui/index.html`) routes.

- [ ] **Step 1: Write failing tests in `backend/tests/test_web_api_e2e.py`**
  - Test Review Focus #1 (cross-tenant isolation `403/404`, CSRF double-submit `403` without `X-CSRF-Token`), Review Focus #5 (5-failure lockout, logout `jti` revocation returning `401`, `.dwg` rejection & filename path-traversal rejection), BYOK key masking & test ping, GCS settings, streaming upload -> pause at Stage 3 -> zoomed PNG crop `GET /api/jobs/{id}/crops/{row_id}` -> inline edit + bulk approve + SHA-256 sign-off -> Stage 4 calc -> HTTP `409` blocked export on sign-off invalidation -> re-signoff -> download `boq_pdf`, `takeoff_csv`, `bbs_csv`, `boq_csv`, `cqoffline_json`, overlay PNG -> DPDP `DELETE /api/jobs/{id}` & `DELETE /api/auth/account`, plus `GET /` rendering the 6-stage UI with DPDP privacy notice.

- [ ] **Step 2: Run tests to verify failure** (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `backend/app/web_api.py` and `backend/app/ui/index.html`**.
- [ ] **Step 4: Run full backend test suite** (`python -m pytest backend/tests/ -v`).
- [ ] **Step 5: Commit** (`feat(phase5): implement FastAPI REST API and 6-stage split-pane web dashboard`).
