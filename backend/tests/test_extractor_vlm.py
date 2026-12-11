from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.classifier import generate_plan_tiles  # noqa: E402
from app.extractor_vlm import (  # noqa: E402
    AllAiSlotsFailedError,
    VlmGatewayProtocol,
    dedup_plan_detections,
    extract_packet_stage1,
    load_stage1_prompt,
)
from app.models import (  # noqa: E402
    BBoxPx,
    ElementType,
    IngestPacketResult,
    InternalRowState,
    NormalizedPage,
    PageKind,
    PlanTile,
    ScheduleKind,
    SheetRole,
    StatusFlag,
    TableRegion,
    TextBlock,
)


def _write_blank_page(
    tmp_path: Path,
    name: str = "sheet.png",
    width_px: int = 3500,
    height_px: int = 2400,
) -> Path:
    img = np.full((height_px, width_px, 3), 255, dtype=np.uint8)
    out = tmp_path / name
    assert cv2.imwrite(str(out), img)
    return out


def _make_region(
    region_id: str,
    schedule_kind: ScheduleKind,
    bbox: tuple[float, float, float, float],
    source_file: str = "S101.pdf",
    page_number: int = 1,
    anchor_text: str = "",
) -> TableRegion:
    return TableRegion(
        region_id=region_id,
        source_file=source_file,
        page_number=page_number,
        bbox_px=BBoxPx(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3]),
        schedule_kind=schedule_kind,
        confidence=0.95,
        anchor_text=anchor_text,
    )


class _RecordingGateway:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def call_vision_json(
        self,
        prompt: str,
        image_bytes: bytes,
        schema_name: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        assert len(image_bytes) > 0
        self.calls.append(
            {
                "prompt": prompt,
                "schema_name": schema_name,
                "metadata": metadata,
            }
        )
        return self._handler(prompt, image_bytes, schema_name, metadata)


def test_load_stage1_prompts_all_nine_templates() -> None:
    expected_names = (
        "stage1_shx_discovery",
        "stage1_beam_schedule",
        "stage1_slab_schedule",
        "stage1_column_schedule",
        "stage1_footing_schedule",
        "stage1_staircase_schedule",
        "stage1_shear_wall_schedule",
        "stage1_plan_tags",
        "stage1_fallback_schedule",
    )
    for name in expected_names:
        content = load_stage1_prompt(name)
        assert isinstance(content, str)
        assert len(content.strip()) > 40
        assert "json" in content.lower()
        assert "ft-in" in content.lower() or "native" in content.lower()
        assert "zero" in content.lower() or "arithmetic" in content.lower()
        # With .txt extension should return identical text
        assert load_stage1_prompt(f"{name}.txt") == content

    with pytest.raises((FileNotFoundError, ValueError)):
        load_stage1_prompt("stage1_does_not_exist")
    with pytest.raises((FileNotFoundError, ValueError)):
        load_stage1_prompt("../secret")


def test_pass1a_shx_discovery_merges_and_recomputes_plan_bbox_before_pass1c(
    tmp_path: Path,
) -> None:
    img_path = _write_blank_page(tmp_path, "S101.png", width_px=3500, height_px=2400)
    page = NormalizedPage(
        source_file="S101.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.MIXED,
        image_path=str(img_path),
        width_px=3500,
        height_px=2400,
    )
    packet = IngestPacketResult(packet_id="pkt-1a", pages=[page])

    existing_beam = _make_region(
        "p1_tbl_01",
        ScheduleKind.BEAM_SCHEDULE,
        (0.0, 0.0, 900.0, 800.0),
        anchor_text="BEAM SCHEDULE",
    )

    def handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if schema_name == "stage1_shx_discovery":
            return {
                "tables": [
                    # High IoU (>= 0.35) duplicate of existing_beam -> must NOT be added
                    {
                        "bbox_px": [20.0, 15.0, 880.0, 790.0],
                        "schedule_kind": "BEAM_SCHEDULE",
                        "anchor_text": "BEAM SCHEDULE",
                        "confidence": 0.9,
                    },
                    # New SHX SLAB_SCHEDULE table at bottom-left -> must be merged & excluded from Pass 1C
                    {
                        "bbox_px": [0.0, 900.0, 950.0, 2400.0],
                        "schedule_kind": "SLAB_SCHEDULE",
                        "anchor_text": "SLAB SCHEDULE",
                        "confidence": 0.92,
                    },
                ]
            }
        if schema_name == "stage1_beam_schedule":
            return {
                "rows": [
                    {
                        "mark": "B1",
                        "width": "230mm",
                        "depth_or_thick": "450mm",
                        "source_unit": "mm",
                    }
                ]
            }
        if schema_name == "stage1_slab_schedule":
            return {
                "rows": [
                    {
                        "mark": "S1",
                        "depth_or_thick": "150mm",
                        "source_unit": "mm",
                    }
                ]
            }
        if schema_name == "stage1_plan_tags":
            return {"detections": []}
        raise AssertionError(f"Unexpected schema_name: {schema_name}")

    gw = _RecordingGateway(handler)
    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={("S101.pdf", 1): [existing_beam]},
        vlm_gateway=gw,
    )

    assert warnings == []
    schemas_called = [c["schema_name"] for c in gw.calls]
    assert schemas_called[0] == "stage1_shx_discovery"
    assert "stage1_beam_schedule" in schemas_called
    assert "stage1_slab_schedule" in schemas_called
    assert schemas_called.count("stage1_beam_schedule") == 1  # duplicate Pass 1A box ignored

    # Pass 1C tiles must exclude BOTH existing_beam AND newly discovered SLAB_SCHEDULE [0..950, 900..2400]
    pass1c_calls = [c for c in gw.calls if c["schema_name"] == "stage1_plan_tags"]
    assert len(pass1c_calls) >= 1
    newly_discovered_box = BBoxPx(x0=0.0, y0=900.0, x1=950.0, y1=2400.0)
    for call in pass1c_calls:
        tile_bbox_dict = call["metadata"]["bbox_px"]
        tile_bbox = BBoxPx(**tile_bbox_dict)
        # Disjoint from newly discovered Pass 1A table
        ix0 = max(tile_bbox.x0, newly_discovered_box.x0)
        iy0 = max(tile_bbox.y0, newly_discovered_box.y0)
        ix1 = min(tile_bbox.x1, newly_discovered_box.x1)
        iy1 = min(tile_bbox.y1, newly_discovered_box.y1)
        assert ix1 <= ix0 or iy1 <= iy0
        assert tile_bbox.x0 >= 950.0

    marks = {r.mark for r in rows}
    assert {"B1", "S1"} <= marks


