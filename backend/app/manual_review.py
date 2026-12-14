"""Stage 3 Manual Verification, Audit Trail, CSV Round-Trip, and SHA-256 Sign-Off Gate.

Preserves native drawing units across all human review edits, records an
immutable audit trail (``ManualEditAuditEntry``), enforces cryptographic
Spec §6.2 ``snapshot_sha256`` sign-off verification, and bridges sign-off state
with ``app.calc_verifier.SignOffState`` without modifying ``calc_verifier.py``.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.calc_verifier import SignOffState
from app.models import CSV_COLUMNS, ElementType, InternalRowState, SheetRole, StatusFlag
from app.validator import FATAL_GEOMETRY_ISSUE_CODES, validate_row_engineering_rules

PROTECTED_FIELDS: frozenset[str] = frozenset({"row_id", "source_file", "page_number"})

_DIM_FIELDS: tuple[str, ...] = ("width", "depth_or_thick", "span_or_length", "breadth")

_EDITABLE_FIELDS: frozenset[str] = (
    frozenset(CSV_COLUMNS) - PROTECTED_FIELDS
) | frozenset({"verifier_status"})

_BLOCKING_REVIEW_FLAGS: frozenset[StatusFlag] = frozenset(
    {
        StatusFlag.REVIEW_UNIT,
        StatusFlag.REVIEW_DIMENSION,
        StatusFlag.REVIEW_GRADE,
        StatusFlag.UNSUPPORTED_FILE,
        StatusFlag.NEEDS_HUMAN_REVIEW,
    }
)

_CLEARABLE_ON_FIX_FLAGS: frozenset[StatusFlag] = frozenset(
    {
        StatusFlag.REVIEW_UNIT,
        StatusFlag.REVIEW_DIMENSION,
        StatusFlag.REVIEW_GRADE,
    }
)


def _review_status_upper(row: InternalRowState) -> str:
    return row.manual_review_status.strip().upper()


class SignOffGateError(ValueError):
    """Raised when Stage 3 sign-off prerequisites or approval checks fail."""


class ManualEditAuditEntry(BaseModel):
    """Immutable audit record for a single Stage 3 field or row operation."""

    audit_id: str = Field(default_factory=lambda: uuid4().hex)
    job_id: str = ""
    row_id: str
    field_name: str
    old_val: str
    new_val: str
    edited_by: str
    edited_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ManualSignOffRecord(BaseModel):
    """Cryptographic Stage 3 sign-off record bound to Spec §6.2 snapshot_sha256."""

    signoff_id: str = Field(default_factory=lambda: uuid4().hex)
    job_id: str = ""
    signed_by: str
    snapshot_sha256: str
    acknowledged_warnings: list[str] = Field(default_factory=list)
    is_valid: bool = True
    invalidated_reason: str | None = None
    signed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def _require_non_empty(value: str, label: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned:
        raise ValueError(f"{label} must be a non-empty string.")
    return cleaned


def _clone_rows(rows: list[InternalRowState]) -> list[InternalRowState]:
    return [row.model_copy(deep=True) for row in rows]


def _find_row_index(rows: list[InternalRowState], row_id: str) -> int:
    for idx, row in enumerate(rows):
        if row.row_id == row_id:
            return idx
    raise ValueError(f"Row with row_id={row_id!r} not found.")


def _new_audit_entry(
    *,
    job_id: str,
    row_id: str,
    field_name: str,
    old_val: str,
    new_val: str,
    edited_by: str,
) -> ManualEditAuditEntry:
    return ManualEditAuditEntry(
        audit_id=uuid4().hex,
        job_id=job_id,
        row_id=row_id,
        field_name=field_name,
        old_val=old_val,
        new_val=new_val,
        edited_by=edited_by,
        edited_at=datetime.now(timezone.utc),
    )


def _coerce_row_field_value(field_name: str, raw_value: Any) -> Any:
    if field_name == "sheet_role":
        return raw_value if isinstance(raw_value, SheetRole) else SheetRole(str(raw_value).strip())
    if field_name == "element_type":
        return raw_value if isinstance(raw_value, ElementType) else ElementType(str(raw_value).strip())
    if field_name == "status_flag":
        return raw_value if isinstance(raw_value, StatusFlag) else StatusFlag(str(raw_value).strip())
    return "" if raw_value is None else str(raw_value)


def _field_str(row: InternalRowState, field_name: str) -> str:
    val = getattr(row, field_name)
    if hasattr(val, "value"):
        return str(val.value)
    return str(val)


def _clear_stale_acknowledgements(row: InternalRowState) -> None:
    row.raw_metadata.pop("acknowledged_flag", None)
    row.raw_metadata.pop("acknowledged_review_flag", None)


def _revalidate_edited_row(
    row: InternalRowState,
    edited_fields: set[str],
    explicit_status_flag: bool,
    explicit_review_status: bool,
) -> None:
    """Validate dimension strings, required geometry, and concrete grade after a manual edit."""
    old_flag = row.status_flag
    computed_flag, _ = validate_row_engineering_rules(row)

    if computed_flag != StatusFlag.OK:
        row.status_flag = computed_flag
        row.manual_review_status = "NEEDS_HUMAN_REVIEW"
        _clear_stale_acknowledgements(row)
        return

    if (
        not explicit_status_flag
        and row.status_flag in _CLEARABLE_ON_FIX_FLAGS
        and (edited_fields & (set(_DIM_FIELDS) | {"source_unit", "concrete_grade"}))
    ):
        row.status_flag = StatusFlag.OK
        if (
            not explicit_review_status
            and _review_status_upper(row) == "NEEDS_HUMAN_REVIEW"
        ):
            row.manual_review_status = "READY_FOR_REVIEW"

    if row.status_flag != old_flag:
        _clear_stale_acknowledgements(row)


def _normalize_warnings(warnings: list[str] | None) -> list[str]:
    if not warnings:
        return []
    cleaned = [str(w).strip() for w in warnings if str(w).strip()]
    return sorted(dict.fromkeys(cleaned))


def _is_row_flag_acknowledged(
    row: InternalRowState,
    ack_set: set[str],
    flag: StatusFlag | None = None,
) -> bool:
    target_flag = flag if flag is not None else row.status_flag
    if target_flag == StatusFlag.OK:
        return True
    if row.raw_metadata.get("acknowledged_flag") == target_flag.value:
        return True
    if target_flag.value in ack_set or f"{row.row_id}:{target_flag.value}" in ack_set:
        return True
    return False


def compute_snapshot_sha256(
    rows: list[InternalRowState],
    acknowledged_warnings: list[str] | None = None,
) -> str:
    """Compute canonical Spec §6.2 SHA-256 over active rows sorted by row_id and sorted warnings."""
    active_rows = [r for r in rows if _review_status_upper(r) != "EXCLUDED"]
    sorted_verified_rows = [
        row.to_csv_dict() for row in sorted(active_rows, key=lambda r: r.row_id)
    ]
    sorted_warnings = sorted(str(w) for w in (acknowledged_warnings or []))
    payload = {
        "rows": sorted_verified_rows,
        "acknowledged_warnings": sorted_warnings,
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def edit_row_fields(
    rows: list[InternalRowState],
    row_id: str,
    updates: dict[str, str],
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Update editable fields on a single row, preserve native units, and log audit entries."""
    actor = _require_non_empty(edited_by, "edited_by")
    if not isinstance(updates, dict) or not updates:
        raise ValueError("updates must be a non-empty dictionary.")

    for field_name in updates:
        if field_name in PROTECTED_FIELDS:
            raise ValueError(f"Field '{field_name}' is protected and cannot be edited.")
        if field_name not in _EDITABLE_FIELDS:
            raise ValueError(f"Field '{field_name}' is not an editable row field.")

    out_rows = _clone_rows(rows)
    idx = _find_row_index(out_rows, row_id)
    target = out_rows[idx]

    entries: list[ManualEditAuditEntry] = []

    for field_name, raw_val in updates.items():
        old_str = _field_str(target, field_name)
        coerced = _coerce_row_field_value(field_name, raw_val)
        setattr(target, field_name, coerced)
        new_str = _field_str(target, field_name)
        if old_str != new_str:
            entries.append(
                _new_audit_entry(
                    job_id=job_id,
                    row_id=target.row_id,
                    field_name=field_name,
                    old_val=old_str,
                    new_val=new_str,
                    edited_by=actor,
                )
            )

    _revalidate_edited_row(
        target,
        edited_fields=set(updates.keys()),
        explicit_status_flag="status_flag" in updates,
        explicit_review_status="manual_review_status" in updates,
    )
    return out_rows, entries


