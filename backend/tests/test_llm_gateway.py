from __future__ import annotations

import inspect
import json
import socket
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import signup_user  # noqa: E402
from app.db import TokenUsageLedger, create_db_engine, init_db, make_session_factory  # noqa: E402
from app.extractor_vlm import AllAiSlotsFailedError, VlmGatewayProtocol  # noqa: E402
from app.llm_gateway import (  # noqa: E402
    AIFailsafeGateway,
    CircuitBreakerRegistry,
    HttpxProviderTransport,
    ProviderCallError,
    ProviderResponse,
    load_model_chains_config,
)
from app.rebar_parser import TextJsonGatewayProtocol  # noqa: E402
from app.user_vault import (  # noqa: E402
    UnsafeBaseUrlError,
    VaultSecurityError,
    get_user_token_usage_summary,
    upsert_vault_slot,
)


def _make_db_session():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)()


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _RecordingTransport:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def send(
        self,
        *,
        provider: str,
        wire_protocol: str,
        model: str,
        api_key: str,
        base_url: str,
        prompt: str,
        payload: dict[str, Any] | None = None,
        image_bytes: bytes | None = None,
        schema_name: str = "",
        metadata: dict[str, Any] | None = None,
        deployment_mode: str = "hosted",
    ) -> ProviderResponse | dict[str, Any]:
        call_rec = {
            "provider": provider,
            "wire_protocol": wire_protocol,
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "prompt": prompt,
            "payload": payload,
            "image_bytes": image_bytes,
            "schema_name": schema_name,
            "metadata": metadata,
            "deployment_mode": deployment_mode,
        }
        self.calls.append(call_rec)
        return self._handler(call_rec)


def test_load_model_chains_config_providers_and_no_secrets() -> None:
    cfg = load_model_chains_config()
    providers = cfg["providers"]

    expected_providers = {
        "gemini",
        "openai",
        "openrouter",
        "groq",
        "kimi",
        "mistral",
        "anthropic",
        "ollama",
    }
    assert expected_providers.issubset(set(providers.keys()))

    assert providers["openrouter"]["default_base_url"] == "https://openrouter.ai/api/v1"
    assert providers["groq"]["default_base_url"] == "https://api.groq.com/openai/v1"
    assert providers["kimi"]["default_base_url"] == "https://api.moonshot.ai/v1"
    assert providers["mistral"]["default_base_url"] == "https://api.mistral.ai/v1"
    assert providers["ollama"]["default_base_url"] == "http://127.0.0.1:11434/v1"

    for alias in ("openrouter", "groq", "kimi", "mistral", "openai_compatible", "ollama"):
        assert providers[alias]["wire_protocol"] == "openai_compatible"
    assert providers["gemini"]["wire_protocol"] == "gemini"
    assert providers["anthropic"]["wire_protocol"] == "anthropic"

    yaml_text = (BACKEND_DIR / "config" / "models.yaml").read_text(encoding="utf-8")
    for secret_prefix in ("AIzaSy", "sk-proj-", "sk-ant-", "gsk_", "xai-"):
        assert secret_prefix not in yaml_text

    for name, p_cfg in providers.items():
        assert isinstance(p_cfg["model_chain"], list)
        assert len(p_cfg["model_chain"]) >= 1, f"{name} must have curated model_chain"