def test_pass1b_dispatches_all_schedule_kinds_and_preserves_units_and_bbox(
    tmp_path: Path,
) -> None:
    img_path = _write_blank_page(tmp_path, "sched.png", width_px=2000, height_px=2000)
    page = NormalizedPage(
        source_file="S202_sched.pdf",
        page_number=2,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=2000,
        height_px=2000,
        text_blocks=[
            TextBlock(
                text='ALL DIMENSIONS IN FT-IN',
                bbox_px=BBoxPx(x0=10.0, y0=10.0, x1=250.0, y1=40.0),
            )
        ],
    )
    packet = IngestPacketResult(packet_id="pkt-1b", pages=[page])

    kinds_and_prompts = [
        (ScheduleKind.BEAM_SCHEDULE, "stage1_beam_schedule", ElementType.BEAM, "B1", '9"', '1\'-4 1/2"'),
        (ScheduleKind.SLAB_SCHEDULE, "stage1_slab_schedule", ElementType.SLAB, "S1", "", '6"'),
        (ScheduleKind.COLUMN_SCHEDULE, "stage1_column_schedule", ElementType.COLUMN, "C1", "300mm", "450mm"),
        (ScheduleKind.FOOTING_SCHEDULE, "stage1_footing_schedule", ElementType.FOOTING, "F1", "180 cm", "45 cm"),
        (ScheduleKind.STAIRCASE_SCHEDULE, "stage1_staircase_schedule", ElementType.STAIRCASE, "ST1", "1.2 m", "0.15 m"),
        (ScheduleKind.SHEAR_WALL_SCHEDULE, "stage1_shear_wall_schedule", ElementType.SHEAR_WALL, "SW1", "250mm", "250mm"),
        (ScheduleKind.FALLBACK_SCHEDULE, "stage1_fallback_schedule", ElementType.BEAM, "GB1", '9"', '12"'),
    ]

    regions: list[TableRegion] = []
    expected_by_region: dict[str, tuple[str, ElementType, str, str, str]] = {}
    for idx, (kind, prompt_name, etype, mark, w, d) in enumerate(kinds_and_prompts):
        y0 = float(idx * 260 + 20)
        box = (50.0, y0, 1950.0, y0 + 220.0)
        rid = f"p2_tbl_{idx+1:02d}"
        regions.append(_make_region(rid, kind, box, source_file="S202_sched.pdf", page_number=2))
        expected_by_region[rid] = (prompt_name, etype, mark, w, d)

    def handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if schema_name == "stage1_plan_tags":
            return {"detections": []}
        rid = metadata["region_id"]
        exp_prompt, etype, mark, w, d = expected_by_region[rid]
        assert schema_name == exp_prompt
        row_payload: dict[str, Any] = {
            "mark": mark,
            "width": w,
            "depth_or_thick": d,
        }
        if schema_name == "stage1_fallback_schedule":
            row_payload["element_type"] = etype.value
        return {"rows": [row_payload]}

    gw = _RecordingGateway(handler)
    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={("S202_sched.pdf", 2): regions},
        vlm_gateway=gw,
    )

    assert warnings == []
    # >= 3 distinct schedule kinds -> Pass 1A SHX discovery must NOT run
    assert all(c["schema_name"] != "stage1_shx_discovery" for c in gw.calls)
    assert len(rows) == 7

    by_mark = {r.mark: r for r in rows}
    assert by_mark["B1"].source_unit == "ft_in"
    assert by_mark["B1"].width == '9"'
    assert by_mark["B1"].depth_or_thick == '1\'-4 1/2"'
    assert by_mark["S1"].source_unit == "ft_in"
    assert by_mark["C1"].source_unit == "mm"
    assert by_mark["F1"].source_unit == "cm"
    assert by_mark["ST1"].source_unit == "m"
    assert by_mark["SW1"].element_type == ElementType.SHEAR_WALL
    assert by_mark["GB1"].element_type == ElementType.BEAM
    assert by_mark["GB1"].source_unit == "ft_in"

    for reg, (_, _, _, mark, _, _) in zip(regions, kinds_and_prompts):
        r = by_mark[mark]
        assert r.bbox_px == reg.bbox_px
        assert r.source_file == "S202_sched.pdf"
        assert r.page_number == 2