def _find_ai_patch(
    row: InternalRowState,
    field_name: str,
    *,
    prefer_applied: bool | None = None,
) -> dict[str, Any]:
    patches = row.raw_metadata.get("ai_patches")
    if not isinstance(patches, list):
        raise ValueError(f"No AI patches recorded on row {row.row_id!r}.")

    matching = [
        p for p in patches if isinstance(p, dict) and p.get("field_name") == field_name
    ]
    if not matching:
        raise ValueError(
            f"No AI patch found for field {field_name!r} on row {row.row_id!r}."
        )

    if prefer_applied is not None:
        preferred = [p for p in matching if bool(p.get("applied")) is prefer_applied]
        if preferred:
            return preferred[-1]
    return matching[-1]


def accept_ai_patch(
    rows: list[InternalRowState],
    row_id: str,
    field_name: str,
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Accept a Stage 2B AI field patch stored in ``raw_metadata['ai_patches']``."""
    actor = _require_non_empty(edited_by, "edited_by")
    if field_name in PROTECTED_FIELDS or field_name not in _EDITABLE_FIELDS:
        raise ValueError(f"Field '{field_name}' cannot be patched.")

    out_rows = _clone_rows(rows)
    target = out_rows[_find_row_index(out_rows, row_id)]
    patch = _find_ai_patch(target, field_name, prefer_applied=False)

    current_val = _field_str(target, field_name)
    new_val = str(patch.get("new_value", ""))
    was_applied = bool(patch.get("applied"))

    coerced = _coerce_row_field_value(field_name, new_val)
    setattr(target, field_name, coerced)
    patch["applied"] = True
    patch["review_decision"] = "ACCEPTED"
    patch["reviewed_by"] = actor

    audit_old = str(patch.get("old_value", current_val)) if was_applied else current_val
    _revalidate_edited_row(
        target,
        edited_fields={field_name},
        explicit_status_flag=False,
        explicit_review_status=False,
    )

    entry = _new_audit_entry(
        job_id=job_id,
        row_id=target.row_id,
        field_name=field_name,
        old_val=audit_old,
        new_val=_field_str(target, field_name),
        edited_by=actor,
    )
    return out_rows, [entry]


def revert_ai_patch(
    rows: list[InternalRowState],
    row_id: str,
    field_name: str,
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Revert a Stage 2B AI field patch back to its ``old_value``."""
    actor = _require_non_empty(edited_by, "edited_by")
    if field_name in PROTECTED_FIELDS or field_name not in _EDITABLE_FIELDS:
        raise ValueError(f"Field '{field_name}' cannot be reverted.")

    out_rows = _clone_rows(rows)
    target = out_rows[_find_row_index(out_rows, row_id)]
    patch = _find_ai_patch(target, field_name, prefer_applied=True)

    current_val = _field_str(target, field_name)
    reverted_val = str(patch.get("old_value", ""))
    coerced = _coerce_row_field_value(field_name, reverted_val)
    setattr(target, field_name, coerced)

    patch["applied"] = False
    patch["review_decision"] = "REVERTED"
    patch["reviewed_by"] = actor

    if target.verifier_status == "PATCHED":
        all_patches = target.raw_metadata.get("ai_patches") or []
        if not any(isinstance(p, dict) and p.get("applied") for p in all_patches):
            target.verifier_status = "VERIFIED"

    _revalidate_edited_row(
        target,
        edited_fields={field_name},
        explicit_status_flag=False,
        explicit_review_status=False,
    )

    entry = _new_audit_entry(
        job_id=job_id,
        row_id=target.row_id,
        field_name=field_name,
        old_val=current_val,
        new_val=_field_str(target, field_name),
        edited_by=actor,
    )
    return out_rows, [entry]


def add_missing_row(
    rows: list[InternalRowState],
    new_row: InternalRowState,
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Append a manually added missing row without mutating caller inputs."""
    actor = _require_non_empty(edited_by, "edited_by")
    row_id = _require_non_empty(new_row.row_id, "new_row.row_id")

    out_rows = _clone_rows(rows)
    if any(r.row_id == row_id for r in out_rows):
        raise ValueError(f"Duplicate row_id {row_id!r} cannot be added.")

    added = new_row.model_copy(deep=True)
    _revalidate_edited_row(
        added,
        edited_fields=set(_DIM_FIELDS) | {"concrete_grade"},
        explicit_status_flag=added.status_flag != StatusFlag.OK,
        explicit_review_status=added.manual_review_status != "PENDING",
    )
    out_rows.append(added)

    entry = _new_audit_entry(
        job_id=job_id,
        row_id=added.row_id,
        field_name="__row_added__",
        old_val="",
        new_val=json.dumps(added.to_csv_dict(), sort_keys=True),
        edited_by=actor,
    )
    return out_rows, [entry]


def split_bay_row(
    rows: list[InternalRowState],
    row_id: str,
    split_specs: list[dict[str, str]],
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Split a multi-bay/typical row into 2+ child rows and exclude the parent row."""
    actor = _require_non_empty(edited_by, "edited_by")
    if not isinstance(split_specs, list) or len(split_specs) < 2:
        raise ValueError("split_specs must contain at least 2 bay specifications.")

    out_rows = _clone_rows(rows)
    parent_idx = _find_row_index(out_rows, row_id)
    parent = out_rows[parent_idx]
    existing_ids = {r.row_id for r in out_rows}

    entries: list[ManualEditAuditEntry] = []
    old_parent_status = parent.manual_review_status
    parent.manual_review_status = "EXCLUDED"
    parent.raw_metadata["exclude_reason"] = "SPLIT_INTO_BAYS"

    children: list[InternalRowState] = []
    child_ids: list[str] = []

    for part_num, spec in enumerate(split_specs, start=1):
        if not isinstance(spec, dict):
            raise ValueError("Each split specification must be a dictionary.")

        requested_id = str(spec.get("row_id") or "").strip()
        if requested_id:
            if requested_id in existing_ids:
                raise ValueError(f"Duplicate child row_id {requested_id!r} in split_bay_row.")
            child_id = requested_id
        else:
            candidate = f"{parent.row_id}_part{part_num}"
            suffix = part_num
            while candidate in existing_ids:
                suffix += 1
                candidate = f"{parent.row_id}_part{suffix}"
            child_id = candidate

        existing_ids.add(child_id)
        child_ids.append(child_id)

        child = parent.model_copy(deep=True)
        child.row_id = child_id
        child.raw_metadata = copy.deepcopy(parent.raw_metadata)
        child.raw_metadata.pop("exclude_reason", None)
        child.raw_metadata["split_from_row_id"] = parent.row_id

        applied_fields: set[str] = set()
        for field_name, raw_val in spec.items():
            if field_name == "row_id":
                continue
            if field_name in PROTECTED_FIELDS:
                raise ValueError(f"Field '{field_name}' is protected and cannot be updated in split.")
            if field_name not in _EDITABLE_FIELDS:
                raise ValueError(f"Field '{field_name}' is not an editable row field.")
            setattr(child, field_name, _coerce_row_field_value(field_name, raw_val))
            applied_fields.add(field_name)

        if "manual_review_status" not in spec:
            child.manual_review_status = (
                "READY_FOR_REVIEW" if child.status_flag == StatusFlag.OK else "NEEDS_HUMAN_REVIEW"
            )

        _revalidate_edited_row(
            child,
            edited_fields=applied_fields,
            explicit_status_flag="status_flag" in spec,
            explicit_review_status="manual_review_status" in spec,
        )
        children.append(child)

    parent.raw_metadata["split_child_row_ids"] = child_ids
    entries.append(
        _new_audit_entry(
            job_id=job_id,
            row_id=parent.row_id,
            field_name="manual_review_status",
            old_val=old_parent_status,
            new_val="EXCLUDED",
            edited_by=actor,
        )
    )
    for child in children:
        entries.append(
            _new_audit_entry(
                job_id=job_id,
                row_id=child.row_id,
                field_name="__row_split_created__",
                old_val=parent.row_id,
                new_val=json.dumps(child.to_csv_dict(), sort_keys=True),
                edited_by=actor,
            )
        )

    out_rows[parent_idx + 1 : parent_idx + 1] = children
    return out_rows, entries


def exclude_row(
    rows: list[InternalRowState],
    row_id: str,
    reason: str,
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Mark a row as ``EXCLUDED`` with an audit reason without deleting it."""
    actor = _require_non_empty(edited_by, "edited_by")
    clean_reason = _require_non_empty(reason, "reason")

    out_rows = _clone_rows(rows)
    target = out_rows[_find_row_index(out_rows, row_id)]
    old_status = target.manual_review_status
    target.manual_review_status = "EXCLUDED"
    target.raw_metadata["exclude_reason"] = clean_reason
    target.raw_metadata["excluded_by"] = actor

    entry = _new_audit_entry(
        job_id=job_id,
        row_id=target.row_id,
        field_name="manual_review_status",
        old_val=old_status,
        new_val="EXCLUDED",
        edited_by=actor,
    )
    return out_rows, [entry]


def approve_row(
    rows: list[InternalRowState],
    row_id: str,
    edited_by: str,
    acknowledge_review_flag: bool = False,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry]]:
    """Approve a single active row to ``VERIFIED`` status."""
    actor = _require_non_empty(edited_by, "edited_by")
    out_rows = _clone_rows(rows)
    target = out_rows[_find_row_index(out_rows, row_id)]

    if _review_status_upper(target) == "EXCLUDED":
        raise SignOffGateError(f"Excluded row {row_id!r} cannot be approved.")

    if target.status_flag != StatusFlag.OK:
        if not acknowledge_review_flag:
            raise SignOffGateError(
                f"Row {row_id!r} has status_flag={target.status_flag.value} and requires "
                "resolution or acknowledge_review_flag=True before approval."
            )
        target.raw_metadata["acknowledged_flag"] = target.status_flag.value
        target.raw_metadata["acknowledged_by"] = actor

    old_status = target.manual_review_status
    target.manual_review_status = "VERIFIED"

    entry = _new_audit_entry(
        job_id=job_id,
        row_id=target.row_id,
        field_name="manual_review_status",
        old_val=old_status,
        new_val="VERIFIED",
        edited_by=actor,
    )
    return out_rows, [entry]


def bulk_approve_rows(
    rows: list[InternalRowState],
    edited_by: str,
    job_id: str = "",
) -> tuple[list[InternalRowState], list[ManualEditAuditEntry], list[str]]:
    """Approve all active ``StatusFlag.OK`` rows while skipping flagged rows."""
    actor = _require_non_empty(edited_by, "edited_by")
    out_rows = _clone_rows(rows)
    entries: list[ManualEditAuditEntry] = []
    skipped_row_ids: list[str] = []

    for row in out_rows:
        if _review_status_upper(row) == "EXCLUDED":
            continue
        if row.status_flag != StatusFlag.OK:
            skipped_row_ids.append(row.row_id)
            continue
        if _review_status_upper(row) != "VERIFIED":
            old_status = row.manual_review_status
            row.manual_review_status = "VERIFIED"
            entries.append(
                _new_audit_entry(
                    job_id=job_id,
                    row_id=row.row_id,
                    field_name="manual_review_status",
                    old_val=old_status,
                    new_val="VERIFIED",
                    edited_by=actor,
                )
            )

    return out_rows, entries, skipped_row_ids


def sign_off_review(
    rows: list[InternalRowState],
    signed_by: str,
    job_id: str = "",
    acknowledged_warnings: list[str] | None = None,
    required_warnings: list[str] | None = None,
) -> ManualSignOffRecord:
    """Validate Stage 3 sign-off gate and mint a canonical Spec §6.2 SHA-256 record."""
    signer = signed_by.strip() if isinstance(signed_by, str) else ""
    if not signer:
        raise SignOffGateError("signed_by must be a non-empty user identifier.")

    active_rows = [r for r in rows if _review_status_upper(r) != "EXCLUDED"]
    if not active_rows:
        raise SignOffGateError("Cannot sign off review with zero active rows.")

    fatal_geometry_errors: list[str] = []
    computed_flags: dict[str, StatusFlag] = {}
    for row in active_rows:
        computed_flag, issues = validate_row_engineering_rules(row)
        computed_flags[row.row_id] = computed_flag
        fatal_codes = [iss.code for iss in issues if iss.code in FATAL_GEOMETRY_ISSUE_CODES]
        if fatal_codes:
            fatal_geometry_errors.append(f"{row.row_id} ({', '.join(fatal_codes)})")

    if fatal_geometry_errors:
        raise SignOffGateError(
            f"Invalid or missing required geometry/unit values prevent sign-off: {fatal_geometry_errors}"
        )

    unverified_ids = [r.row_id for r in active_rows if _review_status_upper(r) != "VERIFIED"]
    if unverified_ids:
        raise SignOffGateError(
            f"All active rows must be VERIFIED before sign-off; unverified: {unverified_ids}"
        )

    normalized_ack = _normalize_warnings(acknowledged_warnings)
    ack_set = set(normalized_ack)

    unack_flagged: list[str] = []
    for r in active_rows:
        computed_flag = computed_flags[r.row_id]
        flags_to_check: list[StatusFlag] = []
        if r.status_flag in _BLOCKING_REVIEW_FLAGS:
            flags_to_check.append(r.status_flag)
        if computed_flag in _BLOCKING_REVIEW_FLAGS and computed_flag not in flags_to_check:
            flags_to_check.append(computed_flag)
        for flag in flags_to_check:
            if not _is_row_flag_acknowledged(r, ack_set, flag=flag):
                unack_flagged.append(f"{r.row_id} ({flag.value})")

    if unack_flagged:
        raise SignOffGateError(
            f"Unacknowledged blocking review flags prevent sign-off: {unack_flagged}"
        )

    missing_warnings = [
        w for w in _normalize_warnings(required_warnings) if w not in ack_set
    ]
    if missing_warnings:
        raise SignOffGateError(
            f"Required engineering warnings were not acknowledged: {missing_warnings}"
        )

    snapshot_sha = compute_snapshot_sha256(rows, normalized_ack)
    return ManualSignOffRecord(
        signoff_id=uuid4().hex,
        job_id=job_id,
        signed_by=signer,
        snapshot_sha256=snapshot_sha,
        acknowledged_warnings=normalized_ack,
        is_valid=True,
        invalidated_reason=None,
        signed_at=datetime.now(timezone.utc),
    )


def verify_signoff_gate(
    rows: list[InternalRowState],
    signoff: ManualSignOffRecord | None,
) -> tuple[bool, str | None]:
    """Verify that ``signoff`` is valid and matches the current active rows' SHA-256."""
    if signoff is None:
        return False, "MISSING_SIGNOFF"
    if not signoff.is_valid:
        return False, signoff.invalidated_reason or "SIGNOFF_INVALIDATED"
    if not signoff.signed_by.strip():
        return False, "MISSING_SIGNED_BY"

    active_rows = [r for r in rows if _review_status_upper(r) != "EXCLUDED"]
    if not active_rows:
        return False, "NO_ACTIVE_ROWS"
    if any(_review_status_upper(r) != "VERIFIED" for r in active_rows):
        return False, "UNVERIFIED_ACTIVE_ROWS"

    current_sha = compute_snapshot_sha256(rows, signoff.acknowledged_warnings)
    if current_sha != signoff.snapshot_sha256:
        return False, "SNAPSHOT_HASH_MISMATCH"

    return True, None


def invalidate_sign_off(
    signoff: ManualSignOffRecord,
    reason: str,
) -> ManualSignOffRecord:
    """Return an invalidated copy of ``signoff`` without mutating the caller's record."""
    clean_reason = reason.strip() if isinstance(reason, str) else ""
    updated = signoff.model_copy(deep=True)
    updated.is_valid = False
    updated.invalidated_reason = clean_reason or "SIGNOFF_INVALIDATED"
    return updated


def to_calc_signoff_state(signoff: ManualSignOffRecord) -> SignOffState:
    """Convert Stage 3 ``ManualSignOffRecord`` into ``calc_verifier.SignOffState``."""
    return SignOffState(
        is_valid=bool(signoff.is_valid),
        invalidated_reason=signoff.invalidated_reason,
        signed_by=signoff.signed_by,
        snapshot_sha256=signoff.snapshot_sha256,
        acknowledged_warnings=list(signoff.acknowledged_warnings),
    )


def sync_signoff_from_calc_verifier(
    signoff: ManualSignOffRecord,
    calc_signoff: SignOffState,
) -> ManualSignOffRecord:
    """Synchronize Stage 4C ``SignOffState`` invalidation back to ``ManualSignOffRecord``."""
    updated = signoff.model_copy(deep=True)
    if not calc_signoff.is_valid:
        updated.is_valid = False
        updated.invalidated_reason = (
            calc_signoff.invalidated_reason
            or updated.invalidated_reason
            or "CALC_VERIFIER_INVALIDATED"
        )
    return updated


def export_review_csv(rows: list[InternalRowState], output_path: Path | str) -> Path:
    """Write rows into the exact 20-column Spec §5.3.2 CSV preserving native units."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(CSV_COLUMNS),
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row.to_csv_dict())
    return out


def import_review_csv(
    csv_path: Path | str,
    preserve_rows: list[InternalRowState] | None = None,
) -> list[InternalRowState]:
    """Read a 20-column CSV back into ``InternalRowState``, restoring metadata via ``preserve_rows``."""
    path = Path(csv_path)
    preserve_map = {r.row_id: r for r in (preserve_rows or [])}

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != CSV_COLUMNS:
            raise ValueError(
                f"CSV header {reader.fieldnames!r} does not match expected 20-column CSV_COLUMNS."
            )

        imported: list[InternalRowState] = []
        seen_row_ids: set[str] = set()
        reval_fields = set(_DIM_FIELDS) | {"source_unit", "concrete_grade", "element_type"}
        for raw in reader:
            row_id = str(raw["row_id"])
            if row_id in seen_row_ids:
                raise SignOffGateError(
                    f"Duplicate row_id {row_id!r} in review CSV {path}."
                )
            seen_row_ids.add(row_id)

            prev = preserve_map.get(row_id)
            restored_bbox = (
                prev.bbox_px.model_copy(deep=True)
                if prev is not None and prev.bbox_px is not None
                else None
            )
            restored_meta = copy.deepcopy(prev.raw_metadata) if prev is not None else {}
            restored_conf = prev.confidence if prev is not None else 1.0
            restored_verifier = prev.verifier_status if prev is not None else "PENDING"

            row = InternalRowState(
                row_id=row_id,
                source_file=str(raw["source_file"]),
                page_number=int(raw["page_number"]),
                sheet_role=SheetRole(str(raw["sheet_role"]).strip()),
                element_type=ElementType(str(raw["element_type"]).strip()),
                mark=str(raw["mark"]),
                zone_or_level=str(raw["zone_or_level"]),
                width=str(raw["width"]),
                depth_or_thick=str(raw["depth_or_thick"]),
                span_or_length=str(raw["span_or_length"]),
                breadth=str(raw["breadth"]),
                plan_count=str(raw["plan_count"]),
                concrete_grade=str(raw["concrete_grade"]),
                steel_grade=str(raw["steel_grade"]),
                main_rebar_spec=str(raw["main_rebar_spec"]),
                dist_or_sec_rebar_spec=str(raw["dist_or_sec_rebar_spec"]),
                stirrup_or_tie_spec=str(raw["stirrup_or_tie_spec"]),
                source_unit=str(raw["source_unit"]),
                status_flag=StatusFlag(str(raw["status_flag"]).strip()),
                manual_review_status=str(raw["manual_review_status"]),
                verifier_status=restored_verifier,
                bbox_px=restored_bbox,
                confidence=restored_conf,
                raw_metadata=restored_meta,
            )

            if prev is not None:
                prev_csv = prev.to_csv_dict()
                curr_csv = row.to_csv_dict()
                if any(prev_csv[f] != curr_csv[f] for f in reval_fields):
                    _clear_stale_acknowledgements(row)

            if _review_status_upper(row) != "EXCLUDED":
                computed_flag, issues = validate_row_engineering_rules(row)
                has_fatal = any(iss.code in FATAL_GEOMETRY_ISSUE_CODES for iss in issues)
                if computed_flag != StatusFlag.OK and (
                    row.status_flag != computed_flag or has_fatal
                ):
                    row.status_flag = computed_flag
                    row.manual_review_status = "NEEDS_HUMAN_REVIEW"
                    _clear_stale_acknowledgements(row)

            imported.append(row)

    return imported