def test_gateway_implements_protocols_falls_back_to_yaml_and_logs_tokens() -> None:
    db = _make_db_session()
    kek = b"k" * 32
    user, _ = signup_user(db, "gw-proto@example.com", "StrongPass#123")
    slot = upsert_vault_slot(
        db,
        user.id,
        "gemini",
        "AIzaFakeGeminiKey12345",
        kek=kek,
        priority=1,
        model_chain=[],  # Empty -> must fall back to models.yaml curated chain
    )

    def handler(call: dict[str, Any]) -> ProviderResponse:
        if call["image_bytes"] is not None:
            return ProviderResponse(
                data={"rows": [{"mark": "B1"}]},
                input_tokens=120,
                output_tokens=45,
            )
        return ProviderResponse(
            data={"ok": True, "parsed": "rebar"},
            input_tokens=80,
            output_tokens=20,
        )

    transport = _RecordingTransport(handler)
    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        job_id="job-123",
        stage="STAGE_1",
        transport=transport,
        sleep_fn=lambda _s: None,
    )
    assert callable(getattr(gw, "call_vision_json", None))
    assert callable(getattr(gw, "call_text_json", None))
    assert tuple(inspect.signature(gw.call_vision_json).parameters) == tuple(
        inspect.signature(VlmGatewayProtocol.call_vision_json).parameters
    )[1:]
    assert tuple(inspect.signature(gw.call_text_json).parameters) == tuple(
        inspect.signature(TextJsonGatewayProtocol.call_text_json).parameters
    )[1:]

    cfg = load_model_chains_config()
    expected_first_model = cfg["providers"]["gemini"]["model_chain"][0]

    vlm_out = gw.call_vision_json(
        prompt="Extract beam schedule",
        image_bytes=b"png-bytes",
        schema_name="stage1_beam_schedule",
        metadata={"stage": "1B"},
    )
    assert vlm_out == {"rows": [{"mark": "B1"}]}
    assert transport.calls[0]["model"] == expected_first_model
    assert transport.calls[0]["wire_protocol"] == "gemini"
    assert transport.calls[0]["api_key"] == "AIzaFakeGeminiKey12345"

    txt_out = gw.call_text_json(
        prompt="Map rebar",
        payload={"raw": "2-16mm"},
        schema_name="stage4_rebar_mapper",
        metadata={"stage": "4A"},
    )
    assert txt_out == {"ok": True, "parsed": "rebar"}

    summary = get_user_token_usage_summary(db, user.id)
    assert summary["call_count"] == 2
    assert summary["total_input_tokens"] == 200
    assert summary["total_output_tokens"] == 65
    assert summary["by_stage"]["1B"]["total_tokens"] == 165
    assert summary["by_stage"]["4A"]["total_tokens"] == 100
    ledger_rows = db.query(TokenUsageLedger).filter_by(user_id=user.id).all()
    assert {r.slot_id for r in ledger_rows} == {slot["id"]}
    assert {r.job_id for r in ledger_rows} == {"job-123"}


def test_gateway_tenant_isolation_and_zero_active_slots() -> None:
    db = _make_db_session()
    kek = b"t" * 32
    user_a, _ = signup_user(db, "tenant-a@example.com", "StrongPass#123")
    user_b, _ = signup_user(db, "tenant-b@example.com", "StrongPass#123")

    upsert_vault_slot(
        db,
        user_a.id,
        "openai",
        "sk-inactive-a",
        kek=kek,
        priority=1,
        model_chain=["gpt-4o"],
        is_active=False,
    )
    slot_a_active = upsert_vault_slot(
        db,
        user_a.id,
        "groq",
        "gsk_active_user_a_key",
        kek=kek,
        priority=2,
        model_chain=["llama-3.3-70b-versatile"],
        is_active=True,
    )
    upsert_vault_slot(
        db,
        user_b.id,
        "anthropic",
        "sk-ant-user-b-secret",
        kek=kek,
        priority=1,
        model_chain=["claude-sonnet-4-20250514"],
        is_active=True,
    )

    transport = _RecordingTransport(lambda _c: {"ok": True})
    gw_a = AIFailsafeGateway(db=db, user_id=user_a.id, kek=kek, transport=transport)
    out = gw_a.call_text_json("p", {}, "s", {})
    assert out == {"ok": True}
    assert len(transport.calls) == 1
    assert transport.calls[0]["provider"] == "groq"
    assert transport.calls[0]["api_key"] == "gsk_active_user_a_key"

    # Disable user A's only active slot -> AllAiSlotsFailedError even though user B has an active slot
    upsert_vault_slot(
        db,
        user_a.id,
        "groq",
        None,
        kek=kek,
        slot_id=slot_a_active["id"],
        priority=2,
        model_chain=["llama-3.3-70b-versatile"],
        is_active=False,
    )
    with pytest.raises(AllAiSlotsFailedError):
        gw_a.call_text_json("p", {}, "s", {})


