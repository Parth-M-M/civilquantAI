"""Stage 0 multi-file blueprint ingestion, smart classification, and geometric preprocessing."""

from __future__ import annotations

import hashlib
import io
import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import cv2
import ezdxf
import numpy as np
import pymupdf
from PIL import Image

from app.models import (
    BBoxPx,
    IngestPacketResult,
    NormalizedPage,
    PageKind,
    SheetRole,
    TextBlock,
    VectorSegment,
)

MAX_PACKET_FILES: int = 25
MAX_FILE_BYTES: int = 50 * 1024 * 1024
MAX_PACKET_BYTES: int = 200 * 1024 * 1024
TARGET_DPI: int = 300
MIN_VECTOR_PATHS: int = 25
MIN_SCHEDULE_TEXT_MATCHES: int = 3

_ALLOWED_RASTER_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
)
_ALLOWED_EXTS: frozenset[str] = frozenset({".pdf", ".dxf"}) | _ALLOWED_RASTER_EXTS

_SCHEDULE_TAG_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:BEAM|SLAB|COLUMN|FOOTING|STAIRCASE|SHEAR\s*WALL|PLINTH|LINTEL|"
        r"SCHEDULE|FRAMING|FOUNDATION|REBAR|STIRRUPS?|TIES|MAIN\s+BARS?|DIST(?:RIBUTION)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:FB|GB|PB|LB|RB|TB|MB|CB|SW|ST|CF|PF|B|S|C|F|W|P)[- ]?\d+[A-Z]?\b"
    ),
    re.compile(r"\bM(?:1[5-9]|[2-9]\d)\b"),
    re.compile(r"\bFe\s*(?:415|500|550|600)\b", re.IGNORECASE),
    re.compile(r"(?:^|\s)(?:T|Y|#)\s*\d+\b"),
    re.compile(r"\b\d+\s*(?:mm|cm)\b", re.IGNORECASE),
    re.compile(r"@\s*\d+\b"),
    re.compile(r"\b\d+\s*[xX\u00d7]\s*\d+\b"),
    re.compile(r"\d+'\s*-?\s*\d*\""),
)


class IngestError(Exception):
    """Base error for Stage 0 packet ingestion."""


class DwgNotSupportedError(IngestError):
    """Raised when a native .dwg file is uploaded instead of .dxf."""


class PathTraversalError(IngestError):
    """Raised when an upload filename contains traversal or path components."""


class PacketLimitError(IngestError):
    """Raised when packet file count, single-file size, or total packet size exceeds limits."""


class UnsupportedFileTypeError(IngestError):
    """Raised when an uploaded file has an unsupported extension."""


@dataclass(frozen=True)
class _RawDxfSegment:
    x0: float
    y0: float
    x1: float
    y1: float
    layer: str


@dataclass(frozen=True)
class _RawDxfText:
    text: str
    x: float
    y: float
    height: float


def sanitize_upload_filename(filename: str) -> str:
    """Validate and return a safe single-component upload filename or raise PathTraversalError."""
    if not isinstance(filename, str):
        raise PathTraversalError("Upload filename must be a string.")
    cleaned = filename.strip()
    if not cleaned:
        raise PathTraversalError("Upload filename must not be empty.")
    if "\x00" in filename or any(ord(ch) < 32 for ch in filename):
        raise PathTraversalError(f"Control or null character in filename: {filename!r}")
    if "/" in filename or "\\" in filename or ":" in filename:
        raise PathTraversalError(f"Path separators or drive letters are not allowed: {filename!r}")
    if cleaned.startswith("~") or cleaned in {".", ".."} or ".." in cleaned.split("/"):
        raise PathTraversalError(f"Unsafe path component in filename: {filename!r}")
    if PureWindowsPath(cleaned).drive or PurePosixPath(cleaned).is_absolute():
        raise PathTraversalError(f"Absolute path not allowed: {filename!r}")
    if Path(cleaned).name != cleaned:
        raise PathTraversalError(f"Filename must be a single path segment: {filename!r}")
    return cleaned


