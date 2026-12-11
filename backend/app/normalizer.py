"""Stage 2A Cross-File Normalizer for CivilQuant.

Implements pure-Python normalization passes across multi-file extracted rows:
- Per-file and packet-wide dominant unit voting (`detect_document_unit`)
- Grouped mark expansion (`expand_grouped_marks`)
- Bay / packed cross-section dimension splitting (`split_bay_sizes`)
- Dual-unit & conditional slab-thickness / grade resolution (`resolve_conditional_and_dual_units`)
- Cross-file schedule-to-plan linking with zone disambiguation (`link_cross_document_rows`)
- Full Stage 2A orchestration (`normalize_stage2a`)

This module intentionally stays isolated from `calc_verifier.py`.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.models import ElementType, InternalRowState, SheetRole, StatusFlag
from app.units import (
    ParsedDimension,
    detect_unit_tag,
    format_in_unit,
    parse_dimension_preserving_unit,
    parse_dual_unit_cell,
)

_UNIT_PRIORITY: tuple[str, ...] = ("mm", "ft_in", "m", "cm")

_UNIT_ALIASES: dict[str, str] = {
    "mm": "mm",
    "millimeter": "mm",
    "millimeters": "mm",
    "millimetre": "mm",
    "millimetres": "mm",
    "cm": "cm",
    "centimeter": "cm",
    "centimeters": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "ft_in": "ft_in",
    "ft-in": "ft_in",
    "ft/in": "ft_in",
    "imperial": "ft_in",
    "ft": "ft_in",
    "feet": "ft_in",
    "foot": "ft_in",
    "in": "ft_in",
    "inch": "ft_in",
    "inches": "ft_in",
}

_PAREN_PAIR_RE = re.compile(r"""^\s*(.+?)\s*\(([^()]+)\)\s*$""")
_MULTI_DIM_SPLIT_RE = re.compile(r"""\s*(?:\u00d7|[xX*])\s*""")
_BAY_PREFIX_RE = re.compile(
    r"""^\s*(?:BAY|PANEL|SIZE|SPAN|DIMS?|DIMENSIONS?)\s*[:=-]\s*""",
    re.IGNORECASE,
)
_TRAILING_DIM_UNIT_RE = re.compile(r"""(mm|cm|m|ft|in|['"])\s*$""", re.IGNORECASE)

_TYPICAL_MARK_HINT_RE = re.compile(
    r"""\btyp(?:ical)?\.?\b|\b\d+\s*nos?\.?\b""",
    re.IGNORECASE,
)
_TYP_SUFFIX_STRIP_RE = re.compile(
    r"""\s*(?:\([^)]*(?:typ|nos)[^)]*\)|\btyp(?:ical)?\.?\b|\b\d+\s*nos?\.?\b).*$""",
    re.IGNORECASE,
)
_MARK_GROUP_SPLIT_RE = re.compile(r"""\s*(?:,|;|&|\band\b)\s*""", re.IGNORECASE)
_MARK_RANGE_RE = re.compile(
    r"""^\s*([A-Za-z]{1,4})(-?)(\d+)\s*(?:-|\bto\b)\s*([A-Za-z]{1,4})(-?)(\d+)\s*$""",
    re.IGNORECASE,
)
_SINGLE_MARK_RE = re.compile(r"""^\s*([A-Za-z]{1,4})(-?)(\d+)([A-Za-z]?)\s*$""")

_CONDITIONAL_SLAB_RE = re.compile(
    r"""(?:as\s+per\s+(?:floor\s+)?slab|per\s+slab|same\s+as\s+slab|see\s+slab|t_?slab|slab\s+thick(?:ness)?|varies\s+with\s+slab)""",
    re.IGNORECASE,
)
_CONDITIONAL_NOTES_RE = re.compile(
    r"""(?:as\s+per\s+notes?|see\s+notes?|tbd|typical)""",
    re.IGNORECASE,
)

_HIGH_SEVERITY_FLAGS: frozenset[StatusFlag] = frozenset(
    {
        StatusFlag.REVIEW_GRADE,
        StatusFlag.REVIEW_UNIT,
        StatusFlag.REVIEW_DIMENSION,
        StatusFlag.NEEDS_HUMAN_REVIEW,
        StatusFlag.UNSUPPORTED_FILE,
        StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
    }
)

_DIM_FIELDS: tuple[str, ...] = ("width", "depth_or_thick", "span_or_length", "breadth")
_PACKED_WIDTH_TYPES: frozenset[ElementType] = frozenset(
    {
        ElementType.BEAM,
        ElementType.COLUMN,
        ElementType.FOOTING,
        ElementType.SHEAR_WALL,
    }
)


def _normalize_dashes(text: str) -> str:
    return (
        text.replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .strip()
    )


def _normalize_primes(text: str) -> str:
    return (
        text.replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", '"')
        .replace("\u201d", '"')
        .replace("\u201c", '"')
    )


def _split_outside_parens(text: str) -> list[str]:
    """Split dimension expressions on x / × / * only outside parentheses."""
    parts: list[str] = []
    depth = 0
    last = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            i += 1
        elif depth == 0 and ch in {"x", "X", "\u00d7", "*"}:
            prev_is_ascii_alpha = i > 0 and text[i - 1].isascii() and text[i - 1].isalpha()
            next_is_ascii_alpha = i + 1 < n and text[i + 1].isascii() and text[i + 1].isalpha()
            if prev_is_ascii_alpha or next_is_ascii_alpha:
                i += 1
                continue
            parts.append(text[last:i].strip())
            i += 1
            while i < n and text[i].isspace():
                i += 1
            last = i
        else:
            i += 1
    tail = text[last:].strip()
    if tail or parts:
        parts.append(tail)
    return [p for p in parts if p]


def _normalize_unit_name(raw_unit: str | None) -> str | None:
    if not isinstance(raw_unit, str) or not raw_unit.strip():
        return None
    key = raw_unit.strip().lower().replace(" ", "_")
    return _UNIT_ALIASES.get(key)


def _pick_winning_unit(counts: Counter[str]) -> str:
    if not counts:
        return "mm"
    priority_idx = {u: idx for idx, u in enumerate(_UNIT_PRIORITY)}
    return max(
        counts.items(),
        key=lambda kv: (kv[1], -priority_idx.get(kv[0], len(_UNIT_PRIORITY))),
    )[0]


def _next_unique_row_id(base_id: str, seen_ids: set[str]) -> str:
    candidate = base_id
    suffix = 2
    while candidate in seen_ids:
        candidate = f"{base_id}_{suffix}"
        suffix += 1
    seen_ids.add(candidate)
    return candidate


def _detect_cell_primary_unit(cell: str) -> str | None:
    if not isinstance(cell, str) or not cell.strip():
        return None
    normalized = _normalize_primes(cell.strip())
    outer_parts = _split_outside_parens(normalized)
    if len(outer_parts) > 1 and any(
        (m_part := _PAREN_PAIR_RE.match(p)) and re.search(r"\d", m_part.group(2))
        for p in outer_parts
    ):
        for part in outer_parts:
            tag = _detect_cell_primary_unit(part)
            if tag is not None:
                return tag
    m_paren = _PAREN_PAIR_RE.match(normalized)
    if m_paren and "(" not in m_paren.group(1) and re.search(r"\d", m_paren.group(2)):
        parsed = parse_dual_unit_cell(normalized)
        for item in parsed:
            if item.is_valid and item.unit:
                return item.unit
    return detect_unit_tag(normalized)


def _lookup_sheet_default(
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None,
    source_file: str,
    page_number: int,
    key: str,
) -> str | None:
    if not sheet_defaults:
        return None
    exact = sheet_defaults.get((source_file, page_number), {}).get(key)
    if exact:
        return exact
    same_file = [
        (pg, defs.get(key, ""))
        for (sf, pg), defs in sheet_defaults.items()
        if sf == source_file and defs.get(key)
    ]
    if same_file:
        same_file.sort(key=lambda pair: pair[0])
        return same_file[0][1]
    return None


def _lookup_packet_unambiguous_default(
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None,
    key: str,
) -> str | None:
    if not sheet_defaults:
        return None
    values = {
        defs[key].strip()
        for defs in sheet_defaults.values()
        if isinstance(defs.get(key), str) and defs[key].strip()
    }
    if len(values) == 1:
        return next(iter(values))
    return None


def detect_document_unit(
    rows: list[InternalRowState],
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None,
) -> dict[str, str]:
    """Vote the dominant native unit per `source_file` and `"__packet__"` overall."""
    per_file_votes: dict[str, Counter[str]] = {}
    packet_votes: Counter[str] = Counter()

    for row in rows:
        explicit_counts: Counter[str] = Counter()
        for field_name in _DIM_FIELDS:
            val = getattr(row, field_name, "")
            tag = _detect_cell_primary_unit(val)
            if tag is not None:
                explicit_counts[tag] += 1

        if explicit_counts:
            voted_unit = _pick_winning_unit(explicit_counts)
        else:
            row_unit = _normalize_unit_name(row.source_unit)
            sheet_unit = _normalize_unit_name(
                _lookup_sheet_default(sheet_defaults, row.source_file, row.page_number, "default_unit")
            )
            source_explicitly_set = "source_unit" in row.model_fields_set
            if source_explicitly_set and row_unit is not None:
                voted_unit = row_unit
            elif sheet_unit is not None:
                voted_unit = sheet_unit
            elif row_unit is not None:
                voted_unit = row_unit
            else:
                voted_unit = "mm"

        per_file_votes.setdefault(row.source_file, Counter())[voted_unit] += 1
        packet_votes[voted_unit] += 1

    result: dict[str, str] = {
        source_file: _pick_winning_unit(counts)
        for source_file, counts in per_file_votes.items()
    }

    if sheet_defaults:
        for (source_file, _page), defs in sorted(sheet_defaults.items()):
            if source_file not in result:
                unit = _normalize_unit_name(defs.get("default_unit"))
                if unit is not None:
                    result[source_file] = unit
                    if not rows:
                        packet_votes[unit] += 1

    result["__packet__"] = _pick_winning_unit(packet_votes)
    return result


def _expand_mark_expression(raw_mark: str) -> list[str]:
    cleaned = _normalize_dashes(raw_mark)
    if not cleaned:
        return []

    if (
        detect_unit_tag(cleaned) is not None
        or any(ch in cleaned for ch in ("'", '"', "\u2032", "\u2033", "\u00d7"))
        or _TYPICAL_MARK_HINT_RE.search(cleaned)
    ):
        return [raw_mark.strip()]

    has_group_sep = bool(_MARK_GROUP_SPLIT_RE.search(cleaned))
    segments = _MARK_GROUP_SPLIT_RE.split(cleaned) if has_group_sep else [cleaned]
    segments = [seg.strip() for seg in segments if seg.strip()]
    if not segments:
        return [raw_mark.strip()]

    expanded: list[str] = []
    seen_marks: set[str] = set()

    for seg in segments:
        m_range = _MARK_RANGE_RE.match(seg)
        if m_range:
            p1, sep1, start_str, p2, sep2, end_str = m_range.groups()
            if p1.upper() != p2.upper() or sep1 != sep2:
                return [raw_mark.strip()]
            start_num = int(start_str)
            end_num = int(end_str)
            if end_num < start_num or (end_num - start_num) > 100:
                return [raw_mark.strip()]
            zero_pad = (
                len(start_str)
                if len(start_str) == len(end_str) and start_str.startswith("0")
                else 0
            )
            for num in range(start_num, end_num + 1):
                num_tok = f"{num:0{zero_pad}d}" if zero_pad else str(num)
                mark_tok = f"{p1}{sep1}{num_tok}"
                if mark_tok not in seen_marks:
                    seen_marks.add(mark_tok)
                    expanded.append(mark_tok)
            continue

        m_single = _SINGLE_MARK_RE.match(seg)
        if m_single:
            mark_tok = "".join(m_single.groups())
            if mark_tok not in seen_marks:
                seen_marks.add(mark_tok)
                expanded.append(mark_tok)
            continue

        return [raw_mark.strip()]

    return expanded if len(expanded) > 1 else [raw_mark.strip()]


def expand_grouped_marks(rows: list[InternalRowState]) -> list[InternalRowState]:
    """Expand grouped marks (e.g. 'B1, B2', 'C1-C4', 'F1 to F3') into distinct rows."""
    out: list[InternalRowState] = []
    seen_ids: set[str] = set()

    for row in rows:
        marks = _expand_mark_expression(row.mark)
        if len(marks) <= 1:
            copy_row = row.model_copy(deep=True)
            copy_row.row_id = _next_unique_row_id(copy_row.row_id, seen_ids)
            out.append(copy_row)
            continue

        for idx, mark_val in enumerate(marks, start=1):
            copy_row = row.model_copy(deep=True)
            copy_row.row_id = _next_unique_row_id(f"{row.row_id}__exp_{idx}", seen_ids)
            copy_row.mark = mark_val
            copy_row.raw_metadata["expanded_from"] = row.mark
            copy_row.raw_metadata["expanded_from_row_id"] = row.row_id
            copy_row.raw_metadata["expanded_index"] = idx
            out.append(copy_row)

    return out


def _propagate_trailing_unit(parts: list[str]) -> list[str]:
    cleaned = [_normalize_primes(p).strip() for p in parts]
    if not cleaned:
        return cleaned
    m_unit = _TRAILING_DIM_UNIT_RE.search(cleaned[-1])
    if not m_unit:
        return cleaned
    unit_tok = m_unit.group(1)
    propagated: list[str] = []
    for part in cleaned:
        if part and detect_unit_tag(part) is None and re.fullmatch(r"\d+(?:\.\d+)?", part):
            if unit_tok in {'"', "'"}:
                propagated.append(f"{part}{unit_tok}")
            else:
                propagated.append(f"{part} {unit_tok}")
        else:
            propagated.append(part)
    return propagated


def _split_packed_dimensions(raw: str) -> list[str] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    cleaned = _normalize_primes(_BAY_PREFIX_RE.sub("", raw.strip()))

    m_paren = _PAREN_PAIR_RE.match(cleaned)
    if (
        m_paren
        and "(" not in m_paren.group(1)
        and ")" not in m_paren.group(1)
        and re.search(r"\d", m_paren.group(2))
    ):
        prim_parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(m_paren.group(1)) if p.strip()]
        sec_parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(m_paren.group(2)) if p.strip()]
        if len(prim_parts) in {2, 3} and len(sec_parts) == len(prim_parts):
            prim_parts = _propagate_trailing_unit(prim_parts)
            sec_parts = _propagate_trailing_unit(sec_parts)
            return [f"{p} ({s})" for p, s in zip(prim_parts, sec_parts)]
        if len(prim_parts) < 2 or len(sec_parts) > 1:
            return None

    parts = _split_outside_parens(cleaned)
    if len(parts) in {2, 3} and all(re.search(r"\d", p) for p in parts):
        prim_extracted: list[str] = []
        sec_extracted: list[str | None] = []
        for part in parts:
            m_part = _PAREN_PAIR_RE.match(part)
            if m_part and "(" not in m_part.group(1) and re.search(r"\d", m_part.group(2)):
                prim_extracted.append(m_part.group(1).strip())
                sec_extracted.append(m_part.group(2).strip())
            else:
                prim_extracted.append(part)
                sec_extracted.append(None)
        prim_propagated = _propagate_trailing_unit(prim_extracted)
        return [
            f"{prim} ({sec})" if sec is not None else prim
            for prim, sec in zip(prim_propagated, sec_extracted)
        ]
    return None


