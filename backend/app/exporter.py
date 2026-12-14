"""Stage 5 Exporters: A4 Commercial PDF, BBS/BOQ/Takeoff CSVs, PNG Audit Overlays, and .cqoffline.json."""

from __future__ import annotations

import csv
import dataclasses
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

import cv2
import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.boq_engine import (
    BoqResult,
    MemberInput,
    MixConfig,
    parse_length_to_meters,
    round_half_up,
    snap_diameter_mm,
)
from app.calc_verifier import BaselineVerificationReport
from app.calculator_ai import AdvisoryReport, generate_advisory_report
from app.manual_review import (
    ManualEditAuditEntry,
    ManualSignOffRecord,
    export_review_csv,
    verify_signoff_gate,
)
from app.models import InternalRowState, NormalizedPage, StatusFlag

CQOFFLINE_SCHEMA_VERSION: str = "1.0"

_DIM_M_FIELDS: tuple[str, ...] = (
    "lx_m",
    "ly_m",
    "thickness_m",
    "drop_depth_m",
    "wall_thick_m",
    "main_spacing_m",
    "dist_spacing_m",
    "top_extra_spacing_m",
    "width_m",
    "depth_m",
    "length_m",
    "height_m",
    "slab_thickness_m",
    "stirrup_spacing_m",
    "tie_conf_spacing_m",
    "tie_unconf_spacing_m",
    "breadth_m",
    "edge_depth_m",
    "total_depth_m",
    "col_width_m",
    "col_depth_m",
    "bar_x_spacing_m",
    "bar_y_spacing_m",
    "starter_foot_hook_m",
    "run_m",
    "rise_m",
    "waist_thickness_m",
    "tread_m",
    "riser_m",
    "landing_length_m",
    "landing_spacing_m",
    "vert_spacing_m",
    "horiz_spacing_m",
    "boundary_zone_length_m",
    "boundary_tie_spacing_m",
)

_DIA_MM_FIELDS: tuple[str, ...] = (
    "chair_dia_mm",
    "main_bar_dia_mm",
    "dist_bar_dia_mm",
    "top_extra_dia_mm",
    "top_bar_dia_mm",
    "bottom_bar_dia_mm",
    "extra_bar_dia_mm",
    "stirrup_dia_mm",
    "primary_bar_dia_mm",
    "secondary_bar_dia_mm",
    "tie_dia_mm",
    "bar_x_dia_mm",
    "bar_y_dia_mm",
    "starter_dia_mm",
    "landing_bar_dia_mm",
    "vert_bar_dia_mm",
    "horiz_bar_dia_mm",
    "boundary_bar_dia_mm",
    "boundary_tie_dia_mm",
)

_INT_FIELDS: tuple[str, ...] = (
    "cranks_per_bar",
    "bends_90_per_bar",
    "top_extra_sides",
    "top_bar_count",
    "bottom_bar_count",
    "extra_bar_count",
    "stirrup_legs",
    "primary_bar_count",
    "secondary_bar_count",
    "starter_count",
    "num_steps",
    "num_landings",
    "boundary_bar_count",
)


_FATAL_BOQ_WARNINGS: frozenset[str] = frozenset(
    {
        "INVALID_DIMENSION",
        "NON_POSITIVE_QTY",
        "INVALID_SPACING_OR_DIA",
    }
)


class Stage5ExportBlockedError(RuntimeError):
    """Raised when Stage 5 export is attempted without valid sign-off and baseline unlock."""