def _is_schedule_or_tag_text(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return any(pattern.search(stripped) for pattern in _SCHEDULE_TAG_PATTERNS)


def classify_pdf_page_kind(vector_line_count: int, text_blocks: list[TextBlock]) -> PageKind:
    """Classify a PDF page as VECTOR_PDF only if both vector and schedule-text thresholds pass."""
    if vector_line_count < MIN_VECTOR_PATHS:
        return PageKind.SCANNED_PDF
    schedule_matches = sum(1 for tb in text_blocks if _is_schedule_or_tag_text(tb.text))
    if schedule_matches < MIN_SCHEDULE_TEXT_MATCHES:
        return PageKind.SCANNED_PDF
    return PageKind.VECTOR_PDF


def _normalize_to_uint8(image: np.ndarray) -> np.ndarray:
    if image.dtype == np.uint8:
        return image
    if image.dtype == np.uint16:
        return (image >> 8).astype(np.uint8)
    if image.dtype == np.bool_:
        return image.astype(np.uint8) * 255
    if np.issubdtype(image.dtype, np.floating):
        clean = np.nan_to_num(image, nan=0.0, posinf=255.0, neginf=0.0)
        if float(np.max(clean)) <= 1.0 and float(np.min(clean)) >= 0.0:
            return np.clip(np.rint(clean * 255.0), 0, 255).astype(np.uint8)
        return np.clip(np.rint(clean), 0, 255).astype(np.uint8)
    if np.issubdtype(image.dtype, np.integer):
        max_val = int(np.max(image))
        if max_val > 255:
            shift = max(0, max_val.bit_length() - 8)
            return np.clip(image >> shift, 0, 255).astype(np.uint8)
        return np.clip(image, 0, 255).astype(np.uint8)
    raise IngestError(f"Unsupported image dtype for preprocessing: {image.dtype!r}")


def _ensure_bgr(image: np.ndarray) -> np.ndarray:
    if image is None or image.size == 0:
        raise IngestError("Cannot preprocess an empty image.")
    norm = _normalize_to_uint8(image)
    if norm.ndim == 2:
        return cv2.cvtColor(norm, cv2.COLOR_GRAY2BGR)
    if norm.ndim == 3 and norm.shape[2] == 1:
        return cv2.cvtColor(norm[:, :, 0], cv2.COLOR_GRAY2BGR)
    if norm.ndim == 3 and norm.shape[2] == 4:
        return cv2.cvtColor(norm, cv2.COLOR_BGRA2BGR)
    if norm.ndim == 3 and norm.shape[2] == 3:
        return norm.copy()
    raise IngestError(f"Unsupported image shape for preprocessing: {image.shape!r}")


def _fold_line_angle_deg(x1: int, y1: int, x2: int, y2: int) -> float:
    angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
    while angle >= 90.0:
        angle -= 180.0
    while angle < -90.0:
        angle += 180.0
    if angle > 45.0:
        angle -= 90.0
    elif angle < -45.0:
        angle += 90.0
    return angle


def _estimate_skew_angle_deg(image_bgr: np.ndarray) -> float:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    min_dim = min(image_bgr.shape[:2])
    min_line_len = max(30, min_dim // 15)
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 1800,
        threshold=50,
        minLineLength=min_line_len,
        maxLineGap=15,
    )
    if lines is None or len(lines) == 0:
        return 0.0
    angles = [
        _fold_line_angle_deg(int(ln[0]), int(ln[1]), int(ln[2]), int(ln[3]))
        for ln in lines.reshape(-1, 4)
    ]
    return float(np.median(angles))


def preprocess_raster_image(
    image_bgr: np.ndarray, dpi: int = TARGET_DPI
) -> tuple[np.ndarray, float, bool, int]:
    """Upscale low-DPI scans, apply LAB CLAHE, and deskew moderate rotations (0.3-15 deg)."""
    work = _ensure_bgr(image_bgr)
    safe_dpi = max(1, int(dpi))
    h, w = work.shape[:2]

    if safe_dpi < TARGET_DPI:
        dpi_scale = TARGET_DPI / safe_dpi
        min_edge = min(h, w)
        min_edge_scale = (1600.0 / min_edge) if min_edge < 1600 else 1.0
        scale = max(dpi_scale, min_edge_scale)
        new_w = max(1, int(math.ceil(w * scale)))
        new_h = max(1, int(math.ceil(h * scale)))
        work = cv2.resize(work, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
        effective_dpi = max(TARGET_DPI, int(round(safe_dpi * scale)))
    else:
        effective_dpi = safe_dpi

    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_chan)
    enhanced = cv2.cvtColor(cv2.merge((l_eq, a_chan, b_chan)), cv2.COLOR_LAB2BGR)

    skew_deg = _estimate_skew_angle_deg(enhanced)
    abs_skew = abs(skew_deg)
    if abs_skew < 0.3:
        return enhanced, 0.0, False, effective_dpi
    if abs_skew > 15.0:
        return enhanced, skew_deg, True, effective_dpi

    eh, ew = enhanced.shape[:2]
    center = (ew / 2.0, eh / 2.0)
    rot_mat = cv2.getRotationMatrix2D(center, skew_deg, 1.0)
    deskewed = cv2.warpAffine(
        enhanced,
        rot_mat,
        (ew, eh),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return deskewed, skew_deg, False, effective_dpi


def _append_pdf_poly(
    pts: Sequence[tuple[float, float]],
    zoom: float,
    layer: str,
    segments: list[VectorSegment],
) -> None:
    for i in range(len(pts)):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % len(pts)]
        segments.append(
            VectorSegment(
                x0=ax * zoom,
                y0=ay * zoom,
                x1=bx * zoom,
                y1=by * zoom,
                layer=layer,
            )
        )


def _extract_pdf_vectors(page: pymupdf.Page, zoom: float) -> list[VectorSegment]:
    segments: list[VectorSegment] = []
    for drawing in page.get_drawings():
        layer = str(drawing.get("layer") or "")
        for item in drawing.get("items", []):
            kind = item[0]
            if kind == "l":
                p0, p1 = item[1], item[2]
                segments.append(
                    VectorSegment(
                        x0=p0.x * zoom,
                        y0=p0.y * zoom,
                        x1=p1.x * zoom,
                        y1=p1.y * zoom,
                        layer=layer,
                    )
                )
            elif kind == "re":
                r = item[1]
                _append_pdf_poly(
                    [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)],
                    zoom,
                    layer,
                    segments,
                )
            elif kind == "qu":
                q = item[1]
                _append_pdf_poly(
                    [(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y)],
                    zoom,
                    layer,
                    segments,
                )
            elif kind == "c":
                p0, p3 = item[1], item[4]
                segments.append(
                    VectorSegment(
                        x0=p0.x * zoom,
                        y0=p0.y * zoom,
                        x1=p3.x * zoom,
                        y1=p3.y * zoom,
                        layer=layer,
                    )
                )
    return segments


