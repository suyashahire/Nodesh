"""Parse ordered text and Word blocks with stable source locations."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
import re

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from nodesh_api.schemas.source import OCRCoverage, PdfBookmark, SourceLocation, SourceSection

MAX_LOCATED_PASSAGES = 5000
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


@dataclass(frozen=True)
class ParsedPassage:
    text: str
    location: SourceLocation
    page_number: int | None = None


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    passages: tuple[ParsedPassage, ...] = ()
    page_count: int | None = None
    pages_processed: int | None = None
    truncated: bool = False
    ocr_coverage: OCRCoverage | None = None
    pdf_bookmarks: list[PdfBookmark] | None = None


def bounded_passages(passages: Iterable[ParsedPassage], max_chars: int) -> ParsedDocument:
    kept = []
    remaining = max_chars
    truncated = False
    for passage in passages:
        if not passage.text.strip():
            continue
        if kept:
            remaining -= 2
        if remaining <= 0 or len(kept) >= MAX_LOCATED_PASSAGES:
            truncated = True
            break
        if len(passage.text) > remaining:
            location = passage.location.model_copy(update={
                "triple": None,
                "spans": [span for span in passage.location.spans if span.end <= remaining],
            })
            kept.append(replace(passage, text=passage.text[:remaining], location=location))
            truncated = True
            break
        kept.append(passage)
        remaining -= len(passage.text)
    return ParsedDocument("\n\n".join(passage.text for passage in kept), tuple(kept), truncated=truncated)


def push_section(path: list[SourceSection], *, id: str, title: str, level: int) -> None:
    while path and path[-1].level >= level:
        path.pop()
    path.append(SourceSection(id=id, title=title.strip()[:180], level=level))


def text_passages(text: str, *, markdown: bool) -> Iterator[ParsedPassage]:
    sections: list[SourceSection] = []
    paragraph = 0
    start = 1
    lines: list[str] = []
    fence: str | None = None

    def passage(end: int) -> ParsedPassage:
        return ParsedPassage("\n".join(lines), SourceLocation(
            kind="paragraph", sections=sections.copy(), paragraph=paragraph,
            line_start=start, line_end=end,
        ))

    for index, line in enumerate(text.splitlines(), 1):
        fence_line = FENCE.match(line) if markdown else None
        heading = HEADING.match(line) if markdown and fence is None else None
        if heading or (not line.strip() and fence is None):
            if lines:
                paragraph += 1
                yield passage(index - 1)
                lines.clear()
            if heading:
                push_section(sections, id=f"line-{index}", title=heading[2], level=len(heading[1]))
                start = index
                lines.append(line)
                paragraph += 1
                yield passage(index)
                lines.clear()
            continue
        if fence_line:
            if fence is None:
                fence = fence_line[1]
            elif fence_line[1].startswith(fence) and not fence_line[2].strip():
                fence = None
        if not lines:
            start = index
        lines.append(line)
    if lines:
        paragraph += 1
        yield passage(start + len(lines) - 1)


def heading_level(paragraph: Paragraph) -> int | None:
    style = paragraph.style.name if paragraph.style else ""
    if match := re.fullmatch(r"Heading (\d+)", style):
        return min(9, max(1, int(match[1])))
    properties = paragraph._p.pPr
    level = properties.find(qn("w:outlineLvl")) if properties is not None else None
    if level is not None and (value := level.get(qn("w:val"), "")).isdigit() and int(value) < 9:
        return int(value) + 1
    return None


def word_passages(path: Path) -> Iterator[ParsedPassage]:
    document = DocxDocument(path)
    sections: list[SourceSection] = []
    paragraph_count = 0
    table_count = 0

    def table_passages(table: Table, depth: int = 0) -> Iterator[ParsedPassage]:
        nonlocal table_count
        table_count += 1
        number = table_count
        seen_cells = set()
        for row_number, row in enumerate(table.rows, 1):
            for column, cell in enumerate(row.cells, 1 + getattr(row, "grid_cols_before", 0)):
                if cell._tc in seen_cells:
                    continue
                seen_cells.add(cell._tc)
                paragraphs = []
                for block in cell.iter_inner_content():
                    if isinstance(block, Paragraph) and block.text.strip():
                        paragraphs.append(block.text)
                    elif isinstance(block, Table) and depth < 8:
                        if paragraphs:
                            yield cell_passage(paragraphs, number, row_number, column)
                            paragraphs = []
                        yield from table_passages(block, depth + 1)
                if paragraphs:
                    yield cell_passage(paragraphs, number, row_number, column)

    def cell_passage(lines: list[str], table: int, row: int, column: int) -> ParsedPassage:
        return ParsedPassage("\n".join(lines), SourceLocation(
            kind="table_cell", sections=sections.copy(), table=table, row=row, column=column,
        ))

    for block in document.iter_inner_content():
        if isinstance(block, Table):
            yield from table_passages(block)
            continue
        paragraph_count += 1
        text = block.text
        if not text.strip():
            continue
        level = heading_level(block)
        if level is not None:
            push_section(sections, id=f"paragraph-{paragraph_count}", title=text, level=level)
        properties = block._p.pPr
        style = block.style.name if block.style else ""
        yield ParsedPassage(text, SourceLocation(
            kind="paragraph", sections=sections.copy(), paragraph=paragraph_count,
            list_item=style.startswith("List ") or (properties is not None and properties.numPr is not None),
        ))