def assert_stage5_unlocked(
    rows: list[InternalRowState],
    signoff: ManualSignOffRecord | None,
    baseline_report: BaselineVerificationReport | None,
    boq_result: BoqResult | None = None,
) -> None:
    """Enforce Stage 3 SHA-256 sign-off, Stage 4C baseline unlock, and fatal BOQ checks."""
    if signoff is None:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: missing Stage 3 manual sign-off record."
        )
    if not signoff.is_valid:
        reason = signoff.invalidated_reason or "SIGNOFF_INVALIDATED"
        raise Stage5ExportBlockedError(
            f"Stage 5 export blocked: Stage 3 sign-off is invalid ({reason})."
        )
    if baseline_report is None:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: missing Stage 4C baseline verification report."
        )
    if not baseline_report.passed or not baseline_report.stage5_unlocked:
        raise Stage5ExportBlockedError(
            "Stage 5 export blocked: Stage 4C baseline verification has not unlocked Stage 5."
        )

    gate_ok, gate_reason = verify_signoff_gate(rows, signoff)
    if not gate_ok:
        raise Stage5ExportBlockedError(
            f"Stage 5 export blocked: Stage 3 sign-off gate failed ({gate_reason})."
        )

    if boq_result is not None:
        seen_fatal: list[str] = []
        for w in boq_result.warnings:
            if w in _FATAL_BOQ_WARNINGS and w not in seen_fatal:
                seen_fatal.append(w)
        for member in boq_result.members:
            for w in member.warnings:
                if w in _FATAL_BOQ_WARNINGS and w not in seen_fatal:
                    seen_fatal.append(w)
        if seen_fatal:
            raise Stage5ExportBlockedError(
                f"Stage 5 export blocked: fatal BOQ geometry/input warnings {seen_fatal}."
            )


def _safe_slug(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "").strip()).strip("._-")
    return cleaned or fallback


def _fmt_float(val: float, decimals: int) -> str:
    rounded = round_half_up(float(val), decimals)
    return f"{rounded:.{decimals}f}"


def _coerce_spacing_or_dim_m(raw: float | str | int | None) -> float:
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0.0 else 0.0
    return parse_length_to_meters(raw)


def _coerce_dia_mm(raw: float | int | str | None) -> int:
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val <= 0.0:
            return 0
        return snap_diameter_mm(val)
    cleaned = re.sub(r"\s*mm\s*$", "", str(raw).strip(), flags=re.IGNORECASE)
    return snap_diameter_mm(cleaned)


def _coerce_qty(raw: float | int | None) -> int | float:
    if raw is None or isinstance(raw, bool):
        return 0
    val = float(raw)
    if not math.isfinite(val) or val <= 0.0:
        return 0
    if abs(val - round(val)) < 1e-9:
        return int(round(val))
    return val