def split_bay_sizes(rows: list[InternalRowState]) -> list[InternalRowState]:
    """Split packed `L x B` bay sizes and `W x D` cross-sections while keeping native units."""
    out: list[InternalRowState] = []
    for row in rows:
        copy_row = row.model_copy(deep=True)

        if copy_row.span_or_length.strip() and not copy_row.breadth.strip():
            parts = _split_packed_dimensions(copy_row.span_or_length)
            if parts is not None:
                if len(parts) == 2:
                    copy_row.span_or_length = parts[0]
                    copy_row.breadth = parts[1]
                elif len(parts) == 3 and not copy_row.depth_or_thick.strip():
                    copy_row.span_or_length = parts[0]
                    copy_row.breadth = parts[1]
                    copy_row.depth_or_thick = parts[2]

        if (
            copy_row.element_type in _PACKED_WIDTH_TYPES
            and copy_row.width.strip()
            and not copy_row.depth_or_thick.strip()
        ):
            parts = _split_packed_dimensions(copy_row.width)
            if parts is not None:
                if len(parts) == 2:
                    copy_row.width = parts[0]
                    copy_row.depth_or_thick = parts[1]
                elif len(parts) == 3 and not copy_row.span_or_length.strip():
                    copy_row.width = parts[0]
                    copy_row.depth_or_thick = parts[1]
                    copy_row.span_or_length = parts[2]

        out.append(copy_row)
    return out