def test_dedup_plan_detections_review_focus_4_boundaries() -> None:
    plan_bbox = BBoxPx(x0=0.0, y0=0.0, x1=2600.0, y1=1536.0)
    tiles = generate_plan_tiles(page_number=1, source_file="S101.pdf", plan_bbox=plan_bbox)
    # 2 tiles horizontally: tile 0 [0..1536], tile 1 [1229..2600], overlap band [1229..1536]
    assert len(tiles) == 2

    def det(
        row_id: str,
        mark: str,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        tile_id: str,
        conf: float = 0.9,
    ) -> InternalRowState:
        return InternalRowState(
            row_id=row_id,
            source_file="S101.pdf",
            page_number=1,
            sheet_role=SheetRole.FRAMING_PLAN,
            element_type=ElementType.BEAM,
            mark=mark,
            bbox_px=BBoxPx(x0=x0, y0=y0, x1=x1, y1=y1),
            confidence=conf,
            raw_metadata={"tile_id": tile_id},
        )

    # Case A: Two "B1" detections inside overlap band [1229..1536], 22 px apart (<= 30 px) -> MERGE to 1
    d_a1 = det("a1", "B1", 1300.0, 200.0, 1340.0, 230.0, tiles[0].tile_id, conf=0.88)
    d_a2 = det("a2", "B1", 1322.0, 200.0, 1362.0, 230.0, tiles[1].tile_id, conf=0.95)
    merged_a = dedup_plan_detections([d_a1, d_a2], tiles)
    assert len(merged_a) == 1
    assert merged_a[0].row_id == "a2"  # higher confidence kept

    # Case A2: Two "B1" detections inside overlap band with IoU >= 0.25 even if center_dist > 30 px -> MERGE to 1
    # Box 1: [1250, 400, 1450, 500] (200x100, center 1350), Box 2: [1285, 400, 1485, 500] (center 1385 -> dist=35 > 30, inter=165x100=16500, union=23500 -> IoU=0.702)
    d_iou1 = det("i1", "B1", 1250.0, 400.0, 1450.0, 500.0, tiles[0].tile_id, conf=0.91)
    d_iou2 = det("i2", "B1", 1285.0, 400.0, 1485.0, 500.0, tiles[1].tile_id, conf=0.85)
    merged_iou = dedup_plan_detections([d_iou1, d_iou2], tiles)
    assert len(merged_iou) == 1

    # Case B: "B1" and "B2" only 20 px apart in NON-OVERLAP interior (x=400..440) -> DO NOT merge (2 rows)
    d_b1 = det("b1", "B1", 400.0, 300.0, 440.0, 330.0, tiles[0].tile_id)
    d_b2 = det("b2", "B2", 420.0, 300.0, 460.0, 330.0, tiles[0].tile_id)
    # Even identical marks in non-overlap interior must NOT merge
    d_b1_dup = det("b1_other", "B1", 420.0, 300.0, 460.0, 330.0, tiles[0].tile_id)
    assert len(dedup_plan_detections([d_b1, d_b2], tiles)) == 2
    assert len(dedup_plan_detections([d_b1, d_b1_dup], tiles)) == 2

    # Case C: Two "B1" detections inside overlap band 45 px apart (> 30 px, IoU < 0.25) -> DO NOT merge (2 rows)
    d_c1 = det("c1", "B1", 1300.0, 600.0, 1320.0, 620.0, tiles[0].tile_id)
    d_c2 = det("c2", "B1", 1345.0, 600.0, 1365.0, 620.0, tiles[1].tile_id)
    assert len(dedup_plan_detections([d_c1, d_c2], tiles)) == 2


