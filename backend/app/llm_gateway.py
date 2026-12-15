"""Multi-provider BYOK AIFailsafeGateway, circuit breaker, SSRF DNS guard, and models.yaml loader."""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import random
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx
import yaml
from sqlalchemy.orm import Session

from app.db import ApiVaultSlot
from app.extractor_vlm import AllAiSlotsFailedError
from app.user_vault import (
    UnsafeBaseUrlError,
    VaultSecurityError,
    _is_blocked_ip,
    decrypt_secret,
    get_active_decrypted_slots,
    record_token_usage,
    validate_provider_base_url,
)

_DEFAULT_MODELS_YAML: Path = Path(__file__).resolve().parents[1] / "config" / "models.yaml"
_RETRY_BASE_DELAYS: tuple[float, ...] = (1.0, 2.0, 4.0)
_AUTH_FAILOVER_CODES: frozenset[int] = frozenset({401, 403})
_TRANSIENT_EXTRA_CODES: frozenset[int] = frozenset({0, 408, 429})
_SELF_HOSTED_LOCAL_PROVIDERS: frozenset[str] = frozenset({"ollama", "openai_compatible"})
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


def _is_retryable_status(status_code: int) -> bool:
    return status_code in _TRANSIENT_EXTRA_CODES or status_code >= 500


def _is_client_model_advance(status_code: int) -> bool:
    return (
        400 <= status_code < 500
        and status_code not in _AUTH_FAILOVER_CODES
        and status_code not in _TRANSIENT_EXTRA_CODES
    )


class ProviderCallError(RuntimeError):
    """Structured upstream provider HTTP/transport failure carrying HTTP status_code."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = int(status_code)
        self.message = str(message)
        super().__init__(f"[{self.status_code}] {self.message}")


@dataclass(frozen=True)
class ProviderResponse:
    """Normalized provider response payload plus token accounting."""

    data: dict[str, Any]
    input_tokens: int = 0
    output_tokens: int = 0


@runtime_checkable
class ProviderTransportProtocol(Protocol):
    """Pluggable provider dispatch transport (live httpx or deterministic test mock)."""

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
    ) -> ProviderResponse | dict[str, Any]: ...


def load_model_chains_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load and validate provider presets and curated model chains from config/models.yaml."""
    target = Path(config_path) if config_path is not None else _DEFAULT_MODELS_YAML
    if not target.is_file():
        raise FileNotFoundError(f"Model chains config not found: {target}")

    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("providers"), dict):
        raise ValueError(f"Invalid models.yaml structure in {target}")

    normalized_providers: dict[str, dict[str, Any]] = {}
    for raw_name, raw_cfg in raw["providers"].items():
        if not isinstance(raw_cfg, dict):
            continue
        name = str(raw_name).strip().lower()
        chain_raw = raw_cfg.get("model_chain") or []
        chain = [str(m).strip() for m in chain_raw if str(m).strip()]
        normalized_providers[name] = {
            "display_name": str(raw_cfg.get("display_name") or name),
            "wire_protocol": str(raw_cfg.get("wire_protocol") or "openai_compatible").strip().lower(),
            "default_base_url": (
                str(raw_cfg["default_base_url"]).strip().rstrip("/")
                if raw_cfg.get("default_base_url")
                else None
            ),
            "self_hosted_only": bool(raw_cfg.get("self_hosted_only", False)),
            "supports_vision": bool(raw_cfg.get("supports_vision", True)),
            "model_chain": chain,
        }

    return {
        "schema_version": str(raw.get("schema_version") or "1.0"),
        "providers": normalized_providers,
    }


