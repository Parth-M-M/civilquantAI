from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.boq_engine import (  # noqa: E402
    BoqResult,
    MemberInput,
    MixConfig,
    calculate_project_boq,
)
from app.calc_verifier import (  # noqa: E402
    BaselineVerificationReport,
    verify_baseline_bounds,
)
from app.calculator_ai import (  # noqa: E402
    AdvisoryReport,
    MixSensitivityScenario,
    generate_advisory_report,
    run_mix_sensitivity,
)
from app.extractor_vlm import AllAiSlotsFailedError  # noqa: E402
from app.rebar_parser import load_stage4_prompt  # noqa: E402


def _sample_project() -> tuple[list[MemberInput], MixConfig, BoqResult, BaselineVerificationReport]:
    members = [
        MemberInput(
            id="B1",
            member_type="beam",
            qty=2,
            concrete_grade="M25",
            steel_grade="Fe500",
            width_m=0.23,
            depth_m=0.45,
            length_m=4.5,
            slab_thickness_m=0.15,
            top_bar_count=2,
            top_bar_dia_mm=16,
            bottom_bar_count=3,
            bottom_bar_dia_mm=16,
            stirrup_legs=2,
            stirrup_dia_mm=8,
            stirrup_spacing_m=0.15,
        ),
        MemberInput(
            id="C1",
            member_type="column",
            qty=4,
            concrete_grade="M25",
            steel_grade="Fe500",
            width_m=0.30,
            depth_m=0.45,
            height_m=3.2,
            primary_bar_count=8,
            primary_bar_dia_mm=16,
            include_lap=True,
            tie_dia_mm=8,
            tie_conf_spacing_m=0.10,
            tie_unconf_spacing_m=0.15,
        ),
        MemberInput(
            id="S1",
            member_type="slab",
            subtype="two_way",
            qty=1,
            concrete_grade="M25",
            steel_grade="Fe500",
            lx_m=4.0,
            ly_m=5.0,
            thickness_m=0.15,
            main_bar_dia_mm=10,
            main_spacing_m=0.15,
            dist_bar_dia_mm=8,
            dist_spacing_m=0.18,
        ),
    ]
    mix_config = MixConfig(
        mode="nominal_m20",
        concrete_grade="M25",
        steel_grade="Fe500",
        wastage_percent=0.0,
        fine_agg_ratio=1.0,
        coarse_agg_ratio=2.0,
    )
    boq_result = calculate_project_boq(members, mix_config)
    baseline_report = verify_baseline_bounds([], members, mix_config, boq_result)
    assert baseline_report.passed is True
    return members, mix_config, boq_result, baseline_report


class _MockTextJsonGateway:
    def __init__(self, response: Any = None, exc: Exception | None = None) -> None:
        self.response = response
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    def call_text_json(
        self,
        prompt: str,
        payload: dict[str, Any],
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "prompt": prompt,
                "payload": payload,
                "schema_name": schema_name,
                "metadata": metadata,
            }
        )
        if self.exc is not None:
            raise self.exc
        return self.response


def test_stage4_calc_advisory_prompt_loads_with_constraints() -> None:
    prompt = load_stage4_prompt("stage4_calc_advisory")
    assert "Stage 4D" in prompt
    assert "NEVER alter" in prompt
    assert '"recommendations"' in prompt
    assert '"executive_note"' in prompt