def test_pass1c_typical_tag_multiplier_and_tile_translation(tmp_path: Path) -> None:
    img_path = _write_blank_page(tmp_path, "plan.png", width_px=2600, height_px=1536)
    page = NormalizedPage(
        source_file="S102_plan.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.FRAMING_PLAN,
        image_path=str(img_path),
        width_px=2600,
        height_px=1536,
    )
    packet = IngestPacketResult(packet_id="pkt-typ", pages=[page])

    def handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        assert schema_name == "stage1_plan_tags"
        tile_id = metadata["tile_id"]
        if tile_id == "p1_r00_c00":
            return {
                "detections": [
                    {
                        "element_type": "SLAB",
                        "mark": "S1 (typ. 4 nos.)",
                        "raw_tag": "S1 (typ. 4 nos.)",
                        "depth_or_thick": "150mm",
                        "source_unit": "mm",
                        "bbox_px": [1300, 100, 1340, 130],
                        "confidence": 0.90,
                    },
                    {
                        "element_type": "COLUMN",
                        "mark": "C2 typ.",
                        "raw_tag": "C2 typ.",
                        "width": "300mm",
                        "depth_or_thick": "300mm",
                        "source_unit": "mm",
                        "bbox_px": [300, 400, 340, 430],
                        "confidence": 0.93,
                    },
                ]
            }
        # Tile 1 starts at x0=1229, so tile-local x=86..126 maps to global x=1315..1355 (15 px away -> deduped!)
        return {
            "detections": [
                {
                    "element_type": "SLAB",
                    "mark": "S1 (typ. 4 nos.)",
                    "raw_tag": "S1 (typ. 4 nos.)",
                    "depth_or_thick": "150mm",
                    "source_unit": "mm",
                    "bbox_px": [86, 100, 126, 130],
                    "confidence": 0.96,
                }
            ]
        }

    gw = _RecordingGateway(handler)
    rows, warnings = extract_packet_stage1(packet=packet, table_regions_by_page={}, vlm_gateway=gw)

    assert warnings == []
    assert len(rows) == 2
    by_mark = {r.mark: r for r in rows}
    s1 = next(r for r in rows if "S1" in r.mark)
    c2 = next(r for r in rows if "C2" in r.mark)
    assert s1.status_flag == StatusFlag.TYPICAL_TAG_MULTIPLIER
    assert s1.plan_count == "4"
    assert s1.confidence == pytest.approx(0.96)
    assert c2.status_flag == StatusFlag.TYPICAL_TAG_MULTIPLIER
    assert len(by_mark) == 2


def test_offline_fallback_vector_dxf_and_scanned_with_ocr_fn(tmp_path: Path) -> None:
    vec_img = _write_blank_page(tmp_path, "vec.png", width_px=1200, height_px=1000)
    dxf_img = _write_blank_page(tmp_path, "dxf.png", width_px=1200, height_px=1000)
    scan_img = _write_blank_page(tmp_path, "scan.png", width_px=1200, height_px=1000)

    vec_page = NormalizedPage(
        source_file="vec.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.MIXED,
        image_path=str(vec_img),
        width_px=1200,
        height_px=1000,
        text_blocks=[
            TextBlock(text="BEAM SCHEDULE", bbox_px=BBoxPx(x0=60, y0=30, x1=300, y1=55)),
            TextBlock(text="B1", bbox_px=BBoxPx(x0=70, y0=120, x1=120, y1=145)),
            TextBlock(text="230x450mm", bbox_px=BBoxPx(x0=150, y0=120, x1=290, y1=145)),
            TextBlock(text="3-16mm bot, 2-12mm top", bbox_px=BBoxPx(x0=320, y0=120, x1=520, y1=145)),
            TextBlock(text="8mm @ 150mm c/c", bbox_px=BBoxPx(x0=540, y0=120, x1=700, y1=145)),
        ],
    )
    dxf_page = NormalizedPage(
        source_file="cad.dxf",
        page_number=1,
        page_kind=PageKind.DXF_SHEET,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(dxf_img),
        width_px=1200,
        height_px=1000,
        text_blocks=[
            TextBlock(text="COLUMN SCHEDULE", bbox_px=BBoxPx(x0=60, y0=30, x1=320, y1=55)),
            TextBlock(text='C1 12"x18" 8-16mm M25 Fe500', bbox_px=BBoxPx(x0=70, y0=120, x1=520, y1=145), source="dxf"),
        ],
    )
    scan_page = NormalizedPage(
        source_file="scan.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(scan_img),
        width_px=1200,
        height_px=1000,
    )

    packet = IngestPacketResult(packet_id="pkt-offline", pages=[vec_page, dxf_page, scan_page])

    vec_tbl = _make_region("p1_tbl_01", ScheduleKind.BEAM_SCHEDULE, (50.0, 80.0, 800.0, 400.0), source_file="vec.pdf")
    dxf_tbl = _make_region("p1_tbl_01", ScheduleKind.COLUMN_SCHEDULE, (50.0, 80.0, 800.0, 400.0), source_file="cad.dxf")
    scan_tbl = _make_region("p1_tbl_01", ScheduleKind.SLAB_SCHEDULE, (50.0, 80.0, 800.0, 400.0), source_file="scan.pdf")

    def failing_handler(*args: Any) -> dict[str, Any]:
        raise AllAiSlotsFailedError("All AI slots exhausted")

    ocr_crops: list[tuple[int, int]] = []

    def fake_ocr(crop_bgr: np.ndarray) -> str:
        ocr_crops.append((crop_bgr.shape[0], crop_bgr.shape[1]))
        return "S1 150mm 10mm @ 150mm c/c M25 Fe500"

    gw = _RecordingGateway(failing_handler)
    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={
            ("vec.pdf", 1): [vec_tbl],
            ("cad.dxf", 1): [dxf_tbl],
            ("scan.pdf", 1): [scan_tbl],
        },
        vlm_gateway=gw,
        ocr_fn=fake_ocr,
    )

    assert len(ocr_crops) == 1
    assert ocr_crops[0] == (320, 750)  # height = 400-80, width = 800-50
    assert len(rows) >= 3
    assert any("fallback" in w.lower() or "allaislotsfailed" in w.lower() or "ai" in w.lower() for w in warnings)

    for row in rows:
        assert row.status_flag == StatusFlag.EXTRACTED_OFFLINE_FALLBACK
        assert row.manual_review_status == "NEEDS_HUMAN_REVIEW"

    by_src = {r.source_file: r for r in rows}
    assert by_src["vec.pdf"].mark == "B1"
    assert by_src["vec.pdf"].source_unit == "mm"
    assert by_src["cad.dxf"].mark == "C1"
    assert by_src["cad.dxf"].source_unit == "ft_in"
    assert by_src["scan.pdf"].mark == "S1"
    assert by_src["scan.pdf"].element_type == ElementType.SLAB
    assert by_src["scan.pdf"].bbox_px == scan_tbl.bbox_px


