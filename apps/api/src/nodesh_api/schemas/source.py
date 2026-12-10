"""Coordinates and structural locators for extracted source passages."""

from typing import Literal

from pydantic import BaseModel, Field


class SourceCell(BaseModel):
    column: int
    header: str | None = None
    text: str
    value: str | None = None
    unit: str | None = None


class SourceSpan(BaseModel):
    start: int
    end: int
    columns: list[int]


class SourceRegion(BaseModel):
    start: int
    end: int
    bounds: tuple[float, float, float, float]


class SourceSection(BaseModel):
    id: str
    title: str
    level: int


class PdfBookmark(BaseModel):
    page_number: int = Field(ge=1)
    sections: list[SourceSection] = Field(min_length=1, max_length=13)


class SourceTriple(BaseModel):
    source: str
    predicate: str
    target: str


class SourceLocation(BaseModel):
    kind: Literal["pdf", "paragraph", "table_cell", "csv_row", "image"]
    sections: list[SourceSection] = Field(default_factory=list)
    paragraph: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    list_item: bool = False
    table: int | None = None
    row: int | None = None
    column: int | None = None
    columns: list[SourceCell] = Field(default_factory=list)
    columns_truncated: bool = False
    spans: list[SourceSpan] = Field(default_factory=list)
    triple: SourceTriple | None = None
    method: Literal["native", "ocr"] = "native"
    regions: list[SourceRegion] = Field(default_factory=list)
    original_available: bool = True


class OCRCoverage(BaseModel):
    attempted: int = 0
    readable: int = 0
    skipped: int = 0
    timed_out: int = 0
    available: bool = True