def _extract_pdf_text_blocks(
    page: pymupdf.Page, zoom: float, width_px: int, height_px: int
) -> list[TextBlock]:
    blocks_out: list[TextBlock] = []
    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = [sp for sp in line.get("spans", []) if sp.get("text", "").strip()]
            if not spans:
                continue
            groups: list[list[dict[str, Any]]] = [[spans[0]]]
            for sp in spans[1:]:
                prev = groups[-1][-1]
                prev_x1 = float(prev["bbox"][2])
                curr_x0 = float(sp["bbox"][0])
                gap_limit = max(12.0, 1.5 * float(prev.get("size", 10.0)))
                if curr_x0 - prev_x1 <= gap_limit:
                    groups[-1].append(sp)
                else:
                    groups.append([sp])

            for group in groups:
                text = " ".join(sp["text"].strip() for sp in group if sp["text"].strip()).strip()
                if not text:
                    continue
                x0 = min(float(sp["bbox"][0]) for sp in group) * zoom
                y0 = min(float(sp["bbox"][1]) for sp in group) * zoom
                x1 = max(float(sp["bbox"][2]) for sp in group) * zoom
                y1 = max(float(sp["bbox"][3]) for sp in group) * zoom
                x0 = max(0.0, min(float(width_px), x0))
                y0 = max(0.0, min(float(height_px), y0))
                x1 = max(x0, min(float(width_px), x1))
                y1 = max(y0, min(float(height_px), y1))
                blocks_out.append(
                    TextBlock(
                        text=text,
                        bbox_px=BBoxPx(x0=x0, y0=y0, x1=x1, y1=y1),
                        source="pdf",
                    )
                )
    return blocks_out