def test_checkpoint_persists_crop1_and_skips_on_resume(tmp_path: Path) -> None:
    img_path = _write_blank_page(tmp_path, "ckpt.png", width_px=1200, height_px=1200)
    page = NormalizedPage(
        source_file="ckpt.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=1200,
        height_px=1200,
    )
    packet = IngestPacketResult(packet_id="pkt-ckpt", pages=[page])
    reg1 = _make_region("p1_tbl_01", ScheduleKind.BEAM_SCHEDULE, (40.0, 40.0, 1160.0, 560.0), source_file="ckpt.pdf")
    reg2 = _make_region("p1_tbl_02", ScheduleKind.COLUMN_SCHEDULE, (40.0, 620.0, 1160.0, 1160.0), source_file="ckpt.pdf")
    regions_map = {("ckpt.pdf", 1): [reg1, reg2]}
    ckpt_dir = tmp_path / "checkpoints"

    # Run 1: crop 1 succeeds, crop 2 raises AllAiSlotsFailedError
    def run1_handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if metadata.get("region_id") == "p1_tbl_01":
            return {
                "rows": [
                    {
                        "mark": "B1",
                        "width": "230mm",
                        "depth_or_thick": "450mm",
                        "source_unit": "mm",
                    }
                ]
            }
        raise AllAiSlotsFailedError("Quota exceeded mid-packet on crop 2")

    gw1 = _RecordingGateway(run1_handler)
    rows1, warnings1 = extract_packet_stage1(
        packet=packet,
        table_regions_by_page=regions_map,
        vlm_gateway=gw1,
        checkpoint_dir=ckpt_dir,
    )
    assert any(r.mark == "B1" and r.status_flag == StatusFlag.OK for r in rows1)
    assert len(warnings1) >= 1
    ckpt_files = list(ckpt_dir.glob("*.json"))
    assert len(ckpt_files) == 1
    ckpt_data = json.loads(ckpt_files[0].read_text(encoding="utf-8"))
    assert "ckpt.pdf:1:p1_tbl_01" in ckpt_data["pass1b"]
    assert "ckpt.pdf:1:p1_tbl_02" not in ckpt_data["pass1b"]

    # Run 2: healthy gateway must skip crop 1 and only call VLM for crop 2 (+ any Pass 1C tiles)
    def run2_handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if metadata.get("region_id") == "p1_tbl_01":
            raise AssertionError("Crop 1 was already checkpointed and must be skipped!")
        if metadata.get("region_id") == "p1_tbl_02":
            return {
                "rows": [
                    {
                        "mark": "C1",
                        "width": "300mm",
                        "depth_or_thick": "450mm",
                        "source_unit": "mm",
                    }
                ]
            }
        return {"detections": []}

    gw2 = _RecordingGateway(run2_handler)
    rows2, warnings2 = extract_packet_stage1(
        packet=packet,
        table_regions_by_page=regions_map,
        vlm_gateway=gw2,
        checkpoint_dir=ckpt_dir,
    )
    assert warnings2 == []
    assert [c["metadata"].get("region_id") for c in gw2.calls if c["schema_name"] != "stage1_plan_tags"] == ["p1_tbl_02"]
    assert {r.mark for r in rows2} == {"B1", "C1"}


def test_scanned_pdf_missing_tesseract_binary_emits_ocr_unavailable_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    img_path = _write_blank_page(tmp_path, "no_tess.png", width_px=1200, height_px=1000)
    page = NormalizedPage(
        source_file="scan_no_ocr.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=1200,
        height_px=1000,
    )
    packet = IngestPacketResult(packet_id="pkt-no-ocr", pages=[page])
    reg = _make_region(
        "p1_tbl_01",
        ScheduleKind.BEAM_SCHEDULE,
        (50.0, 50.0, 800.0, 500.0),
        source_file="scan_no_ocr.pdf",
    )

    monkeypatch.setattr("app.extractor_vlm.shutil.which", lambda cmd: None)

    def failing_handler(*args: Any) -> dict[str, Any]:
        raise AllAiSlotsFailedError("No AI")

    gw = _RecordingGateway(failing_handler)
    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={("scan_no_ocr.pdf", 1): [reg]},
        vlm_gateway=gw,
        ocr_fn=None,
    )

    assert rows == []
    assert any("OCR_UNAVAILABLE" in w for w in warnings)


