from __future__ import annotations

import io
import math
import sys
from pathlib import Path

import cv2
import ezdxf
import numpy as np
import pymupdf
import pytest
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ingest import (  # noqa: E402
    MAX_FILE_BYTES,
    MAX_PACKET_BYTES,
    MAX_PACKET_FILES,
    MIN_SCHEDULE_TEXT_MATCHES,
    MIN_VECTOR_PATHS,
    TARGET_DPI,
    DwgNotSupportedError,
    IngestError,
    PacketLimitError,
    PathTraversalError,
    UnsupportedFileTypeError,
    classify_pdf_page_kind,
    ingest_packet,
    preprocess_raster_image,
    sanitize_upload_filename,
)
from app.models import (  # noqa: E402
    BBoxPx,
    IngestPacketResult,
    NormalizedPage,
    PageKind,
    SheetRole,
    TextBlock,
)


def _make_grid_image(size: int = 800, step: int = 80, angle_deg: float = 0.0) -> np.ndarray:
    """Create a crisp white-background synthetic structural grid image rotated by angle_deg."""
    img = np.full((size, size, 3), 255, dtype=np.uint8)
    margin = 120
    for coord in range(margin, size - margin + 1, step):
        cv2.line(img, (margin, coord), (size - margin, coord), (0, 0, 0), 2)
        cv2.line(img, (coord, margin), (coord, size - margin), (0, 0, 0), 2)
    if angle_deg != 0.0:
        center = (size / 2.0, size / 2.0)
        mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
        img = cv2.warpAffine(
            img,
            mat,
            (size, size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
    return img


def _measure_dominant_grid_angle_deg(image_bgr: np.ndarray) -> float:
    """Measure median folded line angle in [-45, 45] using Canny + HoughLinesP."""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 1800,
        threshold=50,
        minLineLength=60,
        maxLineGap=10,
    )
    assert lines is not None and len(lines) > 0
    angles: list[float] = []
    for line in lines.reshape(-1, 4):
        x1, y1, x2, y2 = int(line[0]), int(line[1]), int(line[2]), int(line[3])
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1))
        while ang >= 90.0:
            ang -= 180.0
        while ang < -90.0:
            ang += 180.0
        if ang > 45.0:
            ang -= 90.0
        elif ang < -45.0:
            ang += 90.0
        angles.append(ang)
    return float(np.median(angles))


def _make_vector_pdf_bytes() -> bytes:
    """Create a real in-memory vector PDF with >= 30 vector lines and >= 4 schedule tags."""
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)
    shape = page.new_shape()
    for i in range(18):
        y = 100.0 + i * 20.0
        shape.draw_line((60.0, y), (700.0, y))
    for j in range(14):
        x = 60.0 + j * 45.0
        shape.draw_line((x, 100.0), (x, 440.0))
    shape.finish(color=(0, 0, 0), width=1.0)
    shape.commit()

    page.insert_text((70.0, 80.0), "BEAM SCHEDULE", fontsize=12)
    page.insert_text((70.0, 115.0), "B1", fontsize=10)
    page.insert_text((130.0, 115.0), "230x450", fontsize=10)
    page.insert_text((220.0, 115.0), "M25 Fe500", fontsize=10)
    page.insert_text((320.0, 115.0), "2-16mm + 2L-8@150", fontsize=10)

    data = doc.tobytes()
    doc.close()
    return data