def _normalize_zone(zone: str) -> str:
    return " ".join(zone.strip().upper().split())


def _is_conditional_slab_ref(value: str) -> bool:
    return bool(value and _CONDITIONAL_SLAB_RE.search(value.strip()))


def _format_primary_from_dual(
    primary_text: str,
    parsed_list: list[ParsedDimension],
) -> str:
    if not parsed_list:
        return primary_text
    if len(parsed_list) == 1:
        dim = parsed_list[0]
        if detect_unit_tag(primary_text) is not None or not dim.is_valid:
            return primary_text
        return format_in_unit(dim.value_m, dim.unit)

    parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(primary_text) if p.strip()]
    if len(parts) == len(parsed_list):
        formatted_parts = [
            part if (detect_unit_tag(part) is not None or not dim.is_valid) else format_in_unit(dim.value_m, dim.unit)
            for part, dim in zip(parts, parsed_list)
        ]
        return " x ".join(formatted_parts)
    return primary_text


def _ensure_unit_token(raw_val: str, default_unit: str | None) -> str:
    stripped = raw_val.strip()
    if not stripped or detect_unit_tag(stripped) is not None:
        return stripped
    parsed = parse_dimension_preserving_unit(stripped, default_unit=default_unit)
    if parsed.is_valid and parsed.unit:
        return format_in_unit(parsed.value_m, parsed.unit)
    return stripped


