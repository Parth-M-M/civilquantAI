"""Stage 2A Engineering Threshold Validator for CivilQuant.

Validates normalized ``InternalRowState`` rows against IS-456 engineering sanity
bounds, minimum RCC concrete grade rules, unit/dual-unit consistency, and
strict ``StatusFlag`` precedence without mutating caller inputs.

This module intentionally stays isolated from ``calc_verifier.py``.
"""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel, Field

from app.models import ElementType, InternalRowState, StatusFlag
from app.units import (
    ParsedDimension,
    detect_unit_tag,
    parse_dimension_preserving_unit,
    parse_dual_unit_cell,
)

IS456_M15_WARNING: str = "IS 456: Minimum RCC grade is M20; M15 is PCC-only"

ELEMENT_DIMENSION_BOUNDS_MM: dict[ElementType, dict[str, tuple[float, float]]] = {
    ElementType.SLAB: {
        "depth_or_thick": (75.0, 600.0),
        "span_or_length": (300.0, 20000.0),
        "breadth": (300.0, 20000.0),
    },
    ElementType.BEAM: {
        "width": (150.0, 1200.0),
        "depth_or_thick": (150.0, 2500.0),
        "span_or_length": (300.0, 30000.0),
    },
    ElementType.COLUMN: {
        "width": (150.0, 3000.0),
        "depth_or_thick": (150.0, 3000.0),
        "span_or_length": (500.0, 12000.0),
    },
    ElementType.FOOTING: {
        "width": (450.0, 15000.0),
        "span_or_length": (450.0, 15000.0),
        "breadth": (450.0, 15000.0),
        "depth_or_thick": (150.0, 3000.0),
    },
    ElementType.STAIRCASE: {
        "width": (600.0, 5000.0),
        "depth_or_thick": (100.0, 450.0),
        "span_or_length": (500.0, 12000.0),
    },
    ElementType.SHEAR_WALL: {
        "width": (150.0, 1500.0),
        "depth_or_thick": (150.0, 1500.0),
        "span_or_length": (500.0, 20000.0),
        "breadth": (500.0, 20000.0),
    },
}

_REQUIRED_DIM_GROUPS: dict[ElementType, tuple[tuple[str, ...], ...]] = {
    ElementType.SLAB: (("depth_or_thick",),),
    ElementType.BEAM: (("width",), ("depth_or_thick",)),
    ElementType.COLUMN: (("width",), ("depth_or_thick",)),
    ElementType.FOOTING: (("depth_or_thick",), ("width", "span_or_length", "breadth")),
    ElementType.STAIRCASE: (("width",), ("depth_or_thick",)),
    ElementType.SHEAR_WALL: (("width", "depth_or_thick"),),
}

_STATUS_PRECEDENCE: tuple[StatusFlag, ...] = (
    StatusFlag.REVIEW_GRADE,
    StatusFlag.REVIEW_UNIT,
    StatusFlag.REVIEW_DIMENSION,
    StatusFlag.UNSUPPORTED_FILE,
    StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
    StatusFlag.PLAN_TAG_ONLY,
    StatusFlag.SCHEDULE_ONLY,
    StatusFlag.TYPICAL_TAG_MULTIPLIER,
    StatusFlag.NEEDS_HUMAN_REVIEW,
    StatusFlag.OK,
)

_PRESERVED_FLAG_CODES: dict[StatusFlag, tuple[str, str]] = {
    StatusFlag.UNSUPPORTED_FILE: (
        "UNSUPPORTED_FILE",
        "Source file could not be parsed automatically and requires manual review.",
    ),
    StatusFlag.EXTRACTED_OFFLINE_FALLBACK: (
        "EXTRACTED_OFFLINE_FALLBACK",
        "Row was extracted via offline fallback and requires human verification.",
    ),
    StatusFlag.PLAN_TAG_ONLY: (
        "PLAN_TAG_ONLY",
        "Plan tag could not be linked to a schedule entry.",
    ),
    StatusFlag.SCHEDULE_ONLY: (
        "SCHEDULE_ONLY",
        "Schedule row could not be linked to a plan tag.",
    ),
    StatusFlag.TYPICAL_TAG_MULTIPLIER: (
        "TYPICAL_TAG_MULTIPLIER",
        "Typical/multiplier tag count requires human confirmation.",
    ),
    StatusFlag.NEEDS_HUMAN_REVIEW: (
        "NEEDS_HUMAN_REVIEW",
        "Row was flagged for human review in an earlier stage.",
    ),
}

