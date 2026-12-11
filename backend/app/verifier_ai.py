"""Stage 2B Verifier AI zoomed crop audit and VerificationReport generator."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from pydantic import BaseModel, Field

from app.extractor_vlm import AllAiSlotsFailedError, VlmGatewayProtocol
from app.models import InternalRowState, NormalizedPage, StatusFlag
from app.validator import ValidationIssue, ValidationResult

_PROMPTS_DIR: Path = Path(__file__).resolve().parents[1] / "prompts"

PROTECTED_FIELDS: frozenset[str] = frozenset({"row_id", "source_file", "page_number"})

PATCHABLE_FIELDS: frozenset[str] = frozenset(
    {
        "mark",
        "zone_or_level",
        "width",
        "depth_or_thick",
        "span_or_length",
        "breadth",
        "plan_count",
        "concrete_grade",
        "steel_grade",
        "main_rebar_spec",
        "dist_or_sec_rebar_spec",
        "stirrup_or_tie_spec",
        "source_unit",
    }
)


class FieldPatch(BaseModel):
    """Single reversible Stage 2B field correction proposed or applied by Verifier AI."""

    row_id: str
    field_name: str
    old_value: str
    new_value: str
    reason: str
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    applied: bool = False


class VerificationReport(BaseModel):
    """Aggregate Stage 2B Verifier AI audit summary across a validated packet."""

    verifier_status: str
    audited_row_ids: list[str] = Field(default_factory=list)
    field_patches: list[FieldPatch] = Field(default_factory=list)
    is_code_warnings: list[str] = Field(default_factory=list)
    cross_file_mismatches: list[str] = Field(default_factory=list)
    audit_sample_size: int = 0
    diagnostics: list[str] = Field(default_factory=list)


def load_stage2_prompt(name: str = "stage2_verifier_audit") -> str:
    """Load a Stage 2 prompt template from backend/prompts/ with path-traversal protection."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Prompt name must be a non-empty string.")
    cleaned = name.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        raise ValueError(f"Unsafe prompt template name: {name!r}")

    filename = cleaned if cleaned.endswith(".txt") else f"{cleaned}.txt"
    prompts_root = _PROMPTS_DIR.resolve()
    candidate = (prompts_root / filename).resolve()
    if not candidate.is_relative_to(prompts_root):
        raise ValueError(f"Prompt path escapes prompts directory: {name!r}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Stage 2 prompt template not found: {candidate}")
    return candidate.read_text(encoding="utf-8")


def _load_page_bgr_or_none(page: NormalizedPage | None) -> np.ndarray | None:
    if page is None or not page.image_path:
        return None
    img_path = Path(page.image_path)
    if not img_path.is_file():
        return None
    img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None
    return img