def _resolve_slab_thickness_for_beam(
    beam: InternalRowState,
    slab_candidates: list[tuple[str, int, str, str, str]],
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None,
) -> tuple[str, str] | None:
    beam_zone = _normalize_zone(beam.zone_or_level)

    if beam_zone:
        same_zone_same_file = [
            (tok, ref)
            for sf, _pg, sz, tok, ref in slab_candidates
            if sz == beam_zone and sf == beam.source_file
        ]
        if same_zone_same_file:
            return same_zone_same_file[0]

        same_zone_any_file = [
            (tok, ref)
            for _sf, _pg, sz, tok, ref in slab_candidates
            if sz == beam_zone
        ]
        if same_zone_any_file:
            return same_zone_any_file[0]

    same_page = [
        (tok, ref)
        for sf, pg, sz, tok, ref in slab_candidates
        if sf == beam.source_file and pg == beam.page_number and (not beam_zone or not sz)
    ]
    if same_page:
        return same_page[0]

    same_file = [
        (tok, ref)
        for sf, _pg, sz, tok, ref in slab_candidates
        if sf == beam.source_file and (not beam_zone or not sz)
    ]
    if same_file:
        return same_file[0]

    local_default = _lookup_sheet_default(
        sheet_defaults, beam.source_file, beam.page_number, "slab_thickness"
    )
    if local_default:
        unit_hint = _normalize_unit_name(
            _lookup_sheet_default(sheet_defaults, beam.source_file, beam.page_number, "default_unit")
        )
        return _ensure_unit_token(local_default, unit_hint or beam.source_unit), "sheet_defaults"

    same_file_any_zone = [
        (tok, ref)
        for sf, _pg, _sz, tok, ref in slab_candidates
        if sf == beam.source_file
    ]
    if same_file_any_zone:
        return same_file_any_zone[0]

    if slab_candidates:
        return (slab_candidates[0][3], slab_candidates[0][4])

    if sheet_defaults:
        for (sf, pg), defs in sorted(sheet_defaults.items()):
            cand = defs.get("slab_thickness")
            if cand:
                unit_hint = _normalize_unit_name(defs.get("default_unit"))
                return _ensure_unit_token(cand, unit_hint), f"sheet_defaults:{sf}:p{pg}"

    return None


def _apply_dual_unit_resolution(
    copy_row: InternalRowState,
    field_name: str,
    raw_val: str,
    formatted_val: str,
    parsed_list: list[ParsedDimension],
    explicit_field_units: Counter[str],
    normalized_m: dict[str, Any],
    warnings: list[str],
) -> None:
    """Record resolved primary value, dual-unit raw history, conflicts, and SI meters."""
    dual_raw_map = dict(copy_row.raw_metadata.get("dual_unit_raw") or {})
    dual_raw_map[field_name] = raw_val
    copy_row.raw_metadata["dual_unit_raw"] = dual_raw_map

    if any(d.needs_review or not d.is_valid for d in parsed_list):
        copy_row.raw_metadata["dual_unit_conflict"] = True
        warnings.append(
            f"Dual-unit mismatch on {copy_row.row_id}.{field_name}: {raw_val!r}"
        )

    setattr(copy_row, field_name, formatted_val)
    for d in parsed_list:
        if d.unit:
            explicit_field_units[d.unit] += 1
    valid_meters = [d.value_m for d in parsed_list if d.is_valid]
    if len(valid_meters) == 1:
        normalized_m[field_name] = valid_meters[0]
    elif len(valid_meters) > 1:
        normalized_m[field_name] = valid_meters


