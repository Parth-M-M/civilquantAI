from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.calc_verifier import SignOffState  # noqa: E402
from app.manual_review import (  # noqa: E402
    ManualEditAuditEntry,
    ManualSignOffRecord,
    SignOffGateError,
    accept_ai_patch,
    add_missing_row,
    approve_row,
    bulk_approve_rows,
    compute_snapshot_sha256,
    edit_row_fields,
    exclude_row,
    export_review_csv,
    import_review_csv,
    invalidate_sign_off,
    revert_ai_patch,
    sign_off_review,
    split_bay_row,
    sync_signoff_from_calc_verifier,
    to_calc_signoff_state,
    verify_signoff_gate,
)
from app.models import (  # noqa: E402
    CSV_COLUMNS,
    BBoxPx,
    ElementType,
    InternalRowState,
    SheetRole,
    StatusFlag,
)


def _make_row(**overrides: object) -> InternalRowState:
    base: dict[str, object] = {
        "row_id": "r1",
        "source_file": "S101.pdf",
        "page_number": 1,
        "sheet_role": SheetRole.SCHEDULE,
        "element_type": ElementType.BEAM,
        "mark": "B1",
        "zone_or_level": "L1",
        "width": "230mm",
        "depth_or_thick": "450mm",
        "span_or_length": "4.5 m",
        "breadth": "",
        "plan_count": "2",
        "concrete_grade": "M25",
        "steel_grade": "Fe500",
        "main_rebar_spec": "2-16mm top, 3-16mm bot",
        "dist_or_sec_rebar_spec": "",
        "stirrup_or_tie_spec": "8mm @ 150mm",
        "source_unit": "mm",
        "status_flag": StatusFlag.OK,
        "manual_review_status": "READY_FOR_REVIEW",
        "verifier_status": "VERIFIED",
        "bbox_px": BBoxPx(x0=10.0, y0=20.0, x1=110.0, y1=80.0),
        "confidence": 0.95,
        "raw_metadata": {"tile_id": "t1"},
    }
    base.update(overrides)
    return InternalRowState(**base)


def test_edit_row_fields_rejects_protected_fields_and_preserves_caller_inputs() -> None:
    rows = [_make_row(row_id="r1")]
    for protected in ("row_id", "source_file", "page_number"):
        with pytest.raises(ValueError, match="protected"):
            edit_row_fields(rows, "r1", {protected: "mutated"}, edited_by="eng@civilquant.local")
    assert rows[0].row_id == "r1"
    assert rows[0].source_file == "S101.pdf"
    assert rows[0].page_number == 1


def test_edit_row_fields_preserves_native_units_and_flags_invalid_dims_or_m15() -> None:
    rows = [_make_row(row_id="r1", width='9"', source_unit="ft-in")]
    updated, entries = edit_row_fields(
        rows,
        "r1",
        {"width": '10"', "span_or_length": "12'-6\""},
        edited_by="eng@civilquant.local",
        job_id="job-1",
    )
    # Caller rows never mutated
    assert rows[0].width == '9"'
    assert rows[0].span_or_length == "4.5 m"

    assert updated[0].width == '10"'
    assert updated[0].span_or_length == "12'-6\""
    assert updated[0].source_unit == "ft-in"
    assert updated[0].status_flag == StatusFlag.OK
    assert len(entries) == 2
    assert all(isinstance(e, ManualEditAuditEntry) for e in entries)
    assert entries[0].job_id == "job-1"
    assert entries[0].old_val == '9"'
    assert entries[0].new_val == '10"'

    # Invalid dimension sets StatusFlag.REVIEW_UNIT + NEEDS_HUMAN_REVIEW
    bad_rows, bad_entries = edit_row_fields(
        updated,
        "r1",
        {"width": "bad_dim"},
        edited_by="eng@civilquant.local",
    )
    assert bad_rows[0].status_flag == StatusFlag.REVIEW_UNIT
    assert bad_rows[0].manual_review_status == "NEEDS_HUMAN_REVIEW"
    assert len(bad_entries) == 1

    # Fixing invalid dimension restores StatusFlag.OK
    fixed_rows, _ = edit_row_fields(
        bad_rows,
        "r1",
        {"width": '12"'},
        edited_by="eng@civilquant.local",
    )
    assert fixed_rows[0].status_flag == StatusFlag.OK
    assert fixed_rows[0].manual_review_status == "READY_FOR_REVIEW"

    # M15 concrete grade sets StatusFlag.REVIEW_GRADE + NEEDS_HUMAN_REVIEW
    m15_rows, _ = edit_row_fields(
        fixed_rows,
        "r1",
        {"concrete_grade": "M15"},
        edited_by="eng@civilquant.local",
    )
    assert m15_rows[0].status_flag == StatusFlag.REVIEW_GRADE
    assert m15_rows[0].manual_review_status == "NEEDS_HUMAN_REVIEW"