@pytest.mark.parametrize("auth_status", [401, 403])
def test_review_focus_2_401_403_immediate_slot_failover_without_retries(auth_status: int) -> None:
    db = _make_db_session()
    kek = b"a" * 32
    user, _ = signup_user(db, f"rf2-auth-{auth_status}@example.com", "StrongPass#123")
    slot1 = upsert_vault_slot(
        db,
        user.id,
        "openrouter",
        "sk-or-bad-key-1234",
        kek=kek,
        priority=1,
        model_chain=["google/gemini-2.5-flash", "openai/gpt-4o-mini"],
    )
    slot2 = upsert_vault_slot(
        db,
        user.id,
        "mistral",
        "mistral-good-key-5678",
        kek=kek,
        priority=2,
        model_chain=["pixtral-large-latest"],
    )

    sleeps: list[float] = []
    breaker = CircuitBreakerRegistry()

    def handler(call: dict[str, Any]) -> ProviderResponse:
        if call["provider"] == "openrouter":
            raise ProviderCallError(auth_status, "Invalid API key")
        return ProviderResponse(data={"winner": "mistral"}, input_tokens=10, output_tokens=5)

    transport = _RecordingTransport(handler)
    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=transport,
        breaker=breaker,
        sleep_fn=sleeps.append,
    )
    res = gw.call_text_json("prompt", {"x": 1}, "schema", {"stage": "4A"})
    assert res == {"winner": "mistral"}
    assert sleeps == []
    # Slot 1 was called ONCE (no retry, no second model on same invalid key), then immediately Slot 2
    assert [(c["provider"], c["model"]) for c in transport.calls] == [
        ("openrouter", "google/gemini-2.5-flash"),
        ("mistral", "pixtral-large-latest"),
    ]
    assert not breaker.is_open(user.id, slot1["id"], "google/gemini-2.5-flash")
    assert not breaker.is_open(user.id, slot2["id"], "pixtral-large-latest")


def test_review_focus_2_400_404_advances_model_chain_without_tripping_breaker() -> None:
    db = _make_db_session()
    kek = b"b" * 32
    user, _ = signup_user(db, "rf2-model@example.com", "StrongPass#123")
    slot1 = upsert_vault_slot(
        db,
        user.id,
        "kimi",
        "sk-kimi-valid-key-9999",
        kek=kek,
        priority=1,
        model_chain=["bad-model-400", "missing-model-404", "kimi-k2-0711-preview"],
    )

    sleeps: list[float] = []
    clock = _FakeClock()
    breaker = CircuitBreakerRegistry(clock=clock)

    def handler(call: dict[str, Any]) -> ProviderResponse:
        if call["model"] == "bad-model-400":
            raise ProviderCallError(400, "Bad request schema")
        if call["model"] == "missing-model-404":
            raise ProviderCallError(404, "Model not found")
        return ProviderResponse(data={"model": call["model"]}, input_tokens=12, output_tokens=6)

    transport = _RecordingTransport(handler)
    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=transport,
        breaker=breaker,
        sleep_fn=sleeps.append,
    )
    for _ in range(4):
        out = gw.call_text_json("prompt", {}, "schema", {})
        assert out == {"model": "kimi-k2-0711-preview"}

    assert sleeps == []
    assert not breaker.is_open(user.id, slot1["id"], "bad-model-400")
    assert not breaker.is_open(user.id, slot1["id"], "missing-model-404")