def resolve_conditional_and_dual_units(
    rows: list[InternalRowState],
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None,
) -> tuple[list[InternalRowState], list[str]]:
    """Resolve dual-unit cells, conditional slab thickness references, and inherited grades."""
    warnings: list[str] = []
    working: list[InternalRowState] = []

    for row in rows:
        copy_row = row.model_copy(deep=True)
        normalized_m: dict[str, Any] = dict(copy_row.raw_metadata.get("normalized_m") or {})

        if not copy_row.concrete_grade.strip():
            conc = _lookup_sheet_default(
                sheet_defaults, copy_row.source_file, copy_row.page_number, "concrete_grade"
            ) or _lookup_packet_unambiguous_default(sheet_defaults, "concrete_grade")
            if conc:
                copy_row.concrete_grade = conc
                copy_row.raw_metadata["inherited_concrete_grade"] = True

        if not copy_row.steel_grade.strip():
            steel = _lookup_sheet_default(
                sheet_defaults, copy_row.source_file, copy_row.page_number, "steel_grade"
            ) or _lookup_packet_unambiguous_default(sheet_defaults, "steel_grade")
            if steel:
                copy_row.steel_grade = steel
                copy_row.raw_metadata["inherited_steel_grade"] = True

        explicit_field_units: Counter[str] = Counter()
        for field_name in _DIM_FIELDS:
            raw_val = getattr(copy_row, field_name, "").strip()
            if not raw_val:
                continue

            normalized_val = _normalize_primes(raw_val)
            m_paren = _PAREN_PAIR_RE.match(normalized_val)
            is_whole_paren = False
            if (
                m_paren
                and "(" not in m_paren.group(1)
                and ")" not in m_paren.group(1)
                and re.search(r"\d", m_paren.group(2))
            ):
                prim_chunks = [p for p in _MULTI_DIM_SPLIT_RE.split(m_paren.group(1)) if p.strip()]
                sec_chunks = [p for p in _MULTI_DIM_SPLIT_RE.split(m_paren.group(2)) if p.strip()]
                is_whole_paren = len(prim_chunks) == 1 or len(sec_chunks) > 1

            if is_whole_paren and m_paren is not None:
                parsed_list = parse_dual_unit_cell(normalized_val)
                if parsed_list:
                    _apply_dual_unit_resolution(
                        copy_row=copy_row,
                        field_name=field_name,
                        raw_val=raw_val,
                        formatted_val=_format_primary_from_dual(
                            m_paren.group(1).strip(), parsed_list
                        ),
                        parsed_list=parsed_list,
                        explicit_field_units=explicit_field_units,
                        normalized_m=normalized_m,
                        warnings=warnings,
                    )
                    continue

            outer_parts = _split_outside_parens(normalized_val)
            if len(outer_parts) > 1 and any(
                (m_part := _PAREN_PAIR_RE.match(p)) and re.search(r"\d", m_part.group(2))
                for p in outer_parts
            ):
                all_parsed: list[ParsedDimension] = []
                formatted_parts: list[str] = []
                for part in outer_parts:
                    m_part = _PAREN_PAIR_RE.match(part)
                    if m_part and "(" not in m_part.group(1) and re.search(r"\d", m_part.group(2)):
                        part_parsed = parse_dual_unit_cell(part)
                        if part_parsed:
                            all_parsed.extend(part_parsed)
                            formatted_parts.append(
                                _format_primary_from_dual(m_part.group(1).strip(), part_parsed)
                            )
                            continue
                    single_parsed = parse_dimension_preserving_unit(part)
                    if single_parsed.is_valid:
                        all_parsed.append(single_parsed)
                    formatted_parts.append(part)

                if all_parsed:
                    _apply_dual_unit_resolution(
                        copy_row=copy_row,
                        field_name=field_name,
                        raw_val=raw_val,
                        formatted_val=" x ".join(formatted_parts),
                        parsed_list=all_parsed,
                        explicit_field_units=explicit_field_units,
                        normalized_m=normalized_m,
                        warnings=warnings,
                    )
                    continue

            tag = detect_unit_tag(normalized_val)
            if tag is not None:
                explicit_field_units[tag] += 1

        if explicit_field_units:
            copy_row.source_unit = _pick_winning_unit(explicit_field_units)
        else:
            sheet_unit = _normalize_unit_name(
                _lookup_sheet_default(sheet_defaults, copy_row.source_file, copy_row.page_number, "default_unit")
            )
            row_unit = _normalize_unit_name(copy_row.source_unit)
            if "source_unit" in row.model_fields_set and row_unit is not None:
                copy_row.source_unit = row_unit
            elif sheet_unit is not None:
                copy_row.source_unit = sheet_unit
            elif row_unit is not None:
                copy_row.source_unit = row_unit

        if normalized_m:
            copy_row.raw_metadata["normalized_m"] = normalized_m
        working.append(copy_row)

    slab_candidates: list[tuple[str, int, str, str, str]] = []
    for row in working:
        if row.element_type != ElementType.SLAB:
            continue
        raw_thick = row.depth_or_thick.strip()
        if not raw_thick or _is_conditional_slab_ref(raw_thick) or _CONDITIONAL_NOTES_RE.search(raw_thick):
            continue
        parsed = parse_dimension_preserving_unit(raw_thick, default_unit=row.source_unit)
        if parsed.is_valid:
            slab_candidates.append(
                (
                    row.source_file,
                    row.page_number,
                    _normalize_zone(row.zone_or_level),
                    _ensure_unit_token(raw_thick, row.source_unit),
                    row.row_id,
                )
            )

    for row in working:
        if row.element_type == ElementType.BEAM:
            raw_breadth = row.breadth.strip()
            has_section_or_sched = (
                _classify_row_origin(row) == "schedule"
                or bool(row.width.strip() or row.depth_or_thick.strip())
            )
            if _is_conditional_slab_ref(raw_breadth) or (not raw_breadth and has_section_or_sched):
                resolved = _resolve_slab_thickness_for_beam(row, slab_candidates, sheet_defaults)
                if resolved is not None:
                    row.breadth = resolved[0]
                    row.raw_metadata["resolved_slab_thickness_from"] = resolved[1]
                elif _is_conditional_slab_ref(raw_breadth):
                    warnings.append(
                        f"Could not resolve conditional slab thickness on {row.row_id}: {raw_breadth!r}"
                    )
        elif row.element_type == ElementType.SLAB and (
            _is_conditional_slab_ref(row.depth_or_thick)
            or _CONDITIONAL_NOTES_RE.search(row.depth_or_thick)
        ):
            local_slab = _lookup_sheet_default(
                sheet_defaults, row.source_file, row.page_number, "slab_thickness"
            )
            if local_slab:
                row.depth_or_thick = _ensure_unit_token(local_slab, row.source_unit)
                row.raw_metadata["resolved_slab_thickness_from"] = "sheet_defaults"

        normalized_m = dict(row.raw_metadata.get("normalized_m") or {})
        for field_name in _DIM_FIELDS:
            val = getattr(row, field_name, "").strip()
            if not val:
                continue
            parsed_single = parse_dimension_preserving_unit(val, default_unit=row.source_unit)
            if parsed_single.is_valid:
                normalized_m[field_name] = parsed_single.value_m
            elif field_name not in normalized_m:
                multi = parse_dual_unit_cell(val)
                valid_multi = [d.value_m for d in multi if d.is_valid]
                if len(valid_multi) > 1:
                    normalized_m[field_name] = valid_multi
        if normalized_m:
            row.raw_metadata["normalized_m"] = normalized_m

    return working, warnings


