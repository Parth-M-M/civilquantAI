"""Envelope-encrypted (AES-256-GCM) BYOK API vault, SSRF base_url guard, and token usage ledger."""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import socket
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import ApiVaultSlot, TokenUsageLedger, User

_AES_256_KEY_BYTES: int = 32
_GCM_NONCE_BYTES: int = 12
_EPHEMERAL_DEV_KEK: bytes = os.urandom(_AES_256_KEY_BYTES)

_HEX_64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

_ALWAYS_BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)
_HOSTED_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
)
_SELF_HOSTED_LOCAL_PROVIDERS: frozenset[str] = frozenset({"ollama", "openai_compatible"})


class VaultSecurityError(ValueError):
    """Raised when vault encryption, key resolution, tenant scoping, or slot validation fails."""


class UnsafeBaseUrlError(VaultSecurityError):
    """Raised when a provider base_url violates SSRF or transport security rules."""


def resolve_master_kek(kek_raw: str | bytes | None = None) -> bytes:
    """Resolve a 32-byte AES-256 master KEK from argument, env var, or ephemeral dev fallback."""
    if isinstance(kek_raw, bytes):
        if len(kek_raw) != _AES_256_KEY_BYTES:
            raise VaultSecurityError("Master KEK bytes must be exactly 32 bytes.")
        return kek_raw

    candidate = ""
    if isinstance(kek_raw, str) and kek_raw.strip():
        candidate = kek_raw.strip()
    else:
        candidate = os.environ.get("CIVILQUANT_MASTER_KEK", "").strip()

    if not candidate:
        env_name = os.environ.get("CIVILQUANT_ENV", "").strip().lower()
        if env_name in {"prod", "production"}:
            raise VaultSecurityError("CIVILQUANT_MASTER_KEK must be configured in production.")
        return _EPHEMERAL_DEV_KEK

    if _HEX_64_RE.fullmatch(candidate):
        return bytes.fromhex(candidate)

    decoded_b64 = _try_decode_32_byte_b64(candidate)
    if decoded_b64 is not None:
        return decoded_b64

    raw_utf8 = candidate.encode("utf-8")
    if len(raw_utf8) == _AES_256_KEY_BYTES:
        return raw_utf8

    return hashlib.sha256(raw_utf8).digest()


def _try_decode_32_byte_b64(value: str) -> bytes | None:
    if len(value) not in {43, 44}:
        return None
    normalized = value.replace("-", "+").replace("_", "/")
    padded = normalized + ("=" * ((4 - len(normalized) % 4) % 4))
    try:
        decoded = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(decoded) == _AES_256_KEY_BYTES:
        return decoded
    return None


def _require_valid_kek(kek: bytes) -> bytes:
    if not isinstance(kek, bytes) or len(kek) != _AES_256_KEY_BYTES:
        raise VaultSecurityError("KEK must be a 32-byte key.")
    return kek


def encrypt_secret(plaintext: str, kek: bytes) -> tuple[str, str, str]:
    """Encrypt plaintext with a fresh 256-bit DEK and wrap the DEK with KEK via AES-256-GCM."""
    key = _require_valid_kek(kek)
    if not isinstance(plaintext, str) or not plaintext:
        raise VaultSecurityError("Secret plaintext must be a non-empty string.")

    dek = os.urandom(_AES_256_KEY_BYTES)
    secret_nonce = os.urandom(_GCM_NONCE_BYTES)
    enc_secret = AESGCM(dek).encrypt(secret_nonce, plaintext.encode("utf-8"), None)

    wrap_nonce = os.urandom(_GCM_NONCE_BYTES)
    wrapped_dek = AESGCM(key).encrypt(wrap_nonce, dek, None)

    enc_dek_b64 = base64.b64encode(wrap_nonce + wrapped_dek).decode("ascii")
    enc_secret_b64 = base64.b64encode(enc_secret).decode("ascii")
    nonce_b64 = base64.b64encode(secret_nonce).decode("ascii")
    return enc_dek_b64, enc_secret_b64, nonce_b64