def test_accept_and_revert_ai_patch_round_trip() -> None:
    patch_entry = {
        "row_id": "r1",
        "field_name": "width",
        "old_value": "2300mm",
        "new_value": "230mm",
        "reason": "OCR extra zero",
        "confidence": 0.65,
        "applied": False,
    }
    rows = [
        _make_row(
            row_id="r1",
            width="2300mm",
            status_flag=StatusFlag.REVIEW_DIMENSION,
            manual_review_status="NEEDS_HUMAN_REVIEW",
            raw_metadata={"ai_patches": [patch_entry]},
        )
    ]

    accepted, accept_audit = accept_ai_patch(
        rows, "r1", "width", edited_by="eng@civilquant.local", job_id="job-2"
    )
    assert rows[0].width == "2300mm"  # non-mutated
    assert accepted[0].width == "230mm"
    assert accepted[0].raw_metadata["ai_patches"][0]["applied"] is True
    assert len(accept_audit) == 1
    assert accept_audit[0].old_val == "2300mm"
    assert accept_audit[0].new_val == "230mm"

    reverted, revert_audit = revert_ai_patch(
        accepted, "r1", "width", edited_by="eng@civilquant.local", job_id="job-2"
    )
    assert accepted[0].width == "230mm"  # non-mutated
    assert reverted[0].width == "2300mm"
    assert reverted[0].raw_metadata["ai_patches"][0]["applied"] is False
    assert len(revert_audit) == 1
    assert revert_audit[0].old_val == "230mm"
    assert revert_audit[0].new_val == "2300mm"


def test_add_split_exclude_approve_and_bulk_approve_rows() -> None:
    base_rows = [_make_row(row_id="r1", mark="S1", span_or_length="8000mm", plan_count="2")]

    # add_missing_row
    extra = _make_row(row_id="r2", mark="B2", status_flag=StatusFlag.OK)
    added_rows, add_audit = add_missing_row(base_rows, extra, edited_by="eng@civilquant.local")
    assert len(base_rows) == 1
    assert len(added_rows) == 2
    assert len(add_audit) == 1
    with pytest.raises(ValueError):
        add_missing_row(added_rows, extra, edited_by="eng@civilquant.local")

    # split_bay_row
    split_rows, split_audit = split_bay_row(
        added_rows,
        "r1",
        [
            {"mark": "S1-A", "span_or_length": "4000mm", "plan_count": "1"},
            {"mark": "S1-B", "span_or_length": "4000mm", "plan_count": "1"},
        ],
        edited_by="eng@civilquant.local",
    )
    parent = next(r for r in split_rows if r.row_id == "r1")
    assert parent.manual_review_status == "EXCLUDED"
    children = [r for r in split_rows if r.row_id != "r1" and r.row_id != "r2"]
    assert len(children) == 2
    assert {c.mark for c in children} == {"S1-A", "S1-B"}
    assert len(split_audit) == 3

    # exclude_row
    excl_rows, excl_audit = exclude_row(
        split_rows, "r2", reason="Duplicate plan tag", edited_by="eng@civilquant.local"
    )
    r2 = next(r for r in excl_rows if r.row_id == "r2")
    assert r2.manual_review_status == "EXCLUDED"
    assert r2.raw_metadata["exclude_reason"] == "Duplicate plan tag"
    assert len(excl_audit) == 1

    # bulk_approve_rows approves safe OK rows, skips REVIEW_* / PLAN_TAG_ONLY / SCHEDULE_ONLY / EXTRACTED_OFFLINE_FALLBACK
    mixed_rows = [
        _make_row(row_id="ok1", status_flag=StatusFlag.OK, manual_review_status="READY_FOR_REVIEW"),
        _make_row(row_id="rev_unit", status_flag=StatusFlag.REVIEW_UNIT, manual_review_status="NEEDS_HUMAN_REVIEW"),
        _make_row(row_id="plan_only", status_flag=StatusFlag.PLAN_TAG_ONLY, manual_review_status="NEEDS_HUMAN_REVIEW"),
        _make_row(row_id="sched_only", status_flag=StatusFlag.SCHEDULE_ONLY, manual_review_status="NEEDS_HUMAN_REVIEW"),
        _make_row(
            row_id="offline_fb",
            status_flag=StatusFlag.EXTRACTED_OFFLINE_FALLBACK,
            manual_review_status="NEEDS_HUMAN_REVIEW",
        ),
    ]
    approved_mixed, bulk_audit, skipped_ids = bulk_approve_rows(
        mixed_rows, edited_by="eng@civilquant.local"
    )
    by_id = {r.row_id: r for r in approved_mixed}
    assert by_id["ok1"].manual_review_status == "VERIFIED"
    assert skipped_ids == ["rev_unit", "plan_only", "sched_only", "offline_fb"]
    for sid in skipped_ids:
        assert by_id[sid].manual_review_status == "NEEDS_HUMAN_REVIEW"
    assert len(bulk_audit) == 1

    # approve_row blocks non-OK without acknowledge_review_flag=True, allows when acknowledged
    with pytest.raises(SignOffGateError):
        approve_row(approved_mixed, "plan_only", edited_by="eng@civilquant.local")
    ack_rows, ack_audit = approve_row(
        approved_mixed,
        "plan_only",
        edited_by="eng@civilquant.local",
        acknowledge_review_flag=True,
    )
    assert next(r for r in ack_rows if r.row_id == "plan_only").manual_review_status == "VERIFIED"
    assert len(ack_audit) == 1