def _normalize_mark_key(mark: str) -> str:
    if not mark:
        return ""
    stripped = _TYP_SUFFIX_STRIP_RE.sub("", mark.strip()).strip()
    return re.sub(r"[\s-]+", "", stripped).upper()


def _classify_row_origin(row: InternalRowState) -> str:
    pass_tag = str(row.raw_metadata.get("pass") or "").strip().upper()
    if pass_tag == "1B" or "schedule_kind" in row.raw_metadata:
        return "schedule"
    if pass_tag == "1C" or "tile_id" in row.raw_metadata:
        return "plan"
    if row.sheet_role == SheetRole.SCHEDULE:
        return "schedule"
    if row.sheet_role in {
        SheetRole.FRAMING_PLAN,
        SheetRole.FOUNDATION_PLAN,
        SheetRole.STAIRCASE_DETAIL,
    }:
        return "plan"
    if row.status_flag in {StatusFlag.PLAN_TAG_ONLY, StatusFlag.TYPICAL_TAG_MULTIPLIER}:
        return "plan"
    if row.status_flag == StatusFlag.SCHEDULE_ONLY:
        return "schedule"
    if row.main_rebar_spec.strip() or row.stirrup_or_tie_spec.strip() or row.dist_or_sec_rebar_spec.strip():
        return "schedule"
    return "other"


def _parse_positive_count(raw_count: str) -> int:
    try:
        val = int(str(raw_count).strip())
        return val if val > 0 else 1
    except (TypeError, ValueError):
        return 1


def _has_typical_signal(row: InternalRowState) -> bool:
    if row.status_flag == StatusFlag.TYPICAL_TAG_MULTIPLIER:
        return True
    if row.raw_metadata.get("is_typical_tag"):
        return True
    raw_tag = str(row.raw_metadata.get("raw_tag") or "")
    return bool(_TYPICAL_MARK_HINT_RE.search(row.mark) or _TYPICAL_MARK_HINT_RE.search(raw_tag))