def _save_page_png(output_dir: Path, file_idx: int, stem: str, page_num: int, bgr: np.ndarray) -> Path:
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_") or "sheet"
    out_path = output_dir / f"{file_idx:02d}_{safe_stem}_p{page_num:03d}.png"
    if not cv2.imwrite(str(out_path), bgr):
        raise IngestError(f"Failed to write rendered PNG to {out_path}")
    return out_path


def _ingest_pdf(
    file_idx: int,
    source_file: str,
    data: bytes,
    sheet_role: SheetRole,
    output_dir: Path,
) -> tuple[list[NormalizedPage], list[str]]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise IngestError(f"Failed to parse PDF {source_file!r}: {exc}") from exc

    if doc.needs_pass:
        doc.close()
        raise IngestError(
            f"PDF {source_file!r} is encrypted/password-protected and cannot be ingested."
        )

    pages: list[NormalizedPage] = []
    warnings: list[str] = []
    zoom = TARGET_DPI / 72.0
    matrix = pymupdf.Matrix(zoom, zoom)
    stem = Path(source_file).stem

    try:
        for page_index in range(len(doc)):
            page_num = page_index + 1
            page = doc[page_index]
            pix = page.get_pixmap(matrix=matrix, alpha=False, colorspace=pymupdf.csRGB)
            raw_img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            bgr = (
                cv2.cvtColor(raw_img, cv2.COLOR_RGB2BGR)
                if pix.n == 3
                else cv2.cvtColor(raw_img, cv2.COLOR_GRAY2BGR)
            )

            vector_segments = _extract_pdf_vectors(page, zoom)
            text_blocks = _extract_pdf_text_blocks(page, zoom, pix.width, pix.height)
            page_kind = classify_pdf_page_kind(len(vector_segments), text_blocks)

            page_warnings: list[str] = []
            deskew_deg = 0.0
            needs_check = False
            effective_dpi = TARGET_DPI

            if page_kind == PageKind.SCANNED_PDF:
                bgr, deskew_deg, needs_check, effective_dpi = preprocess_raster_image(bgr, dpi=TARGET_DPI)
                if needs_check:
                    msg = f"{source_file} p{page_num}: skew {deskew_deg:.2f} deg exceeds 15 deg; check orientation."
                    page_warnings.append(msg)
                    warnings.append(msg)

            out_h, out_w = bgr.shape[:2]
            out_path = _save_page_png(output_dir, file_idx, stem, page_num, bgr)
            pages.append(
                NormalizedPage(
                    source_file=source_file,
                    page_number=page_num,
                    page_kind=page_kind,
                    sheet_role=sheet_role,
                    image_path=str(out_path),
                    width_px=out_w,
                    height_px=out_h,
                    dpi=effective_dpi,
                    deskew_angle_deg=deskew_deg,
                    needs_orientation_check=needs_check,
                    text_blocks=text_blocks,
                    vector_segments=vector_segments,
                    vector_line_count=len(vector_segments),
                    warnings=page_warnings,
                )
            )
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(f"Failed to process PDF {source_file!r}: {exc}") from exc
    finally:
        doc.close()

    return pages, warnings


def _append_dxf_polyline(
    pts: list[tuple[float, float]],
    closed: bool,
    layer: str,
    segments_out: list[_RawDxfSegment],
) -> None:
    for i in range(len(pts) - 1):
        segments_out.append(_RawDxfSegment(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], layer))
    if closed and len(pts) >= 2:
        segments_out.append(_RawDxfSegment(pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], layer))