_PREFLAGGED_FALLBACK_CODES: dict[StatusFlag, tuple[str, str, str]] = {
    StatusFlag.REVIEW_GRADE: (
        "REVIEW_GRADE",
        "concrete_grade",
        "Row was pre-flagged for concrete grade review in an earlier stage.",
    ),
    StatusFlag.REVIEW_UNIT: (
        "REVIEW_UNIT",
        "source_unit",
        "Row was pre-flagged for unit review in an earlier stage.",
    ),
    StatusFlag.REVIEW_DIMENSION: (
        "REVIEW_DIMENSION",
        "dimension",
        "Row was pre-flagged for dimension review in an earlier stage.",
    ),
}

_DIM_FIELDS: tuple[str, ...] = ("width", "depth_or_thick", "span_or_length", "breadth")

_KNOWN_SOURCE_UNITS: frozenset[str] = frozenset(
    {
        "mm",
        "millimeter",
        "millimeters",
        "millimetre",
        "millimetres",
        "cm",
        "centimeter",
        "centimeters",
        "centimetre",
        "centimetres",
        "m",
        "meter",
        "meters",
        "metre",
        "metres",
        "ft_in",
        "ft-in",
        "ft/in",
        "imperial",
        "ft",
        "feet",
        "foot",
        "in",
        "inch",
        "inches",
    }
)

_CONCRETE_GRADE_RE = re.compile(r"\bM\s*[- ]?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
_PAREN_DUAL_RE = re.compile(r"^\s*(.+?)\s*\(([^()]*\d[^()]*)\)\s*$")
_EXPLICIT_UNIT_NUM_RE = re.compile(
    r"""^\s*[+-]?\d+(?:\.\d+)?\s*(?:mm|cm|m|ft|feet|foot|in|inch|inches|['"])\s*$""",
    re.IGNORECASE,
)
_COMPOUND_FT_IN_RE = re.compile(
    r"""^\s*[+-]?\d+(?:\.\d+)?\s*(?:'|ft|feet|foot)\s*(?:[-\s]*\d+(?:\.\d+)?(?:\s*[-\s]\s*\d+\s*/\s*\d+|\s*/\s*\d+)?\s*(?:"|in|inch|inches)?)?\s*$""",
    re.IGNORECASE,
)
_BARE_NUM_RE = re.compile(r"^\s*[+-]?\d+(?:\.\d+)?\s*$")
_STAIR_BREADTH_NOTE_RE = re.compile(
    r"\b(?:rise|riser|tread|steps?|landings?)\b",
    re.IGNORECASE,
)

FATAL_GEOMETRY_ISSUE_CODES: frozenset[str] = frozenset(
    {
        "UNIT_UNPARSEABLE",
        "DUAL_UNIT_CONFLICT",
        "DIMENSION_NON_POSITIVE",
        "MISSING_REQUIRED_DIMENSION",
    }
)


class ValidationIssue(BaseModel):
    """Single engineering, unit, or completeness issue detected on a Stage 2A row."""

    row_id: str
    code: str
    severity: str
    field_name: str
    message: str


class ValidationResult(BaseModel):
    """Aggregate Stage 2A validation output across a packet's normalized rows."""

    rows: list[InternalRowState]
    issues: list[ValidationIssue] = Field(default_factory=list)
    flagged_row_ids: list[str] = Field(default_factory=list)
    is_code_warnings: list[str] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)


def _is_known_source_unit(unit: str) -> bool:
    if not isinstance(unit, str) or not unit.strip():
        return False
    return unit.strip().lower().replace(" ", "_") in _KNOWN_SOURCE_UNITS