def _make_scanned_pdf_with_stamp_bytes() -> bytes:
    """Create a PDF with an embedded raster scan, 35 border lines, and only a TITLE stamp."""
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)

    grid_bgr = _make_grid_image(size=600, step=60, angle_deg=0.0)
    ok, png_buf = cv2.imencode(".png", grid_bgr)
    assert ok
    page.insert_image(pymupdf.Rect(50, 50, 550, 550), stream=png_buf.tobytes())

    shape = page.new_shape()
    for i in range(36):
        y = 30.0 + i * 2.0
        shape.draw_line((20.0, y), (760.0, y))
    shape.finish(color=(0, 0, 0), width=0.5)
    shape.commit()

    page.insert_text((600.0, 560.0), "TITLE", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _make_dxf_with_nested_insert_bytes() -> bytes:
    """Create an ASCII DXF in memory with nested INSERT, ATTRIB, LWPOLYLINE, TEXT, MTEXT, DIMENSION."""
    doc = ezdxf.new("R2010")

    inner = doc.blocks.new("COL_CORE")
    inner.add_line((0.0, 0.0), (20.0, 0.0))
    inner.add_line((20.0, 0.0), (20.0, 20.0))
    inner.add_text("C1", dxfattribs={"insert": (5.0, 5.0), "height": 3.0})

    outer = doc.blocks.new("COL_ASSY")
    outer.add_blockref("COL_CORE", (10.0, 10.0))
    outer.add_attdef("MARK", (2.0, 2.0), dxfattribs={"height": 3.0})

    msp = doc.modelspace()
    ins = msp.add_blockref("COL_ASSY", (100.0, 500.0))
    ins.add_auto_attribs({"MARK": "B1"})

    # Low Y and High Y horizontal lines to explicitly verify Y-flip in pixel output
    msp.add_line((0.0, 50.0), (300.0, 50.0))
    msp.add_line((0.0, 750.0), (300.0, 750.0))
    msp.add_lwpolyline([(0.0, 100.0), (200.0, 100.0), (200.0, 200.0)])
    msp.add_polyline2d([(50.0, 150.0), (150.0, 150.0), (150.0, 250.0)], close=True)
    msp.add_text("LOW_TEXT", dxfattribs={"insert": (20.0, 50.0), "height": 4.0})
    msp.add_text("HIGH_TEXT", dxfattribs={"insert": (20.0, 750.0), "height": 4.0})
    msp.add_mtext("BEAM SCHEDULE\\PB1 230x450", dxfattribs={"insert": (20.0, 400.0), "char_height": 4.0})

    dim = msp.add_linear_dim(base=(0.0, 30.0), p1=(0.0, 50.0), p2=(300.0, 50.0))
    dim.render()

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _make_png_bytes(width: int = 800, height: int = 800, dpi: int | None = 300) -> bytes:
    img_bgr = _make_grid_image(size=max(width, height), step=80, angle_deg=0.0)[:height, :width]
    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(img_rgb)
    buf = io.BytesIO()
    save_kwargs: dict[str, object] = {"format": "PNG"}
    if dpi is not None:
        save_kwargs["dpi"] = (dpi, dpi)
    pil_img.save(buf, **save_kwargs)
    return buf.getvalue()


class TestConstantsAndSecurityValidation:
    def test_constants_match_contract(self) -> None:
        assert MAX_PACKET_FILES == 25
        assert MAX_FILE_BYTES == 50 * 1024 * 1024
        assert MAX_PACKET_BYTES == 200 * 1024 * 1024
        assert TARGET_DPI == 300
        assert MIN_VECTOR_PATHS == 25
        assert MIN_SCHEDULE_TEXT_MATCHES == 3

    def test_reject_dwg_with_explicit_dxf_message(self, tmp_path: Path) -> None:
        with pytest.raises(DwgNotSupportedError) as exc_info:
            ingest_packet([("structural.dwg", b"AC1032", None)], tmp_path)
        assert isinstance(exc_info.value, IngestError)
        assert ".dxf" in str(exc_info.value).lower()

    @pytest.mark.parametrize(
        "bad_name",
        [
            "../../secret.pdf",
            "..\\..\\secret.pdf",
            "C:\\evil.pdf",
            "D:evil.pdf",
            "/etc/passwd",
            "subdir/plan.pdf",
            "subdir\\plan.pdf",
            "plan\x00.pdf",
            ".",
            "..",
            "",
            "   ",
        ],
    )
    def test_sanitize_upload_filename_rejects_traversal_and_paths(self, bad_name: str, tmp_path: Path) -> None:
        with pytest.raises(PathTraversalError):
            sanitize_upload_filename(bad_name)
        with pytest.raises(PathTraversalError):
            ingest_packet([(bad_name, b"%PDF-1.4", None)], tmp_path)

    def test_sanitize_upload_filename_accepts_safe_names(self) -> None:
        assert sanitize_upload_filename("Ground_Floor-Plan (Rev 2).pdf") == "Ground_Floor-Plan (Rev 2).pdf"

    def test_reject_unsupported_file_type(self, tmp_path: Path) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            ingest_packet([("notes.txt", b"hello", None)], tmp_path)

    def test_reject_over_25_files(self, tmp_path: Path) -> None:
        files = [(f"sheet_{i}.png", b"tiny", None) for i in range(26)]
        with pytest.raises(PacketLimitError):
            ingest_packet(files, tmp_path)

    def test_reject_single_file_over_50mb(self, tmp_path: Path) -> None:
        oversized = b"\x00" * (MAX_FILE_BYTES + 1)
        with pytest.raises(PacketLimitError):
            ingest_packet([("huge.pdf", oversized, None)], tmp_path)

    def test_reject_packet_total_over_200mb(self, tmp_path: Path) -> None:
        chunk = b"\x00" * (45 * 1024 * 1024)
        files = [(f"part_{i}.pdf", chunk, None) for i in range(5)]  # 225 MB > 200 MB
        with pytest.raises(PacketLimitError):
            ingest_packet(files, tmp_path)


class TestSmartPdfClassification:
    @staticmethod
    def _tb(text: str) -> TextBlock:
        return TextBlock(text=text, bbox_px=BBoxPx(x0=0.0, y0=0.0, x1=50.0, y1=12.0), source="pdf")

    def test_vector_pdf_requires_both_vector_and_schedule_thresholds(self) -> None:
        blocks = [self._tb("BEAM SCHEDULE"), self._tb("B1"), self._tb("230x450")]
        assert classify_pdf_page_kind(MIN_VECTOR_PATHS, blocks) == PageKind.VECTOR_PDF

    def test_many_lines_with_only_title_stamp_classifies_scanned(self) -> None:
        assert classify_pdf_page_kind(45, [self._tb("TITLE")]) == PageKind.SCANNED_PDF

    def test_many_lines_with_generic_title_block_stamps_classifies_scanned(self) -> None:
        stamps = [
            self._tb("TITLE"),
            self._tb("DATE: 2026-12-10"),
            self._tb("SCALE: 1:100"),
            self._tb("DRAWN BY: AB"),
            self._tb("REV: 01"),
        ]
        assert classify_pdf_page_kind(50, stamps) == PageKind.SCANNED_PDF

    def test_many_schedule_matches_with_only_5_border_lines_classifies_scanned(self) -> None:
        blocks = [
            self._tb("BEAM SCHEDULE"),
            self._tb("B1"),
            self._tb("B2"),
            self._tb("230x450"),
            self._tb("M25"),
        ]
        assert classify_pdf_page_kind(5, blocks) == PageKind.SCANNED_PDF

    def test_real_pdf_classification_end_to_end(self, tmp_path: Path) -> None:
        vec_pdf = _make_vector_pdf_bytes()
        scan_pdf = _make_scanned_pdf_with_stamp_bytes()
        res = ingest_packet(
            [
                ("vec_beams.pdf", vec_pdf, SheetRole.SCHEDULE),
                ("scan_stamp.pdf", scan_pdf, SheetRole.FRAMING_PLAN),
            ],
            tmp_path,
        )
        assert len(res.pages) == 2
        assert res.pages[0].page_kind == PageKind.VECTOR_PDF
        assert res.pages[0].vector_line_count >= MIN_VECTOR_PATHS
        assert res.pages[1].page_kind == PageKind.SCANNED_PDF


class TestRasterPreprocessingAndDeskew:
    def test_deskew_4_degrees_corrects_and_clears_orientation_flag(self) -> None:
        rotated = _make_grid_image(size=900, step=90, angle_deg=4.0)
        processed, angle_deg, needs_check, effective_dpi = preprocess_raster_image(rotated, dpi=300)
        assert effective_dpi == 300
        assert needs_check is False
        assert 0.3 <= abs(angle_deg) <= 15.0
        residual = _measure_dominant_grid_angle_deg(processed)
        assert abs(residual) < 1.0

    def test_skew_25_degrees_not_rotated_and_flags_orientation_check(self) -> None:
        rotated = _make_grid_image(size=900, step=90, angle_deg=25.0)
        processed, angle_deg, needs_check, effective_dpi = preprocess_raster_image(rotated, dpi=300)
        assert effective_dpi == 300
        assert needs_check is True
        assert abs(angle_deg) > 15.0
        residual = _measure_dominant_grid_angle_deg(processed)
        assert abs(abs(residual) - 25.0) < 2.0

    def test_zero_degree_stays_unrotated(self) -> None:
        straight = _make_grid_image(size=800, step=80, angle_deg=0.0)
        processed, angle_deg, needs_check, effective_dpi = preprocess_raster_image(straight, dpi=300)
        assert effective_dpi == 300
        assert angle_deg == 0.0
        assert needs_check is False
        assert processed.shape == straight.shape

    def test_sub_threshold_0_15_degrees_untouched(self) -> None:
        tiny_skew = _make_grid_image(size=900, step=90, angle_deg=0.15)
        processed, angle_deg, needs_check, effective_dpi = preprocess_raster_image(tiny_skew, dpi=300)
        assert effective_dpi == 300
        assert abs(angle_deg) < 0.3
        assert needs_check is False
        assert processed.shape == tiny_skew.shape

    def test_low_dpi_400x300_upscales_short_edge_to_at_least_1600(self) -> None:
        low_res = _make_grid_image(size=400, step=50, angle_deg=0.0)[:300, :400]
        processed, _, needs_check, effective_dpi = preprocess_raster_image(low_res, dpi=72)
        h, w = processed.shape[:2]
        assert min(h, w) >= 1600
        assert effective_dpi >= 300
        assert needs_check is False


class TestMultiFilePacketIngestion:
    def test_multi_file_pdf_dxf_png_packet_and_dxf_y_flip(self, tmp_path: Path) -> None:
        pdf_bytes = _make_vector_pdf_bytes()
        dxf_bytes = _make_dxf_with_nested_insert_bytes()
        png_bytes = _make_png_bytes(width=800, height=600, dpi=72)

        result = ingest_packet(
            [
                ("beams.pdf", pdf_bytes, SheetRole.SCHEDULE),
                ("columns.dxf", dxf_bytes, SheetRole.FRAMING_PLAN),
                ("scan.png", png_bytes, None),
            ],
            tmp_path,
        )

        assert isinstance(result, IngestPacketResult)
        assert result.packet_id
        assert len(result.file_manifests) == 3
        assert len(result.pages) == 3

        pdf_page, dxf_page, img_page = result.pages
        assert isinstance(pdf_page, NormalizedPage)

        assert pdf_page.page_kind == PageKind.VECTOR_PDF
        assert pdf_page.sheet_role == SheetRole.SCHEDULE
        assert pdf_page.dpi == 300
        assert pdf_page.vector_line_count >= 25
        assert len(pdf_page.text_blocks) >= 4

        assert dxf_page.page_kind == PageKind.DXF_SHEET
        assert dxf_page.sheet_role == SheetRole.FRAMING_PLAN
        assert dxf_page.vector_line_count >= 6
        dxf_texts = {tb.text: tb for tb in dxf_page.text_blocks}
        # Nested INSERT text "C1" and ATTRIB "B1" and MTEXT/DIMENSION must be traversed
        assert "C1" in dxf_texts
        assert "B1" in dxf_texts
        assert "LOW_TEXT" in dxf_texts
        assert "HIGH_TEXT" in dxf_texts
        assert any("BEAM SCHEDULE" in t for t in dxf_texts)
        assert any("300" in t for t in dxf_texts)  # DIMENSION measurement text
        # Verify DXF Y-flip: higher DXF Y (750) maps to smaller image y_px than lower DXF Y (50)
        assert dxf_texts["HIGH_TEXT"].bbox_px.y0 < dxf_texts["LOW_TEXT"].bbox_px.y0

        assert img_page.page_kind == PageKind.IMAGE
        assert img_page.sheet_role == SheetRole.UNKNOWN
        assert min(img_page.width_px, img_page.height_px) >= 1600
        assert img_page.dpi >= 300

        # Verify all rendered PNGs were written inside output_dir with matching dimensions
        for page in result.pages:
            img_file = Path(page.image_path)
            assert img_file.exists()
            assert img_file.resolve().is_relative_to(tmp_path.resolve())
            loaded = cv2.imread(str(img_file))
            assert loaded is not None
            assert loaded.shape[1] == page.width_px
            assert loaded.shape[0] == page.height_px


class TestFormatEdgeCasesAndDisambiguation:
    def test_cmyk_pdf_renders_without_crash(self, tmp_path: Path) -> None:
        doc = pymupdf.open()
        page = doc.new_page(width=600, height=400)
        cmyk_pix = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 200, 200), False)
        cmyk_pix.set_rect(cmyk_pix.irect, (0, 255, 255, 0))
        page.insert_image(pymupdf.Rect(50, 50, 250, 250), pixmap=cmyk_pix)
        # Also verify explicit csCMYK pixmap conversion check succeeds cleanly
        assert cmyk_pix.n == 4
        pdf_bytes = doc.tobytes()
        doc.close()

        res = ingest_packet([("cmyk_scan.pdf", pdf_bytes, SheetRole.FRAMING_PLAN)], tmp_path)
        assert len(res.pages) == 1
        out_img = cv2.imread(res.pages[0].image_path, cv2.IMREAD_UNCHANGED)
        assert out_img is not None
        assert out_img.ndim == 3 and out_img.shape[2] == 3
        assert out_img.dtype == np.uint8

    def test_16bit_uint16_png_normalizes_to_uint8(self, tmp_path: Path) -> None:
        gray_u16 = np.full((600, 800), 60000, dtype=np.uint16)
        cv2.rectangle(gray_u16, (100, 100), (700, 500), 5000, thickness=4)
        ok, buf = cv2.imencode(".png", gray_u16)
        assert ok

        res = ingest_packet([("scan_16bit.png", buf.tobytes(), SheetRole.SCHEDULE)], tmp_path)
        assert len(res.pages) == 1
        assert res.pages[0].page_kind == PageKind.IMAGE
        out_img = cv2.imread(res.pages[0].image_path, cv2.IMREAD_UNCHANGED)
        assert out_img is not None
        assert out_img.dtype == np.uint8
        assert out_img.ndim == 3 and out_img.shape[2] == 3

    def test_utf8_bom_dxf_ingests_cleanly(self, tmp_path: Path) -> None:
        dxf_bytes = b"\xef\xbb\xbf" + _make_dxf_with_nested_insert_bytes()
        res = ingest_packet([("bom_plan.dxf", dxf_bytes, SheetRole.FRAMING_PLAN)], tmp_path)
        assert len(res.pages) == 1
        assert res.pages[0].page_kind == PageKind.DXF_SHEET
        assert any("BEAM SCHEDULE" in tb.text for tb in res.pages[0].text_blocks)

    def test_encrypted_pdf_raises_ingest_error(self, tmp_path: Path) -> None:
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=300)
        page.insert_text((50, 50), "SECRET BEAM SCHEDULE")
        encrypted_bytes = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw="user123",
            owner_pw="owner123",
        )
        doc.close()

        with pytest.raises(IngestError, match="encrypted|password"):
            ingest_packet([("locked.pdf", encrypted_bytes, None)], tmp_path)

    def test_duplicate_filenames_disambiguated_deterministically(self, tmp_path: Path) -> None:
        pdf_a = _make_vector_pdf_bytes()
        pdf_b = _make_scanned_pdf_with_stamp_bytes()
        pdf_c = _make_vector_pdf_bytes()

        res = ingest_packet(
            [
                ("sheet.pdf", pdf_a, SheetRole.SCHEDULE),
                ("sheet.pdf", pdf_b, SheetRole.FRAMING_PLAN),
                ("sheet__2.pdf", pdf_c, SheetRole.MIXED),
            ],
            tmp_path,
        )
        page_sources = [p.source_file for p in res.pages]
        manifest_sources = [m["source_file"] for m in res.file_manifests]
        assert page_sources == ["sheet.pdf", "sheet__2.pdf", "sheet__2__2.pdf"]
        assert manifest_sources == page_sources
        assert len(set(page_sources)) == 3
        # Path-prefixed names must still be rejected by sanitize_upload_filename
        with pytest.raises(PathTraversalError):
            ingest_packet([("dir2/sheet.pdf", pdf_b, None)], tmp_path)