def test_image_page_vlm_none_offline_ocr_and_sheet_default_unit_inheritance(
    tmp_path: Path,
) -> None:
    img_path = _write_blank_page(tmp_path, "photo.png", width_px=1000, height_px=800)
    page = NormalizedPage(
        source_file="site_photo.png",
        page_number=1,
        page_kind=PageKind.IMAGE,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=1000,
        height_px=800,
        text_blocks=[
            TextBlock(
                text="ALL DIMENSIONS ARE IN CM",
                bbox_px=BBoxPx(x0=10.0, y0=10.0, x1=300.0, y1=40.0),
            )
        ],
    )
    reg = _make_region(
        "p1_tbl_01",
        ScheduleKind.FOOTING_SCHEDULE,
        (40.0, 60.0, 960.0, 760.0),
        source_file="site_photo.png",
    )
    packet = IngestPacketResult(packet_id="pkt-img-none", pages=[page])

    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={("site_photo.png", 1): [reg]},
        vlm_gateway=None,
        ocr_fn=lambda crop: "F1 180x150x45 M25 Fe500",
    )

    assert len(rows) == 1
    assert rows[0].element_type == ElementType.FOOTING
    assert rows[0].mark == "F1"
    assert rows[0].span_or_length == "180"
    assert rows[0].breadth == "150"
    assert rows[0].depth_or_thick == "45"
    assert rows[0].source_unit == "cm"
    assert rows[0].status_flag == StatusFlag.EXTRACTED_OFFLINE_FALLBACK
    assert rows[0].manual_review_status == "NEEDS_HUMAN_REVIEW"
    assert any("offline" in w.lower() for w in warnings)


def test_offline_rebar_mm_does_not_override_sheet_default_unit_and_cf_footing_mark(
    tmp_path: Path,
) -> None:
    cm_img = _write_blank_page(tmp_path, "cm_footing.png", width_px=1200, height_px=900)
    ft_img = _write_blank_page(tmp_path, "ft_beam.png", width_px=1200, height_px=900)

    cm_page = NormalizedPage(
        source_file="footings_cm.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(cm_img),
        width_px=1200,
        height_px=900,
        text_blocks=[
            TextBlock(
                text="ALL DIMENSIONS ARE IN CM",
                bbox_px=BBoxPx(x0=20.0, y0=15.0, x1=360.0, y1=45.0),
            ),
            TextBlock(
                text="FOOTING SCHEDULE",
                bbox_px=BBoxPx(x0=60.0, y0=55.0, x1=320.0, y1=80.0),
            ),
            TextBlock(
                text="CF1 240x150x50 12mm @ 150mm c/c",
                bbox_px=BBoxPx(x0=70.0, y0=140.0, x1=580.0, y1=170.0),
            ),
        ],
    )
    ft_page = NormalizedPage(
        source_file="beams_ft.dxf",
        page_number=1,
        page_kind=PageKind.DXF_SHEET,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(ft_img),
        width_px=1200,
        height_px=900,
        text_blocks=[
            TextBlock(
                text="ALL DIMENSIONS IN FT-IN",
                bbox_px=BBoxPx(x0=20.0, y0=15.0, x1=360.0, y1=45.0),
            ),
            TextBlock(
                text="B1 9x18 8mm @ 150mm c/c",
                bbox_px=BBoxPx(x0=70.0, y0=140.0, x1=520.0, y1=170.0),
                source="dxf",
            ),
        ],
    )

    cm_reg = _make_region(
        "p1_tbl_01",
        ScheduleKind.FOOTING_SCHEDULE,
        (50.0, 90.0, 900.0, 400.0),
        source_file="footings_cm.pdf",
    )
    ft_reg = _make_region(
        "p1_tbl_01",
        ScheduleKind.BEAM_SCHEDULE,
        (50.0, 90.0, 900.0, 400.0),
        source_file="beams_ft.dxf",
    )
    packet = IngestPacketResult(packet_id="pkt-unit-cf", pages=[cm_page, ft_page])

    rows, warnings = extract_packet_stage1(
        packet=packet,
        table_regions_by_page={
            ("footings_cm.pdf", 1): [cm_reg],
            ("beams_ft.dxf", 1): [ft_reg],
        },
        vlm_gateway=None,
    )

    assert len(rows) == 2
    by_src = {r.source_file: r for r in rows}

    cf_row = by_src["footings_cm.pdf"]
    assert cf_row.mark == "CF1"
    assert cf_row.element_type == ElementType.FOOTING
    assert cf_row.source_unit == "cm"

    ft_row = by_src["beams_ft.dxf"]
    assert ft_row.mark == "B1"
    assert ft_row.element_type == ElementType.BEAM
    assert ft_row.source_unit == "ft_in"
    assert any("offline" in w.lower() for w in warnings)