def _collect_dxf_entities(
    entities: Any,
    segments_out: list[_RawDxfSegment],
    texts_out: list[_RawDxfText],
    depth: int = 0,
    max_depth: int = 32,
) -> None:
    for entity in entities:
        dxftype = entity.dxftype()
        layer = str(getattr(entity.dxf, "layer", "") or "")

        if dxftype == "LINE":
            start = entity.dxf.start
            end = entity.dxf.end
            segments_out.append(
                _RawDxfSegment(float(start.x), float(start.y), float(end.x), float(end.y), layer)
            )
        elif dxftype == "LWPOLYLINE":
            pts = [(float(x), float(y)) for x, y in entity.get_points("xy")]
            _append_dxf_polyline(pts, bool(entity.closed), layer, segments_out)
        elif dxftype == "POLYLINE":
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices]
            _append_dxf_polyline(pts, bool(entity.is_closed), layer, segments_out)
        elif dxftype in {"TEXT", "ATTRIB"}:
            txt = str(getattr(entity.dxf, "text", "") or "").strip()
            ins = getattr(entity.dxf, "insert", None)
            if txt and ins is not None:
                h = float(getattr(entity.dxf, "height", 2.5) or 2.5)
                texts_out.append(_RawDxfText(txt, float(ins.x), float(ins.y), max(h, 0.1)))
        elif dxftype == "MTEXT":
            plain = entity.plain_text().strip()
            ins = getattr(entity.dxf, "insert", None)
            if plain and ins is not None:
                h = float(getattr(entity.dxf, "char_height", 2.5) or 2.5)
                lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
                for line_idx, line_text in enumerate(lines):
                    texts_out.append(
                        _RawDxfText(line_text, float(ins.x), float(ins.y) - line_idx * h * 1.4, max(h, 0.1))
                    )
        elif dxftype == "INSERT":
            for attrib in getattr(entity, "attribs", ()):
                _collect_dxf_entities([attrib], segments_out, texts_out, depth + 1, max_depth)
            if depth < max_depth:
                _collect_dxf_entities(entity.virtual_entities(), segments_out, texts_out, depth + 1, max_depth)
        elif dxftype == "DIMENSION":
            if depth < max_depth:
                try:
                    _collect_dxf_entities(
                        entity.virtual_entities(), segments_out, texts_out, depth + 1, max_depth
                    )
                except Exception:
                    txt = str(getattr(entity.dxf, "text", "") or "").strip()
                    mid = getattr(entity.dxf, "text_midpoint", None)
                    if txt and mid is not None:
                        texts_out.append(_RawDxfText(txt, float(mid.x), float(mid.y), 2.5))


def _read_dxf_document(data: bytes, source_file: str) -> ezdxf.document.Drawing:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text_stream = io.StringIO(data.decode(encoding))
            return ezdxf.read(text_stream)
        except (UnicodeDecodeError, ezdxf.DXFError):
            continue
    raise IngestError(f"Failed to parse DXF file {source_file!r}")


