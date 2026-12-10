# backend/tests/test_fixtures_schema.py
import json
from pathlib import Path

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "boq_parity_cases.json"


def test_parity_fixture_contains_all_15_plus_extended_cases():
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == 18
    assert ids[:15] == [f"case_{i:02d}" for i in range(1, 16)]
    assert ids[15:] == ["case_16", "case_17", "case_18"]
    for case in data["cases"]:
        assert {"id", "name", "category", "mix_config", "members", "raw_stage3_rows", "expected"} <= case.keys()


def test_parity_fixture_conservation_and_verifier_contracts():
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    constants = data["constants"]
    assert constants["STANDARD_BAR_LENGTH_M"] == 12.0
    assert constants["DRY_VOLUME_FACTOR"] == 1.54
    assert constants["UNIT_WEIGHT_FACTOR"] == 162.2
    assert constants["BINDING_WIRE_KG_PER_MT"] == 11.0
    assert constants["STANDARD_DIAMETERS_MM"] == [6, 8, 10, 12, 16, 20, 25, 32]

    by_id = {c["id"]: c for c in data["cases"]}

    # Cases 12-18 must include raw_stage3_rows and verifier expectations
    for i in range(12, 19):
        cid = f"case_{i:02d}"
        assert len(by_id[cid]["raw_stage3_rows"]) >= 1
        assert "verifier" in by_id[cid]["expected"]
        assert by_id[cid]["expected"]["verifier"]["passed"] is True

    # Conservation across all 18 cases
    for case in data["cases"]:
        exp = case["expected"]
        assert exp["gross_wet_m3"] >= exp["net_wet_m3"]
        assert abs((exp["agg_20mm_m3"] + exp["agg_10mm_m3"]) - exp["agg_total_m3"]) <= 0.0002
        bbs_sum = sum(
            line["weight_kg"]
            for member in exp["members"]
            for line in member["bbs_lines"]
        )
        tol = max(0.1, 0.002 * exp["total_net_steel_kg"])
        assert abs(bbs_sum - exp["total_net_steel_kg"]) <= tol