def test_run_mix_sensitivity_wastage_and_steel_grade_without_mutation() -> None:
    members, base_mix, base_boq, _ = _sample_project()
    members_snapshot = copy.deepcopy(members)
    mix_snapshot = copy.deepcopy(base_mix)

    scenarios = run_mix_sensitivity(members, base_mix, wastage_deltas=(0.0, 2.0, 5.0))

    # Caller objects must remain completely unmutated
    assert members == members_snapshot
    assert base_mix == mix_snapshot

    assert len(scenarios) == 4
    assert all(isinstance(s, MixSensitivityScenario) for s in scenarios)

    wastage_scenarios = [s for s in scenarios if s.steel_grade == "Fe500"]
    assert [s.wastage_percent for s in wastage_scenarios] == [0.0, 2.0, 5.0]
    s0, s2, s5 = wastage_scenarios

    # Net wet volume stays constant across wastage deltas; gross & cement scale monotonically
    assert s0.net_wet_m3 == base_boq.materials.net_wet_m3
    assert s2.net_wet_m3 == base_boq.materials.net_wet_m3
    assert s5.net_wet_m3 == base_boq.materials.net_wet_m3
    assert s0.gross_wet_m3 == base_boq.materials.gross_wet_m3
    assert s2.gross_wet_m3 > s0.gross_wet_m3
    assert s5.gross_wet_m3 > s2.gross_wet_m3
    assert s2.cement_bags > s0.cement_bags
    assert s5.cement_bags > s2.cement_bags
    assert s0.total_net_steel_kg == base_boq.total_net_steel_kg

    # Exact parity with calculate_project_boq for +5% wastage
    expected_5 = calculate_project_boq(members, MixConfig(**{**base_mix.__dict__, "wastage_percent": 5.0}))
    assert s5.gross_wet_m3 == expected_5.materials.gross_wet_m3
    assert s5.cement_bags == expected_5.materials.cement_bags

    # Fe500 vs Fe415 deterministic comparison (M25/Fe500 Ld=49d vs M25/Fe415 Ld=40d)
    fe415_scenarios = [s for s in scenarios if s.steel_grade == "Fe415"]
    assert len(fe415_scenarios) == 1
    s_fe415 = fe415_scenarios[0]
    assert s_fe415.wastage_percent == 0.0
    assert s_fe415.net_wet_m3 == base_boq.materials.net_wet_m3
    assert s_fe415.total_net_steel_kg < s0.total_net_steel_kg
    assert s_fe415.total_binding_wire_kg <= s0.total_binding_wire_kg


def test_run_mix_sensitivity_when_base_is_fe415_includes_fe500() -> None:
    members, base_mix, _, _ = _sample_project()
    fe415_mix = MixConfig(
        mode="nominal_m20",
        concrete_grade="M20",
        steel_grade="Fe415",
        wastage_percent=2.0,
    )
    fe415_members = [MemberInput(**{**m.__dict__, "concrete_grade": "M20", "steel_grade": "Fe415"}) for m in members]
    scenarios = run_mix_sensitivity(fe415_members, fe415_mix)

    grades = {s.steel_grade for s in scenarios}
    assert grades == {"Fe415", "Fe500"}
    fe415_base = [s for s in scenarios if s.steel_grade == "Fe415" and s.wastage_percent == 2.0][0]
    fe500_alt = [s for s in scenarios if s.steel_grade == "Fe500"][0]
    assert fe500_alt.wastage_percent == 2.0
    assert fe500_alt.total_net_steel_kg > fe415_base.total_net_steel_kg


def test_generate_advisory_report_offline_when_gateway_is_none() -> None:
    members, mix_config, boq_result, baseline_report = _sample_project()
    boq_snapshot = copy.deepcopy(boq_result)
    report_snapshot = copy.deepcopy(baseline_report)

    advisory = generate_advisory_report(
        members=members,
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        ai_gateway=None,
    )

    assert isinstance(advisory, AdvisoryReport)
    assert advisory.ai_status == "OFFLINE_DETERMINISTIC"
    assert len(advisory.sensitivity_scenarios) == 4
    assert len(advisory.recommendations) >= 1
    assert any("offline" in d.lower() or "gateway" in d.lower() for d in advisory.diagnostics)
    assert advisory.report_markdown.strip() != ""
    assert str(boq_result.materials.net_wet_m3) in advisory.report_markdown
    assert str(boq_result.materials.cement_bags) in advisory.report_markdown
    assert str(boq_result.total_net_steel_kg) in advisory.report_markdown
    assert str(boq_result.total_binding_wire_kg) in advisory.report_markdown
    assert "Fe415" in advisory.report_markdown
    assert "Fe500" in advisory.report_markdown

    # Strict advisory constraint: caller inputs never mutated
    assert boq_result == boq_snapshot
    assert baseline_report == report_snapshot