def _ingest_dxf(
    file_idx: int,
    source_file: str,
    data: bytes,
    sheet_role: SheetRole,
    output_dir: Path,
) -> tuple[list[NormalizedPage], list[str]]:
    doc = _read_dxf_document(data, source_file)
    msp = doc.modelspace()

    raw_segments: list[_RawDxfSegment] = []
    raw_texts: list[_RawDxfText] = []
    _collect_dxf_entities(msp, raw_segments, raw_texts)

    xs: list[float] = []
    ys: list[float] = []
    for seg in raw_segments:
        xs.extend((seg.x0, seg.x1))
        ys.extend((seg.y0, seg.y1))
    for txt in raw_texts:
        xs.append(txt.x)
        ys.append(txt.y)

    warnings: list[str] = []
    if not xs or not ys:
        min_x, max_x, min_y, max_y = 0.0, 100.0, 0.0, 100.0
        warnings.append(f"{source_file}: DXF modelspace contained no geometry or text entities.")
    else:
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

    span_x = max(max_x - min_x, 1e-3)
    span_y = max(max_y - min_y, 1e-3)
    margin = 60
    target_draw_span = 2280.0
    scale = target_draw_span / max(span_x, span_y)

    width_px = max(320, int(math.ceil(span_x * scale)) + 2 * margin)
    height_px = max(320, int(math.ceil(span_y * scale)) + 2 * margin)

    def _to_img_xy(x_dxf: float, y_dxf: float) -> tuple[float, float]:
        x_img = margin + (x_dxf - min_x) * scale
        y_img = margin + (max_y - y_dxf) * scale
        return x_img, y_img

    canvas = np.full((height_px, width_px, 3), 255, dtype=np.uint8)
    vector_segments: list[VectorSegment] = []
    for seg in raw_segments:
        x0, y0 = _to_img_xy(seg.x0, seg.y0)
        x1, y1 = _to_img_xy(seg.x1, seg.y1)
        vector_segments.append(VectorSegment(x0=x0, y0=y0, x1=x1, y1=y1, layer=seg.layer))
        cv2.line(
            canvas,
            (int(round(x0)), int(round(y0))),
            (int(round(x1)), int(round(y1))),
            (0, 0, 0),
            thickness=2,
        )

    text_blocks: list[TextBlock] = []
    for txt in raw_texts:
        x_img, y_img = _to_img_xy(txt.x, txt.y)
        text_h_px = max(12.0, txt.height * scale)
        text_w_px = max(12.0, len(txt.text) * text_h_px * 0.6)
        x0 = max(0.0, min(float(width_px), x_img))
        y1 = max(0.0, min(float(height_px), y_img))
        y0 = max(0.0, min(y1, y1 - text_h_px))
        x1 = max(x0, min(float(width_px), x0 + text_w_px))
        text_blocks.append(
            TextBlock(
                text=txt.text,
                bbox_px=BBoxPx(x0=x0, y0=y0, x1=x1, y1=y1),
                source="dxf",
            )
        )
        font_scale = max(0.4, min(1.5, text_h_px / 28.0))
        cv2.putText(
            canvas,
            txt.text,
            (int(round(x0)), int(round(y1))),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (20, 20, 140),
            thickness=1,
            lineType=cv2.LINE_AA,
        )

    out_path = _save_page_png(output_dir, file_idx, Path(source_file).stem, 1, canvas)
    page = NormalizedPage(
        source_file=source_file,
        page_number=1,
        page_kind=PageKind.DXF_SHEET,
        sheet_role=sheet_role,
        image_path=str(out_path),
        width_px=width_px,
        height_px=height_px,
        dpi=TARGET_DPI,
        deskew_angle_deg=0.0,
        needs_orientation_check=False,
        text_blocks=text_blocks,
        vector_segments=vector_segments,
        vector_line_count=len(vector_segments),
        warnings=warnings,
    )
    return [page], warnings


def _decode_raster_bytes(data: bytes, source_file: str) -> tuple[np.ndarray, int]:
    arr = np.frombuffer(data, dtype=np.uint8)
    decoded = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    pil_dpi: int | None = None
    try:
        with Image.open(io.BytesIO(data)) as pil_img:
            raw_dpi = pil_img.info.get("dpi")
            if isinstance(raw_dpi, tuple) and raw_dpi and raw_dpi[0] and float(raw_dpi[0]) > 0:
                pil_dpi = int(round(float(raw_dpi[0])))
            if decoded is None:
                rgb = pil_img.convert("RGB")
                decoded = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
    except Exception as exc:
        if decoded is None:
            raise IngestError(f"Failed to decode raster image {source_file!r}: {exc}") from exc

    if decoded is None:
        raise IngestError(f"Failed to decode raster image {source_file!r}.")

    bgr = _ensure_bgr(decoded)
    h, w = bgr.shape[:2]
    if pil_dpi is not None:
        inferred_dpi = pil_dpi
    elif min(h, w) < 1600:
        inferred_dpi = 72
    else:
        inferred_dpi = TARGET_DPI
    return bgr, inferred_dpi


