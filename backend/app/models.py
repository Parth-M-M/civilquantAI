"""Shared Stage 0-3 Pydantic v2 schemas and canonical 20-column CSV contract."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

CSV_COLUMNS: tuple[str, ...] = (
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


class ElementType(StrEnum):
    SLAB = "SLAB"
    BEAM = "BEAM"
    COLUMN = "COLUMN"
    FOOTING = "FOOTING"
    STAIRCASE = "STAIRCASE"
    SHEAR_WALL = "SHEAR_WALL"


class SheetRole(StrEnum):
    FRAMING_PLAN = "FRAMING_PLAN"
    SCHEDULE = "SCHEDULE"
    FOUNDATION_PLAN = "FOUNDATION_PLAN"
    STAIRCASE_DETAIL = "STAIRCASE_DETAIL"
    MIXED = "MIXED"
    UNKNOWN = "UNKNOWN"


class PageKind(StrEnum):
    VECTOR_PDF = "VECTOR_PDF"
    SCANNED_PDF = "SCANNED_PDF"
    DXF_SHEET = "DXF_SHEET"
    IMAGE = "IMAGE"


class ScheduleKind(StrEnum):
    BEAM_SCHEDULE = "BEAM_SCHEDULE"
    SLAB_SCHEDULE = "SLAB_SCHEDULE"
    COLUMN_SCHEDULE = "COLUMN_SCHEDULE"
    FOOTING_SCHEDULE = "FOOTING_SCHEDULE"
    STAIRCASE_SCHEDULE = "STAIRCASE_SCHEDULE"
    SHEAR_WALL_SCHEDULE = "SHEAR_WALL_SCHEDULE"
    FALLBACK_SCHEDULE = "FALLBACK_SCHEDULE"


class StatusFlag(StrEnum):
    OK = "OK"
    PLAN_TAG_ONLY = "PLAN_TAG_ONLY"
    SCHEDULE_ONLY = "SCHEDULE_ONLY"
    TYPICAL_TAG_MULTIPLIER = "TYPICAL_TAG_MULTIPLIER"
    EXTRACTED_OFFLINE_FALLBACK = "EXTRACTED_OFFLINE_FALLBACK"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"
    REVIEW_UNIT = "REVIEW_UNIT"
    REVIEW_DIMENSION = "REVIEW_DIMENSION"
    REVIEW_GRADE = "REVIEW_GRADE"
    UNSUPPORTED_FILE = "UNSUPPORTED_FILE"


def _require_finite(value: float, field_name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return value


class BBoxPx(BaseModel):
    """Axis-aligned pixel bounding box with top-left (x0, y0) and bottom-right (x1, y1)."""

    x0: float
    y0: float
    x1: float
    y1: float

    @field_validator("x0", "y0", "x1", "y1")
    @classmethod
    def _validate_finite(cls, v: float, info: Any) -> float:
        return _require_finite(v, info.field_name)

    @model_validator(mode="after")
    def _validate_bounds(self) -> BBoxPx:
        if self.x1 < self.x0:
            raise ValueError(f"x1 ({self.x1}) must be >= x0 ({self.x0})")
        if self.y1 < self.y0:
            raise ValueError(f"y1 ({self.y1}) must be >= y0 ({self.y0})")
        return self

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    @property
    def area(self) -> float:
        return self.width * self.height


class TextBlock(BaseModel):
    """Extracted text snippet anchored to pixel coordinates on a normalized page."""

    text: str
    bbox_px: BBoxPx
    source: str = "pdf"


class VectorSegment(BaseModel):
    """Vector line segment in page pixel coordinates."""

    x0: float
    y0: float
    x1: float
    y1: float
    layer: str = ""

    @field_validator("x0", "y0", "x1", "y1")
    @classmethod
    def _validate_finite(cls, v: float, info: Any) -> float:
        return _require_finite(v, info.field_name)


class NormalizedPage(BaseModel):
    """Stage 0 normalized page/sheet output ready for classification and extraction."""

    source_file: str
    page_number: int = Field(ge=1)
    page_kind: PageKind
    sheet_role: SheetRole
    image_path: str
    width_px: int = Field(gt=0)
    height_px: int = Field(gt=0)
    dpi: int = Field(default=300, gt=0)
    deskew_angle_deg: float = 0.0
    needs_orientation_check: bool = False
    text_blocks: list[TextBlock] = Field(default_factory=list)
    vector_segments: list[VectorSegment] = Field(default_factory=list)
    vector_line_count: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("deskew_angle_deg")
    @classmethod
    def _validate_angle(cls, v: float) -> float:
        return _require_finite(v, "deskew_angle_deg")


class TableRegion(BaseModel):
    """Detected schedule table region and its classified schedule kind."""

    region_id: str
    source_file: str
    page_number: int = Field(ge=1)
    bbox_px: BBoxPx
    schedule_kind: ScheduleKind
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    anchor_text: str = ""


class PlanTile(BaseModel):
    """Cropped plan tile with 20%-overlap band regions for cross-tile deduplication."""

    tile_id: str
    source_file: str
    page_number: int = Field(ge=1)
    bbox_px: BBoxPx
    overlap_bands_px: list[BBoxPx] = Field(default_factory=list)


class IngestPacketResult(BaseModel):
    """Result of Stage 0 packet ingestion across all uploaded drawing files."""

    packet_id: str
    pages: list[NormalizedPage]
    file_manifests: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InternalRowState(BaseModel):
    """Stage 1-3 intermediate/verified row state preserving native drawing units."""

    row_id: str
    source_file: str
    page_number: int = Field(ge=1)
    sheet_role: SheetRole = SheetRole.UNKNOWN
    element_type: ElementType = ElementType.SLAB
    mark: str = ""
    zone_or_level: str = ""
    width: str = ""
    depth_or_thick: str = ""
    span_or_length: str = ""
    breadth: str = ""
    plan_count: str = "1"
    concrete_grade: str = ""
    steel_grade: str = ""
    main_rebar_spec: str = ""
    dist_or_sec_rebar_spec: str = ""
    stirrup_or_tie_spec: str = ""
    source_unit: str = "mm"
    status_flag: StatusFlag = StatusFlag.OK
    manual_review_status: str = "PENDING"
    verifier_status: str = "PENDING"
    bbox_px: BBoxPx | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)

    def to_csv_dict(self) -> dict[str, str]:
        """Serialize into the exact 20-column Spec §5.3.2 CSV dictionary."""
        return {
            "row_id": str(self.row_id),
            "source_file": str(self.source_file),
            "page_number": str(self.page_number),
            "sheet_role": self.sheet_role.value,
            "element_type": self.element_type.value,
            "mark": str(self.mark),
            "zone_or_level": str(self.zone_or_level),
            "width": str(self.width),
            "depth_or_thick": str(self.depth_or_thick),
            "span_or_length": str(self.span_or_length),
            "breadth": str(self.breadth),
            "plan_count": str(self.plan_count),
            "concrete_grade": str(self.concrete_grade),
            "steel_grade": str(self.steel_grade),
            "main_rebar_spec": str(self.main_rebar_spec),
            "dist_or_sec_rebar_spec": str(self.dist_or_sec_rebar_spec),
            "stirrup_or_tie_spec": str(self.stirrup_or_tie_spec),
            "source_unit": str(self.source_unit),
            "status_flag": self.status_flag.value,
            "manual_review_status": str(self.manual_review_status),
        }