def test_review_focus_2_429_5xx_backoff_and_circuit_breaker_open_close() -> None:
    db = _make_db_session()
    kek = b"c" * 32
    user, _ = signup_user(db, "rf2-breaker@example.com", "StrongPass#123")
    slot1 = upsert_vault_slot(
        db,
        user.id,
        "groq",
        "gsk_test_breaker_1234",
        kek=kek,
        priority=1,
        model_chain=["llama-3.3-70b-versatile"],
    )

    sleeps: list[float] = []
    clock = _FakeClock(5000.0)
    breaker = CircuitBreakerRegistry(clock=clock)
    state = {"fail": True}

    def handler(_call: dict[str, Any]) -> ProviderResponse:
        if state["fail"]:
            raise ProviderCallError(429, "Rate limit exceeded")
        return ProviderResponse(data={"recovered": True}, input_tokens=5, output_tokens=5)

    transport = _RecordingTransport(handler)
    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=transport,
        breaker=breaker,
        sleep_fn=sleeps.append,
    )

    # 3 consecutive failed invocations within 60s
    for idx in range(3):
        with pytest.raises(AllAiSlotsFailedError):
            gw.call_text_json("p", {}, "s", {})
        clock.advance(10.0)

    # Each failed invocation attempts 1 + 3 retries = 4 calls, sleeping 3 times around (1, 2, 4)
    assert len(transport.calls) == 12
    assert len(sleeps) == 9
    for batch_start in (0, 3, 6):
        d1, d2, d3 = sleeps[batch_start : batch_start + 3]
        assert 0.5 <= d1 <= 1.5
        assert 1.0 <= d2 <= 3.0
        assert 2.0 <= d3 <= 6.0

    # Circuit must now be OPEN for 120s -> 4th call makes 0 transport calls!
    assert breaker.is_open(user.id, slot1["id"], "llama-3.3-70b-versatile")
    calls_before = len(transport.calls)
    with pytest.raises(AllAiSlotsFailedError):
        gw.call_text_json("p", {}, "s", {})
    assert len(transport.calls) == calls_before

    # Advance past 120s cooldown -> circuit closes, transport succeeds
    clock.advance(121.0)
    assert not breaker.is_open(user.id, slot1["id"], "llama-3.3-70b-versatile")
    state["fail"] = False
    res = gw.call_text_json("p", {}, "s", {})
    assert res == {"recovered": True}
    assert len(transport.calls) == calls_before + 1


def test_review_focus_2_breaker_window_resets_after_60s() -> None:
    clock = _FakeClock(100.0)
    breaker = CircuitBreakerRegistry(clock=clock)
    assert breaker.record_failure("u1", "s1", "m1") is False
    clock.advance(30.0)
    assert breaker.record_failure("u1", "s1", "m1") is False
    clock.advance(61.0)  # first failure fell outside 60s window
    assert breaker.record_failure("u1", "s1", "m1") is False
    assert not breaker.is_open("u1", "s1", "m1")


def test_review_focus_3_ssrf_dns_rebinding_and_redirect_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _make_db_session()
    kek = b"s" * 32
    user, _ = signup_user(db, "rf3-ssrf@example.com", "StrongPass#123")

    # Ollama slot created in self_hosted mode, then used in hosted mode -> must be blocked!
    upsert_vault_slot(
        db,
        user.id,
        "ollama",
        "ollama-local-token",
        kek=kek,
        priority=1,
        model_chain=["qwen2.5vl:7b"],
        base_url="http://127.0.0.1:11434/v1",
        deployment_mode="self_hosted",
    )
    gw_hosted = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=_RecordingTransport(lambda _c: {"ok": True}),
        deployment_mode="hosted",
    )
    with pytest.raises(AllAiSlotsFailedError):
        gw_hosted.call_text_json("p", {}, "s", {})

    gw_self_hosted = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=_RecordingTransport(lambda _c: {"ok": True}),
        deployment_mode="self_hosted",
    )
    assert gw_self_hosted.call_text_json("p", {}, "s", {}) == {"ok": True}

    # Transport-time DNS resolution guard: evil hostname resolving to AWS/GCP metadata IP
    def fake_getaddrinfo_metadata(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_metadata)
    live_transport = HttpxProviderTransport()
    with pytest.raises(UnsafeBaseUrlError):
        live_transport.send(
            provider="openai",
            wire_protocol="openai_compatible",
            model="gpt-4o-mini",
            api_key="sk-test",
            base_url="https://rebind.example.com/v1",
            prompt="hello",
            deployment_mode="hosted",
        )

    # Redirects disabled (follow_redirects=False) + Timeout(60.0, connect=10.0)
    def fake_getaddrinfo_public(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_public)
    captured_kwargs: dict[str, Any] = {}

    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})

    def client_factory(**kwargs: Any) -> httpx.Client:
        captured_kwargs.update(kwargs)
        return httpx.Client(transport=httpx.MockTransport(mock_handler), **kwargs)

    redirect_transport = HttpxProviderTransport(client_factory=client_factory)
    with pytest.raises(ProviderCallError) as exc_info:
        redirect_transport.send(
            provider="openai",
            wire_protocol="openai_compatible",
            model="gpt-4o-mini",
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            prompt="hello",
            deployment_mode="hosted",
        )
    assert exc_info.value.status_code == 302
    assert captured_kwargs["follow_redirects"] is False
    assert isinstance(captured_kwargs["timeout"], httpx.Timeout)
    assert captured_kwargs["timeout"].connect == 10.0
    assert captured_kwargs["timeout"].read == 60.0