def render_bbs_csv(boq_result: BoqResult, output_path: Path | str) -> Path:
    """Write deterministic Bar Bending Schedule (BBS) CSV across all members."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "member_id",
        "bar_mark",
        "dia_mm",
        "bar_count",
        "cut_length_m",
        "laps_per_bar",
        "total_length_m",
        "weight_kg",
    ]
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for member in boq_result.members:
            for line in member.bbs_lines:
                writer.writerow(
                    {
                        "member_id": member.id,
                        "bar_mark": line.mark,
                        "dia_mm": int(line.dia_mm),
                        "bar_count": int(line.count),
                        "cut_length_m": _fmt_float(line.cut_length_m, 2),
                        "laps_per_bar": int(line.laps_per_bar),
                        "total_length_m": _fmt_float(line.total_length_m, 2),
                        "weight_kg": _fmt_float(line.weight_kg, 2),
                    }
                )
    return out


def render_boq_csv(boq_result: BoqResult, output_path: Path | str) -> Path:
    """Write deterministic procurement BOQ CSV (materials, bar summary, and member totals)."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    mat = boq_result.materials
    fieldnames = ["section", "item", "specification", "quantity", "unit", "notes"]
    rows_to_write: list[dict[str, str]] = [
        {
            "section": "MATERIALS",
            "item": "Net Wet Concrete Volume",
            "specification": "RCC Net Volume",
            "quantity": _fmt_float(mat.net_wet_m3, 4),
            "unit": "m3",
            "notes": "",
        },
        {
            "section": "MATERIALS",
            "item": "Gross Wet Concrete Volume",
            "specification": "Includes Wastage Allowance",
            "quantity": _fmt_float(mat.gross_wet_m3, 4),
            "unit": "m3",
            "notes": f"{_fmt_float(mat.gross_wet_cuft, 4)} cu.ft | {_fmt_float(mat.gross_wet_brass, 4)} brass",
        },
        {
            "section": "MATERIALS",
            "item": "Dry Concrete Volume",
            "specification": "Factor 1.54",
            "quantity": _fmt_float(mat.dry_vol_m3, 4),
            "unit": "m3",
            "notes": "",
        },
        {
            "section": "MATERIALS",
            "item": "Cement (Bags)",
            "specification": "50 kg / bag (0.035 m3)",
            "quantity": _fmt_float(mat.cement_bags, 2),
            "unit": "bags",
            "notes": f"{_fmt_float(mat.cement_kg, 2)} kg | {_fmt_float(mat.cement_m3, 4)} m3",
        },
        {
            "section": "MATERIALS",
            "item": "Fine Aggregate (Sand)",
            "specification": "1600 kg/m3",
            "quantity": _fmt_float(mat.sand_m3, 4),
            "unit": "m3",
            "notes": f"{_fmt_float(mat.sand_kg, 2)} kg | {_fmt_float(mat.sand_cuft, 4)} cu.ft | {_fmt_float(mat.sand_brass, 4)} brass",
        },
        {
            "section": "MATERIALS",
            "item": "Coarse Aggregate (Total)",
            "specification": "1500 kg/m3",
            "quantity": _fmt_float(mat.agg_total_m3, 4),
            "unit": "m3",
            "notes": f"{_fmt_float(mat.agg_kg, 2)} kg",
        },
        {
            "section": "MATERIALS",
            "item": "Coarse Aggregate (20mm)",
            "specification": "20mm Graded Metal",
            "quantity": _fmt_float(mat.agg_20mm_m3, 4),
            "unit": "m3",
            "notes": f"{_fmt_float(mat.agg_20mm_kg, 2)} kg",
        },
        {
            "section": "MATERIALS",
            "item": "Coarse Aggregate (10mm)",
            "specification": "10mm Graded Metal",
            "quantity": _fmt_float(mat.agg_10mm_m3, 4),
            "unit": "m3",
            "notes": f"{_fmt_float(mat.agg_10mm_kg, 2)} kg",
        },
        {
            "section": "MATERIALS",
            "item": "Total Net Steel",
            "specification": "All Bar Diameters",
            "quantity": _fmt_float(boq_result.total_net_steel_kg, 2),
            "unit": "kg",
            "notes": f"{_fmt_float(boq_result.total_net_steel_kg / 1000.0, 4)} MT",
        },
        {
            "section": "MATERIALS",
            "item": "Binding Wire",
            "specification": "11 kg / MT Steel",
            "quantity": _fmt_float(boq_result.total_binding_wire_kg, 2),
            "unit": "kg",
            "notes": "",
        },
    ]

    for bar in boq_result.bar_summary:
        rows_to_write.append(
            {
                "section": "BAR_SUMMARY",
                "item": f"Rebar {bar.dia_mm}mm",
                "specification": f"12m Bars: {bar.bars_12m} | Bundles: {bar.bundles}",
                "quantity": _fmt_float(bar.weight_kg, 2),
                "unit": "kg",
                "notes": f"total_length_m={_fmt_float(bar.total_length_m, 2)}",
            }
        )

    for mem in boq_result.members:
        rows_to_write.append(
            {
                "section": "MEMBER",
                "item": mem.id,
                "specification": f"Steel: {_fmt_float(mem.steel_kg, 2)} kg ({_fmt_float(mem.steel_intensity_kg_m3, 2)} kg/m3)",
                "quantity": _fmt_float(mem.net_wet_m3, 4),
                "unit": "m3",
                "notes": "; ".join(mem.warnings),
            }
        )

    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_to_write)
    return out


def _pdf_table_style(header_bg: colors.Color = colors.HexColor("#1F3A5F")) -> TableStyle:
    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), header_bg),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8.5),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 1), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
    )