def _merge_schedule_with_plans(
    sched: InternalRowState,
    plan_group: list[InternalRowState],
    row_id: str,
    warnings: list[str],
) -> InternalRowState:
    merged = sched.model_copy(deep=True)
    merged.row_id = row_id

    if not merged.zone_or_level.strip():
        for plan in plan_group:
            if plan.zone_or_level.strip():
                merged.zone_or_level = plan.zone_or_level.strip()
                break

    fill_fields = (
        "width",
        "depth_or_thick",
        "span_or_length",
        "breadth",
        "concrete_grade",
        "steel_grade",
        "main_rebar_spec",
        "dist_or_sec_rebar_spec",
        "stirrup_or_tie_spec",
    )
    for field_name in fill_fields:
        if not getattr(merged, field_name).strip():
            for plan in plan_group:
                candidate = getattr(plan, field_name).strip()
                if candidate:
                    if field_name in _DIM_FIELDS:
                        candidate = _ensure_unit_token(candidate, plan.source_unit)
                    setattr(merged, field_name, candidate)
                    break

    for dim_field in _DIM_FIELDS:
        s_val = getattr(sched, dim_field, "").strip()
        if not s_val:
            continue
        s_parsed = parse_dimension_preserving_unit(s_val, default_unit=sched.source_unit)
        if not s_parsed.is_valid:
            continue
        for plan in plan_group:
            p_val = getattr(plan, dim_field, "").strip()
            if not p_val:
                continue
            p_parsed = parse_dimension_preserving_unit(p_val, default_unit=plan.source_unit)
            if p_parsed.is_valid:
                diff_mm = abs(s_parsed.value_mm - p_parsed.value_mm)
                max_mm = max(s_parsed.value_mm, p_parsed.value_mm)
                if diff_mm > max(15.0, 0.05 * max_mm):
                    merged.raw_metadata["cross_file_dim_conflict"] = True
                    warnings.append(
                        f"Cross-file dimension mismatch on {merged.element_type.value} {merged.mark} "
                        f"({dim_field}: schedule={s_val!r} vs plan={p_val!r})."
                    )

    total_count = sum(_parse_positive_count(p.plan_count) for p in plan_group)
    merged.plan_count = str(total_count)

    all_rows = [sched, *plan_group]
    if any(r.status_flag in _HIGH_SEVERITY_FLAGS for r in all_rows):
        for flag in (
            StatusFlag.REVIEW_GRADE,
            StatusFlag.REVIEW_UNIT,
            StatusFlag.REVIEW_DIMENSION,
            StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
            StatusFlag.NEEDS_HUMAN_REVIEW,
            StatusFlag.UNSUPPORTED_FILE,
        ):
            if any(r.status_flag == flag for r in all_rows):
                merged.status_flag = flag
                break
    elif any(_has_typical_signal(r) for r in all_rows):
        merged.status_flag = StatusFlag.TYPICAL_TAG_MULTIPLIER
    else:
        merged.status_flag = StatusFlag.OK

    sources: list[str] = []
    for r in all_rows:
        if r.source_file not in sources:
            sources.append(r.source_file)
    merged.raw_metadata["linked_sources"] = sources
    merged.raw_metadata["linked_row_ids"] = [r.row_id for r in all_rows]

    norm_m = dict(merged.raw_metadata.get("normalized_m") or {})
    for plan in plan_group:
        plan_norm = plan.raw_metadata.get("normalized_m") or {}
        for k, v in plan_norm.items():
            norm_m.setdefault(k, v)
        if plan.raw_metadata.get("dual_unit_conflict"):
            merged.raw_metadata["dual_unit_conflict"] = True
    if norm_m:
        merged.raw_metadata["normalized_m"] = norm_m

    merged.confidence = round(min(r.confidence for r in all_rows), 4)
    return merged


def _mark_unmatched_plan(plan: InternalRowState, seen_ids: set[str]) -> InternalRowState:
    copy_row = plan.model_copy(deep=True)
    copy_row.row_id = _next_unique_row_id(copy_row.row_id, seen_ids)
    if copy_row.status_flag not in _HIGH_SEVERITY_FLAGS:
        copy_row.status_flag = StatusFlag.PLAN_TAG_ONLY
    return copy_row


def _mark_unmatched_schedule(sched: InternalRowState, seen_ids: set[str]) -> InternalRowState:
    copy_row = sched.model_copy(deep=True)
    copy_row.row_id = _next_unique_row_id(copy_row.row_id, seen_ids)
    if copy_row.status_flag not in _HIGH_SEVERITY_FLAGS:
        copy_row.status_flag = StatusFlag.SCHEDULE_ONLY
    return copy_row