def decrypt_secret(enc_dek_b64: str, enc_secret_b64: str, nonce_b64: str, kek: bytes) -> str:
    """Unwrap DEK with KEK and decrypt ciphertext via AES-256-GCM."""
    key = _require_valid_kek(kek)
    try:
        raw_enc_dek = base64.b64decode(enc_dek_b64, validate=True)
        raw_enc_secret = base64.b64decode(enc_secret_b64, validate=True)
        secret_nonce = base64.b64decode(nonce_b64, validate=True)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise VaultSecurityError("Malformed base64 vault payload.") from exc

    if len(raw_enc_dek) <= _GCM_NONCE_BYTES or len(secret_nonce) != _GCM_NONCE_BYTES:
        raise VaultSecurityError("Invalid wrapped DEK or nonce length.")

    wrap_nonce = raw_enc_dek[:_GCM_NONCE_BYTES]
    wrapped_dek = raw_enc_dek[_GCM_NONCE_BYTES:]

    try:
        dek = AESGCM(key).decrypt(wrap_nonce, wrapped_dek, None)
    except InvalidTag as exc:
        raise VaultSecurityError("Failed to unwrap DEK: invalid KEK or tampered ciphertext.") from exc

    if len(dek) != _AES_256_KEY_BYTES:
        raise VaultSecurityError("Unwrapped DEK has invalid key length.")

    try:
        plaintext_bytes = AESGCM(dek).decrypt(secret_nonce, raw_enc_secret, None)
        return plaintext_bytes.decode("utf-8")
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise VaultSecurityError("Failed to decrypt secret: tampered ciphertext or nonce.") from exc


def mask_secret(secret: str) -> str:
    """Return a non-reversible masked preview of a secret key."""
    if not isinstance(secret, str) or len(secret) < 10:
        return "••••"
    return f"{secret[:4]}••••{secret[-4:]}"


def _is_blocked_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_local: bool,
) -> None:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        _is_blocked_ip(ip_obj.ipv4_mapped, allow_local=allow_local)
        return

    if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
        raise UnsafeBaseUrlError(f"Blocked link-local or unspecified address: {ip_obj}")

    if str(ip_obj).lower() in {"169.254.169.254", "169.254.170.2", "fd00:ec2::254"}:
        raise UnsafeBaseUrlError(f"Blocked cloud metadata address: {ip_obj}")

    if not allow_local:
        if ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_reserved or not ip_obj.is_global:
            raise UnsafeBaseUrlError(f"Blocked private or loopback address in hosted mode: {ip_obj}")


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    ip_v4 = ipaddress.IPv4Address(packed)
    if str(ip_v4) != host:
        raise UnsafeBaseUrlError(f"Non-canonical IPv4 address is not permitted: {host}")
    return ip_v4


def validate_provider_base_url(
    provider: str,
    base_url: str | None,
    deployment_mode: str | None = None,
) -> str | None:
    """Validate provider base_url against SSRF rules for hosted vs self_hosted deployments."""
    norm_provider = _normalize_provider(provider)
    if base_url is None:
        return None
    raw = str(base_url).strip()
    if not raw:
        return None

    parsed = urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise UnsafeBaseUrlError(f"Unsupported base_url scheme: {scheme or '<empty>'}")
    if parsed.username or parsed.password:
        raise UnsafeBaseUrlError("Credentials embedded in base_url are not permitted.")
    if not parsed.netloc or not parsed.hostname:
        raise UnsafeBaseUrlError("base_url must include a valid hostname.")

    mode = (
        deployment_mode
        if deployment_mode is not None
        else os.environ.get("CIVILQUANT_DEPLOYMENT_MODE", "hosted")
    )
    is_self_hosted = mode.strip().lower() == "self_hosted"
    allow_local_http = is_self_hosted and norm_provider in _SELF_HOSTED_LOCAL_PROVIDERS

    if not allow_local_http and scheme != "https":
        raise UnsafeBaseUrlError(
            f"Provider '{norm_provider}' base_url must use https in this deployment mode."
        )

    host = parsed.hostname.rstrip(".").lower()
    if host in _ALWAYS_BLOCKED_HOSTS:
        raise UnsafeBaseUrlError(f"Blocked cloud metadata host: {host}")

    ip_obj = _parse_ip_literal(host)
    if ip_obj is not None:
        _is_blocked_ip(ip_obj, allow_local=allow_local_http)
    else:
        if ":" in host:
            raise UnsafeBaseUrlError(f"Malformed IPv6 host literal: {host}")
        if not allow_local_http:
            if (
                host == "localhost"
                or host.endswith(_HOSTED_BLOCKED_HOST_SUFFIXES)
                or "." not in host
            ):
                raise UnsafeBaseUrlError(f"Blocked local/internal hostname in hosted mode: {host}")

    return raw.rstrip("/")


