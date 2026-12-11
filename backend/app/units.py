"""Unit-preserving dimension parsers and formatters for Stages 0-3.

This module intentionally stays isolated from calc_verifier.py.
"""

from __future__ import annotations

import math
import re
from pydantic import BaseModel

_FT_TO_M: float = 0.3048
_IN_TO_M: float = 0.0254
_MM_PER_M: float = 1000.0
_CM_PER_M: float = 100.0

_PAREN_PAIR_RE = re.compile(r"""^\s*(.+?)\s*\(([^()]+)\)\s*$""")
_MULTI_DIM_SPLIT_RE = re.compile(r"""\s*(?:\u00d7|[xX*])\s*""")

_DETECT_MM_RE = re.compile(r"""\d\s*mm\b""", re.IGNORECASE)
_DETECT_CM_RE = re.compile(r"""\d\s*cm\b""", re.IGNORECASE)
_DETECT_M_RE = re.compile(r"""\d\s*m\b""", re.IGNORECASE)
_DETECT_FT_IN_RE = re.compile(
    r"""(?:\d\s*(?:['"]|ft\b|feet\b|foot\b|in\b|inch\b|inches\b))""",
    re.IGNORECASE,
)

_FT_IN_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(?:'|ft|feet|foot)\s*(?:[-\s]*(\d+(?:\.\d+)?(?:\s*[-\s]\s*\d+\s*/\s*\d+)?|\d+\s*/\s*\d+)\s*(?:"|in|inch|inches)?)?\s*$""",
    re.IGNORECASE,
)
_IN_ONLY_RE = re.compile(
    r"""^\s*([+-]?(?:\d+(?:\.\d+)?(?:\s*[-\s]\s*\d+\s*/\s*\d+)?|\d+\s*/\s*\d+))\s*(?:"|in|inch|inches)\s*$""",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"""^\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)\s*$""",
    re.IGNORECASE,
)
_PLAIN_NUM_RE = re.compile(r"""^\s*([+-]?\d+(?:\.\d+)?)\s*$""")

_MIXED_FRAC_RE = re.compile(r"""^\s*([+-]?\d+)\s*[-\s]\s*(\d+)\s*/\s*(\d+)\s*$""")
_SIMPLE_FRAC_RE = re.compile(r"""^\s*([+-]?\d+)\s*/\s*(\d+)\s*$""")


class ParsedDimension(BaseModel):
    """Parsed dimension preserving its native unit alongside SI meter/mm values."""

    raw: str
    value_m: float
    value_mm: float
    unit: str
    is_valid: bool
    needs_review: bool


def _normalize_text(raw: str) -> str:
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


def _invalid_dimension(raw: str, unit: str = "") -> ParsedDimension:
    return ParsedDimension(
        raw=raw,
        value_m=0.0,
        value_mm=0.0,
        unit=unit,
        is_valid=False,
        needs_review=True,
    )


def _make_valid_dimension(raw: str, value_m: float, unit: str, needs_review: bool = False) -> ParsedDimension:
    if not math.isfinite(value_m) or value_m <= 0.0:
        return _invalid_dimension(raw)
    clean_m = round(value_m, 9)
    clean_mm = round(value_m * _MM_PER_M, 6)
    return ParsedDimension(
        raw=raw,
        value_m=clean_m,
        value_mm=clean_mm,
        unit=unit,
        is_valid=True,
        needs_review=needs_review,
    )


def _parse_fraction_or_float(token: str) -> float | None:
    text = token.strip()
    if not text:
        return None
    m_mixed = _MIXED_FRAC_RE.match(text)
    if m_mixed:
        whole = int(m_mixed.group(1))
        num = int(m_mixed.group(2))
        den = int(m_mixed.group(3))
        if den == 0:
            return None
        sign = -1.0 if text.lstrip().startswith("-") else 1.0
        return float(whole) + sign * (num / den)

    m_frac = _SIMPLE_FRAC_RE.match(text)
    if m_frac:
        num = int(m_frac.group(1))
        den = int(m_frac.group(2))
        if den == 0:
            return None
        return num / den

    try:
        val = float(text)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _detect_tag_in_fragment(normalized: str) -> str | None:
    # Check mm and cm before m so "mm" / "cm" never match trailing "m".
    if _DETECT_MM_RE.search(normalized):
        return "mm"
    if _DETECT_CM_RE.search(normalized):
        return "cm"
    if _DETECT_FT_IN_RE.search(normalized):
        return "ft_in"
    if _DETECT_M_RE.search(normalized):
        return "m"
    return None


