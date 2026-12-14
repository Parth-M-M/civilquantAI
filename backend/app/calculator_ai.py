"""Stage 4D Advisory & Mix Sensitivity Reporter (strictly non-mutating).

Computes deterministic concrete wastage and steel grade sensitivity scenarios via
``calculate_project_boq`` and generates an advisory Markdown memo optionally
enhanced by ``TextJsonGatewayProtocol``. Stage 4D never alters any verified
``BoqResult`` concrete volumes, BBS counts, cut lengths, steel weights, or
bundle counts.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any

from app.boq_engine import (
    BoqResult,
    MemberInput,
    MixConfig,
    calculate_project_boq,
    round_half_up,
)
from app.calc_verifier import BaselineVerificationReport
from app.extractor_vlm import AllAiSlotsFailedError
from app.rebar_parser import TextJsonGatewayProtocol, load_stage4_prompt


@dataclass
class MixSensitivityScenario:
    """Deterministic BOQ comparison snapshot for one wastage or steel-grade variant."""

    scenario_name: str
    wastage_percent: float
    steel_grade: str
    concrete_grade: str
    net_wet_m3: float
    gross_wet_m3: float
    cement_bags: float
    total_net_steel_kg: float
    total_binding_wire_kg: float


@dataclass
class AdvisoryReport:
    """Stage 4D advisory output containing Markdown memo, scenarios, and diagnostics."""

    report_markdown: str
    ai_status: str
    recommendations: list[str] = field(default_factory=list)
    sensitivity_scenarios: list[MixSensitivityScenario] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)


def _normalize_concrete_grade(raw: str | None) -> str:
    cleaned = (raw or "").strip().upper()
    return cleaned or "M20"


def _normalize_steel_grade(raw: str | None) -> str:
    cleaned = (raw or "").strip().replace(" ", "")
    if not cleaned:
        return "Fe415"
    upper = cleaned.upper()
    if upper.startswith("FE"):
        return f"Fe{upper[2:]}"
    return cleaned


def _safe_nonneg_float(raw: Any) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val) and val >= 0.0:
            return val
    return 0.0


def _fmt_num(value: float, min_decimals: int) -> str:
    """Format a float with at least ``min_decimals`` while preserving exact str() precision."""
    if not math.isfinite(value):
        return "0"
    if round(value, min_decimals) == value:
        return f"{value:.{min_decimals}f}"
    return str(value)


def _scenario_from_boq(
    scenario_name: str,
    wastage_percent: float,
    steel_grade: str,
    concrete_grade: str,
    boq: BoqResult,
) -> MixSensitivityScenario:
    return MixSensitivityScenario(
        scenario_name=scenario_name,
        wastage_percent=round_half_up(wastage_percent, 2),
        steel_grade=steel_grade,
        concrete_grade=concrete_grade,
        net_wet_m3=boq.materials.net_wet_m3,
        gross_wet_m3=boq.materials.gross_wet_m3,
        cement_bags=boq.materials.cement_bags,
        total_net_steel_kg=boq.total_net_steel_kg,
        total_binding_wire_kg=boq.total_binding_wire_kg,
    )


def run_mix_sensitivity(
    members: list[MemberInput],
    base_mix: MixConfig,
    wastage_deltas: tuple[float, ...] = (0.0, 2.0, 5.0),
) -> list[MixSensitivityScenario]:
    """Compute deterministic wastage and Fe500-vs-Fe415 steel grade scenarios.

    Never mutates ``members`` or ``base_mix``.
    """
    base_c_grade = _normalize_concrete_grade(base_mix.concrete_grade)
    base_s_grade = _normalize_steel_grade(base_mix.steel_grade)
    base_wastage = _safe_nonneg_float(base_mix.wastage_percent)

    safe_members = [dataclasses.replace(m) for m in members]
    scenarios: list[MixSensitivityScenario] = []

    for raw_delta in wastage_deltas:
        delta = float(raw_delta)
        wastage = max(0.0, base_wastage + delta)
        if abs(delta) < 1e-9:
            label = f"Baseline ({round_half_up(wastage, 2):g}% wastage)"
        elif delta > 0.0:
            label = f"Wastage +{delta:g}% ({round_half_up(wastage, 2):g}%)"
        else:
            label = f"Wastage {delta:g}% ({round_half_up(wastage, 2):g}%)"

        scenario_mix = dataclasses.replace(base_mix, wastage_percent=wastage)
        boq = calculate_project_boq(safe_members, scenario_mix)
        scenarios.append(
            _scenario_from_boq(
                scenario_name=label,
                wastage_percent=wastage,
                steel_grade=base_s_grade,
                concrete_grade=base_c_grade,
                boq=boq,
            )
        )

    upper_steel = base_s_grade.upper()
    if upper_steel == "FE415":
        alt_grades: tuple[str, ...] = ("Fe500",)
    elif upper_steel == "FE500":
        alt_grades = ("Fe415",)
    else:
        alt_grades = ("Fe415", "Fe500")

    for alt_grade in alt_grades:
        alt_mix = dataclasses.replace(
            base_mix,
            steel_grade=alt_grade,
            wastage_percent=base_wastage,
        )
        alt_members = [dataclasses.replace(m, steel_grade=alt_grade) for m in members]
        alt_boq = calculate_project_boq(alt_members, alt_mix)
        scenarios.append(
            _scenario_from_boq(
                scenario_name=f"Steel Grade {alt_grade} (vs {base_s_grade})",
                wastage_percent=base_wastage,
                steel_grade=alt_grade,
                concrete_grade=base_c_grade,
                boq=alt_boq,
            )
        )

    return scenarios


def _build_deterministic_recommendations(
    mix_config: MixConfig,
    boq_result: BoqResult,
    baseline_report: BaselineVerificationReport,
    scenarios: list[MixSensitivityScenario],
) -> list[str]:
    recs: list[str] = []
    base_s = _normalize_steel_grade(mix_config.steel_grade)
    base_w = round_half_up(_safe_nonneg_float(mix_config.wastage_percent), 2)

    same_grade = [s for s in scenarios if s.steel_grade == base_s]
    if len(same_grade) >= 2:
        low_s = min(same_grade, key=lambda s: s.wastage_percent)
        high_s = max(same_grade, key=lambda s: s.wastage_percent)
        bag_delta = round_half_up(high_s.cement_bags - low_s.cement_bags, 2)
        vol_delta = round_half_up(high_s.gross_wet_m3 - low_s.gross_wet_m3, 4)
        recs.append(
            f"Concrete wastage sensitivity ({low_s.wastage_percent:g}% to {high_s.wastage_percent:g}%): "
            f"gross concrete volume increases by {vol_delta:g} m3 (+{bag_delta:g} cement bags)."
        )

    fe415_list = [s for s in scenarios if s.steel_grade == "Fe415"]
    fe500_list = [s for s in scenarios if s.steel_grade == "Fe500"]
    if fe415_list and fe500_list:
        s415 = min(fe415_list, key=lambda s: abs(s.wastage_percent - base_w))
        s500 = min(fe500_list, key=lambda s: abs(s.wastage_percent - base_w))
        steel_diff = round_half_up(s500.total_net_steel_kg - s415.total_net_steel_kg, 2)
        recs.append(
            f"IS 456 development length impact ({base_s} baseline): Fe500 total steel is "
            f"{_fmt_num(s500.total_net_steel_kg, 2)} kg vs Fe415 {_fmt_num(s415.total_net_steel_kg, 2)} kg "
            f"(delta {steel_diff:+g} kg from Ld multiplier)."
        )

    if boq_result.bar_summary:
        total_bars = sum(b.bars_12m for b in boq_result.bar_summary)
        total_bundles = sum(b.bundles for b in boq_result.bar_summary)
        recs.append(
            f"Procurement stock plan: {total_bars} standard 12m bars across {total_bundles} commercial "
            f"bundles plus {_fmt_num(boq_result.total_binding_wire_kg, 2)} kg binding wire."
        )

    if baseline_report.passed and not boq_result.warnings:
        recs.append(
            f"Baseline verification passed across {baseline_report.checked_members} checked member(s) "
            f"with volume conservation verified."
        )
    else:
        recs.append(
            f"Review {len(baseline_report.violations)} baseline violation(s) and "
            f"{len(boq_result.warnings)} BOQ warning(s) before final site procurement."
        )

    return recs


def _build_gateway_payload(
    members: list[MemberInput],
    mix_config: MixConfig,
    boq_result: BoqResult,
    baseline_report: BaselineVerificationReport,
    scenarios: list[MixSensitivityScenario],
) -> dict[str, Any]:
    mat = boq_result.materials
    return {
        "mix_config": {
            "mode": mix_config.mode,
            "concrete_grade": _normalize_concrete_grade(mix_config.concrete_grade),
            "steel_grade": _normalize_steel_grade(mix_config.steel_grade),
            "wastage_percent": _safe_nonneg_float(mix_config.wastage_percent),
        },
        "verified_boq_summary": {
            "net_wet_m3": mat.net_wet_m3,
            "gross_wet_m3": mat.gross_wet_m3,
            "dry_vol_m3": mat.dry_vol_m3,
            "cement_bags": mat.cement_bags,
            "cement_kg": mat.cement_kg,
            "sand_m3": mat.sand_m3,
            "agg_total_m3": mat.agg_total_m3,
            "agg_20mm_m3": mat.agg_20mm_m3,
            "agg_10mm_m3": mat.agg_10mm_m3,
            "total_net_steel_kg": boq_result.total_net_steel_kg,
            "total_binding_wire_kg": boq_result.total_binding_wire_kg,
            "warnings": list(boq_result.warnings),
        },
        "bar_summary": [dataclasses.asdict(b) for b in boq_result.bar_summary],
        "member_count": len(members),
        "members_summary": [
            {
                "id": m.id,
                "net_wet_m3": m.net_wet_m3,
                "steel_kg": m.steel_kg,
                "steel_intensity_kg_m3": m.steel_intensity_kg_m3,
                "warnings": list(m.warnings),
            }
            for m in boq_result.members
        ],
        "baseline_verification": {
            "passed": baseline_report.passed,
            "stage5_unlocked": baseline_report.stage5_unlocked,
            "recalc_passes": baseline_report.recalc_passes,
            "checked_members": baseline_report.checked_members,
            "conservation_passed": baseline_report.conservation_passed,
            "violations_count": len(baseline_report.violations),
        },
        "sensitivity_scenarios": [dataclasses.asdict(s) for s in scenarios],
    }


def _extract_ai_advisory(payload: Any) -> tuple[list[str], str, str | None]:
    """Validate AI advisory JSON; returns ``(recommendations, executive_note, error_msg)``."""
    if not isinstance(payload, dict):
        return [], "", "Invalid AI advisory payload: expected JSON object."

    raw_recs = payload.get("recommendations")
    recs: list[str] = []
    if isinstance(raw_recs, list):
        for item in raw_recs:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in recs:
                    recs.append(cleaned)

    raw_note = payload.get("executive_note")
    note = raw_note.strip() if isinstance(raw_note, str) else ""

    if not recs:
        return [], "", "Invalid AI advisory payload: 'recommendations' contained no usable items."

    return recs, note, None


def _render_markdown_memo(
    mix_config: MixConfig,
    boq_result: BoqResult,
    baseline_report: BaselineVerificationReport,
    scenarios: list[MixSensitivityScenario],
    recommendations: list[str],
    executive_note: str,
    ai_status: str,
    diagnostics: list[str],
) -> str:
    mat = boq_result.materials
    c_grade = _normalize_concrete_grade(mix_config.concrete_grade)
    s_grade = _normalize_steel_grade(mix_config.steel_grade)
    wastage = _safe_nonneg_float(mix_config.wastage_percent)
    verif_label = "PASSED" if baseline_report.passed else "FAILED"

    lines: list[str] = [
        "# CivilQuant Stage 4D Advisory & Mix Sensitivity Report",
        "",
        f"- **Advisory Mode:** `{ai_status}`",
        f"- **Mix Configuration:** `{mix_config.mode}` | Concrete `{c_grade}` | Steel `{s_grade}` | Wastage `{wastage:g}%`",
        f"- **Baseline Verification:** `{verif_label}` (`stage5_unlocked={baseline_report.stage5_unlocked}`, `checked_members={baseline_report.checked_members}`, `conservation_passed={baseline_report.conservation_passed}`)",
        "",
    ]

    if executive_note:
        lines.extend(
            [
                "## Executive Note",
                "",
                executive_note,
                "",
            ]
        )

    lines.extend(
        [
            "## Verified Baseline BOQ Summary",
            "",
            "> All quantities below are strictly deterministic and verified by Stages 4B/4C.",
            "",
            "| Metric | Value | Unit |",
            "| --- | ---: | --- |",
            f"| Net Wet Concrete Volume | {_fmt_num(mat.net_wet_m3, 4)} | m3 |",
            f"| Gross Wet Concrete Volume | {_fmt_num(mat.gross_wet_m3, 4)} | m3 |",
            f"| Dry Concrete Volume | {_fmt_num(mat.dry_vol_m3, 4)} | m3 |",
            f"| Cement | {_fmt_num(mat.cement_bags, 2)} | bags ({_fmt_num(mat.cement_kg, 2)} kg) |",
            f"| Fine Aggregate (Sand) | {_fmt_num(mat.sand_m3, 4)} | m3 ({_fmt_num(mat.sand_kg, 2)} kg) |",
            f"| Coarse Aggregate (Total) | {_fmt_num(mat.agg_total_m3, 4)} | m3 ({_fmt_num(mat.agg_kg, 2)} kg) |",
            f"| Coarse Aggregate (20mm / 10mm) | {_fmt_num(mat.agg_20mm_m3, 4)} / {_fmt_num(mat.agg_10mm_m3, 4)} | m3 |",
            f"| Total Net Steel | {_fmt_num(boq_result.total_net_steel_kg, 2)} | kg |",
            f"| Total Binding Wire | {_fmt_num(boq_result.total_binding_wire_kg, 2)} | kg |",
            "",
        ]
    )

    if boq_result.bar_summary:
        lines.extend(
            [
                "## Commercial Bar & Bundle Summary",
                "",
                "| Diameter (mm) | Total Length (m) | Weight (kg) | 12m Bars | Bundles |",
                "| ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for bar in boq_result.bar_summary:
            lines.append(
                f"| {bar.dia_mm} | {_fmt_num(bar.total_length_m, 2)} | {_fmt_num(bar.weight_kg, 2)} | {bar.bars_12m} | {bar.bundles} |"
            )
        lines.append("")

    if scenarios:
        lines.extend(
            [
                "## Mix & Steel Grade Sensitivity Scenarios",
                "",
                "| Scenario | Wastage (%) | Steel | Concrete | Net Wet (m3) | Gross Wet (m3) | Cement (bags) | Net Steel (kg) | Binding Wire (kg) |",
                "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for sc in scenarios:
            lines.append(
                f"| {sc.scenario_name} | {sc.wastage_percent:g} | {sc.steel_grade} | {sc.concrete_grade} | "
                f"{_fmt_num(sc.net_wet_m3, 4)} | {_fmt_num(sc.gross_wet_m3, 4)} | "
                f"{_fmt_num(sc.cement_bags, 2)} | {_fmt_num(sc.total_net_steel_kg, 2)} | "
                f"{_fmt_num(sc.total_binding_wire_kg, 2)} |"
            )
        lines.append("")

    lines.extend(["## Engineering & Procurement Recommendations", ""])
    for rec in recommendations:
        lines.append(f"- {rec}")
    lines.append("")

    if diagnostics or boq_result.warnings or baseline_report.violations:
        lines.extend(["## Diagnostics & Warnings", ""])
        for diag in diagnostics:
            lines.append(f"- **Diagnostic:** {diag}")
        for warn in boq_result.warnings:
            lines.append(f"- **BOQ Warning:** `{warn}`")
        for viol in baseline_report.violations:
            lines.append(f"- **Baseline Violation ({viol.code}):** {viol.message}")
        lines.append("")

    return "\n".join(lines)


def _build_offline_report(
    mix_config: MixConfig,
    boq_result: BoqResult,
    baseline_report: BaselineVerificationReport,
    scenarios: list[MixSensitivityScenario],
    recommendations: list[str],
    diagnostics: list[str],
) -> AdvisoryReport:
    markdown = _render_markdown_memo(
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        scenarios=scenarios,
        recommendations=recommendations,
        executive_note="",
        ai_status="OFFLINE_DETERMINISTIC",
        diagnostics=diagnostics,
    )
    return AdvisoryReport(
        report_markdown=markdown,
        ai_status="OFFLINE_DETERMINISTIC",
        recommendations=recommendations,
        sensitivity_scenarios=scenarios,
        diagnostics=diagnostics,
    )


def generate_advisory_report(
    members: list[MemberInput],
    mix_config: MixConfig,
    boq_result: BoqResult,
    baseline_report: BaselineVerificationReport,
    ai_gateway: TextJsonGatewayProtocol | None = None,
) -> AdvisoryReport:
    """Generate Stage 4D deterministic sensitivity comparisons and advisory Markdown memo.

    Never mutates ``members``, ``mix_config``, ``boq_result``, or ``baseline_report``.
    Falls back cleanly to ``ai_status="OFFLINE_DETERMINISTIC"`` whenever ``ai_gateway``
    is ``None`` or raises ``AllAiSlotsFailedError`` (or any exception / invalid payload).
    """
    scenarios = run_mix_sensitivity(members, mix_config)
    deterministic_recs = _build_deterministic_recommendations(
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        scenarios=scenarios,
    )
    diagnostics: list[str] = []

    if ai_gateway is None:
        diagnostics.append(
            "AI gateway not provided; generated deterministic offline advisory memo (OFFLINE_DETERMINISTIC)."
        )
        return _build_offline_report(
            mix_config, boq_result, baseline_report, scenarios, deterministic_recs, diagnostics
        )

    prompt = load_stage4_prompt("stage4_calc_advisory")
    payload = _build_gateway_payload(
        members=members,
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        scenarios=scenarios,
    )
    metadata = {
        "stage": "4D",
        "concrete_grade": _normalize_concrete_grade(mix_config.concrete_grade),
        "steel_grade": _normalize_steel_grade(mix_config.steel_grade),
        "member_count": len(members),
    }

    try:
        ai_resp = ai_gateway.call_text_json(
            prompt=prompt,
            payload=payload,
            schema_name="stage4_calc_advisory",
            metadata=metadata,
        )
    except (AllAiSlotsFailedError, Exception) as exc:
        diagnostics.append(
            f"{type(exc).__name__} during Stage 4D advisory call: {exc}; degraded to OFFLINE_DETERMINISTIC."
        )
        return _build_offline_report(
            mix_config, boq_result, baseline_report, scenarios, deterministic_recs, diagnostics
        )

    ai_recs, exec_note, err_msg = _extract_ai_advisory(ai_resp)
    if err_msg is not None:
        diagnostics.append(f"{err_msg} Degraded to OFFLINE_DETERMINISTIC.")
        return _build_offline_report(
            mix_config, boq_result, baseline_report, scenarios, deterministic_recs, diagnostics
        )

    markdown = _render_markdown_memo(
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        scenarios=scenarios,
        recommendations=ai_recs,
        executive_note=exec_note,
        ai_status="AI_ENHANCED",
        diagnostics=diagnostics,
    )
    return AdvisoryReport(
        report_markdown=markdown,
        ai_status="AI_ENHANCED",
        recommendations=ai_recs,
        sensitivity_scenarios=scenarios,
        diagnostics=diagnostics,
    )