def _normalize_provider(provider: str) -> str:
    norm = (provider or "").strip().lower()
    if not _PROVIDER_RE.fullmatch(norm):
        raise VaultSecurityError("Invalid AI provider identifier.")
    return norm


def _normalize_model_chain(model_chain: list[str] | None) -> list[str]:
    if model_chain is None:
        return []
    if not isinstance(model_chain, list):
        raise VaultSecurityError("model_chain must be a list of model names.")
    cleaned: list[str] = []
    for item in model_chain:
        name = str(item).strip()
        if not name:
            raise VaultSecurityError("model_chain entries must be non-empty strings.")
        cleaned.append(name)
    return cleaned


def _slot_to_masked_dict(slot: ApiVaultSlot, masked_key: str) -> dict[str, Any]:
    try:
        chain = json.loads(slot.model_chain_json)
        if not isinstance(chain, list):
            chain = []
    except json.JSONDecodeError:
        chain = []
    return {
        "id": slot.id,
        "user_id": slot.user_id,
        "priority": slot.priority,
        "provider": slot.provider,
        "model_chain": chain,
        "base_url": slot.base_url,
        "is_active": slot.is_active,
        "has_api_key": True,
        "masked_key": masked_key,
    }


def upsert_vault_slot(
    db: Session,
    user_id: str,
    provider: str,
    api_key: str | None = None,
    kek: bytes | None = None,
    *,
    slot_id: str | None = None,
    priority: int = 1,
    model_chain: list[str] | None = None,
    base_url: str | None = None,
    is_active: bool = True,
    deployment_mode: str | None = None,
) -> dict[str, Any]:
    """Create or update a tenant-scoped BYOK vault slot and return a masked summary."""
    if db.get(User, user_id) is None:
        raise VaultSecurityError("User account not found.")

    norm_provider = _normalize_provider(provider)
    if int(priority) < 1:
        raise VaultSecurityError("Slot priority must be >= 1.")
    cleaned_chain = _normalize_model_chain(model_chain)
    validated_url = validate_provider_base_url(
        norm_provider,
        base_url,
        deployment_mode=deployment_mode,
    )
    effective_kek = kek if kek is not None else resolve_master_kek()

    slot: ApiVaultSlot | None = None
    if slot_id is not None:
        existing = db.get(ApiVaultSlot, slot_id)
        if existing is None:
            raise VaultSecurityError("Vault slot not found.")
        if existing.user_id != user_id:
            raise VaultSecurityError("Vault slot does not belong to the authenticated user.")
        slot = existing

    masked_preview: str
    if slot is None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise VaultSecurityError("API key must be a non-empty string.")
        raw_secret = api_key.strip()
        enc_dek, enc_api_key, nonce = encrypt_secret(raw_secret, effective_kek)
        masked_preview = mask_secret(raw_secret)
        slot = ApiVaultSlot(
            id=uuid4().hex,
            user_id=user_id,
            priority=int(priority),
            provider=norm_provider,
            model_chain_json=json.dumps(cleaned_chain),
            base_url=validated_url,
            enc_dek=enc_dek,
            enc_api_key=enc_api_key,
            nonce=nonce,
            is_active=bool(is_active),
        )
        db.add(slot)
    else:
        if api_key is not None and api_key.strip():
            raw_secret = api_key.strip()
            enc_dek, enc_api_key, nonce = encrypt_secret(raw_secret, effective_kek)
            slot.enc_dek = enc_dek
            slot.enc_api_key = enc_api_key
            slot.nonce = nonce
            masked_preview = mask_secret(raw_secret)
        else:
            decrypted = decrypt_secret(slot.enc_dek, slot.enc_api_key, slot.nonce, effective_kek)
            masked_preview = mask_secret(decrypted)
        slot.priority = int(priority)
        slot.provider = norm_provider
        slot.model_chain_json = json.dumps(cleaned_chain)
        slot.base_url = validated_url
        slot.is_active = bool(is_active)

    db.commit()
    db.refresh(slot)
    return _slot_to_masked_dict(slot, masked_preview)


