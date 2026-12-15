"""End-to-end FastAPI REST API and split-pane Web UI tests (Phase 5 Task 4)."""

from __future__ import annotations

import html as html_lib
import io
import json
import sys
from pathlib import Path
from typing import Any

import cv2
import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.llm_gateway import ProviderResponse  # noqa: E402
from app.web_api import create_app  # noqa: E402

TEST_JWT_SECRET = "e2e-test-only-jwt-secret-key-32-bytes-minimum"
TEST_MASTER_KEK = "0123456789abcdef" * 4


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
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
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


class _ScriptedAiTransport:
    """Deterministic VLM/text transport that emits a Stage 2B patch on B1 for UI accept/revert testing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def send(self, **kwargs: Any) -> ProviderResponse:
        self.calls.append(kwargs)
        schema = str(kwargs.get("schema_name") or "")
        if schema == "slot_ping":
            return ProviderResponse(data={"ok": True}, input_tokens=5, output_tokens=3)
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
                input_tokens=40,
                output_tokens=20,
            )
        if schema == "stage2_verifier_audit":
            meta = kwargs.get("metadata") or {}
            row_id = str(meta.get("row_id") or "")
            mark = str(meta.get("mark") or "")
            if mark == "B1" and row_id and ":plan:" not in row_id:
                return ProviderResponse(
                    data={
                        "field_patches": [
                            {
                                "field_name": "span_or_length",
                                "old_value": "",
                                "new_value": "4200mm",
                                "reason": "Verified span from framing callout",
                                "confidence": 0.92,
                            }
                        ],
                        "is_code_warnings": [],
                    },
                    input_tokens=25,
                    output_tokens=15,
                )
            return ProviderResponse(
                data={"field_patches": [], "is_code_warnings": []},
                input_tokens=15,
                output_tokens=8,
            )
        if schema == "stage4d_advisory":
            return ProviderResponse(
                data={
                    "executive_summary": "BOQ verified deterministically.",
                    "engineering_notes": ["Confirm beam B1 stirrup spacing at site."],
                    "cost_sensitivity": ["Wastage 0% baseline."],
                },
                input_tokens=30,
                output_tokens=20,
            )
        return ProviderResponse(data={"regions": []}, input_tokens=10, output_tokens=5)


def _make_test_env(
    tmp_path: Path,
    *,
    transport: Any = None,
    fake_gcs: _FakeGcsClient | None = None,
    google_verifier: Any = None,
) -> tuple[TestClient, Path, _FakeGcsClient]:
    db_path = tmp_path / "civilquant_e2e.db"
    data_root = tmp_path / "data"
    gcs = fake_gcs or _FakeGcsClient()
    app = create_app(
        db_url=f"sqlite:///{db_path.as_posix()}",
        data_root=data_root,
        jwt_secret=TEST_JWT_SECRET,
        master_kek=TEST_MASTER_KEK,
        transport=transport,
        gcs_client_factory=lambda _creds: gcs,
        google_verifier=google_verifier,
    )
    return TestClient(app), data_root, gcs


def _signup_and_login(
    client: TestClient, email: str, password: str = "StrongPass#123"
) -> dict[str, str]:
    r_signup = client.post("/api/auth/signup", json={"email": email, "password": password})
    assert r_signup.status_code in {200, 201}, r_signup.text
    verify_token = r_signup.json().get("verify_email_token")
    if verify_token:
        r_ver = client.post("/api/auth/verify-email", json={"token": verify_token})
        assert r_ver.status_code == 200, r_ver.text

    r_login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r_login.status_code == 200, r_login.text
    body = r_login.json()
    csrf = body["csrf_token"]
    assert client.cookies.get("cq_access_token")
    assert client.cookies.get("cq_csrf_token") == csrf
    return {"X-CSRF-Token": csrf}


def test_ui_root_serves_offline_html_with_6_stages_and_privacy_notice(tmp_path: Path) -> None:
    client, _, _ = _make_test_env(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    html = resp.text
    rendered_text = html_lib.unescape(html)

    # 6-stage stepper & core UI widgets
    assert "Upload & Ingest" in rendered_text
    assert "Extract AI" in rendered_text
    assert "Verify AI" in rendered_text
    assert "Manual Sign-Off" in rendered_text
    assert "Calculate & Baseline Audit" in rendered_text
    assert "Export & Sync" in rendered_text
    assert "Third-Party AI Privacy Notice" in rendered_text
    assert "openrouter" in html
    assert "ollama" in html
    assert "/api/jobs" in html
    # Self-hosted offline SPA (no external CDN scripts)
    assert '<script src="http' not in html.lower()


def test_auth_lifecycle_lockout_csrf_and_jti_revocation(tmp_path: Path) -> None:
    def _mock_google(token: str) -> dict[str, Any]:
        assert token == "good-google-id-token"
        return {
            "sub": "google-sub-12345",
            "email": "oauth.user@example.com",
            "email_verified": True,
        }

    client, _, _ = _make_test_env(tmp_path, google_verifier=_mock_google)

    # Unauthenticated /me fails 401
    assert client.get("/api/auth/me").status_code == 401

    headers = _signup_and_login(client, "authuser@example.com", "StrongPass#123")
    me_resp = client.get("/api/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["user"]["email"] == "authuser@example.com"
    assert me_resp.json()["user"]["email_verified"] is True

    # Review Focus #1: CSRF guard on state-changing authenticated route
    no_csrf = client.post(
        "/api/settings/api-keys",
        json={"provider": "openai", "api_key": "sk-test-no-csrf-123456"},
    )
    assert no_csrf.status_code == 403

    bad_csrf = client.post(
        "/api/settings/api-keys",
        headers={"X-CSRF-Token": "wrong-csrf-token"},
        json={"provider": "openai", "api_key": "sk-test-bad-csrf-123456"},
    )
    assert bad_csrf.status_code == 403

    # Logout without CSRF fails 403, then with CSRF succeeds and revokes jti
    assert client.post("/api/auth/logout").status_code == 403
    saved_access = client.cookies.get("cq_access_token")
    r_logout = client.post("/api/auth/logout", headers=headers)
    assert r_logout.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    # Replaying revoked JWT cookie fails 401
    client.cookies.set("cq_access_token", str(saved_access))
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.clear()

    # Review Focus #5: 5 failed login attempts lock account (429)
    for _ in range(4):
        bad = client.post(
            "/api/auth/login", json={"email": "authuser@example.com", "password": "WrongPassword"}
        )
        assert bad.status_code == 401
    locked = client.post(
        "/api/auth/login", json={"email": "authuser@example.com", "password": "WrongPassword"}
    )
    assert locked.status_code == 429

    # Forgot + reset password unlocks and rotates cutoff
    r_forgot = client.post("/api/auth/forgot-password", json={"email": "authuser@example.com"})
    assert r_forgot.status_code == 200
    reset_token = r_forgot.json()["reset_token"]
    r_reset = client.post(
        "/api/auth/reset-password",
        json={"token": reset_token, "new_password": "NewStrongPassword#456"},
    )
    assert r_reset.status_code == 200

    # Login with new password works immediately
    r_relogin = client.post(
        "/api/auth/login",
        json={"email": "authuser@example.com", "password": "NewStrongPassword#456"},
    )
    assert r_relogin.status_code == 200

    # Google OAuth flow
    client.cookies.clear()
    r_google = client.post("/api/auth/google", json={"id_token": "good-google-id-token"})
    assert r_google.status_code == 200
    assert r_google.json()["user"]["email"] == "oauth.user@example.com"
    assert client.get("/api/auth/me").status_code == 200


def test_cross_tenant_isolation_jobs_crops_vault_and_exports(tmp_path: Path) -> None:
    db_path = tmp_path / "tenant.db"
    data_root = tmp_path / "data"
    app = create_app(
        db_url=f"sqlite:///{db_path.as_posix()}",
        data_root=data_root,
        jwt_secret=TEST_JWT_SECRET,
        master_kek=TEST_MASTER_KEK,
    )
    client_a = TestClient(app)
    client_b = TestClient(app)

    headers_a = _signup_and_login(client_a, "owner@example.com")
    headers_b = _signup_and_login(client_b, "intruder@example.com")

    r_slot = client_a.post(
        "/api/settings/api-keys",
        headers=headers_a,
        json={"provider": "openai", "api_key": "sk-owner-secret-key-9999"},
    )
    assert r_slot.status_code in {200, 201}, r_slot.text
    slot_id = r_slot.json()["slot"]["id"]

    r_job = client_a.post(
        "/api/jobs",
        headers=headers_a,
        files=[("files", ("beam.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    assert r_job.status_code in {200, 201}, r_job.text
    job_id = r_job.json()["job"]["id"]
    row_id = r_job.json()["rows"][0]["row_id"]

    # Non-existent job -> 404
    assert client_a.get("/api/jobs/does-not-exist").status_code == 404

    # Cross-tenant User B attempts -> 403
    assert client_b.get(f"/api/jobs/{job_id}").status_code == 403
    assert client_b.get(f"/api/jobs/{job_id}/rows").status_code == 403
    assert client_b.get(f"/api/jobs/{job_id}/crops/{row_id}").status_code == 403
    assert (
        client_b.patch(
            f"/api/jobs/{job_id}/rows/{row_id}",
            headers=headers_b,
            json={"width": "300mm"},
        ).status_code
        == 403
    )
    assert client_b.post(f"/api/jobs/{job_id}/signoff", headers=headers_b, json={}).status_code == 403
    assert (
        client_b.post(f"/api/jobs/{job_id}/calculate", headers=headers_b, json={}).status_code == 403
    )
    assert client_b.get(f"/api/jobs/{job_id}/export/boq_pdf").status_code == 403
    assert client_b.delete(f"/api/jobs/{job_id}", headers=headers_b).status_code == 403

    # Cross-tenant vault slot protection
    assert client_b.delete(f"/api/settings/api-keys/{slot_id}", headers=headers_b).status_code == 403
    assert (
        client_b.post(
            "/api/settings/api-keys/test",
            headers=headers_b,
            json={"slot_id": slot_id},
        ).status_code
        == 403
    )


def test_byok_vault_masking_ssrf_ping_and_gcs_settings(tmp_path: Path) -> None:
    transport = _ScriptedAiTransport()
    client, _, _ = _make_test_env(tmp_path, transport=transport)
    headers = _signup_and_login(client, "vault@example.com")

    # SSRF guard in hosted mode rejects loopback / metadata URLs with HTTP 400
    for bad_url in ("http://127.0.0.1:11434/v1", "http://169.254.169.254/latest"):
        bad_resp = client.post(
            "/api/settings/api-keys",
            headers=headers,
            json={
                "provider": "ollama",
                "api_key": "local-key-123456",
                "base_url": bad_url,
            },
        )
        assert bad_resp.status_code == 400

    # Valid BYOK slot creation + masked response
    raw_secret = "sk-live-secret-key-abcd1234"
    r_add = client.post(
        "/api/settings/api-keys",
        headers=headers,
        json={
            "provider": "openai",
            "api_key": raw_secret,
            "priority": 1,
            "model_chain": ["gpt-4o"],
        },
    )
    assert r_add.status_code in {200, 201}, r_add.text
    assert raw_secret not in r_add.text
    slot = r_add.json()["slot"]
    assert slot["masked_key"] == "sk-l••••1234"

    r_list = client.get("/api/settings/api-keys")
    assert r_list.status_code == 200
    assert raw_secret not in r_list.text
    assert len(r_list.json()["slots"]) == 1

    # Ping test + token ledger attribution
    r_ping = client.post(
        "/api/settings/api-keys/test",
        headers=headers,
        json={"slot_id": slot["id"]},
    )
    assert r_ping.status_code == 200
    assert r_ping.json()["ok"] is True

    me = client.get("/api/auth/me").json()
    assert me["token_usage"]["total_tokens"] == 8

    # Delete slot
    r_del = client.delete(f"/api/settings/api-keys/{slot['id']}", headers=headers)
    assert r_del.status_code == 200
    assert client.get("/api/settings/api-keys").json()["slots"] == []

    # GCS settings: invalid bucket rejected 400, valid saved masked & tested
    bad_gcs = client.post(
        "/api/settings/gcs",
        headers=headers,
        json={
            "bucket_name": "gs://bad-bucket",
            "auth_mode": "service_account",
            "service_account_json": {"client_email": "sa@proj.iam.gserviceaccount.com"},
        },
    )
    assert bad_gcs.status_code == 400

    good_gcs = client.post(
        "/api/settings/gcs",
        headers=headers,
        json={
            "bucket_name": "civilquant-user-bucket",
            "prefix": "projects/p1",
            "auth_mode": "service_account",
            "service_account_json": {
                "type": "service_account",
                "client_email": "sa@proj.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----",
            },
        },
    )
    assert good_gcs.status_code == 200
    assert "BEGIN PRIVATE KEY" not in good_gcs.text
    assert good_gcs.json()["config"]["bucket_name"] == "civilquant-user-bucket"

    r_gcs_test = client.post("/api/settings/gcs/test", headers=headers)
    assert r_gcs_test.status_code == 200
    assert r_gcs_test.json()["ok"] is True
    assert r_gcs_test.json()["verified_at"] is not None


def test_upload_validation_dwg_path_traversal_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = _make_test_env(tmp_path)
    headers = _signup_and_login(client, "uploader@example.com")

    # .dwg rejected with clear .dxf guidance
    r_dwg = client.post(
        "/api/jobs",
        headers=headers,
        files=[("files", ("structural.dwg", b"AC1027", "application/acad"))],
    )
    assert r_dwg.status_code == 400
    assert ".dxf" in r_dwg.json()["detail"].lower()

    # Path traversal rejected cleanly BEFORE Path(filename).name strips traversal
    for bad_name in ("../evil.dxf", "subdir/evil.dxf", "..\\evil.dxf", "C:evil.dxf"):
        r_trav = client.post(
            "/api/jobs",
            headers=headers,
            files=[("files", (bad_name, b"0\nEOF\n", "application/dxf"))],
        )
        assert r_trav.status_code == 400, f"Expected 400 for {bad_name!r}, got {r_trav.status_code}"

    # > 25 files rejected
    too_many = [("files", (f"sheet_{i}.png", b"pngdata", "image/png")) for i in range(26)]
    r_count = client.post("/api/jobs", headers=headers, files=too_many)
    assert r_count.status_code == 400

    # Streaming size limit -> 413 (monkeypatch MAX_FILE_BYTES to test streaming limit fast)
    import app.web_api as web_api_mod

    monkeypatch.setattr(web_api_mod, "_STREAM_MAX_FILE_BYTES", 1024)
    r_big = client.post(
        "/api/jobs",
        headers=headers,
        files=[("files", ("large.png", b"x" * 2048, "image/png"))],
    )
    assert r_big.status_code == 413


def test_e2e_stage3_crop_ai_patch_stage4c_409_gate_resign_export_and_gcs_sync(
    tmp_path: Path,
) -> None:
    transport = _ScriptedAiTransport()
    client, _, fake_gcs = _make_test_env(tmp_path, transport=transport)
    headers = _signup_and_login(client, "fullflow@example.com")

    # Configure BYOK slot and GCS bucket
    client.post(
        "/api/settings/api-keys",
        headers=headers,
        json={
            "provider": "openai",
            "api_key": "sk-e2e-vlm-key-123456",
            "priority": 1,
            "model_chain": ["gpt-4o"],
        },
    )
    client.post(
        "/api/settings/gcs",
        headers=headers,
        json={
            "bucket_name": "cq-e2e-bucket",
            "prefix": "firm-a",
            "auth_mode": "service_account",
            "service_account_json": {"client_email": "sa@proj.iam.gserviceaccount.com"},
        },
    )

    # Stage 0->2B upload + auto-run to Stage 3 pause
    r_upload = client.post(
        "/api/jobs",
        headers=headers,
        files=[
            ("files", ("beam_packet.dxf", _sample_dxf_bytes(), "application/dxf")),
            ("files", ("beam_scan.png", _sample_png_bytes(), "image/png")),
        ],
    )
    assert r_upload.status_code in {200, 201}, r_upload.text
    job_payload = r_upload.json()
    job_id = job_payload["job"]["id"]
    assert job_payload["job"]["status"] == "AWAITING_MANUAL_VERIFICATION"

    rows = job_payload["rows"]
    b1_row = next(r for r in rows if r["mark"] == "B1" and r["element_type"] == "BEAM")
    b1_id = b1_row["row_id"]

    # Stage 3 zoomed PNG crop endpoint
    r_crop = client.get(f"/api/jobs/{job_id}/crops/{b1_id}?zoom=150")
    assert r_crop.status_code == 200
    assert r_crop.headers.get("content-type") == "image/png"
    assert r_crop.content.startswith(b"\x89PNG")

    # 1-click AI patch revert & accept
    r_revert = client.patch(
        f"/api/jobs/{job_id}/rows/{b1_id}",
        headers=headers,
        json={"ai_patch_action": "revert", "field_name": "span_or_length"},
    )
    assert r_revert.status_code == 200, r_revert.text
    r_accept = client.patch(
        f"/api/jobs/{job_id}/rows/{b1_id}",
        headers=headers,
        json={"ai_patch_action": "accept", "field_name": "span_or_length"},
    )
    assert r_accept.status_code == 200, r_accept.text

    # Add missing row, split bay, exclude row
    r_add = client.post(
        f"/api/jobs/{job_id}/rows",
        headers=headers,
        json={
            "row_id": "manual_slab_1",
            "source_file": "beam_packet.dxf",
            "page_number": 1,
            "sheet_role": "SCHEDULE",
            "element_type": "SLAB",
            "mark": "S1",
            "width": "4000mm",
            "depth_or_thick": "150mm",
            "span_or_length": "5000mm",
            "breadth": "4000mm",
            "concrete_grade": "M25",
            "steel_grade": "Fe500",
            "main_rebar_spec": "10mm@150mm",
            "dist_or_sec_rebar_spec": "8mm@200mm",
            "source_unit": "mm",
        },
    )
    assert r_add.status_code in {200, 201}, r_add.text

    r_split = client.post(
        f"/api/jobs/{job_id}/rows/manual_slab_1/split",
        headers=headers,
        json={
            "split_specs": [
                {"row_id": "manual_slab_1a", "mark": "S1A"},
                {"row_id": "manual_slab_1b", "mark": "S1B"},
            ]
        },
    )
    assert r_split.status_code == 200, r_split.text
    assert (
        client.post(
            f"/api/jobs/{job_id}/rows/manual_slab_1b/exclude",
            headers=headers,
            json={"reason": "Duplicate bay"},
        ).status_code
        == 200
    )

    # Exclude plan tag rows without dimensions
    for r in rows:
        if ":plan:" in r["row_id"]:
            assert (
                client.post(
                    f"/api/jobs/{job_id}/rows/{r['row_id']}/exclude",
                    headers=headers,
                    json={"reason": "Plan tag covered by schedule"},
                ).status_code
                == 200
            )

    # Edit B1 stirrup to "2L-8mm@150m" to trigger Stage 4C mm_in_stirrup_swap auto-patch!
    r_edit_bad = client.patch(
        f"/api/jobs/{job_id}/rows/{b1_id}",
        headers=headers,
        json={
            "updates": {
                "span_or_length": "4500mm",
                "main_rebar_spec": "2-16mm top; 3-16mm bot",
                "stirrup_or_tie_spec": "2L-8mm@150m",
            }
        },
    )
    assert r_edit_bad.status_code == 200, r_edit_bad.text

    # Bulk approve OK rows and approve any remaining flagged rows
    assert client.post(f"/api/jobs/{job_id}/bulk-approve", headers=headers).status_code == 200
    curr_rows = client.get(f"/api/jobs/{job_id}/rows").json()["rows"]
    for cr in curr_rows:
        if cr["manual_review_status"] not in {"VERIFIED", "EXCLUDED"}:
            assert (
                client.post(
                    f"/api/jobs/{job_id}/rows/{cr['row_id']}/approve",
                    headers=headers,
                    json={"acknowledge_review_flag": True},
                ).status_code
                == 200
            )

    # Sign off Stage 3
    r_sign1 = client.post(
        f"/api/jobs/{job_id}/signoff",
        headers=headers,
        json={
            "acknowledged_warnings": job_payload.get("is_code_warnings", []),
            "allow_review_ack": True,
        },
    )
    assert r_sign1.status_code == 200, r_sign1.text
    assert len(r_sign1.json()["signoff"]["snapshot_sha256"]) == 64

    # Export before Stage 4 calculation must be blocked with HTTP 409
    assert client.get(f"/api/jobs/{job_id}/export/boq_pdf").status_code == 409

    # Review Focus #4: Calculate triggers Stage 4C mm_in_stirrup_swap invalidation -> HTTP 409 on export & GCS push
    mix_payload = {
        "mix_config": {"mode": "nominal_m20", "concrete_grade": "M25", "steel_grade": "Fe500"},
        "project_name": "E2E Structural Building",
    }
    r_calc1 = client.post(f"/api/jobs/{job_id}/calculate", headers=headers, json=mix_payload)
    assert r_calc1.status_code == 200, r_calc1.text
    calc1 = r_calc1.json()
    assert calc1["stage5_unlocked"] is False
    assert calc1["signoff_invalidated"] is True
    assert any(p["rule"] == "mm_in_stirrup_swap" for p in calc1["baseline_report"]["patches_applied"])

    assert client.get(f"/api/jobs/{job_id}/export/boq_pdf").status_code == 409
    assert (
        client.post(
            f"/api/jobs/{job_id}/sync-gcs", headers=headers, json={"action": "push"}
        ).status_code
        == 409
    )

    # Fix stirrup unit swap -> approve -> re-signoff -> calculate -> Stage 5 unlocked!
    assert (
        client.patch(
            f"/api/jobs/{job_id}/rows/{b1_id}",
            headers=headers,
            json={"stirrup_or_tie_spec": "2L-8mm@150mm"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/jobs/{job_id}/rows/{b1_id}/approve",
            headers=headers,
            json={"acknowledge_review_flag": True},
        ).status_code
        == 200
    )
    r_sign2 = client.post(
        f"/api/jobs/{job_id}/signoff",
        headers=headers,
        json={
            "acknowledged_warnings": job_payload.get("is_code_warnings", []),
            "allow_review_ack": True,
        },
    )
    assert r_sign2.status_code == 200

    r_calc2 = client.post(f"/api/jobs/{job_id}/calculate", headers=headers, json=mix_payload)
    assert r_calc2.status_code == 200, r_calc2.text
    calc2 = r_calc2.json()
    assert calc2["stage5_unlocked"] is True
    assert calc2["status"] == "COMPLETED"
    assert calc2["advisory_report"]["report_markdown"]

    # Download every Stage 5 artifact
    for artifact in (
        "takeoff_csv",
        "audit_json",
        "baseline_report_json",
        "advisory_md",
        "bbs_csv",
        "boq_csv",
        "boq_pdf",
        "cqoffline_json",
    ):
        dl = client.get(f"/api/jobs/{job_id}/export/{artifact}")
        assert dl.status_code == 200, f"Download failed for {artifact}: {dl.text}"
        if artifact == "boq_pdf":
            assert dl.content.startswith(b"%PDF")

    detail = client.get(f"/api/jobs/{job_id}").json()
    overlay_files = detail["overlay_files"]
    assert len(overlay_files) >= 1
    ov = client.get(f"/api/jobs/{job_id}/export/audit/{overlay_files[0]}")
    assert ov.status_code == 200
    assert ov.content.startswith(b"\x89PNG")

    # Path traversal guard on audit/{file}
    assert client.get(f"/api/jobs/{job_id}/export/audit/..%2F..%2Finputs%2Fbeam_packet.dxf").status_code == 400
    assert client.get(f"/api/jobs/{job_id}/export/audit/..\\..\\inputs\\beam_packet.dxf").status_code == 400

    # Push to GCS succeeds when Stage 5 is unlocked
    r_push = client.post(f"/api/jobs/{job_id}/sync-gcs", headers=headers, json={"action": "push"})
    assert r_push.status_code == 200
    assert r_push.json()["count"] >= 8

    # Simulate Android offline edit in GCS -> pull invalidates sign-off -> blocks Stage 5 409!
    cq_key = next(
        k for (_b, k) in fake_gcs.objects if k.endswith(".cqoffline.json")
    )
    bundle = json.loads(fake_gcs.objects[("cq-e2e-bucket", cq_key)].decode("utf-8"))
    bundle["requires_web_resignoff"] = True
    fake_gcs.objects[("cq-e2e-bucket", cq_key)] = json.dumps(bundle).encode("utf-8")

    r_pull = client.post(f"/api/jobs/{job_id}/sync-gcs", headers=headers, json={"action": "pull"})
    assert r_pull.status_code == 200
    assert r_pull.json()["signoff_invalidated"] is True
    assert client.get(f"/api/jobs/{job_id}/export/boq_pdf").status_code == 409

    # Resume endpoint check
    r_resume = client.post(f"/api/jobs/{job_id}/resume", headers=headers)
    assert r_resume.status_code == 200
    assert r_resume.json()["status"] == "AWAITING_MANUAL_VERIFICATION"


def test_dpdp_job_delete_and_account_delete(tmp_path: Path) -> None:
    client, data_root, fake_gcs = _make_test_env(tmp_path)
    headers = _signup_and_login(client, "dpdpweb@example.com", "StrongPass#123")

    client.post(
        "/api/settings/gcs",
        headers=headers,
        json={
            "bucket_name": "cq-dpdp-web-bucket",
            "prefix": "tenant",
            "auth_mode": "service_account",
            "service_account_json": {"client_email": "sa@proj.iam.gserviceaccount.com"},
        },
    )

    r_job1 = client.post(
        "/api/jobs",
        headers=headers,
        files=[("files", ("a.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    job1_id = r_job1.json()["job"]["id"]
    fake_gcs.upload_bytes("cq-dpdp-web-bucket", f"tenant/{job1_id}/boq.csv", b"csv")

    r_del_job = client.delete(f"/api/jobs/{job1_id}", headers=headers)
    assert r_del_job.status_code == 200
    assert not (data_root / "jobs" / job1_id).exists()
    assert ("cq-dpdp-web-bucket", f"tenant/{job1_id}/boq.csv") not in fake_gcs.objects
    assert client.get(f"/api/jobs/{job1_id}").status_code == 404

    # Create job2 then delete entire account (DPDP right to erasure)
    r_job2 = client.post(
        "/api/jobs",
        headers=headers,
        files=[("files", ("b.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    job2_id = r_job2.json()["job"]["id"]
    fake_gcs.upload_bytes("cq-dpdp-web-bucket", f"tenant/{job2_id}/boq.csv", b"csv")

    r_del_acct = client.delete("/api/auth/account", headers=headers)
    assert r_del_acct.status_code == 200
    assert not (data_root / "jobs" / job2_id).exists()
    assert ("cq-dpdp-web-bucket", f"tenant/{job2_id}/boq.csv") not in fake_gcs.objects
    assert client.get("/api/auth/me").status_code == 401
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "dpdpweb@example.com", "password": "StrongPass#123"},
        ).status_code
        == 401
    )


def test_cross_tenant_post_rows_invalid_payload_returns_403_and_404_not_400(tmp_path: Path) -> None:
    db_path = tmp_path / "tenant_rows.db"
    data_root = tmp_path / "data"
    app = create_app(
        db_url=f"sqlite:///{db_path.as_posix()}",
        data_root=data_root,
        jwt_secret=TEST_JWT_SECRET,
        master_kek=TEST_MASTER_KEK,
    )
    client_owner = TestClient(app)
    client_intruder = TestClient(app)

    headers_owner = _signup_and_login(client_owner, "row_owner@example.com")
    headers_intruder = _signup_and_login(client_intruder, "row_intruder@example.com")

    r_job = client_owner.post(
        "/api/jobs",
        headers=headers_owner,
        files=[("files", ("beam.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    assert r_job.status_code == 201
    job_id = r_job.json()["job"]["id"]

    invalid_payload = {"element_type": "INVALID_TYPE_123"}

    # Cross-tenant POST /rows with invalid payload must return 403 (NOT 400)
    r_cross = client_intruder.post(
        f"/api/jobs/{job_id}/rows",
        headers=headers_intruder,
        json=invalid_payload,
    )
    assert r_cross.status_code == 403, r_cross.text

    # Nonexistent job POST /rows with invalid payload must return 404 (NOT 400)
    r_missing = client_owner.post(
        "/api/jobs/nonexistent-job-999/rows",
        headers=headers_owner,
        json=invalid_payload,
    )
    assert r_missing.status_code == 404, r_missing.text


def test_auto_run_false_resume_packet_limit_413_and_post_reset_jwt_401(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = _make_test_env(tmp_path)
    headers = _signup_and_login(client, "autorun_reset@example.com", "OldPass#123")

    # 1. Post-password-reset pre-existing access JWT returns 401 on /api/auth/me
    old_access_cookie = client.cookies.get("cq_access_token")
    assert old_access_cookie
    r_forgot = client.post("/api/auth/forgot-password", json={"email": "autorun_reset@example.com"})
    assert r_forgot.status_code == 200
    reset_token = r_forgot.json()["reset_token"]
    r_reset = client.post(
        "/api/auth/reset-password",
        json={"token": reset_token, "new_password": "NewPass#456"},
    )
    assert r_reset.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    # Re-login with new password
    client.cookies.clear()
    r_relogin = client.post(
        "/api/auth/login",
        json={"email": "autorun_reset@example.com", "password": "NewPass#456"},
    )
    assert r_relogin.status_code == 200
    headers = {"X-CSRF-Token": r_relogin.json()["csrf_token"]}

    # 2. auto_run=false upload stays at CREATED / INGEST, then /resume reaches Stage 3 pause
    r_upload = client.post(
        "/api/jobs?auto_run=false",
        headers=headers,
        files=[("files", ("beam.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    assert r_upload.status_code == 201, r_upload.text
    detail = r_upload.json()
    job_id = detail["job"]["id"]
    assert detail["job"]["status"] == "CREATED"
    assert detail["job"]["active_stage"] == "INGEST"
    assert detail["rows"] == []

    r_resume = client.post(f"/api/jobs/{job_id}/resume", headers=headers)
    assert r_resume.status_code == 200, r_resume.text
    resumed = r_resume.json()
    assert resumed["status"] == "AWAITING_MANUAL_VERIFICATION"
    assert resumed["row_count"] >= 1

    # 3. Packet byte limit (_STREAM_MAX_PACKET_BYTES) returns 413 across multiple small files
    import app.web_api as web_api_mod

    monkeypatch.setattr(web_api_mod, "_STREAM_MAX_FILE_BYTES", 10_000)
    monkeypatch.setattr(web_api_mod, "_STREAM_MAX_PACKET_BYTES", 1500)
    r_pkt_big = client.post(
        "/api/jobs",
        headers=headers,
        files=[
            ("files", ("p1.png", b"a" * 900, "image/png")),
            ("files", ("p2.png", b"b" * 900, "image/png")),
        ],
    )
    assert r_pkt_big.status_code == 413


def test_gcs_sdk_errors_map_to_clean_400_in_http_routes(tmp_path: Path) -> None:
    class _FailingSdkGcsClient(_FakeGcsClient):
        def upload_bytes(self, *args, **kwargs):
            raise RuntimeError("GCS upload 503 backendError")

        def list_prefix(self, *args, **kwargs):
            raise RuntimeError("GCS list 503 backendError")

        def delete_prefix(self, *args, **kwargs):
            raise RuntimeError("GCS delete 503 backendError")

    failing_gcs = _FailingSdkGcsClient()
    client, _, _ = _make_test_env(tmp_path, fake_gcs=failing_gcs)
    headers = _signup_and_login(client, "gcs_http_err@example.com")

    client.post(
        "/api/settings/gcs",
        headers=headers,
        json={
            "bucket_name": "cq-err-http-bucket",
            "prefix": "p",
            "auth_mode": "service_account",
            "service_account_json": {"client_email": "sa@proj.iam.gserviceaccount.com"},
        },
    )

    r_job = client.post(
        "/api/jobs",
        headers=headers,
        files=[("files", ("beam.dxf", _sample_dxf_bytes(), "application/dxf"))],
    )
    assert r_job.status_code == 201
    job_id = r_job.json()["job"]["id"]
    rows = r_job.json()["rows"]

    for r in rows:
        if ":plan:" in r["row_id"]:
            client.post(
                f"/api/jobs/{job_id}/rows/{r['row_id']}/exclude",
                headers=headers,
                json={"reason": "Plan tag"},
            )
        else:
            client.patch(
                f"/api/jobs/{job_id}/rows/{r['row_id']}",
                headers=headers,
                json={"span_or_length": "4500mm"},
            )
            client.post(
                f"/api/jobs/{job_id}/rows/{r['row_id']}/approve",
                headers=headers,
                json={"acknowledge_review_flag": True},
            )
    client.post(
        f"/api/jobs/{job_id}/signoff",
        headers=headers,
        json={"acknowledged_warnings": r_job.json().get("is_code_warnings", []), "allow_review_ack": True},
    )
    r_calc = client.post(
        f"/api/jobs/{job_id}/calculate",
        headers=headers,
        json={"mix_config": {"mode": "nominal_m20", "concrete_grade": "M25", "steel_grade": "Fe500"}},
    )
    assert r_calc.status_code == 200 and r_calc.json()["stage5_unlocked"] is True

    r_push = client.post(f"/api/jobs/{job_id}/sync-gcs", headers=headers, json={"action": "push"})
    assert r_push.status_code == 400
    assert "503 backendError" in r_push.json()["detail"]

    r_pull = client.post(f"/api/jobs/{job_id}/sync-gcs", headers=headers, json={"action": "pull"})
    assert r_pull.status_code == 400

    r_del_job = client.delete(f"/api/jobs/{job_id}", headers=headers)
    assert r_del_job.status_code == 400
    assert "503 backendError" in r_del_job.json()["detail"]

    r_del_acct = client.delete("/api/auth/account", headers=headers)
    assert r_del_acct.status_code == 400
    assert "503 backendError" in r_del_acct.json()["detail"]


def test_ui_html_gcs_auth_toggle_null_secrets_page_reset_and_single_upload_fetch(
    tmp_path: Path,
) -> None:
    client, _, _ = _make_test_env(tmp_path)
    html = client.get("/").text

    # 1. syncGcsAuthModeUi helper exists and is called inside loadGcsConfig
    assert "function syncGcsAuthModeUi()" in html
    load_gcs_start = html.index("async function loadGcsConfig()")
    load_gcs_end = html.index("async function loadJobsList(", load_gcs_start)
    load_gcs_body = html[load_gcs_start:load_gcs_end]
    assert "syncGcsAuthModeUi();" in load_gcs_body

    # 2. btnSaveGcs sends null for blank secrets and clears inputs after saving
    save_gcs_start = html.index('$("btnSaveGcs").addEventListener')
    save_gcs_end = html.index('$("btnTestGcs").addEventListener', save_gcs_start)
    save_gcs_body = html[save_gcs_start:save_gcs_end]
    assert "|| null" in save_gcs_body
    assert '$("gcsSaJson").value = ""' in save_gcs_body
    assert '$("gcsOauthToken").value = ""' in save_gcs_body

    # 3. renderCurrentJob validates state.selectedPageKey is present in pages
    render_start = html.index("function renderCurrentJob()")
    render_end = html.index("function refreshViewportImage()", render_start)
    render_body = html[render_start:render_end]
    assert "includes(state.selectedPageKey)" in render_body

    # 4. logout, deleteAccount, selectJob(""), and deleteJob clear selectedPageKey & selectedRowId
    for marker in (
        "async function selectJob(jobId)",
        '$("btnLogout").addEventListener',
        '$("btnDeleteAccount").addEventListener',
        '$("btnDeleteJob").addEventListener',
    ):
        idx = html.index(marker)
        snippet = html[idx : idx + 600]
        assert 'state.selectedPageKey = ""' in snippet, f"Missing selectedPageKey reset in {marker}"
        assert 'state.selectedRowId = ""' in snippet, f"Missing selectedRowId reset in {marker}"

    # 5. btnUploadJob does not call redundant selectJob + refreshSession triple-fetch
    upload_start = html.index('$("btnUploadJob").addEventListener')
    upload_end = html.index('$("jobSelect").addEventListener', upload_start)
    upload_body = html[upload_start:upload_end]
    assert "refreshSession()" not in upload_body
    assert "await selectJob(" not in upload_body


def test_import_web_api_does_not_create_db_eagerly_and_supports_with_and_direct_testclient(
    tmp_path: Path,
) -> None:
    import os
    import subprocess

    repo_root = Path(__file__).resolve().parents[2]
    isolated_data_root = tmp_path / "isolated_import_data"
    env = dict(os.environ)
    env["CIVILQUANT_DATA_ROOT"] = str(isolated_data_root)
    env.pop("CIVILQUANT_DB_URL", None)

    proc = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, 'backend'); import app.web_api"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    assert not isolated_data_root.exists(), (
        "Importing app.web_api must not eagerly create data_root or civilquant.db"
    )
    assert not (repo_root / "backend" / "data" / "civilquant.db").exists(), (
        "Importing app.web_api must not eagerly create backend/data/civilquant.db"
    )

    # Both `with TestClient(app)` and direct `TestClient(app)` work cleanly
    db1 = tmp_path / "with_ctx.db"
    app1 = create_app(
        db_url=f"sqlite:///{db1.as_posix()}",
        data_root=tmp_path / "d1",
        jwt_secret=TEST_JWT_SECRET,
        master_kek=TEST_MASTER_KEK,
    )
    with TestClient(app1) as c1:
        assert c1.get("/api/auth/me").status_code == 401
        assert db1.is_file()

    db2 = tmp_path / "direct_client.db"
    app2 = create_app(
        db_url=f"sqlite:///{db2.as_posix()}",
        data_root=tmp_path / "d2",
        jwt_secret=TEST_JWT_SECRET,
        master_kek=TEST_MASTER_KEK,
    )
    c2 = TestClient(app2)
    assert c2.get("/api/auth/me").status_code == 401
    assert db2.is_file()

