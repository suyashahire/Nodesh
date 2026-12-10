"""Preserve PDF pages and bookmarks while improving common reading layouts."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import DictionaryObject

from nodesh_api.config import Settings
from nodesh_api.schemas.source import PdfBookmark, SourceLocation, SourceSection
from nodesh_api.services.ocr import LocalOCR
from nodesh_api.services.source_passages import ParsedDocument, ParsedPassage

GUTTER = re.compile(r"(?<=\S) {8,}(?=\S)")
NUMERIC_CELL = re.compile(r"^[+-]?[\d,.]+(?:\s*[%A-Za-z/]+)?$")
NATIVE_WORD = re.compile(r"[^\W\d_]{2,}")


def visual_table_rows(lines: list[str]) -> str | None:
    """Keep aligned numeric tables in row order and preserve cell boundaries."""
    cells = [GUTTER.split(line.strip()) for line in lines]
    for index in range(len(lines) - 2):
        group = cells[index:index + 3]
        columns = len(group[0])
        if columns < 2 or not all(len(row) == columns and NUMERIC_CELL.fullmatch(row[-1]) for row in group):
            continue
        right_edges = [len(lines[position].rstrip()) for position in range(index, index + 3)]
        if max(right_edges) - min(right_edges) > 3:
            continue
        start = index - 1 if index and len(cells[index - 1]) == columns else index
        end = index + len(group)
        while end < len(cells) and len(cells[end]) == columns and NUMERIC_CELL.fullmatch(cells[end][-1]):
            end += 1
        ordered_rows = "\n\n".join(" | ".join(row) for row in cells[start:end])
        return "\n\n".join(part for part in ("\n".join(lines[:start]).strip(), ordered_rows,
                                               "\n".join(lines[end:]).strip()) if part)
    return None


def visual_reading_order(layout: str) -> str | None:
    """Read a recurring two-column gutter top to bottom, then left to right."""
    lines = layout.splitlines()
    if table := visual_table_rows(lines):
        return table
    candidates = [
        (index, gap.start(), gap.end())
        for index, line in enumerate(lines)
        if len(gaps := list(GUTTER.finditer(line))) == 1
        for gap in gaps
        if len(line[:gap.start()].split()) >= 3 and len(line[gap.end():].split()) >= 3
    ]
    if len(candidates) < 3:
        return None
    # Group fragments only when they agree on the beginning of the right column.
    counts = Counter(right for _, _, right in candidates)
    split = max(counts, key=lambda right: sum(counts[right + offset] for offset in range(-2, 3)))
    matching = {index: (left, right) for index, left, right in candidates if abs(right - split) <= 2}
    if len(matching) < 3 or len(matching) * 2 < sum(bool(line.strip()) for line in lines):
        return None

    output = []
    left_column = []
    right_column = []
    for index, line in enumerate(lines):
        if index in matching:
            left, right = matching[index]
            left_column.append(line[:left].strip())
            right_column.append(line[right:].strip())
        else:
            if left_column:
                output.extend(("\n".join(left_column), "\n".join(right_column)))
                left_column.clear()
                right_column.clear()
            if line.strip():
                output.append(line.strip())
    if left_column:
        output.extend(("\n".join(left_column), "\n".join(right_column)))
    return "\n\n".join(output)


def pdf_bookmarks(reader: PdfReader) -> list[PdfBookmark]:
    bookmarks = []
    sequence = 0

    def visit(entries, parents: list[SourceSection]) -> None:
        nonlocal sequence
        previous = parents
        for entry in entries:
            if isinstance(entry, list):
                if len(parents) < 12:
                    visit(entry, previous)
                continue
            try:
                page = reader.get_destination_page_number(entry) + 1
                title = str(entry.title).strip()[:180]
            except (AttributeError, TypeError, ValueError):
                previous = parents
                continue
            sequence += 1
            previous = [*parents, SourceSection(id=f"bookmark-{sequence}", title=title, level=len(parents) + 1)]
            if page > 0 and title:
                bookmarks.append(PdfBookmark(page_number=page, sections=previous))

    try:
        visit(reader.outline, [])
    except (AttributeError, KeyError, ValueError, TypeError, RecursionError, PdfReadError):
        return []
    return bookmarks


def read_pdf_bookmarks(path: Path) -> list[PdfBookmark] | None:
    try:
        return pdf_bookmarks(PdfReader(path))
    except (OSError, PdfReadError, ValueError):
        return None


def has_scan_image(resources, depth: int = 0) -> bool:
    if resources is None or depth > 3:
        return False
    resources = resources.get_object()
    if not isinstance(resources, DictionaryObject) or (objects := resources.get("/XObject")) is None:
        return False
    objects = objects.get_object()
    if not isinstance(objects, DictionaryObject):
        return False
    for reference in list(objects.values())[:64]:
        item = reference.get_object()
        if not isinstance(item, DictionaryObject):
            continue
        width, height = item.get("/Width", 0), item.get("/Height", 0)
        if item.get("/Subtype") == "/Image" and isinstance(width, int) and isinstance(height, int) and min(width, height) >= 128:
            return True
        if item.get("/Subtype") == "/Form" and has_scan_image(item.get("/Resources"), depth + 1):
            return True
    return False


def without_running_margins(passages: list[ParsedPassage]) -> list[ParsedPassage]:
    # Text extraction alone does not establish whether repeated lines are decorative.
    # Remove only labeled page numbers that match their physical page.
    for index, page in enumerate(passages):
        lines = page.text.strip().splitlines()
        if page.location.method != "native" or len(lines) < 3:
            continue
        numbering = re.compile(rf"page\s+{page.page_number}(?:\s+(?:of\s+|/\s*)\d+)?", re.IGNORECASE)
        headings = {section.title.strip().casefold() for section in page.location.sections}
        start = int(bool(numbering.fullmatch(lines[0].strip())) and lines[0].strip().casefold() not in headings)
        end = len(lines) - int(bool(numbering.fullmatch(lines[-1].strip())) and lines[-1].strip().casefold() not in headings)
        if start or end != len(lines):
            passages[index] = replace(page, text="\n".join(lines[start:end]).strip())
    return passages


def extract_pdf(path: Path, settings: Settings) -> ParsedDocument:
    reader = PdfReader(path)
    bookmarks = pdf_bookmarks(reader)
    starts = {}
    for bookmark in bookmarks:
        starts.setdefault(bookmark.page_number, bookmark.sections)
    pages = []
    sections: list[SourceSection] = []
    page_count = len(reader.pages)
    remaining = settings.max_extracted_characters
    processed = 0
    clipped = False
    ocr = LocalOCR(pdf=True, max_pages=settings.max_ocr_pages,
                   timeout_seconds=settings.ocr_timeout_seconds, max_pixels=settings.max_ocr_pixels)

    for index in range(min(page_count, settings.max_pdf_pages)):
        if index:
            remaining -= 1
        if remaining <= 0:
            break
        number = index + 1
        sections = starts.get(number, sections)
        page = reader.pages[index]
        try:
            text = page.extract_text() or ""
        except (PdfReadError, ValueError, KeyError, TypeError):
            text = ""
        location = SourceLocation(kind="pdf", sections=sections)
        words = NATIVE_WORD.findall(text)
        has_native_text = len(words) >= 2 and sum(map(len, words)) >= 9 and text.count("\ufffd") <= len(words)
        if not has_native_text and has_scan_image(page.get("/Resources")):
            if result := ocr.read(path, number):
                text = result.text
                location.method = "ocr"
                location.regions = [region for region in result.regions if region.end <= remaining]
        elif len(text) >= 160 and len(text.splitlines()) >= 5:
            try:
                layout = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
                text = visual_reading_order(layout) or text
            except (AttributeError, KeyError, ValueError, TypeError):
                pass
        processed += 1
        if text[:remaining].strip():
            pages.append(ParsedPassage(text[:remaining], location, page_number=number))
        if len(text) > remaining:
            clipped = True
            break
        remaining -= len(text)

    without_running_margins(pages)
    parts = {page.page_number: page.text for page in pages}
    text = "\n".join(parts.get(page, "") for page in range(1, processed + 1))
    coverage = ocr.coverage if ocr.coverage.attempted or ocr.coverage.skipped else None
    return ParsedDocument(text, tuple(pages), page_count, processed, clipped or processed < page_count, coverage, bookmarks)
