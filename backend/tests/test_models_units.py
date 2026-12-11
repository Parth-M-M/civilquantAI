from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import (  # noqa: E402
    CSV_COLUMNS,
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
    VectorSegment,
)
from app.units import (  # noqa: E402
    ParsedDimension,
    detect_unit_tag,
    format_in_unit,
    parse_dimension_preserving_unit,
    parse_dual_unit_cell,
)


class TestModelsAndCsvSchema:
    def test_csv_columns_exact_20_column_order(self) -> None:
        expected = (
            "row_id",
            "source_file",
            "page_number",
            "sheet_role",
            "element_type",
            "mark",
            "zone_or_level",
            "width",
            "depth_or_thick",
            "span_or_length",
            "breadth",
            "plan_count",
            "concrete_grade",
            "steel_grade",
            "main_rebar_spec",
            "dist_or_sec_rebar_spec",
            "stirrup_or_tie_spec",
            "source_unit",
            "status_flag",
            "manual_review_status",
        )
        assert isinstance(CSV_COLUMNS, tuple)
        assert len(CSV_COLUMNS) == 20
        assert CSV_COLUMNS == expected

    def test_enums_have_expected_members(self) -> None:
        assert {e.value for e in ElementType} == {
            "SLAB",
            "BEAM",
            "COLUMN",
            "FOOTING",
            "STAIRCASE",
            "SHEAR_WALL",
        }
        assert {e.value for e in SheetRole} == {
            "FRAMING_PLAN",
            "SCHEDULE",
            "FOUNDATION_PLAN",
            "STAIRCASE_DETAIL",
            "MIXED",
            "UNKNOWN",
        }
        assert {e.value for e in PageKind} == {
            "VECTOR_PDF",
            "SCANNED_PDF",
            "DXF_SHEET",
            "IMAGE",
        }
        assert {e.value for e in ScheduleKind} == {
            "BEAM_SCHEDULE",
            "SLAB_SCHEDULE",
            "COLUMN_SCHEDULE",
            "FOOTING_SCHEDULE",
            "STAIRCASE_SCHEDULE",
            "SHEAR_WALL_SCHEDULE",
            "FALLBACK_SCHEDULE",
        }
        assert {e.value for e in StatusFlag} == {
            "OK",
            "PLAN_TAG_ONLY",
            "SCHEDULE_ONLY",
            "TYPICAL_TAG_MULTIPLIER",
            "EXTRACTED_OFFLINE_FALLBACK",
            "NEEDS_HUMAN_REVIEW",
            "REVIEW_UNIT",
            "REVIEW_DIMENSION",
            "REVIEW_GRADE",
            "UNSUPPORTED_FILE",
        }

    def test_bbox_properties_and_validation(self) -> None:
        box = BBoxPx(x0=10.0, y0=20.0, x1=110.0, y1=70.0)
        assert box.width == 100.0
        assert box.height == 50.0
        assert box.center == (60.0, 45.0)
        assert box.area == 5000.0

        with pytest.raises(ValidationError):
            BBoxPx(x0=100.0, y0=10.0, x1=50.0, y1=50.0)
        with pytest.raises(ValidationError):
            BBoxPx(x0=10.0, y0=100.0, x1=50.0, y1=50.0)
        with pytest.raises(ValidationError):
            BBoxPx(x0=float("nan"), y0=0.0, x1=10.0, y1=10.0)

    def test_stage_0_to_3_models_and_to_csv_dict(self) -> None:
        bbox = BBoxPx(x0=0.0, y0=0.0, x1=500.0, y1=300.0)
        tb = TextBlock(text="BEAM SCHEDULE", bbox_px=bbox, source="pdf")
        vs = VectorSegment(x0=100.0, y0=100.0, x1=10.0, y1=20.0, layer="BEAMS")
        assert tb.source == "pdf"
        assert vs.x1 < vs.x0  # directional vector segments allowed

        page = NormalizedPage(
            source_file="structural_01.pdf",
            page_number=1,
            page_kind=PageKind.VECTOR_PDF,
            sheet_role=SheetRole.SCHEDULE,
            image_path="out/page_1.png",
            width_px=3500,
            height_px=2400,
            text_blocks=[tb],
            vector_segments=[vs],
            vector_line_count=1,
        )
        assert page.dpi == 300
        assert page.deskew_angle_deg == 0.0
        assert page.needs_orientation_check is False

        region = TableRegion(
            region_id="reg-1",
            source_file="structural_01.pdf",
            page_number=1,
            bbox_px=bbox,
            schedule_kind=ScheduleKind.BEAM_SCHEDULE,
            anchor_text="BEAM SCHEDULE",
        )
        tile = PlanTile(
            tile_id="tile-0-0",
            source_file="structural_01.pdf",
            page_number=1,
            bbox_px=BBoxPx(x0=0.0, y0=0.0, x1=1536.0, y1=1536.0),
            overlap_bands_px=[BBoxPx(x0=1229.0, y0=0.0, x1=1536.0, y1=1536.0)],
        )
        packet = IngestPacketResult(packet_id="pkt-1", pages=[page])
        assert packet.pages[0].page_number == 1
        assert region.confidence == 1.0
        assert len(tile.overlap_bands_px) == 1

        row = InternalRowState(
            row_id="row-1",
            source_file="structural_01.pdf",
            page_number=2,
            sheet_role=SheetRole.SCHEDULE,
            element_type=ElementType.BEAM,
            mark="B1",
            zone_or_level="First Floor",
            width="230mm",
            depth_or_thick="450mm",
            span_or_length="4.5 m",
            breadth="",
            plan_count="3",
            concrete_grade="M25",
            steel_grade="Fe500",
            main_rebar_spec="3-16mm bot, 2-12mm top",
            dist_or_sec_rebar_spec="",
            stirrup_or_tie_spec="8mm @ 150mm c/c",
            source_unit="mm",
            status_flag=StatusFlag.OK,
            manual_review_status="VERIFIED",
            bbox_px=bbox,
        )
        csv_dict = row.to_csv_dict()
        assert tuple(csv_dict.keys()) == CSV_COLUMNS
        assert all(isinstance(v, str) for v in csv_dict.values())
        assert csv_dict["page_number"] == "2"
        assert csv_dict["sheet_role"] == "SCHEDULE"
        assert csv_dict["element_type"] == "BEAM"
        assert csv_dict["status_flag"] == "OK"
        assert csv_dict["mark"] == "B1"

        with pytest.raises(ValidationError):
            InternalRowState(row_id="r", source_file="f.pdf", page_number=0)