def test_sign_off_review_gate_and_canonical_spec_6_2_sha256() -> None:
    ok_row = _make_row(row_id="r2", manual_review_status="VERIFIED")
    ok_row_2 = _make_row(row_id="r1", mark="B0", manual_review_status="VERIFIED")
    excluded_row = _make_row(row_id="r9", manual_review_status="EXCLUDED")

    # Empty signed_by blocked
    with pytest.raises(SignOffGateError):
        sign_off_review([ok_row], signed_by="   ")

    # Zero active rows blocked
    with pytest.raises(SignOffGateError):
        sign_off_review([excluded_row], signed_by="eng@civilquant.local")

    # Unverified active row blocked
    unverified = _make_row(row_id="r3", manual_review_status="READY_FOR_REVIEW")
    with pytest.raises(SignOffGateError):
        sign_off_review([ok_row, unverified], signed_by="eng@civilquant.local")

    # Unacknowledged REVIEW_* or UNSUPPORTED_FILE blocked even if manual_review_status=="VERIFIED"
    unack_flag = _make_row(
        row_id="r4",
        status_flag=StatusFlag.REVIEW_GRADE,
        manual_review_status="VERIFIED",
    )
    with pytest.raises(SignOffGateError):
        sign_off_review([ok_row, unack_flag], signed_by="eng@civilquant.local")

    unsupported = _make_row(
        row_id="r5",
        status_flag=StatusFlag.UNSUPPORTED_FILE,
        manual_review_status="VERIFIED",
    )
    with pytest.raises(SignOffGateError):
        sign_off_review([ok_row, unsupported], signed_by="eng@civilquant.local")

    # Unacknowledged required_warnings blocked
    with pytest.raises(SignOffGateError):
        sign_off_review(
            [ok_row],
            signed_by="eng@civilquant.local",
            acknowledged_warnings=[],
            required_warnings=["IS 456: Minimum RCC grade is M20; M15 is PCC-only"],
        )

    # Succeeds when resolved / acknowledged and matches Spec §6.2 canonical SHA-256
    warnings = ["WARN_B", "WARN_A"]
    rows = [ok_row, excluded_row, ok_row_2]
    record = sign_off_review(
        rows,
        signed_by="eng@civilquant.local",
        job_id="job-10",
        acknowledged_warnings=warnings,
        required_warnings=["WARN_A"],
    )
    assert isinstance(record, ManualSignOffRecord)
    assert record.is_valid is True
    assert record.acknowledged_warnings == ["WARN_A", "WARN_B"]

    expected_payload = {
        "rows": [ok_row_2.to_csv_dict(), ok_row.to_csv_dict()],  # sorted by row_id: r1, r2; r9 excluded
        "acknowledged_warnings": ["WARN_A", "WARN_B"],
    }
    expected_sha = hashlib.sha256(
        json.dumps(expected_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert record.snapshot_sha256 == expected_sha
    assert compute_snapshot_sha256(rows, ["WARN_B", "WARN_A"]) == expected_sha


def test_review_focus_1_post_signoff_edit_and_calc_verifier_invalidation() -> None:
    rows = [_make_row(row_id="r1", manual_review_status="VERIFIED")]
    signoff = sign_off_review(rows, signed_by="eng@civilquant.local", job_id="job-rf1")

    ok, reason = verify_signoff_gate(rows, signoff)
    assert ok is True
    assert reason is None

    # Edit active row post-signoff -> SNAPSHOT_HASH_MISMATCH
    edited_rows, _ = edit_row_fields(
        rows, "r1", {"width": "300mm"}, edited_by="eng@civilquant.local"
    )
    ok_after_edit, reason_after_edit = verify_signoff_gate(edited_rows, signoff)
    assert ok_after_edit is False
    assert reason_after_edit == "SNAPSHOT_HASH_MISMATCH"

    # Explicit invalidation does not mutate caller signoff
    invalidated = invalidate_sign_off(signoff, "MANUAL_OVERRIDE")
    assert signoff.is_valid is True
    assert invalidated.is_valid is False
    assert invalidated.invalidated_reason == "MANUAL_OVERRIDE"
    ok_inv, reason_inv = verify_signoff_gate(rows, invalidated)
    assert ok_inv is False
    assert reason_inv == "MANUAL_OVERRIDE"

    # Round-trip to calc_verifier.SignOffState and sync back after calc_verifier invalidation
    calc_state = to_calc_signoff_state(signoff)
    assert isinstance(calc_state, SignOffState)
    assert calc_state.is_valid is True
    assert calc_state.snapshot_sha256 == signoff.snapshot_sha256

    calc_state.is_valid = False
    calc_state.invalidated_reason = "AUTO_PATCH_APPLIED: ft_in_unit_mismatch"
    synced = sync_signoff_from_calc_verifier(signoff, calc_state)
    assert signoff.is_valid is True  # caller input not mutated
    assert synced.is_valid is False
    assert synced.invalidated_reason == "AUTO_PATCH_APPLIED: ft_in_unit_mismatch"

    ok_sync, reason_sync = verify_signoff_gate(rows, synced)
    assert ok_sync is False
    assert reason_sync == "AUTO_PATCH_APPLIED: ft_in_unit_mismatch"


def test_export_and_import_review_csv_20_col_round_trip(tmp_path: Path) -> None:
    rows = [
        _make_row(
            row_id="r1",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.5 m",
            source_unit="mm",
            bbox_px=BBoxPx(x0=12.0, y0=34.0, x1=56.0, y1=78.0),
            raw_metadata={"tile_id": "tile-01", "review_reasons": ["CHECK"]},
            manual_review_status="VERIFIED",
        ),
        _make_row(
            row_id="r2",
            element_type=ElementType.COLUMN,
            mark="C1",
            width='9"',
            depth_or_thick="1'-6\"",
            span_or_length="10'-0\"",
            source_unit="ft-in",
            bbox_px=BBoxPx(x0=100.0, y0=120.0, x1=220.0, y1=260.0),
            raw_metadata={"note": "imperial"},
            manual_review_status="READY_FOR_REVIEW",
        ),
    ]

    csv_path = tmp_path / "takeoff_review.csv"
    out_path = export_review_csv(rows, csv_path)
    assert out_path == csv_path
    assert csv_path.is_file()

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        data_rows = list(reader)

    assert tuple(header) == CSV_COLUMNS
    assert len(header) == 20
    assert len(data_rows) == 2

    restored = import_review_csv(csv_path, preserve_rows=rows)
    assert len(restored) == 2
    assert restored[0].to_csv_dict() == rows[0].to_csv_dict()
    assert restored[1].to_csv_dict() == rows[1].to_csv_dict()
    assert restored[0].bbox_px == rows[0].bbox_px
    assert restored[0].raw_metadata == rows[0].raw_metadata
    assert restored[1].source_unit == "ft-in"
    assert restored[1].depth_or_thick == "1'-6\""
    assert compute_snapshot_sha256(restored) == compute_snapshot_sha256(rows)

    bad_csv = tmp_path / "bad_header.csv"
    bad_csv.write_text("row_id,mark\nr1,B1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="CSV header"):
        import_review_csv(bad_csv)


def test_bare_unit_edit_and_preapplied_patch_revert() -> None:
    # Bare number with source_unit="mm" is valid; with source_unit="" triggers REVIEW_UNIT
    rows = [_make_row(row_id="r1", width="230mm", source_unit="mm")]
    ok_bare, _ = edit_row_fields(rows, "r1", {"width": "250"}, edited_by="eng@civilquant.local")
    assert ok_bare[0].status_flag == StatusFlag.OK
    assert ok_bare[0].width == "250"

    no_unit_rows = [_make_row(row_id="r1", width="230mm", source_unit="")]
    flagged_bare, _ = edit_row_fields(
        no_unit_rows, "r1", {"width": "250"}, edited_by="eng@civilquant.local"
    )
    assert flagged_bare[0].status_flag == StatusFlag.REVIEW_UNIT
    assert flagged_bare[0].manual_review_status == "NEEDS_HUMAN_REVIEW"

    # Pre-applied Stage 2B patch revert clears PATCHED verifier_status back to VERIFIED
    pre_applied = _make_row(
        row_id="r2",
        width="230mm",
        verifier_status="PATCHED",
        raw_metadata={
            "ai_patches": [
                {
                    "row_id": "r2",
                    "field_name": "width",
                    "old_value": "2300mm",
                    "new_value": "230mm",
                    "reason": "OCR fix",
                    "confidence": 0.92,
                    "applied": True,
                }
            ]
        },
    )
    reverted, entries = revert_ai_patch([pre_applied], "r2", "width", edited_by="eng@civilquant.local")
    assert reverted[0].width == "2300mm"
    assert reverted[0].verifier_status == "VERIFIED"
    assert len(entries) == 1


def test_import_csv_and_signoff_reject_malformed_missing_and_bare_unit_bypass(
    tmp_path: Path,
) -> None:
    # 1. Tampered CSV rows claiming status_flag="OK" & manual_review_status="VERIFIED"
    bypass_cases = [
        ("bad_dim", {"width": "bad_dim", "source_unit": "mm"}),
        ("missing_beam_width", {"width": "", "source_unit": "mm"}),
        ("bare_no_unit", {"width": "250", "source_unit": ""}),
        ("zero_dim", {"width": "0mm", "source_unit": "mm"}),
        ("m15_grade", {"concrete_grade": "M15", "source_unit": "mm"}),
    ]
    for label, overrides in bypass_cases:
        row = _make_row(
            row_id=f"r_{label}",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            **overrides,
        )
        csv_path = tmp_path / f"{label}.csv"
        export_review_csv([row], csv_path)

        imported = import_review_csv(csv_path)
        assert imported[0].status_flag != StatusFlag.OK
        assert imported[0].manual_review_status == "NEEDS_HUMAN_REVIEW"

        with pytest.raises(SignOffGateError):
            sign_off_review(imported, signed_by="eng@civilquant.local")

        # Direct in-memory sign_off_review must also block even if status_flag/manual_review_status were forged
        with pytest.raises(SignOffGateError):
            sign_off_review([row], signed_by="eng@civilquant.local")

    # 2. Fatal geometry (unparseable/missing) cannot be bypassed even with acknowledged_flag / acknowledged_warnings
    fatal_ack_row = _make_row(
        row_id="r_fatal_ack",
        width="bad_dim",
        status_flag=StatusFlag.REVIEW_UNIT,
        manual_review_status="VERIFIED",
        raw_metadata={"acknowledged_flag": "REVIEW_UNIT"},
    )
    with pytest.raises(SignOffGateError):
        sign_off_review(
            [fatal_ack_row],
            signed_by="eng@civilquant.local",
            acknowledged_warnings=["r_fatal_ack:REVIEW_UNIT", "REVIEW_UNIT"],
        )

    # 3. EXCLUDED rows with bad geometry are skipped and do not block valid active rows
    valid_active = _make_row(row_id="r_ok", manual_review_status=" verified ")
    excluded_bad = _make_row(
        row_id="r_excl",
        width="bad_dim",
        concrete_grade="M15",
        manual_review_status=" excluded ",
    )
    excl_csv = tmp_path / "with_excluded.csv"
    export_review_csv([valid_active, excluded_bad], excl_csv)
    imported_excl = import_review_csv(excl_csv)
    assert imported_excl[1].status_flag == StatusFlag.OK
    record = sign_off_review(imported_excl, signed_by="eng@civilquant.local")
    assert record.is_valid is True


def test_revalidate_edited_row_supports_compound_and_staircase_formats() -> None:
    rows = [
        _make_row(
            row_id="f1",
            element_type=ElementType.FOOTING,
            mark="F1",
            width="2.0m",
            depth_or_thick="0.25m/0.55m",
            span_or_length="2.0m",
            breadth="2.0m",
            source_unit="m",
        ),
        _make_row(
            row_id="b_dual",
            element_type=ElementType.BEAM,
            mark="B1",
            width='9" (230mm)',
            depth_or_thick="450mm",
            span_or_length="4.5m",
            source_unit="mm",
        ),
        _make_row(
            row_id="st1",
            element_type=ElementType.STAIRCASE,
            mark="ST1",
            width="1.2m",
            depth_or_thick="0.15m",
            span_or_length="3.0m",
            breadth="rise 1.65m; 11 steps, 1 landing 1.2m",
            source_unit="m",
        ),
        _make_row(
            row_id="b_packed",
            element_type=ElementType.BEAM,
            mark="B2",
            width="230 x 450 x 4000",
            depth_or_thick="",
            span_or_length="",
            source_unit="mm",
        ),
    ]

    for row_id in ("f1", "b_dual", "st1", "b_packed"):
        edited, _ = edit_row_fields(
            rows,
            row_id,
            {"concrete_grade": "M30"},
            edited_by="eng@civilquant.local",
        )
        target = next(r for r in edited if r.row_id == row_id)
        assert target.status_flag == StatusFlag.OK, f"{row_id} unexpectedly flipped to {target.status_flag}"
        assert target.manual_review_status == "READY_FOR_REVIEW"


def test_stale_blanket_acknowledgement_blocked_and_cleared_on_edit() -> None:
    # Blanket acknowledged_review_flag=True without matching acknowledged_flag must NOT bypass sign-off
    stale_row = _make_row(
        row_id="r_stale",
        status_flag=StatusFlag.REVIEW_GRADE,
        manual_review_status="VERIFIED",
        raw_metadata={"acknowledged_review_flag": True, "acknowledged_flag": "REVIEW_UNIT"},
    )
    with pytest.raises(SignOffGateError):
        sign_off_review([stale_row], signed_by="eng@civilquant.local")

    # Editing an acknowledged REVIEW_DIMENSION row to M15 clears stale acknowledgement metadata
    ack_row = _make_row(
        row_id="r_ack",
        status_flag=StatusFlag.REVIEW_DIMENSION,
        manual_review_status="VERIFIED",
        raw_metadata={"acknowledged_flag": "REVIEW_DIMENSION", "acknowledged_review_flag": True},
    )
    edited_m15, _ = edit_row_fields(
        [ack_row],
        "r_ack",
        {"concrete_grade": "M15"},
        edited_by="eng@civilquant.local",
    )
    assert edited_m15[0].status_flag == StatusFlag.REVIEW_GRADE
    assert "acknowledged_flag" not in edited_m15[0].raw_metadata
    assert "acknowledged_review_flag" not in edited_m15[0].raw_metadata


def test_split_bay_row_handles_none_row_id_and_import_rejects_duplicate_row_id(
    tmp_path: Path,
) -> None:
    rows = [_make_row(row_id="r1", mark="S1", span_or_length="8000mm")]
    split_rows, _ = split_bay_row(
        rows,
        "r1",
        [
            {"row_id": None, "mark": "S1-A", "span_or_length": "4000mm"},  # type: ignore[dict-item]
            {"row_id": None, "mark": "S1-B", "span_or_length": "4000mm"},  # type: ignore[dict-item]
        ],
        edited_by="eng@civilquant.local",
    )
    assert len(split_rows) == 3

    dup_csv = tmp_path / "dup.csv"
    r_a = _make_row(row_id="dup_id", mark="B1")
    r_b = _make_row(row_id="dup_id", mark="B2")
    export_review_csv([r_a, r_b], dup_csv)
    with pytest.raises((ValueError, SignOffGateError), match="Duplicate row_id"):
        import_review_csv(dup_csv)