def test_httpx_transport_wire_protocols_gemini_anthropic_openai_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo_public(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_public)
    seen_requests: list[tuple[str, dict[str, Any]]] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append((str(request.url), body))
        url_s = str(request.url)
        if "generateContent" in url_s:
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"proto": "gemini"}'}]}}],
                    "usageMetadata": {"promptTokenCount": 33, "candidatesTokenCount": 11},
                },
            )
        if url_s.endswith("/messages"):
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": '```json\n{"proto": "anthropic"}\n```'}],
                    "usage": {"input_tokens": 44, "output_tokens": 12},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"proto": "openai_compatible"}'}}],
                "usage": {"prompt_tokens": 55, "completion_tokens": 13},
            },
        )

    transport = HttpxProviderTransport(
        client_factory=lambda **kw: httpx.Client(transport=httpx.MockTransport(mock_handler), **kw)
    )

    r_gem = transport.send(
        provider="gemini",
        wire_protocol="gemini",
        model="gemini-2.5-flash",
        api_key="gem-key",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        prompt="extract",
        image_bytes=b"\x89PNG\r\n",
    )
    assert r_gem.data == {"proto": "gemini"}
    assert (r_gem.input_tokens, r_gem.output_tokens) == (33, 11)

    r_ant = transport.send(
        provider="anthropic",
        wire_protocol="anthropic",
        model="claude-sonnet-4-20250514",
        api_key="ant-key",
        base_url="https://api.anthropic.com/v1",
        prompt="extract",
        image_bytes=b"\x89PNG\r\n",
    )
    assert r_ant.data == {"proto": "anthropic"}
    assert (r_ant.input_tokens, r_ant.output_tokens) == (44, 12)

    r_oai = transport.send(
        provider="openrouter",
        wire_protocol="openai_compatible",
        model="google/gemini-2.5-flash",
        api_key="or-key",
        base_url="https://openrouter.ai/api/v1",
        prompt="map rebar",
        payload={"mark": "B1"},
    )
    assert r_oai.data == {"proto": "openai_compatible"}
    assert (r_oai.input_tokens, r_oai.output_tokens) == (55, 13)
    assert len(seen_requests) == 3