def _ingest_raster(
    file_idx: int,
    source_file: str,
    data: bytes,
    sheet_role: SheetRole,
    output_dir: Path,
) -> tuple[list[NormalizedPage], list[str]]:
    bgr, raw_dpi = _decode_raster_bytes(data, source_file)
    processed, deskew_deg, needs_check, effective_dpi = preprocess_raster_image(bgr, dpi=raw_dpi)
    warnings: list[str] = []
    if needs_check:
        warnings.append(
            f"{source_file} p1: skew {deskew_deg:.2f} deg exceeds 15 deg; check orientation."
        )

    out_h, out_w = processed.shape[:2]
    out_path = _save_page_png(output_dir, file_idx, Path(source_file).stem, 1, processed)
    page = NormalizedPage(
        source_file=source_file,
        page_number=1,
        page_kind=PageKind.IMAGE,
        sheet_role=sheet_role,
        image_path=str(out_path),
        width_px=out_w,
        height_px=out_h,
        dpi=effective_dpi,
        deskew_angle_deg=deskew_deg,
        needs_orientation_check=needs_check,
        text_blocks=[],
        vector_segments=[],
        vector_line_count=0,
        warnings=warnings,
    )
    return [page], warnings


def _disambiguate_filename(safe_name: str, seen_lower: set[str]) -> str:
    if safe_name.lower() not in seen_lower:
        seen_lower.add(safe_name.lower())
        return safe_name
    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix
    counter = 2
    while True:
        candidate = f"{stem}__{counter}{suffix}"
        if candidate.lower() not in seen_lower:
            seen_lower.add(candidate.lower())
            return candidate
        counter += 1


def ingest_packet(
    files: Sequence[tuple[str, bytes, SheetRole | None]],
    output_dir: Path,
) -> IngestPacketResult:
    """Validate and ingest a mixed .pdf/.dxf/raster packet into NormalizedPage artifacts."""
    if len(files) > MAX_PACKET_FILES:
        raise PacketLimitError(
            f"Packet contains {len(files)} files, exceeding MAX_PACKET_FILES ({MAX_PACKET_FILES})."
        )

    validated: list[tuple[str, str, bytes, SheetRole]] = []
    seen_names_lower: set[str] = set()
    total_bytes = 0
    for raw_name, data, role in files:
        safe_name = sanitize_upload_filename(raw_name)
        ext = Path(safe_name).suffix.lower()
        if ext == ".dwg":
            raise DwgNotSupportedError(
                f"Native .dwg file {safe_name!r} is not supported. Please export your drawing to .dxf and re-upload."
            )
        if ext not in _ALLOWED_EXTS:
            raise UnsupportedFileTypeError(
                f"Unsupported file type {ext!r} for {safe_name!r}. Allowed: PDF, DXF, PNG/JPG/TIFF/BMP/WEBP."
            )
        file_size = len(data)
        if file_size > MAX_FILE_BYTES:
            raise PacketLimitError(
                f"File {safe_name!r} is {file_size} bytes, exceeding MAX_FILE_BYTES ({MAX_FILE_BYTES})."
            )
        total_bytes += file_size
        if total_bytes > MAX_PACKET_BYTES:
            raise PacketLimitError(
                f"Total packet size {total_bytes} bytes exceeds MAX_PACKET_BYTES ({MAX_PACKET_BYTES})."
            )
        unique_name = _disambiguate_filename(safe_name, seen_names_lower)
        validated.append((unique_name, ext, data, role if role is not None else SheetRole.UNKNOWN))

    output_dir.mkdir(parents=True, exist_ok=True)
    pages_all: list[NormalizedPage] = []
    file_manifests: list[dict[str, Any]] = []
    warnings_all: list[str] = []

    for idx, (safe_name, ext, data, role) in enumerate(validated, start=1):
        if ext == ".pdf":
            file_pages, file_warnings = _ingest_pdf(idx, safe_name, data, role, output_dir)
        elif ext == ".dxf":
            file_pages, file_warnings = _ingest_dxf(idx, safe_name, data, role, output_dir)
        else:
            file_pages, file_warnings = _ingest_raster(idx, safe_name, data, role, output_dir)

        pages_all.extend(file_pages)
        warnings_all.extend(file_warnings)
        file_manifests.append(
            {
                "source_file": safe_name,
                "extension": ext,
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "page_count": len(file_pages),
                "sheet_role": role.value,
            }
        )

    return IngestPacketResult(
        packet_id=uuid.uuid4().hex[:12],
        pages=pages_all,
        file_manifests=file_manifests,
        warnings=warnings_all,
    )
