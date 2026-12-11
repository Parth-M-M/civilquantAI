from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.classifier import (  # noqa: E402
    DEFAULT_OVERLAP_RATIO,
    DEFAULT_TILE_SIZE,
    bbox_iou,
    compute_plan_bbox,
    detect_table_regions,
    generate_plan_tiles,
    resolve_sheet_defaults,
)
from app.models import (  # noqa: E402
    BBoxPx,
    NormalizedPage,
    PageKind,
    PlanTile,
    ScheduleKind,
    SheetRole,
    TableRegion,
    TextBlock,
)


def _draw_grid_table(
    img: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    rows: int = 5,
    cols: int = 4,
    thickness: int = 3,
    color: tuple[int, int, int] = (0, 0, 0),
) -> None:
    """Draw a crisp grid table on a BGR canvas."""
    cv2.rectangle(img, (x0, y0), (x1, y1), color, thickness)
    for r in range(1, rows):
        y = int(round(y0 + (y1 - y0) * (r / rows)))
        cv2.line(img, (x0, y), (x1, y), color, thickness)
    for c in range(1, cols):
        x = int(round(x0 + (x1 - x0) * (c / cols)))
        cv2.line(img, (x, y0), (x, y1), color, thickness)


def _draw_framing_plan(img: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> None:
    """Draw a synthetic framing plan with overhanging grid axes, columns, and beam lines."""
    # Overhanging grid lines with grid bubbles at the top/left (typical framing plan)
    gx_coords = [x0 + 180, x0 + 850, x1 - 220]
    gy_coords = [y0 + 180, y0 + 950, y1 - 220]
    for gx in gx_coords:
        cv2.line(img, (gx, y0 + 60), (gx, y1 - 60), (80, 80, 80), 2)
        cv2.circle(img, (gx, y0 + 40), 22, (0, 0, 0), 2)
    for gy in gy_coords:
        cv2.line(img, (x0 + 60, gy), (x1 - 60, gy), (80, 80, 80), 2)
        cv2.circle(img, (x0 + 40, gy), 22, (0, 0, 0), 2)

    # Filled column squares at grid intersections
    for gx in gx_coords:
        for gy in gy_coords:
            cv2.rectangle(img, (gx - 18, gy - 18), (gx + 18, gy + 18), (0, 0, 0), -1)


def _make_page(
    image_path: str = "dummy.png",
    width_px: int = 3500,
    height_px: int = 2400,
    sheet_role: SheetRole = SheetRole.MIXED,
    text_blocks: list[TextBlock] | None = None,
) -> NormalizedPage:
    return NormalizedPage(
        source_file="S101_mixed.pdf",
        page_number=1,
        page_kind=PageKind.VECTOR_PDF,
        sheet_role=sheet_role,
        image_path=image_path,
        width_px=width_px,
        height_px=height_px,
        dpi=300,
        text_blocks=text_blocks or [],
    )


def test_bbox_iou_values() -> None:
    a = BBoxPx(x0=0.0, y0=0.0, x1=100.0, y1=100.0)
    b_disjoint = BBoxPx(x0=200.0, y0=200.0, x1=300.0, y1=300.0)
    b_touching = BBoxPx(x0=100.0, y0=0.0, x1=200.0, y1=100.0)
    b_partial = BBoxPx(x0=50.0, y0=0.0, x1=150.0, y1=100.0)
    b_inner = BBoxPx(x0=25.0, y0=25.0, x1=75.0, y1=75.0)
    b_zero = BBoxPx(x0=10.0, y0=10.0, x1=10.0, y1=50.0)

    assert bbox_iou(a, a) == pytest.approx(1.0)
    assert bbox_iou(a, b_disjoint) == pytest.approx(0.0)
    assert bbox_iou(a, b_touching) == pytest.approx(0.0)
    # Intersection = 50*100 = 5000, Union = 10000 + 10000 - 5000 = 15000
    assert bbox_iou(a, b_partial) == pytest.approx(1.0 / 3.0)
    # Inner = 2500, Outer = 10000 -> IoU = 0.25
    assert bbox_iou(a, b_inner) == pytest.approx(0.25)
    assert bbox_iou(b_zero, b_zero) == pytest.approx(0.0)


def test_detect_table_regions_blueprint_with_two_tables_and_framing_plan(tmp_path: Path) -> None:
    canvas = np.full((2400, 3500, 3), 255, dtype=np.uint8)
    beam_box = (120, 180, 1080, 860)
    col_box = (120, 1040, 1080, 1720)
    _draw_grid_table(canvas, *beam_box, rows=6, cols=4)
    _draw_grid_table(canvas, *col_box, rows=6, cols=4)
    _draw_framing_plan(canvas, 1280, 160, 3360, 2240)

    img_path = tmp_path / "sheet.png"
    assert cv2.imwrite(str(img_path), canvas)

    text_blocks = [
        TextBlock(text="BEAM SCHEDULE", bbox_px=BBoxPx(x0=140, y0=120, x1=460, y1=165)),
        TextBlock(text="COLUMN SCHEDULE", bbox_px=BBoxPx(x0=140, y0=980, x1=520, y1=1025)),
        TextBlock(text="FRAMING PLAN", bbox_px=BBoxPx(x0=2000, y0=2250, x1=2450, y1=2300)),
        TextBlock(text="B1 230x450", bbox_px=BBoxPx(x0=1700, y0=320, x1=1860, y1=350)),
        TextBlock(text="S1 150mm", bbox_px=BBoxPx(x0=2100, y0=720, x1=2250, y1=750)),
    ]
    page = _make_page(image_path=str(img_path), text_blocks=text_blocks)

    # Load from disk when image_bgr is None
    regions = detect_table_regions(page)
    assert len(regions) == 2
    assert all(isinstance(r, TableRegion) for r in regions)
    assert regions[0].schedule_kind == ScheduleKind.BEAM_SCHEDULE
    assert regions[1].schedule_kind == ScheduleKind.COLUMN_SCHEDULE
    assert "BEAM SCHEDULE" in regions[0].anchor_text.upper()
    assert "COLUMN SCHEDULE" in regions[1].anchor_text.upper()

    gt_beam = BBoxPx(x0=float(beam_box[0]), y0=float(beam_box[1]), x1=float(beam_box[2]), y1=float(beam_box[3]))
    gt_col = BBoxPx(x0=float(col_box[0]), y0=float(col_box[1]), x1=float(col_box[2]), y1=float(col_box[3]))
    assert bbox_iou(regions[0].bbox_px, gt_beam) >= 0.92
    assert bbox_iou(regions[1].bbox_px, gt_col) >= 0.92

    # Direct image_bgr call should yield identical results
    regions_direct = detect_table_regions(page, image_bgr=canvas)
    assert [r.schedule_kind for r in regions_direct] == [
        ScheduleKind.BEAM_SCHEDULE,
        ScheduleKind.COLUMN_SCHEDULE,
    ]


@pytest.mark.parametrize(
    ("anchor_text", "sheet_role", "expected_kind"),
    [
        ("SLAB SCHEDULE", SheetRole.SCHEDULE, ScheduleKind.SLAB_SCHEDULE),
        ("FOOTING SCHEDULE", SheetRole.SCHEDULE, ScheduleKind.FOOTING_SCHEDULE),
        ("STAIRCASE SCHEDULE", SheetRole.SCHEDULE, ScheduleKind.STAIRCASE_SCHEDULE),
        ("SHEAR WALL SCHEDULE", SheetRole.SCHEDULE, ScheduleKind.SHEAR_WALL_SCHEDULE),
        ("MISC NOTES", SheetRole.UNKNOWN, ScheduleKind.FALLBACK_SCHEDULE),
        ("", SheetRole.FOUNDATION_PLAN, ScheduleKind.FOOTING_SCHEDULE),
        ("", SheetRole.STAIRCASE_DETAIL, ScheduleKind.STAIRCASE_SCHEDULE),
    ],
)
def test_detect_table_regions_schedule_kinds_and_role_fallback(
    anchor_text: str,
    sheet_role: SheetRole,
    expected_kind: ScheduleKind,
) -> None:
    canvas = np.full((1400, 1800, 3), 255, dtype=np.uint8)
    _draw_grid_table(canvas, 200, 250, 1200, 900, rows=5, cols=4)

    text_blocks = (
        [TextBlock(text=anchor_text, bbox_px=BBoxPx(x0=220, y0=190, x1=650, y1=235))]
        if anchor_text
        else []
    )
    page = _make_page(
        width_px=1800,
        height_px=1400,
        sheet_role=sheet_role,
        text_blocks=text_blocks,
    )

    regions = detect_table_regions(page, image_bgr=canvas)
    assert len(regions) == 1
    assert regions[0].schedule_kind == expected_kind


def test_compute_plan_bbox_excludes_tables_and_handles_full_sheet() -> None:
    tables = [
        TableRegion(
            region_id="p1_tbl_01",
            source_file="S101_mixed.pdf",
            page_number=1,
            bbox_px=BBoxPx(x0=120.0, y0=180.0, x1=1080.0, y1=860.0),
            schedule_kind=ScheduleKind.BEAM_SCHEDULE,
            anchor_text="BEAM SCHEDULE",
        ),
        TableRegion(
            region_id="p1_tbl_02",
            source_file="S101_mixed.pdf",
            page_number=1,
            bbox_px=BBoxPx(x0=120.0, y0=1040.0, x1=1080.0, y1=1720.0),
            schedule_kind=ScheduleKind.COLUMN_SCHEDULE,
            anchor_text="COLUMN SCHEDULE",
        ),
    ]

    plan_bbox = compute_plan_bbox(3500, 2400, tables)
    assert plan_bbox is not None
    for tbl in tables:
        assert bbox_iou(plan_bbox, tbl.bbox_px) == pytest.approx(0.0)
    # Framing plan area on the right [1280..3360, 160..2240] must sit inside plan_bbox
    assert plan_bbox.x0 <= 1280.0
    assert plan_bbox.x1 >= 3360.0
    assert plan_bbox.y0 <= 160.0
    assert plan_bbox.y1 >= 2240.0

    # No tables -> whole sheet
    full_bbox = compute_plan_bbox(3500, 2400, [])
    assert full_bbox == BBoxPx(x0=0.0, y0=0.0, x1=3500.0, y1=2400.0)

    # Full-sheet table -> None
    full_table = [
        TableRegion(
            region_id="p1_tbl_full",
            source_file="S102_sched.pdf",
            page_number=1,
            bbox_px=BBoxPx(x0=20.0, y0=20.0, x1=3480.0, y1=2380.0),
            schedule_kind=ScheduleKind.BEAM_SCHEDULE,
        )
    ]
    assert compute_plan_bbox(3500, 2400, full_table) is None


def test_generate_plan_tiles_overlap_and_small_plan() -> None:
    assert DEFAULT_TILE_SIZE == 1536
    assert DEFAULT_OVERLAP_RATIO == pytest.approx(0.20)

    plan_bbox = BBoxPx(x0=1080.0, y0=0.0, x1=3500.0, y1=2400.0)
    tiles = generate_plan_tiles(
        page_number=1,
        source_file="S101_mixed.pdf",
        plan_bbox=plan_bbox,
    )
    assert len(tiles) == 4
    assert all(isinstance(t, PlanTile) for t in tiles)

    expected_overlap = int(round(DEFAULT_TILE_SIZE * DEFAULT_OVERLAP_RATIO))
    assert expected_overlap == 307

    for tile in tiles:
        assert tile.bbox_px.width <= DEFAULT_TILE_SIZE
        assert tile.bbox_px.height <= DEFAULT_TILE_SIZE
        assert tile.bbox_px.x0 >= plan_bbox.x0
        assert tile.bbox_px.y0 >= plan_bbox.y0
        assert tile.bbox_px.x1 <= plan_bbox.x1
        assert tile.bbox_px.y1 <= plan_bbox.y1
        assert len(tile.overlap_bands_px) == 2
        for band in tile.overlap_bands_px:
            assert band.x0 >= tile.bbox_px.x0
            assert band.y0 >= tile.bbox_px.y0
            assert band.x1 <= tile.bbox_px.x1
            assert band.y1 <= tile.bbox_px.y1
            assert band.width == pytest.approx(expected_overlap) or band.height == pytest.approx(expected_overlap)

    # Verify horizontal adjacency overlap between col 0 and col 1 in top row
    top_left, top_right = tiles[0], tiles[1]
    horiz_overlap = min(top_left.bbox_px.x1, top_right.bbox_px.x1) - max(top_left.bbox_px.x0, top_right.bbox_px.x0)
    assert horiz_overlap == pytest.approx(expected_overlap)

    # Verify vertical adjacency overlap between row 0 and row 1 in left col
    bottom_left = tiles[2]
    vert_overlap = min(top_left.bbox_px.y1, bottom_left.bbox_px.y1) - max(top_left.bbox_px.y0, bottom_left.bbox_px.y0)
    assert vert_overlap == pytest.approx(expected_overlap)

    # Small plan smaller than tile_size -> single tile with no overlap bands
    small_bbox = BBoxPx(x0=50.0, y0=60.0, x1=950.0, y1=760.0)
    small_tiles = generate_plan_tiles(page_number=2, source_file="S103.pdf", plan_bbox=small_bbox)
    assert len(small_tiles) == 1
    assert small_tiles[0].bbox_px == small_bbox
    assert small_tiles[0].overlap_bands_px == []


def test_resolve_sheet_defaults_from_general_notes() -> None:
    page = _make_page(
        text_blocks=[
            TextBlock(text="GENERAL NOTES:", bbox_px=BBoxPx(x0=50, y0=50, x1=300, y1=80)),
            TextBlock(
                text="1. ALL CONCRETE SHALL BE M25 GRADE UNLESS NOTED.",
                bbox_px=BBoxPx(x0=50, y0=90, x1=700, y1=120),
            ),
            TextBlock(
                text="2. REINFORCEMENT STEEL: Fe 500 CONFORMING TO IS 1786.",
                bbox_px=BBoxPx(x0=50, y0=130, x1=720, y1=160),
            ),
            TextBlock(
                text="3. ALL DIMENSIONS ARE IN MM.",
                bbox_px=BBoxPx(x0=50, y0=170, x1=520, y1=200),
            ),
            TextBlock(
                text="4. TYPICAL SLAB THICKNESS = 150 mm UNLESS OTHERWISE SPECIFIED.",
                bbox_px=BBoxPx(x0=50, y0=210, x1=780, y1=240),
            ),
        ]
    )

    defaults = resolve_sheet_defaults(page)
    assert defaults["concrete_grade"] == "M25"
    assert defaults["steel_grade"] == "Fe500"
    assert defaults["default_unit"] == "mm"
    assert defaults["slab_thickness"] == "150 mm"

    empty_page = _make_page(text_blocks=[])
    assert resolve_sheet_defaults(empty_page) == {}


def test_resolve_sheet_defaults_imperial_and_variants() -> None:
    page = _make_page(
        text_blocks=[
            TextBlock(text="CONCRETE: M30", bbox_px=BBoxPx(x0=20, y0=20, x1=220, y1=50)),
            TextBlock(text="STEEL GRADE: Fe550D", bbox_px=BBoxPx(x0=20, y0=60, x1=260, y1=90)),
            TextBlock(text="ALL DIMENSIONS IN FEET & INCHES", bbox_px=BBoxPx(x0=20, y0=100, x1=420, y1=130)),
            TextBlock(text='SLAB THICKNESS = 6"', bbox_px=BBoxPx(x0=20, y0=140, x1=260, y1=170)),
        ]
    )
    defaults = resolve_sheet_defaults(page)
    assert defaults == {
        "concrete_grade": "M30",
        "steel_grade": "Fe550D",
        "default_unit": "ft_in",
        "slab_thickness": '6"',
    }


def test_detect_table_regions_stacked_tables_and_dark_background() -> None:
    # Dark-background blueprint with white grid lines and tightly stacked tables
    canvas = np.full((1800, 1400, 3), 20, dtype=np.uint8)
    for box in [(120, 140, 1000, 740), (120, 820, 1000, 1420)]:
        _draw_grid_table(canvas, *box, rows=5, cols=4, thickness=3, color=(255, 255, 255))

    page = _make_page(
        width_px=1400,
        height_px=1800,
        sheet_role=SheetRole.SCHEDULE,
        text_blocks=[
            TextBlock(text="SLAB SCHEDULE", bbox_px=BBoxPx(x0=140, y0=85, x1=420, y1=125)),
            TextBlock(text="FOOTING SCHEDULE", bbox_px=BBoxPx(x0=140, y0=765, x1=460, y1=805)),
        ],
    )
    regions = detect_table_regions(page, image_bgr=canvas)
    assert [r.schedule_kind for r in regions] == [
        ScheduleKind.SLAB_SCHEDULE,
        ScheduleKind.FOOTING_SCHEDULE,
    ]


def test_resolve_sheet_defaults_mixed_unit_note_and_concrete_grade_priority() -> None:
    page = _make_page(
        text_blocks=[
            TextBlock(
                text="NOTE 1: USE M20 ANCHOR BOLTS FOR BASE PLATES.",
                bbox_px=BBoxPx(x0=20, y0=20, x1=520, y1=50),
            ),
            TextBlock(
                text="NOTE 2: ALL DIMENSIONS ARE IN FEET & INCHES EXCEPT REBAR DIA IN MM.",
                bbox_px=BBoxPx(x0=20, y0=60, x1=760, y1=90),
            ),
            TextBlock(
                text="NOTE 3: CONCRETE GRADE M30 FOR ALL STRUCTURAL MEMBERS.",
                bbox_px=BBoxPx(x0=20, y0=100, x1=640, y1=130),
            ),
        ]
    )
    defaults = resolve_sheet_defaults(page)
    assert defaults["default_unit"] == "ft_in"
    assert defaults["concrete_grade"] == "M30"