def render_boq_pdf(
    boq_result: BoqResult,
    project_meta: dict[str, Any],
    signoff: ManualSignOffRecord,
    baseline_report: BaselineVerificationReport,
    output_path: Path | str,
) -> Path:
    """Render a commercial A4 procurement BOQ and BBS summary PDF using ReportLab."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CQTitle",
        parent=styles["Heading1"],
        fontSize=15,
        leading=19,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "CQSubtitle",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#475569"),
        spaceAfter=10,
    )
    section_style = ParagraphStyle(
        "CQSection",
        parent=styles["Heading2"],
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#1F3A5F"),
        spaceBefore=8,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "CQBody",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#1E293B"),
    )

    meta = dict(project_meta or {})
    project_name = str(meta.get("project_name") or meta.get("title") or "CivilQuant Structural Takeoff")
    job_id = str(meta.get("job_id") or signoff.job_id or "job")
    client_name = str(meta.get("client") or "-")
    location = str(meta.get("location") or "-")
    concrete_grade = str(meta.get("concrete_grade") or "-")
    steel_grade = str(meta.get("steel_grade") or "-")
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"CivilQuant BOQ - {project_name}",
    )
    avail_w = A4[0] - 28 * mm
    elements: list[Any] = []

    elements.append(Paragraph(_xml_escape(f"CivilQuant Commercial BOQ & Bar Summary: {project_name}"), title_style))
    elements.append(
        Paragraph(
            _xml_escape(
                f"Standards: IS 456:2000 | IS 2502:1963 | IS 13920:2016 | IS 1200 Part II   |   Generated: {generated_at}"
            ),
            subtitle_style,
        )
    )

    # Project Metadata & Sign-Off Stamp
    elements.append(Paragraph("1. Project Metadata & Cryptographic Sign-Off Stamp", section_style))
    meta_rows = [
        ["Field", "Value", "Verification Gate", "Status / Value"],
        ["Project Name", project_name, "Signed By", signoff.signed_by],
        ["Job ID", job_id, "Sign-Off ID", signoff.signoff_id],
        ["Client / Location", f"{client_name} / {location}", "Snapshot SHA-256", signoff.snapshot_sha256],
        [
            "Default Grades",
            f"Concrete: {concrete_grade} | Steel: {steel_grade}",
            "Baseline Unlocked",
            f"passed={baseline_report.passed} | stage5_unlocked={baseline_report.stage5_unlocked} | members={baseline_report.checked_members}",
        ],
    ]
    meta_table = Table(
        [
            [Paragraph(_xml_escape(str(c)), body_style) for c in row]
            if idx > 0
            else row
            for idx, row in enumerate(meta_rows)
        ],
        colWidths=[avail_w * 0.16, avail_w * 0.30, avail_w * 0.18, avail_w * 0.36],
        repeatRows=1,
    )
    meta_table.setStyle(_pdf_table_style())
    elements.append(meta_table)
    elements.append(Spacer(1, 6))

    # Concrete & Aggregate Procurement Quantities
    elements.append(Paragraph("2. Concrete & Aggregate Procurement Quantities", section_style))
    mat = boq_result.materials
    mat_rows = [
        ["Material / Metric", "Primary Qty", "Unit", "Secondary / Commercial Conversion"],
        ["Net Wet Concrete", _fmt_float(mat.net_wet_m3, 4), "m3", "Theoretical structural volume"],
        [
            "Gross Wet Concrete",
            _fmt_float(mat.gross_wet_m3, 4),
            "m3",
            f"{_fmt_float(mat.gross_wet_cuft, 4)} cu.ft | {_fmt_float(mat.gross_wet_brass, 4)} brass",
        ],
        ["Dry Concrete Volume", _fmt_float(mat.dry_vol_m3, 4), "m3", "Dry factor 1.54 applied"],
        [
            "Cement",
            _fmt_float(mat.cement_bags, 2),
            "bags",
            f"{_fmt_float(mat.cement_kg, 2)} kg | {_fmt_float(mat.cement_m3, 4)} m3",
        ],
        [
            "Fine Aggregate (Sand)",
            _fmt_float(mat.sand_m3, 4),
            "m3",
            f"{_fmt_float(mat.sand_kg, 2)} kg | {_fmt_float(mat.sand_cuft, 4)} cu.ft | {_fmt_float(mat.sand_brass, 4)} brass",
        ],
        [
            "Coarse Aggregate (Total)",
            _fmt_float(mat.agg_total_m3, 4),
            "m3",
            f"{_fmt_float(mat.agg_kg, 2)} kg",
        ],
        [
            "Coarse Aggregate (20mm / 10mm)",
            f"{_fmt_float(mat.agg_20mm_m3, 4)} / {_fmt_float(mat.agg_10mm_m3, 4)}",
            "m3",
            f"20mm: {_fmt_float(mat.agg_20mm_kg, 2)} kg | 10mm: {_fmt_float(mat.agg_10mm_kg, 2)} kg",
        ],
        [
            "Total Net Reinforcement Steel",
            _fmt_float(boq_result.total_net_steel_kg, 2),
            "kg",
            f"{_fmt_float(boq_result.total_net_steel_kg / 1000.0, 4)} MT",
        ],
        [
            "Binding Wire",
            _fmt_float(boq_result.total_binding_wire_kg, 2),
            "kg",
            "11 kg per MT of reinforcement steel",
        ],
    ]
    mat_table = Table(
        mat_rows,
        colWidths=[avail_w * 0.28, avail_w * 0.18, avail_w * 0.10, avail_w * 0.44],
        repeatRows=1,
    )
    mat_table.setStyle(_pdf_table_style())
    elements.append(mat_table)
    elements.append(Spacer(1, 6))

    # Commercial Bar Summary
    elements.append(Paragraph("3. Reinforcement Bar Summary (12m Bars & Commercial Bundles)", section_style))
    bar_rows: list[list[Any]] = [
        ["Diameter (mm)", "Total Length (m)", "Weight (kg)", "12m Bars", "Bundles"]
    ]
    if boq_result.bar_summary:
        for bar in boq_result.bar_summary:
            bar_rows.append(
                [
                    str(bar.dia_mm),
                    _fmt_float(bar.total_length_m, 2),
                    _fmt_float(bar.weight_kg, 2),
                    str(bar.bars_12m),
                    str(bar.bundles),
                ]
            )
    else:
        bar_rows.append(["-", "0.00", "0.00", "0", "0"])
    bar_table = Table(
        bar_rows,
        colWidths=[avail_w * 0.18, avail_w * 0.22, avail_w * 0.22, avail_w * 0.19, avail_w * 0.19],
        repeatRows=1,
    )
    bar_style = _pdf_table_style()
    bar_style.add("ALIGN", (0, 1), (-1, -1), "RIGHT")
    bar_table.setStyle(bar_style)
    elements.append(bar_table)
    elements.append(Spacer(1, 6))

    # Element BOQ Table
    elements.append(Paragraph("4. Element-Wise Structural BOQ", section_style))
    mem_rows: list[list[Any]] = [
        ["Member ID", "Net Concrete (m3)", "Steel Weight (kg)", "Intensity (kg/m3)", "Notes / Warnings"]
    ]
    for mem in boq_result.members:
        mem_rows.append(
            [
                Paragraph(_xml_escape(mem.id), body_style),
                _fmt_float(mem.net_wet_m3, 4),
                _fmt_float(mem.steel_kg, 2),
                _fmt_float(mem.steel_intensity_kg_m3, 2),
                Paragraph(_xml_escape("; ".join(mem.warnings) if mem.warnings else "OK"), body_style),
            ]
        )
    if len(mem_rows) == 1:
        mem_rows.append(["-", "0.0000", "0.00", "0.00", "No members"])
    mem_table = Table(
        mem_rows,
        colWidths=[avail_w * 0.16, avail_w * 0.17, avail_w * 0.17, avail_w * 0.17, avail_w * 0.33],
        repeatRows=1,
    )
    mem_style = _pdf_table_style()
    mem_style.add("ALIGN", (1, 1), (3, -1), "RIGHT")
    mem_table.setStyle(mem_style)
    elements.append(mem_table)
    elements.append(Spacer(1, 6))

    # IS-456 & Baseline Warnings
    elements.append(Paragraph("5. IS-456 Engineering & Baseline Verification Warnings", section_style))
    collected_warnings: list[str] = []
    for w in boq_result.warnings:
        if w not in collected_warnings:
            collected_warnings.append(f"BOQ: {w}")
    for viol in baseline_report.violations:
        msg = f"Baseline [{viol.code}] ({viol.member_id or 'PROJECT'}): {viol.message}"
        if msg not in collected_warnings:
            collected_warnings.append(msg)
    for ack in signoff.acknowledged_warnings:
        msg = f"Acknowledged: {ack}"
        if msg not in collected_warnings:
            collected_warnings.append(msg)
    meta_warns = meta.get("is_code_warnings")
    if isinstance(meta_warns, list):
        for w in meta_warns:
            if isinstance(w, str) and w.strip() and w.strip() not in collected_warnings:
                collected_warnings.append(w.strip())

    if collected_warnings:
        for w in collected_warnings:
            elements.append(Paragraph(_xml_escape(f"- {w}"), body_style))
    else:
        elements.append(
            Paragraph(
                "No IS-456 or baseline violations detected. All member bounds and volume conservation checks passed.",
                body_style,
            )
        )

    doc.build(elements)
    return out


def _serialize_cqoffline_member(member: MemberInput) -> dict[str, Any]:
    """Serialize MemberInput into Spec §5.3.3 typed numeric JSON dict."""
    raw_dict = dataclasses.asdict(member)
    out: dict[str, Any] = {
        "id": str(member.id),
        "member_type": member.member_type.strip().upper(),
        "subtype": str(member.subtype or ""),
        "qty": _coerce_qty(member.qty),
        "concrete_grade": member.concrete_grade,
        "steel_grade": member.steel_grade,
        "chair_rate_per_m2": float(member.chair_rate_per_m2),
        "include_lap": bool(member.include_lap),
    }
    for field_name in _DIM_M_FIELDS:
        out[field_name] = float(round_half_up(_coerce_spacing_or_dim_m(raw_dict[field_name]), 6))
    for field_name in _DIA_MM_FIELDS:
        out[field_name] = int(_coerce_dia_mm(raw_dict[field_name]))
    for field_name in _INT_FIELDS:
        out[field_name] = int(raw_dict[field_name])
    return out


def build_cqoffline_bundle(
    job_id: str,
    project_meta: dict[str, Any],
    mix_config: MixConfig,
    members: list[MemberInput],
    boq_result: BoqResult,
    signoff: ManualSignOffRecord,
) -> dict[str, Any]:
    """Build Spec §5.3.3 `.cqoffline.json` bundle for CivilQuant Offline Android sync."""
    mix_dict = {
        "mode": str(mix_config.mode),
        "concrete_grade": str(mix_config.concrete_grade),
        "steel_grade": str(mix_config.steel_grade),
        "wastage_percent": float(mix_config.wastage_percent),
        "cement_kg_per_m3": float(mix_config.cement_kg_per_m3) if mix_config.cement_kg_per_m3 is not None else None,
        "bags_per_m3": float(mix_config.bags_per_m3) if mix_config.bags_per_m3 is not None else None,
        "fine_agg_fraction": float(mix_config.fine_agg_fraction),
        "fine_agg_ratio": float(mix_config.fine_agg_ratio),
        "coarse_agg_ratio": float(mix_config.coarse_agg_ratio),
        "agg_20mm_ratio": float(mix_config.agg_20mm_ratio),
        "beam_cover_mm": float(mix_config.beam_cover_mm),
    }

    boq_summary = {
        "materials": dataclasses.asdict(boq_result.materials),
        "total_net_steel_kg": float(boq_result.total_net_steel_kg),
        "total_binding_wire_kg": float(boq_result.total_binding_wire_kg),
        "bar_summary": [dataclasses.asdict(b) for b in boq_result.bar_summary],
        "members": [
            {
                "id": m.id,
                "net_wet_m3": float(m.net_wet_m3),
                "steel_kg": float(m.steel_kg),
                "steel_intensity_kg_m3": float(m.steel_intensity_kg_m3),
                "warnings": list(m.warnings),
                "bbs_lines": [dataclasses.asdict(line) for line in m.bbs_lines],
            }
            for m in boq_result.members
        ],
        "warnings": list(boq_result.warnings),
    }

    return {
        "schema_version": CQOFFLINE_SCHEMA_VERSION,
        "job_id": str(job_id),
        "source_snapshot_sha256": signoff.snapshot_sha256,
        "requires_web_resignoff": False,
        "signed_by": signoff.signed_by,
        "signed_at": signoff.signed_at.isoformat(),
        "project_meta": dict(project_meta or {}),
        "mix_config": mix_dict,
        "members": [_serialize_cqoffline_member(m) for m in members],
        "boq_summary": boq_summary,
    }


def _overlay_color(row: InternalRowState) -> tuple[int, int, int]:
    status = row.manual_review_status.strip().upper()
    if status == "EXCLUDED":
        return (130, 130, 130)
    if status == "VERIFIED" and row.status_flag == StatusFlag.OK:
        return (34, 139, 34)
    if status == "NEEDS_HUMAN_REVIEW" or row.status_flag in {
        StatusFlag.REVIEW_UNIT,
        StatusFlag.REVIEW_DIMENSION,
        StatusFlag.REVIEW_GRADE,
        StatusFlag.UNSUPPORTED_FILE,
        StatusFlag.NEEDS_HUMAN_REVIEW,
    }:
        return (0, 69, 255)
    return (200, 110, 0)


def render_audit_overlays(
    rows: list[InternalRowState],
    pages_by_key: dict[tuple[str, int], NormalizedPage],
    output_dir: Path | str,
) -> list[Path]:
    """Render per-page PNG audit overlays with color-coded bounding boxes and row labels."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not pages_by_key:
        return []

    rows_by_page: dict[tuple[str, int], list[InternalRowState]] = {}
    for row in rows:
        rows_by_page.setdefault((row.source_file, row.page_number), []).append(row)

    emitted: list[Path] = []
    used_names: set[str] = set()

    for page_key in sorted(pages_by_key.keys()):
        page = pages_by_key[page_key]
        img: np.ndarray | None = None
        if page.image_path:
            img_path = Path(page.image_path)
            if img_path.is_file():
                img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
        if img is None:
            img = np.full((max(1, page.height_px), max(1, page.width_px), 3), 255, dtype=np.uint8)

        canvas = img.copy()
        h, w = canvas.shape[:2]

        for row in rows_by_page.get(page_key, []):
            if row.bbox_px is None:
                continue
            x0 = max(0, min(w - 1, int(round(row.bbox_px.x0))))
            y0 = max(0, min(h - 1, int(round(row.bbox_px.y0))))
            x1 = max(0, min(w - 1, int(round(row.bbox_px.x1))))
            y1 = max(0, min(h - 1, int(round(row.bbox_px.y1))))
            if x1 <= x0:
                x1 = min(w - 1, x0 + 2)
            if y1 <= y0:
                y1 = min(h - 1, y0 + 2)

            color = _overlay_color(row)
            cv2.rectangle(canvas, (x0, y0), (x1, y1), color, 2)
            label = f"{row.mark or row.row_id} [{row.element_type.value}] {row.manual_review_status}"
            text_y = max(16, y0 - 6)
            cv2.putText(
                canvas,
                label,
                (x0, text_y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                color,
                1,
                cv2.LINE_AA,
            )

        base_stem = _safe_slug(Path(page.source_file).stem, "sheet")
        candidate_name = f"{base_stem}_p{page.page_number}_audit.png"
        counter = 2
        while candidate_name.lower() in used_names:
            candidate_name = f"{base_stem}_p{page.page_number}_{counter}_audit.png"
            counter += 1
        used_names.add(candidate_name.lower())

        out_path = out_dir / candidate_name
        ok = cv2.imwrite(str(out_path), canvas)
        if not ok:
            raise RuntimeError(f"Failed to write audit overlay PNG to {out_path}")
        emitted.append(out_path)

    return emitted


def export_stage5_bundle(
    rows: list[InternalRowState],
    members: list[MemberInput],
    mix_config: MixConfig,
    boq_result: BoqResult,
    signoff: ManualSignOffRecord | None,
    baseline_report: BaselineVerificationReport | None,
    output_dir: Path | str,
    *,
    job_id: str = "job",
    advisory_report: AdvisoryReport | None = None,
    project_meta: dict[str, Any] | None = None,
    audit_entries: list[ManualEditAuditEntry] | None = None,
    pages_by_key: dict[tuple[str, int], NormalizedPage] | None = None,
) -> dict[str, Path]:
    """Export all Stage 5 procurement and audit artifacts after enforcing Stage 3+4C gates."""
    assert_stage5_unlocked(rows, signoff, baseline_report, boq_result=boq_result)
    assert signoff is not None and baseline_report is not None

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = dict(project_meta or {})
    meta.setdefault("job_id", job_id)
    meta.setdefault("concrete_grade", mix_config.concrete_grade)
    meta.setdefault("steel_grade", mix_config.steel_grade)

    effective_advisory = (
        advisory_report
        if advisory_report is not None
        else generate_advisory_report(members, mix_config, boq_result, baseline_report)
    )

    takeoff_csv = export_review_csv(rows, out_dir / "takeoff_verified.csv")
    bbs_csv = render_bbs_csv(boq_result, out_dir / "bbs.csv")
    boq_csv = render_boq_csv(boq_result, out_dir / "boq.csv")
    boq_pdf = render_boq_pdf(boq_result, meta, signoff, baseline_report, out_dir / "boq_report.pdf")

    audit_payload = {
        "job_id": job_id,
        "signoff": signoff.model_dump(mode="json"),
        "row_count": len(rows),
        "active_row_count": sum(1 for r in rows if r.manual_review_status != "EXCLUDED"),
        "excluded_row_count": sum(1 for r in rows if r.manual_review_status == "EXCLUDED"),
        "edit_audit_entries": [entry.model_dump(mode="json") for entry in (audit_entries or [])],
    }
    audit_json = out_dir / "audit.json"
    audit_json.write_text(json.dumps(audit_payload, indent=2, sort_keys=True), encoding="utf-8")

    baseline_report_json = out_dir / "baseline_report.json"
    baseline_report_json.write_text(
        json.dumps(dataclasses.asdict(baseline_report), indent=2, sort_keys=True),
        encoding="utf-8",
    )

    advisory_md = out_dir / "advisory.md"
    advisory_md.write_text(effective_advisory.report_markdown, encoding="utf-8")

    safe_job = _safe_slug(job_id, "project")
    cqoffline_payload = build_cqoffline_bundle(
        job_id=job_id,
        project_meta=meta,
        mix_config=mix_config,
        members=members,
        boq_result=boq_result,
        signoff=signoff,
    )
    cqoffline_json = out_dir / f"{safe_job}.cqoffline.json"
    cqoffline_json.write_text(json.dumps(cqoffline_payload, indent=2), encoding="utf-8")

    overlays_dir = out_dir / "audit_overlays"
    overlays_dir.mkdir(parents=True, exist_ok=True)
    render_audit_overlays(rows, pages_by_key or {}, overlays_dir)

    return {
        "takeoff_csv": takeoff_csv,
        "bbs_csv": bbs_csv,
        "boq_csv": boq_csv,
        "boq_pdf": boq_pdf,
        "audit_json": audit_json,
        "baseline_report_json": baseline_report_json,
        "advisory_md": advisory_md,
        "cqoffline_json": cqoffline_json,
        "overlays_dir": overlays_dir,
    }