def test_ping_slot_tenant_check_and_status() -> None:
    db = _make_db_session()
    kek = b"p" * 32
    user_a, _ = signup_user(db, "ping-a@example.com", "StrongPass#123")
    user_b, _ = signup_user(db, "ping-b@example.com", "StrongPass#123")

    slot_ok = upsert_vault_slot(
        db,
        user_a.id,
        "openai",
        "sk-good-key-1234",
        kek=kek,
        priority=1,
        model_chain=["gpt-4o-mini"],
    )
    slot_bad = upsert_vault_slot(
        db,
        user_a.id,
        "groq",
        "gsk-bad-key-1234",
        kek=kek,
        priority=2,
        model_chain=["llama-3.3-70b-versatile"],
    )
    slot_other = upsert_vault_slot(
        db,
        user_b.id,
        "openai",
        "sk-user-b-1234",
        kek=kek,
        priority=1,
        model_chain=["gpt-4o-mini"],
    )

    def handler(call: dict[str, Any]) -> ProviderResponse:
        if call["provider"] == "groq":
            raise ProviderCallError(401, "Unauthorized")
        return ProviderResponse(data={"ok": True}, input_tokens=4, output_tokens=2)

    gw = AIFailsafeGateway(
        db=db,
        user_id=user_a.id,
        kek=kek,
        transport=_RecordingTransport(handler),
        sleep_fn=lambda _s: None,
    )

    ok_res = gw.ping_slot(slot_ok["id"])
    assert ok_res["ok"] is True
    assert ok_res["provider"] == "openai"
    assert ok_res["model"] == "gpt-4o-mini"

    bad_res = gw.ping_slot(slot_bad["id"])
    assert bad_res["ok"] is False
    assert bad_res["status_code"] == 401

    with pytest.raises(VaultSecurityError):
        gw.ping_slot(slot_other["id"])


@pytest.mark.parametrize("transient_code", [501, 520])
def test_transient_5xx_status_codes_retry_and_trip_breaker(transient_code: int) -> None:
    db = _make_db_session()
    kek = b"x" * 32
    user, _ = signup_user(db, f"rf-5xx-{transient_code}@example.com", "StrongPass#123")
    slot = upsert_vault_slot(
        db,
        user.id,
        "openai",
        "sk-test-5xx-12345",
        kek=kek,
        priority=1,
        model_chain=["gpt-4o-mini"],
    )

    sleeps: list[float] = []
    clock = _FakeClock(2000.0)
    breaker = CircuitBreakerRegistry(clock=clock)
    state = {"attempts": 0, "succeed_on": 3}

    def handler(_call: dict[str, Any]) -> ProviderResponse:
        state["attempts"] += 1
        if state["attempts"] < state["succeed_on"]:
            raise ProviderCallError(transient_code, f"Upstream HTTP {transient_code}")
        return ProviderResponse(data={"ok": True, "code": transient_code}, input_tokens=5, output_tokens=5)

    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=_RecordingTransport(handler),
        breaker=breaker,
        sleep_fn=sleeps.append,
    )
    out = gw.call_text_json("p", {}, "s", {})
    assert out == {"ok": True, "code": transient_code}
    assert state["attempts"] == 3
    assert len(sleeps) == 2
    assert not breaker.is_open(user.id, slot["id"], "gpt-4o-mini")


def test_non_auth_client_4xx_advances_model_without_tripping_breaker() -> None:
    db = _make_db_session()
    kek = b"y" * 32
    user, _ = signup_user(db, "rf-410@example.com", "StrongPass#123")
    slot = upsert_vault_slot(
        db,
        user.id,
        "openai",
        "sk-test-410-12345",
        kek=kek,
        priority=1,
        model_chain=["deprecated-model", "gpt-4o-mini"],
    )

    sleeps: list[float] = []
    breaker = CircuitBreakerRegistry()

    def handler(call: dict[str, Any]) -> ProviderResponse:
        if call["model"] == "deprecated-model":
            raise ProviderCallError(410, "Model retired")
        return ProviderResponse(data={"model": call["model"]}, input_tokens=4, output_tokens=4)

    gw = AIFailsafeGateway(
        db=db,
        user_id=user.id,
        kek=kek,
        transport=_RecordingTransport(handler),
        breaker=breaker,
        sleep_fn=sleeps.append,
    )
    for _ in range(4):
        assert gw.call_text_json("p", {}, "s", {}) == {"model": "gpt-4o-mini"}
    assert sleeps == []
    assert not breaker.is_open(user.id, slot["id"], "deprecated-model")