def test_partial_pass1c_failure_vector_no_duplicates_and_scanned_ocr_runs(
    tmp_path: Path,
) -> None:
    vec_img = _write_blank_page(tmp_path, "vec_p1c.png", width_px=2600, height_px=1536)
    vec_page = NormalizedPage(
        source_file="vec_p1c.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.FRAMING_PLAN,
        image_path=str(vec_img),
        width_px=2600,
        height_px=1536,
        text_blocks=[
            TextBlock(
                text="B1 230x450mm",
                bbox_px=BBoxPx(x0=200.0, y0=200.0, x1=360.0, y1=230.0),
            ),
            TextBlock(
                text="B2 300x500mm",
                bbox_px=BBoxPx(x0=2000.0, y0=200.0, x1=2180.0, y1=230.0),
            ),
        ],
    )

    def vec_handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if schema_name == "stage1_shx_discovery":
            return {"tables": []}
        assert schema_name == "stage1_plan_tags"
        if metadata["tile_id"] == "p1_r00_c00":
            return {
                "detections": [
                    {
                        "element_type": "BEAM",
                        "mark": "B1",
                        "width": "230mm",
                        "depth_or_thick": "450mm",
                        "source_unit": "mm",
                        "bbox_px": [200, 200, 360, 230],
                    }
                ]
            }
        raise AllAiSlotsFailedError("Quota exhausted on tile 1")

    vec_rows, vec_warnings = extract_packet_stage1(
        packet=IngestPacketResult(packet_id="pkt-p1c-vec", pages=[vec_page]),
        table_regions_by_page={},
        vlm_gateway=_RecordingGateway(vec_handler),
    )
    assert any("Pass 1C failed" in w for w in vec_warnings)
    marks_vec = [r.mark for r in vec_rows]
    # B1 came from Tile 0 VLM and must NOT be duplicated by offline fallback; B2 comes from Tile 1 offline fallback.
    assert marks_vec.count("B1") == 1
    assert marks_vec.count("B2") == 1
    b1_row = next(r for r in vec_rows if r.mark == "B1")
    b2_row = next(r for r in vec_rows if r.mark == "B2")
    assert b1_row.status_flag == StatusFlag.PLAN_TAG_ONLY
    assert b2_row.status_flag == StatusFlag.EXTRACTED_OFFLINE_FALLBACK

    # Scanned page WITH non-empty page_regions where Pass 1C fails on Tile 1:
    # offline OCR must still run on uncompleted Tile 1!
    scan_img = _write_blank_page(tmp_path, "scan_p1c.png", width_px=3500, height_px=1536)
    scan_page = NormalizedPage(
        source_file="scan_p1c.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.MIXED,
        image_path=str(scan_img),
        width_px=3500,
        height_px=1536,
    )
    scan_tbl = _make_region(
        "p1_tbl_01",
        ScheduleKind.BEAM_SCHEDULE,
        (0.0, 0.0, 900.0, 1536.0),
        source_file="scan_p1c.pdf",
    )

    def scan_handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if schema_name == "stage1_beam_schedule":
            return {
                "rows": [
                    {
                        "mark": "B1",
                        "width": "230mm",
                        "depth_or_thick": "450mm",
                        "source_unit": "mm",
                    }
                ]
            }
        assert schema_name == "stage1_plan_tags"
        if metadata["tile_id"] == "p1_r00_c00":
            return {
                "detections": [
                    {
                        "element_type": "COLUMN",
                        "mark": "C1",
                        "width": "300mm",
                        "depth_or_thick": "300mm",
                        "source_unit": "mm",
                        "bbox_px": [100, 100, 150, 140],
                    }
                ]
            }
        raise AllAiSlotsFailedError("Quota exhausted on tile 1")

    ocr_calls: list[tuple[int, int]] = []

    def fake_plan_ocr(crop: np.ndarray) -> str:
        ocr_calls.append((crop.shape[0], crop.shape[1]))
        return "C2 350x350mm M25 Fe500"

    scan_rows, _ = extract_packet_stage1(
        packet=IngestPacketResult(packet_id="pkt-p1c-scan", pages=[scan_page]),
        table_regions_by_page={("scan_p1c.pdf", 1): [scan_tbl]},
        vlm_gateway=_RecordingGateway(scan_handler),
        ocr_fn=fake_plan_ocr,
    )
    assert len(ocr_calls) == 1  # uncompleted Tile 1 only (table was completed in Pass 1B)
    assert {r.mark for r in scan_rows} == {"B1", "C1", "C2"}