def _encode_png_bytes(image_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise RuntimeError("Failed to encode zoomed crop as PNG.")
    return buf.tobytes()


def crop_row_region_png(
    row: InternalRowState,
    page: NormalizedPage | None,
    pad_px: int = 48,
    target_min_edge: int = 512,
) -> bytes:
    """Crop a padded PNG region around ``row.bbox_px`` and upscale to ``target_min_edge``.

    Falls back safely to the full page crop (or a blank PNG canvas if the page/image
    is unavailable) when ``bbox_px`` or ``page`` is missing or completely out-of-bounds.
    """
    min_edge_target = max(1, int(target_min_edge))
    image_bgr = _load_page_bgr_or_none(page)
    if image_bgr is None:
        fallback = np.full((min_edge_target, min_edge_target, 3), 255, dtype=np.uint8)
        return _encode_png_bytes(fallback)

    h, w = image_bgr.shape[:2]
    safe_pad = max(0, int(pad_px))
    crop = image_bgr

    if row.bbox_px is not None:
        bbox = row.bbox_px
        if bbox.x1 > 0 and bbox.x0 < w and bbox.y1 > 0 and bbox.y0 < h:
            x0 = max(0, int(math.floor(bbox.x0 - safe_pad)))
            y0 = max(0, int(math.floor(bbox.y0 - safe_pad)))
            x1 = min(w, int(math.ceil(bbox.x1 + safe_pad)))
            y1 = min(h, int(math.ceil(bbox.y1 + safe_pad)))
            if x1 > x0 and y1 > y0:
                crop = image_bgr[y0:y1, x0:x1]

    ch, cw = crop.shape[:2]
    current_min = min(ch, cw)
    if target_min_edge > 0 and current_min > 0 and current_min < min_edge_target:
        scale = min_edge_target / float(current_min)
        new_w = max(min_edge_target, int(math.ceil(cw * scale)))
        new_h = max(min_edge_target, int(math.ceil(ch * scale)))
        crop = cv2.resize(crop, (new_w, new_h), interpolation=cv2.INTER_CUBIC)

    return _encode_png_bytes(crop)


def _append_unique(items: list[str], value: str) -> None:
    text = value.strip()
    if text and text not in items:
        items.append(text)


def _safe_confidence(raw_val: Any, default: float = 0.0) -> float:
    try:
        val = float(raw_val)
        if math.isfinite(val):
            return max(0.0, min(1.0, val))
    except (TypeError, ValueError):
        pass
    return default


def _is_flagged_row(row: InternalRowState, flagged_id_set: set[str]) -> bool:
    return (
        row.row_id in flagged_id_set
        or row.status_flag != StatusFlag.OK
        or bool(row.raw_metadata.get("cross_file_dim_conflict"))
        or bool(row.raw_metadata.get("dual_unit_conflict"))
    )


def _select_audit_indices(
    rows: list[InternalRowState],
    validation: ValidationResult,
    sample_rate: float,
) -> tuple[set[int], set[int]]:
    flagged_id_set = set(validation.flagged_row_ids)
    flagged_indices: set[int] = set()
    ok_entries: list[tuple[int, str]] = []

    for idx, row in enumerate(rows):
        if _is_flagged_row(row, flagged_id_set):
            flagged_indices.add(idx)
        else:
            ok_entries.append((idx, row.row_id))

    sampled_ok_indices: set[int] = set()
    if ok_entries and sample_rate > 0.0:
        clamped_rate = min(1.0, float(sample_rate))
        target_n = min(len(ok_entries), max(1, math.ceil(len(ok_entries) * clamped_rate)))
        ranked = sorted(
            ok_entries,
            key=lambda item: (
                hashlib.sha256(item[1].encode("utf-8")).hexdigest(),
                item[0],
            ),
        )
        sampled_ok_indices = {idx for idx, _ in ranked[:target_n]}

    return flagged_indices, sampled_ok_indices


def _build_audit_prompt(
    base_prompt: str,
    row: InternalRowState,
    row_issues: list[ValidationIssue],
) -> str:
    context = {
        "row": row.to_csv_dict(),
        "review_reasons": list(row.raw_metadata.get("review_reasons") or []),
        "validation_issues": [iss.model_dump() for iss in row_issues],
    }
    return f"{base_prompt.rstrip()}\n\nExtracted Row Context:\n{json.dumps(context, ensure_ascii=False)}"


def _evaluate_and_apply_patches(
    row: InternalRowState,
    raw_patches: Any,
    apply_high_confidence_patches: bool,
    min_patch_confidence: float,
    diagnostics: list[str],
) -> list[FieldPatch]:
    if not isinstance(raw_patches, list):
        if raw_patches is not None:
            diagnostics.append(
                f"Malformed field_patches payload for row {row.row_id}; expected list."
            )
        return []

    evaluated: list[FieldPatch] = []
    patch_history = list(row.raw_metadata.get("ai_patches") or [])

    for item in raw_patches:
        if not isinstance(item, dict):
            diagnostics.append(f"Skipped non-dict patch item on row {row.row_id}.")
            continue

        field_name = str(item.get("field_name") or "").strip()
        if not field_name:
            diagnostics.append(f"Skipped patch with blank field_name on row {row.row_id}.")
            continue

        confidence = _safe_confidence(item.get("confidence"), default=0.0)
        reason = str(item.get("reason") or "").strip() or "Stage 2B Verifier AI visual check."

        raw_new = item.get("new_value")
        new_value = "" if raw_new is None else str(raw_new).strip()

        if field_name in PATCHABLE_FIELDS:
            old_value = str(getattr(row, field_name))
        elif field_name in InternalRowState.model_fields:
            old_value = str(getattr(row, field_name))
        else:
            old_value = str(item.get("old_value") or "").strip()

        can_apply = (
            apply_high_confidence_patches
            and field_name not in PROTECTED_FIELDS
            and field_name in PATCHABLE_FIELDS
            and raw_new is not None
            and not isinstance(raw_new, (dict, list))
            and confidence >= min_patch_confidence
            and new_value != old_value
        )

        if can_apply:
            setattr(row, field_name, new_value)

        patch = FieldPatch(
            row_id=row.row_id,
            field_name=field_name,
            old_value=old_value,
            new_value=new_value,
            reason=reason,
            confidence=confidence,
            applied=can_apply,
        )
        evaluated.append(patch)
        patch_history.append(patch.model_dump())

    if patch_history:
        row.raw_metadata["ai_patches"] = patch_history

    return evaluated


def verify_rows_stage2b(
    rows: list[InternalRowState],
    validation: ValidationResult,
    pages_by_key: dict[tuple[str, int], NormalizedPage],
    vlm_gateway: VlmGatewayProtocol | None = None,
    sample_rate: float = 0.15,
    apply_high_confidence_patches: bool = True,
    min_patch_confidence: float = 0.75,
) -> tuple[list[InternalRowState], VerificationReport]:
    """Run Stage 2B Verifier AI zoomed crop audit over flagged rows and an OK sample.

    Never mutates caller input ``rows``; stores reversible patch diffs in
    ``row.raw_metadata["ai_patches"]`` and degrades cleanly to ``OFFLINE_SKIPPED``
    if ``vlm_gateway`` is ``None`` or raises ``AllAiSlotsFailedError``.
    """
    out_rows = [r.model_copy(deep=True) for r in rows]

    is_code_warnings: list[str] = []
    for warning in validation.is_code_warnings:
        _append_unique(is_code_warnings, warning)

    cross_file_mismatches: list[str] = []
    for row in out_rows:
        if row.raw_metadata.get("cross_file_dim_conflict"):
            _append_unique(
                cross_file_mismatches,
                f"Cross-file dimension mismatch on {row.row_id} "
                f"({row.element_type.value} {row.mark}).",
            )

    if vlm_gateway is None:
        for row in out_rows:
            row.verifier_status = "OFFLINE_SKIPPED"
        return out_rows, VerificationReport(
            verifier_status="OFFLINE_SKIPPED",
            audited_row_ids=[],
            field_patches=[],
            is_code_warnings=is_code_warnings,
            cross_file_mismatches=cross_file_mismatches,
            audit_sample_size=0,
            diagnostics=["VLM gateway not provided; Stage 2B audit skipped (OFFLINE_SKIPPED)."],
        )

    base_prompt = load_stage2_prompt("stage2_verifier_audit")
    issues_by_row: dict[str, list[ValidationIssue]] = {}
    for issue in validation.issues:
        issues_by_row.setdefault(issue.row_id, []).append(issue)

    flagged_indices, sampled_ok_indices = _select_audit_indices(
        out_rows, validation, sample_rate
    )
    audit_indices = flagged_indices | sampled_ok_indices

    audited_row_ids: list[str] = []
    all_patches: list[FieldPatch] = []
    diagnostics: list[str] = []
    audited_ok_sample_count = 0
    ai_failed = False

    for idx, row in enumerate(out_rows):
        if idx not in audit_indices:
            continue

        if ai_failed:
            row.verifier_status = "OFFLINE_SKIPPED"
            continue

        page = pages_by_key.get((row.source_file, row.page_number))
        crop_bytes = crop_row_region_png(row, page)
        row_issues = issues_by_row.get(row.row_id, [])
        prompt = _build_audit_prompt(base_prompt, row, row_issues)
        metadata: dict[str, Any] = {
            "stage": "2B",
            "row_id": row.row_id,
            "source_file": row.source_file,
            "page_number": row.page_number,
            "element_type": row.element_type.value,
            "mark": row.mark,
            "status_flag": row.status_flag.value,
            "row": row.to_csv_dict(),
            "review_reasons": list(row.raw_metadata.get("review_reasons") or []),
            "validation_issues": [iss.model_dump() for iss in row_issues],
        }

        try:
            payload = vlm_gateway.call_vision_json(
                prompt=prompt,
                image_bytes=crop_bytes,
                schema_name="stage2_verifier_audit",
                metadata=metadata,
            )
        except AllAiSlotsFailedError as exc:
            ai_failed = True
            row.verifier_status = "OFFLINE_SKIPPED"
            diagnostics.append(
                f"AllAiSlotsFailedError on row {row.row_id}: {exc}; "
                "remaining rows degraded to OFFLINE_SKIPPED."
            )
            continue

        if not isinstance(payload, dict):
            diagnostics.append(
                f"Non-dict VLM payload for row {row.row_id}; marking VERIFIED without patches."
            )
            audited_row_ids.append(row.row_id)
            if idx in sampled_ok_indices:
                audited_ok_sample_count += 1
            row.verifier_status = "VERIFIED"
            continue

        row_patches = _evaluate_and_apply_patches(
            row=row,
            raw_patches=payload.get("field_patches", []),
            apply_high_confidence_patches=apply_high_confidence_patches,
            min_patch_confidence=min_patch_confidence,
            diagnostics=diagnostics,
        )
        all_patches.extend(row_patches)

        raw_warnings = payload.get("is_code_warnings")
        if isinstance(raw_warnings, list):
            for warn in raw_warnings:
                if isinstance(warn, str):
                    _append_unique(is_code_warnings, warn)

        raw_mismatches = payload.get("cross_file_mismatches")
        if isinstance(raw_mismatches, list):
            for mismatch in raw_mismatches:
                if isinstance(mismatch, str):
                    _append_unique(cross_file_mismatches, mismatch)

        audited_row_ids.append(row.row_id)
        if idx in sampled_ok_indices:
            audited_ok_sample_count += 1

        row.verifier_status = "PATCHED" if any(p.applied for p in row_patches) else "VERIFIED"

    report_status = "OFFLINE_SKIPPED" if ai_failed else "COMPLETED"
    report = VerificationReport(
        verifier_status=report_status,
        audited_row_ids=audited_row_ids,
        field_patches=all_patches,
        is_code_warnings=is_code_warnings,
        cross_file_mismatches=cross_file_mismatches,
        audit_sample_size=audited_ok_sample_count,
        diagnostics=diagnostics,
    )
    return out_rows, report