def _normalize_unicode_dashes(raw: str) -> str:
    return (
        raw.replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", '"')
        .replace("\u201d", '"')
        .replace("\u201c", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .strip()
    )


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _check_concrete_grade(
    row: InternalRowState,
    row_issues: list[ValidationIssue],
    candidate_flags: set[StatusFlag],
    is_code_warnings: list[str],
) -> None:
    grade_raw = row.concrete_grade.strip()
    if not grade_raw:
        return
    match = _CONCRETE_GRADE_RE.search(grade_raw)
    if not match:
        return
    grade_num = float(match.group(1))
    if grade_num < 20.0:
        candidate_flags.add(StatusFlag.REVIEW_GRADE)
        msg = (
            IS456_M15_WARNING
            if grade_num == 15.0
            else f"IS 456: Minimum RCC grade is M20; M{grade_num:g} is PCC-only"
        )
        _append_unique(is_code_warnings, msg)
        row_issues.append(
            ValidationIssue(
                row_id=row.row_id,
                code="IS456_MIN_RCC_GRADE",
                severity="ERROR",
                field_name="concrete_grade",
                message=msg,
            )
        )


def _check_parsed_bounds(
    row: InternalRowState,
    field_name: str,
    parsed: ParsedDimension,
    bounds: tuple[float, float] | None,
    row_issues: list[ValidationIssue],
    candidate_flags: set[StatusFlag],
) -> None:
    if bounds is None:
        return
    min_mm, max_mm = bounds
    if parsed.value_mm < min_mm or parsed.value_mm > max_mm:
        candidate_flags.add(StatusFlag.REVIEW_DIMENSION)
        row_issues.append(
            ValidationIssue(
                row_id=row.row_id,
                code="DIMENSION_OUT_OF_BOUNDS",
                severity="ERROR",
                field_name=field_name,
                message=(
                    f"{row.element_type.value}.{field_name} = {parsed.value_mm:g} mm "
                    f"({parsed.raw!r}) is outside IS-456 bounds [{min_mm:g}, {max_mm:g}] mm."
                ),
            )
        )


def _split_packed_dims(normalized: str) -> list[str]:
    """Split a dimension expression on x / × / * outside parentheses."""
    parts: list[str] = []
    depth = 0
    last = 0
    n = len(normalized)
    for i, ch in enumerate(normalized):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in {"x", "X", "\u00d7", "*"}:
            if ch in {"x", "X"}:
                prev_alpha = i > 0 and normalized[i - 1].isascii() and normalized[i - 1].isalpha()
                next_alpha_or_end = i + 1 >= n or (
                    normalized[i + 1].isascii() and normalized[i + 1].isalpha()
                )
                if prev_alpha and next_alpha_or_end:
                    continue
            parts.append(normalized[last:i].strip())
            last = i + 1
    parts.append(normalized[last:].strip())
    return parts


def _parse_dim_cell_for_validation(
    row: InternalRowState,
    field_name: str,
    raw_val: str,
    default_unit: str | None,
) -> tuple[list[tuple[str, ParsedDimension]], set[str], tuple[StatusFlag, str, str] | None]:
    """Parse one dimension cell (supporting dual-unit, sloped '/', and packed 'x' forms)."""
    if not raw_val.strip():
        return [], set(), None

    if row.element_type == ElementType.STAIRCASE and field_name == "breadth":
        if _STAIR_BREADTH_NOTE_RE.search(raw_val):
            return [], set(), None

    normalized = _normalize_unicode_dashes(raw_val)

    if _PAREN_DUAL_RE.match(normalized):
        parsed_list = parse_dual_unit_cell(raw_val)
        if not parsed_list or any(d.needs_review or not d.is_valid for d in parsed_list):
            return (
                [],
                set(),
                (
                    StatusFlag.REVIEW_UNIT,
                    "DUAL_UNIT_CONFLICT",
                    f"Dual-unit conflict or unparseable cell in {field_name}: {raw_val!r}.",
                ),
            )
        if field_name == "width" and len(parsed_list) in (2, 3):
            target_fields = ("width", "depth_or_thick", "span_or_length")[: len(parsed_list)]
            return list(zip(target_fields, parsed_list)), set(target_fields), None
        return [(field_name, d) for d in parsed_list], {field_name}, None

    if (
        row.element_type == ElementType.FOOTING
        and field_name == "depth_or_thick"
        and "/" in normalized
        and "'" not in normalized
        and '"' not in normalized
    ):
        parts = [p.strip() for p in normalized.split("/")]
        if len(parts) != 2 or not all(parts):
            return (
                [],
                set(),
                (
                    StatusFlag.REVIEW_UNIT,
                    "UNIT_UNPARSEABLE",
                    f"Cannot resolve unit for {field_name}={raw_val!r} (source_unit={row.source_unit!r}).",
                ),
            )
        parsed_parts: list[ParsedDimension] = []
        for part in parts:
            parsed = parse_dimension_preserving_unit(part, default_unit=default_unit)
            if parsed.is_valid:
                parsed_parts.append(parsed)
            elif _is_non_positive_with_valid_unit(part, default_unit):
                return (
                    [],
                    set(),
                    (
                        StatusFlag.REVIEW_DIMENSION,
                        "DIMENSION_NON_POSITIVE",
                        f"{row.element_type.value}.{field_name} must be > 0, got {raw_val!r}.",
                    ),
                )
            else:
                return (
                    [],
                    set(),
                    (
                        StatusFlag.REVIEW_UNIT,
                        "UNIT_UNPARSEABLE",
                        f"Cannot resolve unit for {field_name}={raw_val!r} (source_unit={row.source_unit!r}).",
                    ),
                )
        return [(field_name, p) for p in parsed_parts], {field_name}, None

    packed_parts = _split_packed_dims(normalized)
    if len(packed_parts) > 1:
        if any(not p for p in packed_parts):
            return (
                [],
                set(),
                (
                    StatusFlag.REVIEW_UNIT,
                    "UNIT_UNPARSEABLE",
                    f"Cannot resolve unit for {field_name}={raw_val!r} (source_unit={row.source_unit!r}).",
                ),
            )
        if default_unit is not None:
            group_default = default_unit
        else:
            explicit = [detect_unit_tag(p) for p in packed_parts if detect_unit_tag(p) is not None]
            group_default = explicit[-1] if explicit else None
        parsed_packed: list[ParsedDimension] = []
        for part in packed_parts:
            parsed = parse_dimension_preserving_unit(part, default_unit=group_default)
            if parsed.is_valid:
                parsed_packed.append(parsed)
            elif _is_non_positive_with_valid_unit(part, group_default):
                return (
                    [],
                    set(),
                    (
                        StatusFlag.REVIEW_DIMENSION,
                        "DIMENSION_NON_POSITIVE",
                        f"{row.element_type.value}.{field_name} must be > 0, got {raw_val!r}.",
                    ),
                )
            else:
                return (
                    [],
                    set(),
                    (
                        StatusFlag.REVIEW_UNIT,
                        "UNIT_UNPARSEABLE",
                        f"Cannot resolve unit for {field_name}={raw_val!r} (source_unit={row.source_unit!r}).",
                    ),
                )
        if field_name == "width" and len(parsed_packed) in (2, 3):
            target_fields = ("width", "depth_or_thick", "span_or_length")[: len(parsed_packed)]
            return list(zip(target_fields, parsed_packed)), set(target_fields), None
        return [(field_name, p) for p in parsed_packed], {field_name}, None

    parsed = parse_dimension_preserving_unit(raw_val, default_unit=default_unit)
    if parsed.is_valid:
        return [(field_name, parsed)], {field_name}, None

    if _is_non_positive_with_valid_unit(normalized, default_unit):
        return (
            [],
            set(),
            (
                StatusFlag.REVIEW_DIMENSION,
                "DIMENSION_NON_POSITIVE",
                f"{row.element_type.value}.{field_name} must be > 0, got {raw_val!r}.",
            ),
        )
    return (
        [],
        set(),
        (
            StatusFlag.REVIEW_UNIT,
            "UNIT_UNPARSEABLE",
            f"Cannot resolve unit for {field_name}={raw_val!r} (source_unit={row.source_unit!r}).",
        ),
    )


def _check_dimensions_and_units(
    row: InternalRowState,
    row_issues: list[ValidationIssue],
    candidate_flags: set[StatusFlag],
) -> None:
    if row.raw_metadata.get("dual_unit_conflict") is True:
        candidate_flags.add(StatusFlag.REVIEW_UNIT)
        row_issues.append(
            ValidationIssue(
                row_id=row.row_id,
                code="DUAL_UNIT_CONFLICT",
                severity="ERROR",
                field_name="raw_metadata",
                message="Dual-unit mismatch flagged during Stage 2A normalization.",
            )
        )

    if row.raw_metadata.get("cross_file_dim_conflict") is True:
        candidate_flags.add(StatusFlag.REVIEW_DIMENSION)
        row_issues.append(
            ValidationIssue(
                row_id=row.row_id,
                code="CROSS_FILE_DIM_CONFLICT",
                severity="WARNING",
                field_name="dimension",
                message="Cross-file dimension mismatch flagged between schedule and plan.",
            )
        )

    bounds_map = ELEMENT_DIMENSION_BOUNDS_MM[row.element_type]
    default_unit = row.source_unit.strip() if _is_known_source_unit(row.source_unit) else None

    covered_fields: set[str] = set()
    parsed_entries: list[tuple[str, ParsedDimension]] = []
    for field_name in _DIM_FIELDS:
        raw_val = getattr(row, field_name, "").strip()
        if not raw_val:
            continue

        pairs, covered, err = _parse_dim_cell_for_validation(
            row, field_name, raw_val, default_unit
        )
        covered_fields.update(covered)
        if err is not None:
            flag, code, msg = err
            candidate_flags.add(flag)
            row_issues.append(
                ValidationIssue(
                    row_id=row.row_id,
                    code=code,
                    severity="ERROR",
                    field_name=field_name,
                    message=msg,
                )
            )
            continue

        parsed_entries.extend(pairs)

    sw_width_mm: float | None = None
    if row.element_type == ElementType.SHEAR_WALL:
        for tf, p in parsed_entries:
            if tf == "width":
                sw_width_mm = p.value_mm
                break

    for target_field, parsed in parsed_entries:
        bounds = bounds_map.get(target_field)
        if (
            row.element_type == ElementType.SHEAR_WALL
            and target_field == "depth_or_thick"
            and not row.breadth.strip()
            and sw_width_mm is not None
            and abs(parsed.value_mm - sw_width_mm) > 1e-6
        ):
            # When breadth is omitted on a shear wall, depth_or_thick holds wall height
            # (rebar_parser._build_shear_wall_member convention) rather than wall thickness.
            bounds = bounds_map.get("breadth")
        _check_parsed_bounds(
            row,
            target_field,
            parsed,
            bounds,
            row_issues,
            candidate_flags,
        )

    if row.status_flag != StatusFlag.PLAN_TAG_ONLY:
        for group in _REQUIRED_DIM_GROUPS[row.element_type]:
            if not any(
                getattr(row, fname, "").strip() or fname in covered_fields
                for fname in group
            ):
                candidate_flags.add(StatusFlag.REVIEW_DIMENSION)
                field_label = group[0] if len(group) == 1 else "/".join(group)
                row_issues.append(
                    ValidationIssue(
                        row_id=row.row_id,
                        code="MISSING_REQUIRED_DIMENSION",
                        severity="ERROR",
                        field_name=field_label,
                        message=(
                            f"Missing required dimension '{field_label}' for "
                            f"{row.element_type.value}."
                        ),
                    )
                )


def validate_row_engineering_rules(
    row: InternalRowState,
) -> tuple[StatusFlag, list[ValidationIssue]]:
    """Validate concrete grade, units, and dimensions for a single row without mutating it."""
    row_issues: list[ValidationIssue] = []
    candidate_flags: set[StatusFlag] = set()
    is_code_warnings: list[str] = []
    _check_concrete_grade(row, row_issues, candidate_flags, is_code_warnings)
    _check_dimensions_and_units(row, row_issues, candidate_flags)
    return _select_primary_flag(candidate_flags), row_issues


def _is_non_positive_with_valid_unit(normalized: str, default_unit: str | None) -> bool:
    if _EXPLICIT_UNIT_NUM_RE.match(normalized):
        return True
    if _BARE_NUM_RE.match(normalized) and default_unit is not None:
        return True
    stripped = normalized.lstrip()
    unsigned = stripped[1:].lstrip() if stripped.startswith(("-", "+")) else stripped
    if stripped.startswith(("-", "+")) and parse_dimension_preserving_unit(
        unsigned, default_unit=default_unit
    ).is_valid:
        return True
    if _COMPOUND_FT_IN_RE.match(unsigned):
        probe = re.sub(r"\d+(?:\.\d+)?", "1", unsigned, count=1)
        return parse_dimension_preserving_unit(probe).is_valid
    return False


def _select_primary_flag(candidate_flags: set[StatusFlag]) -> StatusFlag:
    for flag in _STATUS_PRECEDENCE:
        if flag in candidate_flags:
            return flag
    return StatusFlag.OK


def validate_stage2a_rows(rows: list[InternalRowState]) -> ValidationResult:
    """Validate Stage 2A rows against IS-456 bounds, concrete grades, and unit rules."""
    validated_rows: list[InternalRowState] = []
    all_issues: list[ValidationIssue] = []
    flagged_row_ids: list[str] = []
    is_code_warnings: list[str] = []
    flag_counts: Counter[str] = Counter()
    ready_count = 0
    needs_review_count = 0

    for src_row in rows:
        row = src_row.model_copy(deep=True)
        row_issues: list[ValidationIssue] = []
        candidate_flags: set[StatusFlag] = set()

        initial_flag = row.status_flag
        if initial_flag != StatusFlag.OK:
            candidate_flags.add(initial_flag)
            if initial_flag in _PRESERVED_FLAG_CODES:
                code, msg = _PRESERVED_FLAG_CODES[initial_flag]
                row_issues.append(
                    ValidationIssue(
                        row_id=row.row_id,
                        code=code,
                        severity="WARNING",
                        field_name="status_flag",
                        message=msg,
                    )
                )

        _check_concrete_grade(row, row_issues, candidate_flags, is_code_warnings)
        _check_dimensions_and_units(row, row_issues, candidate_flags)

        primary_flag = _select_primary_flag(candidate_flags)
        row.status_flag = primary_flag

        if primary_flag in _PREFLAGGED_FALLBACK_CODES and not row_issues:
            code, field_name, msg = _PREFLAGGED_FALLBACK_CODES[primary_flag]
            row_issues.append(
                ValidationIssue(
                    row_id=row.row_id,
                    code=code,
                    severity="WARNING",
                    field_name=field_name,
                    message=msg,
                )
            )

        if primary_flag == StatusFlag.OK:
            row.manual_review_status = "READY_FOR_REVIEW"
            ready_count += 1
        else:
            row.manual_review_status = "NEEDS_HUMAN_REVIEW"
            needs_review_count += 1
            flagged_row_ids.append(row.row_id)

        if row_issues:
            reasons = list(row.raw_metadata.get("review_reasons") or [])
            for iss in row_issues:
                _append_unique(reasons, f"{iss.code}: {iss.message}")
            row.raw_metadata["review_reasons"] = reasons
            all_issues.extend(row_issues)

        flag_counts[primary_flag.value] += 1
        validated_rows.append(row)

    summary: dict[str, int] = {
        "total_rows": len(validated_rows),
        "flagged_rows": len(flagged_row_ids),
        "ready_for_review": ready_count,
        "needs_human_review": needs_review_count,
        "total_issues": len(all_issues),
        **{flag.value: flag_counts.get(flag.value, 0) for flag in StatusFlag},
    }

    return ValidationResult(
        rows=validated_rows,
        issues=all_issues,
        flagged_row_ids=flagged_row_ids,
        is_code_warnings=is_code_warnings,
        summary=summary,
    )