class CircuitBreakerRegistry:
    """Thread-safe per-(user_id, slot_id, model_name) sliding-window circuit breaker."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        window_seconds: float = 60.0,
        cooldown_seconds: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = max(1, int(failure_threshold))
        self._window_seconds = float(window_seconds)
        self._cooldown_seconds = float(cooldown_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: dict[tuple[str, str, str], list[float]] = {}
        self._open_until: dict[tuple[str, str, str], float] = {}

    def is_open(self, user_id: str, slot_id: str, model_name: str) -> bool:
        """Return True while the breaker is open for (user_id, slot_id, model_name)."""
        key = (user_id, slot_id, model_name)
        now = self._clock()
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return False
            if now < until:
                return True
            self._open_until.pop(key, None)
            self._failures.pop(key, None)
            return False

    def record_failure(self, user_id: str, slot_id: str, model_name: str) -> bool:
        """Record a transient failure; return True if this failure opened the circuit."""
        key = (user_id, slot_id, model_name)
        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            recent = [ts for ts in self._failures.get(key, []) if ts >= cutoff]
            recent.append(now)
            if len(recent) >= self._failure_threshold:
                self._failures.pop(key, None)
                self._open_until[key] = now + self._cooldown_seconds
                return True
            self._failures[key] = recent
            return False

    def record_success(self, user_id: str, slot_id: str, model_name: str) -> None:
        """Reset failure window and open state on a successful provider call."""
        key = (user_id, slot_id, model_name)
        with self._lock:
            self._failures.pop(key, None)
            self._open_until.pop(key, None)


def _resolve_deployment_mode(deployment_mode: str | None) -> str:
    raw = (
        deployment_mode
        if deployment_mode is not None
        else os.environ.get("CIVILQUANT_DEPLOYMENT_MODE", "hosted")
    )
    cleaned = str(raw or "hosted").strip().lower()
    return "self_hosted" if cleaned == "self_hosted" else "hosted"


def validate_resolved_host_ssrf(
    provider: str,
    base_url: str,
    deployment_mode: str | None = None,
) -> str:
    """Validate base_url syntax AND resolve hostname via DNS to block private/metadata IPs."""
    mode = _resolve_deployment_mode(deployment_mode)
    validated = validate_provider_base_url(provider, base_url, deployment_mode=mode)
    if not validated:
        raise UnsafeBaseUrlError("Provider base_url must not be empty.")

    parsed = urlsplit(validated)
    hostname = (parsed.hostname or "").rstrip(".")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    norm_provider = provider.strip().lower()
    allow_local = mode == "self_hosted" and norm_provider in _SELF_HOSTED_LOCAL_PROVIDERS

    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ProviderCallError(0, f"DNS resolution failed for provider host '{hostname}': {exc}") from exc

    if not addr_infos:
        raise ProviderCallError(0, f"DNS resolution returned no addresses for '{hostname}'.")

    for info in addr_infos:
        sockaddr = info[4]
        raw_ip = str(sockaddr[0])
        if "%" in raw_ip:
            if not allow_local:
                raise UnsafeBaseUrlError(f"Blocked scoped link-local IP address: {raw_ip}")
            raw_ip = raw_ip.split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise UnsafeBaseUrlError(f"Unparseable resolved IP address: {raw_ip}") from exc
        _is_blocked_ip(ip_obj, allow_local=allow_local)

    return validated


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    match = _CODE_FENCE_RE.match(text)
    if match:
        text = match.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProviderCallError(502, f"Provider returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProviderCallError(502, "Provider JSON response must be a JSON object.")
    return parsed


def _build_text_content(prompt: str, payload: dict[str, Any] | None) -> str:
    if payload is None:
        return prompt
    return f"{prompt}\n\nINPUT_JSON:\n{json.dumps(payload, separators=(',', ':'))}"


def _build_wire_request(
    *,
    wire_protocol: str,
    model: str,
    api_key: str,
    base_url: str,
    prompt: str,
    payload: dict[str, Any] | None,
    image_bytes: bytes | None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    text_body = _build_text_content(prompt, payload)
    b64_img = base64.b64encode(image_bytes).decode("ascii") if image_bytes is not None else None

    if wire_protocol == "gemini":
        url = f"{base_url}/models/{model}:generateContent"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        parts: list[dict[str, Any]] = [{"text": text_body}]
        if b64_img is not None:
            parts.append({"inlineData": {"mimeType": "image/png", "data": b64_img}})
        body: dict[str, Any] = {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        return url, headers, body

    if wire_protocol == "anthropic":
        url = f"{base_url}/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        content_blocks: list[dict[str, Any]] = []
        if b64_img is not None:
            content_blocks.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": b64_img},
                }
            )
        content_blocks.append({"type": "text", "text": text_body})
        body = {
            "model": model,
            "max_tokens": 4096,
            "messages": [{"role": "user", "content": content_blocks}],
        }
        return url, headers, body

    # Default: openai_compatible (OpenAI, OpenRouter, Groq, Kimi, Mistral, Ollama, custom)
    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if b64_img is not None:
        user_content: Any = [
            {"type": "text", "text": text_body},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
        ]
    else:
        user_content = text_body
    body = {
        "model": model,
        "messages": [{"role": "user", "content": user_content}],
        "response_format": {"type": "json_object"},
    }
    return url, headers, body


def _parse_wire_response(wire_protocol: str, body: dict[str, Any]) -> ProviderResponse:
    if wire_protocol == "gemini":
        try:
            text = body["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderCallError(502, f"Unexpected Gemini response shape: {exc}") from exc
        usage = body.get("usageMetadata") or {}
        return ProviderResponse(
            data=_extract_json_dict(str(text)),
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0),
        )

    if wire_protocol == "anthropic":
        try:
            text = body["content"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderCallError(502, f"Unexpected Anthropic response shape: {exc}") from exc
        usage = body.get("usage") or {}
        return ProviderResponse(
            data=_extract_json_dict(str(text)),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
        )

    try:
        text = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderCallError(502, f"Unexpected OpenAI-compatible response shape: {exc}") from exc
    usage = body.get("usage") or {}
    return ProviderResponse(
        data=_extract_json_dict(str(text)),
        input_tokens=int(usage.get("prompt_tokens") or 0),
        output_tokens=int(usage.get("completion_tokens") or 0),
    )


class HttpxProviderTransport:
    """Default live HTTPX provider transport with DNS SSRF check and redirects disabled."""

    def __init__(
        self,
        client_factory: Callable[..., httpx.Client] | None = None,
    ) -> None:
        self._client_factory = client_factory or httpx.Client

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
    ) -> ProviderResponse:
        del schema_name, metadata  # Unused by raw HTTP transport
        safe_base_url = validate_resolved_host_ssrf(
            provider,
            base_url,
            deployment_mode=deployment_mode,
        )
        url, headers, body = _build_wire_request(
            wire_protocol=wire_protocol,
            model=model,
            api_key=api_key,
            base_url=safe_base_url,
            prompt=prompt,
            payload=payload,
            image_bytes=image_bytes,
        )

        timeout = httpx.Timeout(60.0, connect=10.0)
        try:
            with self._client_factory(timeout=timeout, follow_redirects=False) as client:
                resp = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise ProviderCallError(408, f"Provider request timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderCallError(0, f"Provider transport error: {exc}") from exc

        if 300 <= resp.status_code < 400:
            raise ProviderCallError(
                resp.status_code,
                f"Provider returned redirect ({resp.status_code}); redirects are disabled.",
            )
        if resp.status_code >= 400:
            snippet = resp.text[:300]
            raise ProviderCallError(resp.status_code, f"Provider error HTTP {resp.status_code}: {snippet}")

        try:
            resp_json = resp.json()
        except ValueError as exc:
            raise ProviderCallError(502, f"Provider returned non-JSON HTTP 200 body: {exc}") from exc
        if not isinstance(resp_json, dict):
            raise ProviderCallError(502, "Provider HTTP 200 response must be a JSON object.")
        return _parse_wire_response(wire_protocol, resp_json)


def _normalize_transport_result(result: ProviderResponse | dict[str, Any]) -> ProviderResponse:
    if isinstance(result, ProviderResponse):
        return result
    if isinstance(result, dict):
        if (
            "data" in result
            and isinstance(result["data"], dict)
            and ("input_tokens" in result or "output_tokens" in result)
        ):
            return ProviderResponse(
                data=result["data"],
                input_tokens=int(result.get("input_tokens") or 0),
                output_tokens=int(result.get("output_tokens") or 0),
            )
        return ProviderResponse(data=result, input_tokens=0, output_tokens=0)
    raise ProviderCallError(502, f"Unsupported transport response type: {type(result).__name__}")


_DEFAULT_BREAKER = CircuitBreakerRegistry()


class AIFailsafeGateway:
    """Tenant-scoped multi-provider BYOK failsafe AI gateway implementing VLM & Text JSON protocols."""

    def __init__(
        self,
        db: Session,
        user_id: str,
        kek: bytes,
        job_id: str = "",
        stage: str = "",
        transport: ProviderTransportProtocol | None = None,
        breaker: CircuitBreakerRegistry | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        deployment_mode: str | None = None,
        config_path: Path | None = None,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.db = db
        self.user_id = user_id
        self.kek = kek
        self.job_id = job_id
        self.stage = stage
        self._transport: ProviderTransportProtocol = transport or HttpxProviderTransport()
        self.breaker = breaker if breaker is not None else _DEFAULT_BREAKER
        self._sleep_fn = sleep_fn
        self.deployment_mode = _resolve_deployment_mode(deployment_mode)
        self._config = load_model_chains_config(config_path)
        self._jitter_fn = jitter_fn

    def _resolve_provider_slot_params(
        self,
        provider: str,
        slot_base_url: str | None,
        slot_model_chain: list[str],
    ) -> tuple[str, str, list[str]]:
        norm_provider = provider.strip().lower()
        provider_cfg = self._config["providers"].get(norm_provider, {})
        wire_protocol = str(provider_cfg.get("wire_protocol") or "openai_compatible")
        candidate_url = slot_base_url or provider_cfg.get("default_base_url")
        validated_url = validate_provider_base_url(
            norm_provider,
            candidate_url,
            deployment_mode=self.deployment_mode,
        )
        if not validated_url:
            raise UnsafeBaseUrlError(f"Provider '{norm_provider}' has no configured base_url.")
        models = list(slot_model_chain) if slot_model_chain else list(provider_cfg.get("model_chain") or [])
        return wire_protocol, validated_url, models

    def _call_with_retries(
        self,
        *,
        slot_id: str,
        provider: str,
        wire_protocol: str,
        model: str,
        api_key: str,
        base_url: str,
        prompt: str,
        payload: dict[str, Any] | None,
        image_bytes: bytes | None,
        schema_name: str,
        metadata: dict[str, Any],
    ) -> ProviderResponse:
        max_attempts = 1 + len(_RETRY_BASE_DELAYS)
        for attempt in range(max_attempts):
            try:
                raw = self._transport.send(
                    provider=provider,
                    wire_protocol=wire_protocol,
                    model=model,
                    api_key=api_key,
                    base_url=base_url,
                    prompt=prompt,
                    payload=payload,
                    image_bytes=image_bytes,
                    schema_name=schema_name,
                    metadata=metadata,
                    deployment_mode=self.deployment_mode,
                )
                return _normalize_transport_result(raw)
            except UnsafeBaseUrlError:
                raise
            except (httpx.TimeoutException, httpx.HTTPError, TimeoutError, OSError) as exc:
                err = ProviderCallError(0, f"{type(exc).__name__}: {exc}")
            except ProviderCallError as exc:
                err = exc

            if err.status_code in _AUTH_FAILOVER_CODES or _is_client_model_advance(err.status_code):
                raise err
            if 300 <= err.status_code < 400:
                raise err
            if not _is_retryable_status(err.status_code):
                raise err

            if attempt < len(_RETRY_BASE_DELAYS):
                base_delay = _RETRY_BASE_DELAYS[attempt]
                jitter_factor = self._jitter_fn(0.8, 1.2)
                self._sleep_fn(max(0.0, base_delay * jitter_factor))
                continue
            raise err
        raise ProviderCallError(0, "Exhausted retry attempts.")

    def _dispatch(
        self,
        *,
        prompt: str,
        payload: dict[str, Any] | None,
        image_bytes: bytes | None,
        schema_name: str,
        metadata: dict[str, Any] | None,
    ) -> dict[str, Any]:
        slots = get_active_decrypted_slots(self.db, self.user_id, self.kek)
        if not slots:
            raise AllAiSlotsFailedError("No active BYOK AI slots configured for authenticated user.")

        meta = dict(metadata or {})
        stage_label = str(meta.get("stage") or self.stage or "UNKNOWN").strip() or "UNKNOWN"
        job_id_val = str(meta.get("job_id") or self.job_id or "").strip() or None
        failures: list[str] = []

        for slot in slots:
            slot_id = str(slot["id"])
            provider = str(slot["provider"]).strip().lower()
            provider_cfg = self._config["providers"].get(provider, {})
            if image_bytes is not None and provider_cfg.get("supports_vision") is False:
                failures.append(f"slot={slot_id} ({provider}): vision not supported")
                continue
            try:
                wire_protocol, base_url, models = self._resolve_provider_slot_params(
                    provider,
                    slot.get("base_url"),
                    list(slot.get("model_chain") or []),
                )
            except UnsafeBaseUrlError as exc:
                failures.append(f"slot={slot_id} ({provider}): unsafe base_url ({exc})")
                continue

            if not models:
                failures.append(f"slot={slot_id} ({provider}): empty model_chain")
                continue

            for model in models:
                if self.breaker.is_open(self.user_id, slot_id, model):
                    failures.append(f"slot={slot_id} model={model}: circuit open")
                    continue

                try:
                    resp = self._call_with_retries(
                        slot_id=slot_id,
                        provider=provider,
                        wire_protocol=wire_protocol,
                        model=model,
                        api_key=str(slot["api_key"]),
                        base_url=base_url,
                        prompt=prompt,
                        payload=payload,
                        image_bytes=image_bytes,
                        schema_name=schema_name,
                        metadata=meta,
                    )
                except UnsafeBaseUrlError as exc:
                    failures.append(f"slot={slot_id} ({provider}): SSRF blocked ({exc})")
                    break
                except ProviderCallError as exc:
                    if exc.status_code in _AUTH_FAILOVER_CODES or (300 <= exc.status_code < 400):
                        failures.append(
                            f"slot={slot_id} ({provider}): HTTP {exc.status_code} slot failover"
                        )
                        break
                    if _is_client_model_advance(exc.status_code):
                        failures.append(
                            f"slot={slot_id} model={model}: HTTP {exc.status_code} advance model"
                        )
                        continue
                    self.breaker.record_failure(self.user_id, slot_id, model)
                    failures.append(f"slot={slot_id} model={model}: HTTP {exc.status_code}")
                    continue

                self.breaker.record_success(self.user_id, slot_id, model)
                record_token_usage(
                    self.db,
                    self.user_id,
                    provider=provider,
                    model=model,
                    stage=stage_label,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    job_id=job_id_val,
                    slot_id=slot_id,
                )
                return resp.data

        raise AllAiSlotsFailedError(
            f"All active AI slots/models failed ({len(failures)} attempts): {'; '.join(failures[:6])}"
        )

    def call_vision_json(
        self,
        prompt: str,
        image_bytes: bytes,
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a VLM vision+prompt JSON call with BYOK slot failover and circuit breaker."""
        return self._dispatch(
            prompt=prompt,
            payload=None,
            image_bytes=image_bytes,
            schema_name=schema_name,
            metadata=metadata,
        )

    def call_text_json(
        self,
        prompt: str,
        payload: dict[str, Any],
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a text-only structured JSON call with BYOK slot failover and circuit breaker."""
        return self._dispatch(
            prompt=prompt,
            payload=payload,
            image_bytes=None,
            schema_name=schema_name,
            metadata=metadata,
        )

    def ping_slot(self, slot_id: str) -> dict[str, Any]:
        """Verify connectivity and key validity for a single tenant-owned BYOK vault slot."""
        slot = self.db.get(ApiVaultSlot, slot_id)
        if slot is None or slot.user_id != self.user_id:
            raise VaultSecurityError("Vault slot not found for the authenticated user.")

        api_key = decrypt_secret(slot.enc_dek, slot.enc_api_key, slot.nonce, self.kek)
        provider = slot.provider.strip().lower()
        try:
            chain = json.loads(slot.model_chain_json)
            if not isinstance(chain, list):
                chain = []
        except json.JSONDecodeError:
            chain = []

        wire_protocol, base_url, models = self._resolve_provider_slot_params(
            provider,
            slot.base_url,
            [str(m) for m in chain],
        )
        if not models:
            raise VaultSecurityError(f"No models configured for slot {slot_id}.")

        last_status = 0
        last_error = "No model responded."
        last_model = models[0]
        started = time.monotonic()

        for model in models:
            last_model = model
            try:
                raw = self._transport.send(
                    provider=provider,
                    wire_protocol=wire_protocol,
                    model=model,
                    api_key=api_key,
                    base_url=base_url,
                    prompt='Reply with JSON {"ok": true}.',
                    payload={"ping": True},
                    image_bytes=None,
                    schema_name="slot_ping",
                    metadata={"stage": self.stage or "PING", "slot_id": slot_id},
                    deployment_mode=self.deployment_mode,
                )
                resp = _normalize_transport_result(raw)
                record_token_usage(
                    self.db,
                    self.user_id,
                    provider=provider,
                    model=model,
                    stage=self.stage or "PING",
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    job_id=self.job_id or None,
                    slot_id=slot_id,
                )
                return {
                    "ok": True,
                    "slot_id": slot_id,
                    "provider": provider,
                    "model": model,
                    "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                    "input_tokens": resp.input_tokens,
                    "output_tokens": resp.output_tokens,
                }
            except UnsafeBaseUrlError:
                raise
            except ProviderCallError as exc:
                last_status = exc.status_code
                last_error = exc.message
                if exc.status_code in _AUTH_FAILOVER_CODES:
                    break
                if _is_client_model_advance(exc.status_code):
                    continue
                break
            except (httpx.TimeoutException, httpx.HTTPError, TimeoutError, OSError) as exc:
                last_status = 0
                last_error = str(exc)
                break

        return {
            "ok": False,
            "slot_id": slot_id,
            "provider": provider,
            "model": last_model,
            "status_code": last_status,
            "error": last_error,
        }