@pytest.mark.parametrize(
    ("exc_or_resp", "expected_diag_token"),
    [
        (AllAiSlotsFailedError("All 3 slots exhausted"), "AllAiSlotsFailedError"),
        (RuntimeError("Gateway timeout"), "RuntimeError"),
        (["not", "a", "dict"], "invalid"),
        ({"recommendations": [], "executive_note": ""}, "invalid"),
    ],
)
def test_generate_advisory_report_review_focus_5_fallback_on_gateway_failure_or_invalid_payload(
    exc_or_resp: Any,
    expected_diag_token: str,
) -> None:
    members, mix_config, boq_result, baseline_report = _sample_project()
    if isinstance(exc_or_resp, Exception):
        gateway = _MockTextJsonGateway(exc=exc_or_resp)
    else:
        gateway = _MockTextJsonGateway(response=exc_or_resp)

    advisory = generate_advisory_report(
        members=members,
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        ai_gateway=gateway,
    )

    assert len(gateway.calls) == 1
    assert advisory.ai_status == "OFFLINE_DETERMINISTIC"
    assert len(advisory.sensitivity_scenarios) == 4
    assert len(advisory.recommendations) >= 1
    assert any(expected_diag_token.lower() in d.lower() for d in advisory.diagnostics)
    assert str(boq_result.materials.net_wet_m3) in advisory.report_markdown
    assert str(boq_result.total_net_steel_kg) in advisory.report_markdown


def test_generate_advisory_report_ai_enhanced_preserves_verified_boq() -> None:
    members, mix_config, boq_result, baseline_report = _sample_project()
    members_snapshot = copy.deepcopy(members)
    mix_snapshot = copy.deepcopy(mix_config)
    boq_snapshot = copy.deepcopy(boq_result)
    report_snapshot = copy.deepcopy(baseline_report)

    gateway = _MockTextJsonGateway(
        response={
            "recommendations": [
                "Procure 16mm bars in full 12m stock lengths to minimize offcut scrap on beams B1 and columns C1.",
                "Hold 2% concrete wastage allowance as baseline; 5% adds significant cement bag contingency.",
            ],
            "executive_note": "Verified M25/Fe500 RCC package with balanced steel intensity across slabs, beams, and columns.",
            # Malicious/erroneous override attempt must be completely ignored
            "total_net_steel_kg": 999999.0,
            "net_wet_m3": 8888.0,
        }
    )

    advisory = generate_advisory_report(
        members=members,
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        ai_gateway=gateway,
    )

    assert len(gateway.calls) == 1
    call = gateway.calls[0]
    assert call["schema_name"] == "stage4_calc_advisory"
    assert "Stage 4D" in call["prompt"]
    assert call["metadata"]["stage"] == "4D"
    assert call["payload"]["verified_boq_summary"]["total_net_steel_kg"] == boq_result.total_net_steel_kg

    assert advisory.ai_status == "AI_ENHANCED"
    assert advisory.recommendations == [
        "Procure 16mm bars in full 12m stock lengths to minimize offcut scrap on beams B1 and columns C1.",
        "Hold 2% concrete wastage allowance as baseline; 5% adds significant cement bag contingency.",
    ]
    assert "Verified M25/Fe500 RCC package" in advisory.report_markdown
    assert "Procure 16mm bars in full 12m stock lengths" in advisory.report_markdown
    assert "999999" not in advisory.report_markdown
    assert "8888" not in advisory.report_markdown
    assert str(boq_result.materials.net_wet_m3) in advisory.report_markdown
    assert str(boq_result.materials.cement_bags) in advisory.report_markdown
    assert str(boq_result.total_net_steel_kg) in advisory.report_markdown
    assert len(advisory.sensitivity_scenarios) == 4

    # Verified inputs remain completely immutable
    assert members == members_snapshot
    assert mix_config == mix_snapshot
    assert boq_result == boq_snapshot
    assert baseline_report == report_snapshot


def test_generate_advisory_report_degrades_on_prompt_load_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.calculator_ai as ca

    members, mix_config, boq_result, baseline_report = _sample_project()
    gateway = _MockTextJsonGateway(response={"recommendations": ["unused"]})

    def _boom_prompt(_name: str = "stage4_calc_advisory") -> str:
        raise FileNotFoundError("missing advisory prompt")

    monkeypatch.setattr(ca, "load_stage4_prompt", _boom_prompt)
    advisory = generate_advisory_report(
        members=members,
        mix_config=mix_config,
        boq_result=boq_result,
        baseline_report=baseline_report,
        ai_gateway=gateway,
    )
    assert advisory.ai_status == "OFFLINE_DETERMINISTIC"
    assert len(gateway.calls) == 0
    assert any("FileNotFoundError" in d for d in advisory.diagnostics)