class TestUnitsParsersAndFormatter:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ('9"', "ft_in"),
            ('1\'-4 1/2"', "ft_in"),
            ("1\u2032-4 1/2\u2033", "ft_in"),
            ("10 ft", "ft_in"),
            ("6 in", "ft_in"),
            ("230mm", "mm"),
            ("230 mm", "mm"),
            ("45 cm", "cm"),
            ("3.2 m", "m"),
            ('230mm (9")', "mm"),
            ('9" (230mm)', "ft_in"),
            ("230", None),
            ("", None),
            ("main beam", None),
        ],
    )
    def test_detect_unit_tag(self, raw: str, expected: str | None) -> None:
        assert detect_unit_tag(raw) == expected

    def test_parse_imperial_dimensions(self) -> None:
        d1 = parse_dimension_preserving_unit('9"')
        assert isinstance(d1, ParsedDimension)
        assert d1.is_valid is True
        assert d1.needs_review is False
        assert d1.unit == "ft_in"
        assert d1.value_m == pytest.approx(0.2286)
        assert d1.value_mm == pytest.approx(228.6)

        d2 = parse_dimension_preserving_unit('1\'-4 1/2"')
        assert d2.is_valid is True
        assert d2.needs_review is False
        assert d2.unit == "ft_in"
        assert d2.value_m == pytest.approx(0.4191)
        assert d2.value_mm == pytest.approx(419.1)

        d3 = parse_dimension_preserving_unit("1\u2032\u20134 1/2\u2033")
        assert d3.is_valid is True
        assert d3.unit == "ft_in"
        assert d3.value_m == pytest.approx(0.4191)

        d4 = parse_dimension_preserving_unit("10'")
        assert d4.is_valid is True
        assert d4.unit == "ft_in"
        assert d4.value_m == pytest.approx(3.048)

        d5 = parse_dimension_preserving_unit("1 ft 6 in")
        assert d5.is_valid is True
        assert d5.unit == "ft_in"
        assert d5.value_m == pytest.approx(0.4572)

    def test_parse_metric_dimensions(self) -> None:
        d_mm = parse_dimension_preserving_unit("230mm")
        assert d_mm.is_valid is True
        assert d_mm.needs_review is False
        assert d_mm.unit == "mm"
        assert d_mm.value_m == pytest.approx(0.23)
        assert d_mm.value_mm == pytest.approx(230.0)

        d_cm = parse_dimension_preserving_unit("45 cm")
        assert d_cm.is_valid is True
        assert d_cm.needs_review is False
        assert d_cm.unit == "cm"
        assert d_cm.value_m == pytest.approx(0.45)
        assert d_cm.value_mm == pytest.approx(450.0)

        d_m = parse_dimension_preserving_unit("3.2 m")
        assert d_m.is_valid is True
        assert d_m.needs_review is False
        assert d_m.unit == "m"
        assert d_m.value_m == pytest.approx(3.2)
        assert d_m.value_mm == pytest.approx(3200.0)

    def test_parse_default_unit_inheritance(self) -> None:
        d_mm = parse_dimension_preserving_unit("230", default_unit="mm")
        assert d_mm.is_valid is True
        assert d_mm.needs_review is False
        assert d_mm.unit == "mm"
        assert d_mm.value_m == pytest.approx(0.23)

        d_cm = parse_dimension_preserving_unit("45", default_unit="cm")
        assert d_cm.is_valid is True
        assert d_cm.unit == "cm"
        assert d_cm.value_m == pytest.approx(0.45)

        d_m = parse_dimension_preserving_unit("3.2", default_unit="m")
        assert d_m.is_valid is True
        assert d_m.unit == "m"
        assert d_m.value_m == pytest.approx(3.2)

        d_ft_in = parse_dimension_preserving_unit("9", default_unit="ft_in")
        assert d_ft_in.is_valid is True
        assert d_ft_in.unit == "ft_in"
        assert d_ft_in.value_m == pytest.approx(0.2286)

        # Bare number without default_unit cannot guess scale silently
        d_none = parse_dimension_preserving_unit("230")
        assert d_none.is_valid is False
        assert d_none.needs_review is True

    @pytest.mark.parametrize("raw", ["", "   ", "N/A", "-", "-230mm", "0mm", '1/0"'])
    def test_parse_invalid_and_empty_inputs(self, raw: str) -> None:
        parsed = parse_dimension_preserving_unit(raw)
        assert parsed.is_valid is False
        assert parsed.needs_review is True

    def test_parse_dual_unit_cell(self) -> None:
        dims = parse_dual_unit_cell('230x450 (9"x18")')
        assert len(dims) == 2
        assert dims[0].is_valid is True
        assert dims[0].needs_review is False
        assert dims[0].unit == "mm"
        assert dims[0].value_mm == pytest.approx(230.0)
        assert dims[1].is_valid is True
        assert dims[1].needs_review is False
        assert dims[1].unit == "mm"
        assert dims[1].value_mm == pytest.approx(450.0)

        # Conflicting dual units flag needs_review
        conflict = parse_dual_unit_cell('230x450 (12"x24")')
        assert len(conflict) == 2
        assert all(d.needs_review for d in conflict)

        # Single dimension with dual-unit parenthetical
        single = parse_dual_unit_cell('230mm (9")')
        assert len(single) == 1
        assert single[0].is_valid is True
        assert single[0].needs_review is False
        assert single[0].value_mm == pytest.approx(230.0)

        # Imperial primary with bare metric parenthetical
        imp_first = parse_dual_unit_cell('9"x18" (230x450)')
        assert len(imp_first) == 2
        assert all(d.is_valid and not d.needs_review and d.unit == "ft_in" for d in imp_first)

        # Trailing shared unit
        trailing = parse_dual_unit_cell("300 x 600 mm")
        assert len(trailing) == 2
        assert trailing[0].unit == "mm"
        assert trailing[0].value_mm == pytest.approx(300.0)
        assert trailing[1].value_mm == pytest.approx(600.0)

        # Empty & invalid
        assert parse_dual_unit_cell("") == []
        invalid = parse_dual_unit_cell("TBD")
        assert len(invalid) == 1
        assert invalid[0].is_valid is False
        assert invalid[0].needs_review is True

    @pytest.mark.parametrize(
        ("value_m", "unit"),
        [
            (0.23, "mm"),
            (0.45, "cm"),
            (3.2, "m"),
            (0.2286, "ft_in"),
            (0.4191, "ft_in"),
            (3.048, "ft_in"),
        ],
    )
    def test_format_in_unit_round_trips(self, value_m: float, unit: str) -> None:
        formatted = format_in_unit(value_m, unit)
        reparsed = parse_dimension_preserving_unit(formatted)
        assert reparsed.is_valid is True
        assert reparsed.unit == unit
        assert reparsed.value_m == pytest.approx(value_m, rel=1e-4, abs=1e-4)

    def test_format_in_unit_invalid_inputs(self) -> None:
        with pytest.raises(ValueError):
            format_in_unit(-1.0, "mm")
        with pytest.raises(ValueError):
            format_in_unit(1.0, "yards")

    def test_ft_in_aliases_negative_zero_rejection_and_12in_carry(self) -> None:
        # "ft-in" and "ft/in" aliases accepted case-insensitively
        for alias in ("ft-in", "FT-IN", "ft/in"):
            parsed = parse_dimension_preserving_unit("9", default_unit=alias)
            assert parsed.is_valid is True
            assert parsed.needs_review is False
            assert parsed.unit == "ft_in"
            assert parsed.value_m == pytest.approx(0.2286)
            assert format_in_unit(0.2286, alias) == '9"'

        # Leading-minus zero-foot/zero-inch forms must be rejected & flagged
        for bad in ('-0 1/2"', "-0'-9\""):
            res = parse_dimension_preserving_unit(bad)
            assert res.is_valid is False
            assert res.needs_review is True

        # Carry 12" cleanly into whole feet
        assert format_in_unit(0.3047, "ft_in") == "1'-0\""
        assert format_in_unit(0.6095, "ft_in") == "2'-0\""