def list_vault_slots(
    db: Session,
    user_id: str,
    kek: bytes | None = None,
) -> list[dict[str, Any]]:
    """List a user's BYOK vault slots ordered by priority with masked key previews only."""
    slots = list(
        db.scalars(
            select(ApiVaultSlot)
            .where(ApiVaultSlot.user_id == user_id)
            .order_by(ApiVaultSlot.priority.asc(), ApiVaultSlot.id.asc())
        ).all()
    )
    effective_kek: bytes | None = kek
    if effective_kek is None and slots:
        try:
            effective_kek = resolve_master_kek()
        except VaultSecurityError:
            effective_kek = None

    results: list[dict[str, Any]] = []
    for slot in slots:
        masked_preview = "••••"
        if effective_kek is not None:
            try:
                plaintext = decrypt_secret(slot.enc_dek, slot.enc_api_key, slot.nonce, effective_kek)
                masked_preview = mask_secret(plaintext)
            except VaultSecurityError:
                masked_preview = "••••"
        results.append(_slot_to_masked_dict(slot, masked_preview))
    return results


def get_active_decrypted_slots(
    db: Session,
    user_id: str,
    kek: bytes,
) -> list[dict[str, Any]]:
    """Return active BYOK slots for user_id with decrypted API keys ordered by priority."""
    key = _require_valid_kek(kek)
    slots = list(
        db.scalars(
            select(ApiVaultSlot)
            .where(ApiVaultSlot.user_id == user_id, ApiVaultSlot.is_active.is_(True))
            .order_by(ApiVaultSlot.priority.asc(), ApiVaultSlot.id.asc())
        ).all()
    )
    decrypted_slots: list[dict[str, Any]] = []
    for slot in slots:
        api_key = decrypt_secret(slot.enc_dek, slot.enc_api_key, slot.nonce, key)
        try:
            chain = json.loads(slot.model_chain_json)
            if not isinstance(chain, list):
                chain = []
        except json.JSONDecodeError:
            chain = []
        decrypted_slots.append(
            {
                "id": slot.id,
                "user_id": slot.user_id,
                "priority": slot.priority,
                "provider": slot.provider,
                "model_chain": chain,
                "base_url": slot.base_url,
                "api_key": api_key,
                "is_active": slot.is_active,
            }
        )
    return decrypted_slots


def delete_vault_slot(db: Session, user_id: str, slot_id: str) -> bool:
    """Delete a vault slot only if it belongs to user_id; return True if deleted."""
    slot = db.scalar(
        select(ApiVaultSlot).where(
            ApiVaultSlot.id == slot_id,
            ApiVaultSlot.user_id == user_id,
        )
    )
    if slot is None:
        return False
    db.delete(slot)
    db.commit()
    return True


def record_token_usage(
    db: Session,
    user_id: str,
    *,
    provider: str,
    model: str,
    stage: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    job_id: str | None = None,
    slot_id: str | None = None,
) -> TokenUsageLedger:
    """Persist a per-user token usage ledger entry."""
    if input_tokens < 0 or output_tokens < 0:
        raise VaultSecurityError("Token counts must be non-negative.")
    entry = TokenUsageLedger(
        id=uuid4().hex,
        user_id=user_id,
        job_id=job_id,
        stage=stage,
        slot_id=slot_id,
        provider=provider,
        model=model,
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def get_user_token_usage_summary(db: Session, user_id: str) -> dict[str, Any]:
    """Aggregate per-user token usage across providers, stages, models, and jobs."""
    entries = list(
        db.scalars(
            select(TokenUsageLedger)
            .where(TokenUsageLedger.user_id == user_id)
            .order_by(TokenUsageLedger.recorded_at.asc())
        ).all()
    )

    total_input = 0
    total_output = 0
    by_provider: dict[str, dict[str, int]] = {}
    by_stage: dict[str, dict[str, int]] = {}
    by_model: dict[str, dict[str, int]] = {}
    by_job: dict[str, dict[str, int]] = {}

    def _accumulate(bucket: dict[str, dict[str, int]], key: str, inp: int, out: int) -> None:
        stats = bucket.setdefault(
            key,
            {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "calls": 0},
        )
        stats["input_tokens"] += inp
        stats["output_tokens"] += out
        stats["total_tokens"] += inp + out
        stats["calls"] += 1

    for row in entries:
        inp = int(row.input_tokens)
        out = int(row.output_tokens)
        total_input += inp
        total_output += out
        _accumulate(by_provider, row.provider, inp, out)
        _accumulate(by_stage, row.stage, inp, out)
        _accumulate(by_model, row.model, inp, out)
        _accumulate(by_job, row.job_id or "unassigned", inp, out)

    return {
        "user_id": user_id,
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_tokens": total_input + total_output,
        "call_count": len(entries),
        "by_provider": by_provider,
        "by_stage": by_stage,
        "by_model": by_model,
        "by_job": by_job,
    }