def link_cross_document_rows(
    rows: list[InternalRowState],
) -> tuple[list[InternalRowState], list[str]]:
    """Link schedule rows with framing/foundation plan tags across files by type, mark, and zone."""
    warnings: list[str] = []
    seen_ids: set[str] = set()
    output: list[InternalRowState] = []

    buckets: dict[tuple[ElementType, str], dict[str, list[InternalRowState]]] = {}
    bucket_order: list[tuple[ElementType, str]] = []
    passthrough_rows: list[InternalRowState] = []

    for row in rows:
        origin = _classify_row_origin(row)
        norm_mark = _normalize_mark_key(row.mark)
        if origin == "other" or not norm_mark:
            if origin == "plan":
                unmatched = _mark_unmatched_plan(row, seen_ids)
                warnings.append(
                    f"Unmatched plan tag row {unmatched.row_id} ({unmatched.element_type.value}) has blank mark."
                )
                output.append(unmatched)
            elif origin == "schedule":
                unmatched = _mark_unmatched_schedule(row, seen_ids)
                warnings.append(
                    f"Unmatched schedule row {unmatched.row_id} ({unmatched.element_type.value}) has blank mark."
                )
                output.append(unmatched)
            else:
                copy_row = row.model_copy(deep=True)
                copy_row.row_id = _next_unique_row_id(copy_row.row_id, seen_ids)
                passthrough_rows.append(copy_row)
            continue

        key = (row.element_type, norm_mark)
        if key not in buckets:
            buckets[key] = {"schedule": [], "plan": []}
            bucket_order.append(key)
        buckets[key][origin].append(row)

    for key in bucket_order:
        scheds = buckets[key]["schedule"]
        plans = buckets[key]["plan"]

        if not scheds:
            for plan in plans:
                unmatched = _mark_unmatched_plan(plan, seen_ids)
                warnings.append(
                    f"Unmatched plan tag row {unmatched.row_id} ({unmatched.element_type.value} {unmatched.mark})."
                )
                output.append(unmatched)
            continue

        if not plans:
            for sched in scheds:
                unmatched = _mark_unmatched_schedule(sched, seen_ids)
                warnings.append(
                    f"Unmatched schedule row {unmatched.row_id} ({unmatched.element_type.value} {unmatched.mark})."
                )
                output.append(unmatched)
            continue

        plan_by_zone: dict[str, list[InternalRowState]] = {}
        for plan in plans:
            pz = _normalize_zone(plan.zone_or_level)
            plan_by_zone.setdefault(pz, []).append(plan)

        zoned_scheds: dict[str, list[InternalRowState]] = {}
        blank_scheds: list[InternalRowState] = []
        for sched in scheds:
            sz = _normalize_zone(sched.zone_or_level)
            if sz:
                zoned_scheds.setdefault(sz, []).append(sched)
            else:
                blank_scheds.append(sched)

        matched_plan_zones: set[str] = set()
        matched_sched_ids: set[int] = set()
        used_base_sched_id: set[str] = set()

        # 1. Exact non-empty zone matches
        for sz, sz_scheds in zoned_scheds.items():
            if sz in plan_by_zone:
                primary_sched = sz_scheds[0]
                matched_sched_ids.add(id(primary_sched))
                matched_plan_zones.add(sz)
                rid = _next_unique_row_id(primary_sched.row_id, seen_ids)
                used_base_sched_id.add(primary_sched.row_id)
                output.append(_merge_schedule_with_plans(primary_sched, plan_by_zone[sz], rid, warnings))

        # 2. Blank-zone plans link to blank-zone schedule (or unambiguous single zoned schedule)
        if "" in plan_by_zone:
            if blank_scheds:
                primary_sched = blank_scheds[0]
                matched_sched_ids.add(id(primary_sched))
                matched_plan_zones.add("")
                base_rid = (
                    f"{primary_sched.row_id}__zone_unassigned"
                    if primary_sched.row_id in used_base_sched_id
                    else primary_sched.row_id
                )
                rid = _next_unique_row_id(base_rid, seen_ids)
                used_base_sched_id.add(primary_sched.row_id)
                output.append(_merge_schedule_with_plans(primary_sched, plan_by_zone[""], rid, warnings))
            elif len(zoned_scheds) == 1:
                only_sched = next(iter(zoned_scheds.values()))[0]
                if id(only_sched) not in matched_sched_ids:
                    matched_sched_ids.add(id(only_sched))
                    matched_plan_zones.add("")
                    rid = _next_unique_row_id(only_sched.row_id, seen_ids)
                    used_base_sched_id.add(only_sched.row_id)
                    output.append(_merge_schedule_with_plans(only_sched, plan_by_zone[""], rid, warnings))

        # 3. Blank-zone schedule links separately to each remaining zoned plan (preserving distinct zones)
        if blank_scheds:
            template_sched = blank_scheds[0]
            remaining_zones = [pz for pz in plan_by_zone if pz and pz not in matched_plan_zones]
            for idx, pz in enumerate(remaining_zones, start=1):
                matched_sched_ids.add(id(template_sched))
                matched_plan_zones.add(pz)
                base_rid = (
                    template_sched.row_id
                    if template_sched.row_id not in used_base_sched_id and idx == 1
                    else f"{template_sched.row_id}__zone_{idx}"
                )
                rid = _next_unique_row_id(base_rid, seen_ids)
                used_base_sched_id.add(template_sched.row_id)
                output.append(_merge_schedule_with_plans(template_sched, plan_by_zone[pz], rid, warnings))

        # 4. Unmatched schedules (including conflicting non-empty zones)
        unmatched_plan_zones = [pz for pz in plan_by_zone if pz not in matched_plan_zones]
        for sched in scheds:
            if id(sched) not in matched_sched_ids:
                unmatched = _mark_unmatched_schedule(sched, seen_ids)
                if unmatched_plan_zones and sched.zone_or_level.strip():
                    warnings.append(
                        f"Zone mismatch for {unmatched.element_type.value} {unmatched.mark}: "
                        f"schedule zone {sched.zone_or_level!r} did not match plan zones {unmatched_plan_zones}."
                    )
                else:
                    warnings.append(
                        f"Unmatched schedule row {unmatched.row_id} ({unmatched.element_type.value} {unmatched.mark})."
                    )
                output.append(unmatched)

        # 5. Unmatched plans
        for pz, p_group in plan_by_zone.items():
            if pz not in matched_plan_zones:
                for plan in p_group:
                    unmatched = _mark_unmatched_plan(plan, seen_ids)
                    warnings.append(
                        f"Unmatched plan tag row {unmatched.row_id} ({unmatched.element_type.value} {unmatched.mark}, zone={plan.zone_or_level!r})."
                    )
                    output.append(unmatched)

    output.extend(passthrough_rows)
    return output, warnings


def normalize_stage2a(
    rows: list[InternalRowState],
    sheet_defaults: dict[tuple[str, int], dict[str, str]] | None = None,
) -> tuple[list[InternalRowState], dict[str, str], list[str]]:
    """Run all Stage 2A cross-file normalization passes in deterministic order."""
    expanded = expand_grouped_marks(rows)
    split_rows = split_bay_sizes(expanded)
    unit_votes = detect_document_unit(split_rows, sheet_defaults=sheet_defaults)
    resolved_rows, resolve_warnings = resolve_conditional_and_dual_units(
        split_rows, sheet_defaults=sheet_defaults
    )
    linked_rows, link_warnings = link_cross_document_rows(resolved_rows)
    return linked_rows, unit_votes, [*resolve_warnings, *link_warnings]