def test_dedup_4tile_corner_transitive_merge_guard_and_global_bbox_not_shifted(
    tmp_path: Path,
) -> None:
    plan_bbox = BBoxPx(x0=0.0, y0=0.0, x1=2600.0, y1=2600.0)
    tiles = generate_plan_tiles(page_number=1, source_file="S101.pdf", plan_bbox=plan_bbox)
    assert len(tiles) == 4  # 2x2 grid; 4-way overlap corner around x=1229..1536, y=1229..1536

    def det(row_id: str, tile_id: str, x0: float, y0: float, conf: float = 0.9) -> InternalRowState:
        return InternalRowState(
            row_id=row_id,
            source_file="S101.pdf",
            page_number=1,
            sheet_role=SheetRole.FRAMING_PLAN,
            element_type=ElementType.BEAM,
            mark="B1",
            bbox_px=BBoxPx(x0=x0, y0=y0, x1=x0 + 40.0, y1=y0 + 30.0),
            confidence=conf,
            raw_metadata={"tile_id": tile_id},
        )

    # Corner detections from all 4 distinct tiles -> merge to 1, while a second B1 from r00_c01
    # must NOT transitively merge into the already-merged group!
    d00 = det("d00", "p1_r00_c00", 1300.0, 1300.0, conf=0.95)
    d01 = det("d01", "p1_r00_c01", 1305.0, 1305.0, conf=0.90)
    d10 = det("d10", "p1_r01_c00", 1310.0, 1300.0, conf=0.88)
    d11 = det("d11", "p1_r01_c01", 1305.0, 1310.0, conf=0.87)
    d01_second = det("d01_b", "p1_r00_c01", 1312.0, 1308.0, conf=0.86)

    merged = dedup_plan_detections([d00, d01, d10, d11, d01_second], tiles)
    assert len(merged) == 2
    assert set(merged[0].raw_metadata["merged_tile_ids"]) == {
        "p1_r00_c00",
        "p1_r00_c01",
        "p1_r01_c00",
        "p1_r01_c01",
    }
    assert merged[1].row_id == "d01_b"

    # global_bbox_px with x1 <= tb.width on Tile 1 (x0=1229, width=1371) must NOT be double-shifted
    img_path = _write_blank_page(tmp_path, "global_bbox.png", width_px=2600, height_px=1536)
    page = NormalizedPage(
        source_file="S102.pdf",
        page_number=1,
        page_kind=PageKind.SCANNED_PDF,
        sheet_role=SheetRole.FRAMING_PLAN,
        image_path=str(img_path),
        width_px=2600,
        height_px=1536,
    )

    def global_handler(
        prompt: str, image_bytes: bytes, schema_name: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        if metadata["tile_id"] == "p1_r00_c01":
            return {
                "detections": [
                    {
                        "element_type": "COLUMN",
                        "mark": "C1",
                        "width": "300mm",
                        "depth_or_thick": "300mm",
                        "source_unit": "mm",
                        # 1350 <= tb.width (1371), previously misclassified as tile-local!
                        "global_bbox_px": [1300.0, 200.0, 1350.0, 240.0],
                    }
                ]
            }
        return {"detections": []}

    rows, _ = extract_packet_stage1(
        packet=IngestPacketResult(packet_id="pkt-global", pages=[page]),
        table_regions_by_page={},
        vlm_gateway=_RecordingGateway(global_handler),
    )
    assert len(rows) == 1
    assert rows[0].bbox_px == BBoxPx(x0=1300.0, y0=200.0, x1=1350.0, y1=240.0)


def test_offline_3rd_dim_ft_in_two_zone_ties_and_mesh_routing(tmp_path: Path) -> None:
    img_path = _write_blank_page(tmp_path, "offline_syntax.png", width_px=1200, height_px=900)
    page = NormalizedPage(
        source_file="mixed_syntax.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=SheetRole.SCHEDULE,
        image_path=str(img_path),
        width_px=1200,
        height_px=900,
        text_blocks=[
            TextBlock(
                text='F1 6\'-0" x 5\'-0" x 1\'-6" 12mm @ 150mm c/c',
                bbox_px=BBoxPx(x0=60.0, y0=120.0, x1=720.0, y1=145.0),
            ),
            TextBlock(
                text="B1 230x450mm 3-16mm bot 8mm @ 100/200mm c/c",
                bbox_px=BBoxPx(x0=60.0, y0=320.0, x1=720.0, y1=345.0),
            ),
            TextBlock(
                text="ST1 150mm 10mm @ 150mm c/c",
                bbox_px=BBoxPx(x0=60.0, y0=520.0, x1=720.0, y1=545.0),
            ),
            TextBlock(
                text="SW1 250mm 12mm @ 200mm c/c",
                bbox_px=BBoxPx(x0=60.0, y0=620.0, x1=720.0, y1=645.0),
            ),
        ],
    )
    regions = [
        _make_region("p1_tbl_01", ScheduleKind.FOOTING_SCHEDULE, (40.0, 90.0, 800.0, 200.0), source_file="mixed_syntax.pdf"),
        _make_region("p1_tbl_02", ScheduleKind.BEAM_SCHEDULE, (40.0, 280.0, 800.0, 400.0), source_file="mixed_syntax.pdf"),
        _make_region("p1_tbl_03", ScheduleKind.STAIRCASE_SCHEDULE, (40.0, 480.0, 800.0, 580.0), source_file="mixed_syntax.pdf"),
        _make_region("p1_tbl_04", ScheduleKind.SHEAR_WALL_SCHEDULE, (40.0, 590.0, 800.0, 700.0), source_file="mixed_syntax.pdf"),
    ]
    rows, _ = extract_packet_stage1(
        packet=IngestPacketResult(packet_id="pkt-syntax", pages=[page]),
        table_regions_by_page={("mixed_syntax.pdf", 1): regions},
        vlm_gateway=None,
    )
    by_mark = {r.mark: r for r in rows}

    f1 = by_mark["F1"]
    assert f1.element_type == ElementType.FOOTING
    assert f1.span_or_length == "6'-0\""
    assert f1.breadth == "5'-0\""
    assert f1.depth_or_thick == "1'-6\""
    assert f1.source_unit == "ft_in"
    assert f1.main_rebar_spec == "12mm @ 150mm c/c"
    assert f1.stirrup_or_tie_spec == ""

    b1 = by_mark["B1"]
    assert b1.stirrup_or_tie_spec == "8mm @ 100/200mm c/c"

    assert by_mark["ST1"].main_rebar_spec == "10mm @ 150mm c/c"
    assert by_mark["ST1"].stirrup_or_tie_spec == ""
    assert by_mark["SW1"].main_rebar_spec == "12mm @ 200mm c/c"
    assert by_mark["SW1"].stirrup_or_tie_spec == ""