def detect_unit_tag(raw: str) -> str | None:
    """Detect explicit unit tag ('ft_in', 'mm', 'cm', 'm') in a raw dimension string."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    normalized = _normalize_text(raw)
    # Prefer the primary expression before any parenthetical dual-unit annotation.
    m_paren = _PAREN_PAIR_RE.match(normalized)
    if m_paren:
        primary_tag = _detect_tag_in_fragment(m_paren.group(1))
        if primary_tag is not None:
            return primary_tag
    return _detect_tag_in_fragment(normalized)


def _normalize_unit_hint(unit_hint: str) -> str:
    return unit_hint.strip().lower().replace("-", "_").replace("/", "_").replace(" ", "_")


def _convert_bare_value(value: float, unit_hint: str) -> tuple[float, str] | None:
    unit = _normalize_unit_hint(unit_hint)
    if unit == "mm":
        return value / _MM_PER_M, "mm"
    if unit == "cm":
        return value / _CM_PER_M, "cm"
    if unit == "m":
        return value, "m"
    if unit in {"ft_in", "in", "inch", "inches"}:
        return value * _IN_TO_M, "ft_in"
    if unit in {"ft", "feet", "foot"}:
        return value * _FT_TO_M, "ft_in"
    return None


def parse_dimension_preserving_unit(raw: str, default_unit: str | None = None) -> ParsedDimension:
    """Parse a dimension string while preserving its native unit.

    Bare numbers inherit `default_unit` when provided; otherwise they return
    `is_valid=False, needs_review=True` rather than guessing scale silently.
    """
    if not isinstance(raw, str) or not raw.strip():
        return _invalid_dimension(raw if isinstance(raw, str) else "")

    normalized = _normalize_text(raw)
    if normalized.lstrip().startswith("-"):
        return _invalid_dimension(raw)

    m_ft_in = _FT_IN_RE.match(normalized)
    if m_ft_in:
        feet = _parse_fraction_or_float(m_ft_in.group(1))
        if feet is None or feet < 0.0:
            return _invalid_dimension(raw)
        inches = 0.0
        if m_ft_in.group(2) is not None:
            inches_parsed = _parse_fraction_or_float(m_ft_in.group(2))
            if inches_parsed is None or inches_parsed < 0.0:
                return _invalid_dimension(raw)
            inches = inches_parsed
        return _make_valid_dimension(raw, feet * _FT_TO_M + inches * _IN_TO_M, "ft_in")

    m_in = _IN_ONLY_RE.match(normalized)
    if m_in:
        inches = _parse_fraction_or_float(m_in.group(1))
        if inches is None:
            return _invalid_dimension(raw)
        return _make_valid_dimension(raw, inches * _IN_TO_M, "ft_in")

    m_metric = _METRIC_RE.match(normalized)
    if m_metric:
        num = _parse_fraction_or_float(m_metric.group(1))
        if num is None:
            return _invalid_dimension(raw)
        unit_tok = m_metric.group(2).lower()
        converted = _convert_bare_value(num, unit_tok)
        if converted is None:
            return _invalid_dimension(raw)
        return _make_valid_dimension(raw, converted[0], converted[1])

    m_plain = _PLAIN_NUM_RE.match(normalized)
    if m_plain and default_unit is not None:
        num = _parse_fraction_or_float(m_plain.group(1))
        if num is None:
            return _invalid_dimension(raw)
        converted = _convert_bare_value(num, default_unit)
        if converted is None:
            return _invalid_dimension(raw)
        return _make_valid_dimension(raw, converted[0], converted[1])

    return _invalid_dimension(raw)


def _parse_dim_group(group_text: str, inferred_unit: str | None = None) -> list[ParsedDimension]:
    parts = [p.strip() for p in _MULTI_DIM_SPLIT_RE.split(group_text) if p.strip()]
    if not parts:
        return []

    explicit_units = [detect_unit_tag(part) for part in parts]
    non_null_units = [u for u in explicit_units if u is not None]
    group_default = non_null_units[-1] if non_null_units else inferred_unit

    return [
        parse_dimension_preserving_unit(part, default_unit=group_default)
        for part in parts
    ]


def _dimensions_agree(a: ParsedDimension, b: ParsedDimension) -> bool:
    if not (a.is_valid and b.is_valid):
        return False
    diff_mm = abs(a.value_mm - b.value_mm)
    max_mm = max(a.value_mm, b.value_mm)
    return diff_mm <= max(15.0, 0.05 * max_mm)


def parse_dual_unit_cell(raw: str) -> list[ParsedDimension]:
    """Parse multi-dimension and/or dual-unit cells such as '230x450 (9\"x18\")'.

    Returns the primary list of parsed dimensions. When a parenthetical secondary
    unit representation is present, bare primary values infer their scale if
    consistent and are flagged `needs_review=True` if the two representations disagree.
    """
    if not isinstance(raw, str) or not raw.strip():
        return []

    normalized = _normalize_text(raw)
    m_paren = _PAREN_PAIR_RE.match(normalized)
    if not m_paren:
        return _parse_dim_group(normalized)

    primary_text = m_paren.group(1).strip()
    secondary_text = m_paren.group(2).strip()

    secondary = _parse_dim_group(secondary_text)
    primary = _parse_dim_group(primary_text)

    if primary and all(d.is_valid for d in primary) and secondary and all(not d.is_valid for d in secondary):
        prim_unit = primary[0].unit
        candidates = ("mm", "cm", "m") if prim_unit == "ft_in" else ("ft_in", "mm", "cm", "m")
        for cand in candidates:
            trial = _parse_dim_group(secondary_text, inferred_unit=cand)
            if len(trial) == len(primary) and all(_dimensions_agree(p, s) for p, s in zip(primary, trial)):
                secondary = trial
                break

    if primary and all(not d.is_valid for d in primary) and secondary and all(d.is_valid for d in secondary):
        sec_unit = secondary[0].unit
        candidates = ("mm", "cm", "m") if sec_unit == "ft_in" else ("ft_in", "mm", "cm", "m")
        matched_primary: list[ParsedDimension] | None = None
        for cand in candidates:
            trial = _parse_dim_group(primary_text, inferred_unit=cand)
            if len(trial) == len(secondary) and all(_dimensions_agree(p, s) for p, s in zip(trial, secondary)):
                matched_primary = trial
                break

        if matched_primary is not None:
            return matched_primary

        # Secondary disagreed with all candidate scales; fall back to mm/ft_in and mark review.
        fallback_unit = "mm" if sec_unit == "ft_in" else "ft_in"
        primary = _parse_dim_group(primary_text, inferred_unit=fallback_unit)
        return [d.model_copy(update={"needs_review": True}) for d in primary]

    if not secondary or len(primary) != len(secondary) or not all(
        _dimensions_agree(p, s) for p, s in zip(primary, secondary)
    ):
        return [d.model_copy(update={"needs_review": True}) for d in primary]

    return primary


def _format_decimal(value: float, max_decimals: int = 4) -> str:
    formatted = f"{value:.{max_decimals}f}".rstrip("0").rstrip(".")
    return "0" if formatted in {"", "-0"} else formatted


def _format_inches_value(inches: float) -> str:
    whole = int(math.floor(inches + 1e-9))
    frac = inches - whole
    if frac < 1e-4:
        return str(whole)

    sixteenths = round(frac * 16.0)
    if abs(frac - sixteenths / 16.0) < 1e-4:
        if sixteenths == 16:
            return str(whole + 1)
        if sixteenths == 0:
            return str(whole)
        divisor = math.gcd(sixteenths, 16)
        num = sixteenths // divisor
        den = 16 // divisor
        return f"{whole} {num}/{den}" if whole > 0 else f"{num}/{den}"

    return _format_decimal(inches, max_decimals=2)


def format_in_unit(value_m: float, target_unit: str) -> str:
    """Format a length in meters into the requested target unit."""
    if not math.isfinite(value_m) or value_m < 0.0:
        raise ValueError(f"value_m must be finite and >= 0, got {value_m!r}")

    unit = _normalize_unit_hint(target_unit)
    if unit == "mm":
        return f"{_format_decimal(value_m * _MM_PER_M, max_decimals=3)} mm"
    if unit == "cm":
        return f"{_format_decimal(value_m * _CM_PER_M, max_decimals=3)} cm"
    if unit == "m":
        return f"{_format_decimal(value_m, max_decimals=4)} m"
    if unit == "ft":
        return f"{_format_decimal(value_m / _FT_TO_M, max_decimals=3)} ft"
    if unit == "in":
        return f'{_format_inches_value(value_m / _IN_TO_M)}"'
    if unit == "ft_in":
        total_inches = value_m / _IN_TO_M
        feet = int(math.floor(total_inches / 12.0 + 1e-9))
        rem_inches = max(0.0, total_inches - feet * 12.0)
        rem_str = "0" if rem_inches >= 12.0 - 1e-4 else _format_inches_value(rem_inches)
        if rem_inches >= 12.0 - 1e-4 or rem_str == "12":
            feet += 1
            rem_str = "0"
        if feet == 0:
            return f'{rem_str}"'
        return f"{feet}'-{rem_str}\""

    raise ValueError(f"Unsupported target_unit: {target_unit!r}")
