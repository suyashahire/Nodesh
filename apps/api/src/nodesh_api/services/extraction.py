"""Text extraction for supported source document formats with strict security safeguards."""

import csv
from collections.abc import Iterator
from dataclasses import replace
from itertools import chain, islice
import io
from pathlib import Path
import re
from typing import Literal
import zipfile

from nodesh_api.config import get_settings
from nodesh_api.schemas.source import SourceCell, SourceLocation, SourceSpan, SourceTriple
from nodesh_api.services.ocr import IMAGE_MEDIA_TYPES, LocalOCR, image_size
from nodesh_api.services.pdf_extraction import extract_pdf
from nodesh_api.services.source_passages import ParsedDocument, ParsedPassage, bounded_passages, text_passages, word_passages


class TextExtractionError(ValueError):
    """Raised when a stored document cannot be read as its declared format."""


def _is_numeric_or_trivial(val: str) -> bool:
    if not val:
        return True
    cleaned = val.replace(".", "", 1).replace("-", "", 1).replace(",", "", 1).strip("%$€£ ")
    if cleaned.isdigit():
        return True
    return val.lower() in {"true", "false", "yes", "no", "null", "none", "n/a", "na", "-", "nil", "undefined"}


def _split_multivalue(cell: str) -> list[str]:
    """Split cell containing multiple values (e.g. 'Python, TypeScript' or 'A; B | C')."""
    raw = cell.strip()
    if not raw:
        return []
    if ";" in raw:
        items = [i.strip() for i in raw.split(";") if i.strip()]
        if len(items) > 1:
            return items
    if "|" in raw:
        items = [i.strip() for i in raw.split("|") if i.strip()]
        if len(items) > 1:
            return items
    if "," in raw and not any(p in raw for p in [".", "!", "?"]):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if 2 <= len(parts) <= 8 and all(len(p.split()) <= 4 for p in parts):
            return parts
    return [raw]


def _format_triple_sentence(source: str, predicate: str, target: str) -> str:
    """Format an explicit Subject-Predicate-Object triple into a natural declarative sentence."""
    p_norm = predicate.lower().strip().replace(" ", "_").replace("-", "_")

    if p_norm in {"uses", "utilizes", "use", "utilize", "leveraging", "leverages"}:
        return f"{source} utilizes {target}."
    if p_norm in {"built_with", "developed_with", "coded_in", "written_in"}:
        return f"{source} is built with {target}."
    if p_norm in {"runs_on", "runs", "deployed_on", "hosted_on", "deploys_on"}:
        return f"{source} runs on {target}."
    if p_norm in {"powers", "drives", "serves"}:
        return f"{source} powers {target}."
    if p_norm in {"produces", "generates", "outputs", "yields", "creates"}:
        return f"{source} produces {target}."
    if p_norm in {"analyzes", "evaluates", "measures", "benchmarks", "monitors"}:
        return f"{source} analyzes {target}."
    if p_norm in {"improves", "optimizes", "enhances", "boosts"}:
        return f"{source} improves {target}."
    if p_norm in {"depends_on", "requires", "needs"}:
        return f"{source} depends on {target}."
    if p_norm in {"integrates_with", "connects_with", "connected_to"}:
        return f"{source} integrates with {target}."
    if p_norm in {"affiliated_with", "associated_with", "works_at", "member_of"}:
        return f"{source} is affiliated with {target}."
    if p_norm in {"part_of", "includes", "component_of", "belongs_to"}:
        return f"{source} is part of {target}."
    if p_norm in {"causes", "leads_to", "results_in"}:
        return f"{source} causes {target}."
    if p_norm in {"applied_to", "aimed_at", "used_for"}:
        return f"{source} is applied to {target}."
    if p_norm in {"trained_for", "trained_on", "fine_tuned_for"}:
        return f"{source} is trained for {target}."
    if p_norm in {"compared_to", "versus", "vs"}:
        return f"{source} is compared to {target}."
    if p_norm in {"consists_of", "composed_of"}:
        return f"{source} consists of {target}."

    clean_p = predicate.strip().replace("_", " ")
    if clean_p.endswith(("s", "ed", "ing")) or clean_p.startswith(("is ", "are ", "was ", "has ")):
        return f"{source} {clean_p} {target}."
    return f"{source} is {clean_p} {target}."


def _map_header_to_predicate(header: str) -> tuple[str, str]:
    """Map a column header name to a natural sentence template linking Subject {S} to Object {O}."""
    h = header.lower().strip()

    # 1. Architecture, Language, Stack
    if re.search(r"\b(lang(?:uages?|s)?|written\s*in|built\s*with|frameworks?|stacks?|tech(?:nolog(?:y|ies))?|tools?|engines?|librar(?:y|ies))\b", h):
        return ("{S} is built with {O}.", "built_with")

    # 2. Database, Storage, Integration
    if re.search(r"\b(databases?|dbs?|storages?|backends?|stores?|integrated?\s*with|connect(?:ed|ion|ions)?)\b", h):
        return ("{S} integrates with {O}.", "integrated_with")

    # 3. Platform, Cloud, Deployment, OS
    if re.search(r"\b(platforms?|deploy(?:ments?|ed\s*on)?|clouds?|hosts?|hostings?|os|operating\s*systems?|infrastructures?|infra|environments?)\b", h):
        return ("{S} runs on {O}.", "runs_on")

    # 4. Dependency, Requirements
    if re.search(r"\b(depends?\s*(?:on)?|dependenc(?:y|ies)|requir(?:es?|ements?)|prereq(?:uisite)?s?)\b", h):
        return ("{S} depends on {O}.", "depends_on")

    # 5. Use, Utilizes
    if re.search(r"\b(uses?|utiliz(?:es?|ing)?|leverag(?:es?|ing)?)\b", h):
        return ("{S} utilizes {O}.", "uses")

    # 6. Purpose, Application, Target Goal
    if re.search(r"\b(used\s*for|purposes?|applications?|targets?|aims?|goals?|solves?|tasks?|problems?)\b", h):
        return ("{S} is applied to {O}.", "applied_to")

    # 7. Powers, Drives
    if re.search(r"\b(powers?|drives?|serves?|fuels?)\b", h):
        return ("{S} powers {O}.", "powers")

    # 8. Produces, Generates, Outputs
    if re.search(r"\b(produces?|outputs?|generat(?:es?|ion|ions)?|yields?|creates?|results?)\b", h):
        return ("{S} produces {O}.", "produces")

    # 9. Analyzes, Evaluates, Measures
    if re.search(r"\b(analyz(?:es?|ing|is)?|evaluat(?:es?|ion|ions)?|measures?|benchmarks?|monitors?|tracks?)\b", h):
        return ("{S} analyzes {O}.", "analyzes")

    # 10. Improves, Optimizes, Enhances
    if re.search(r"\b(improv(?:es?|ing|ements?)?|optimiz(?:es?|ing|ations?)?|enhanc(?:es?|ing|ements?)?|boosts?)\b", h):
        return ("{S} improves {O}.", "improves")

    # 11. Causes, Symptoms, Risks
    if re.search(r"\b(symptoms?|causes?|leads?\s*to|risks?|origins?)\b", h):
        return ("{S} causes {O}.", "causes")

    # 12. Treatment, Remedy (Object improves Subject)
    if re.search(r"\b(treat(?:ments?|s)?|remed(?:y|ies)|cures?|medications?|drugs?|solutions?)\b", h):
        return ("{O} improves {S}.", "improves")

    # 13. Category, Type, Taxonomy, Domain
    if re.search(r"\b(categor(?:y|ies)|types?|class(?:es|ifications?)?|domains?|fields?|genres?|sectors?|industr(?:y|ies)|part\s*of)\b", h):
        return ("{S} is part of {O}.", "part_of")

    # 14. Affiliation, Company, Author, Creator, Founder, Location
    if re.search(r"\b(compan(?:y|ies)|org(?:anizations?)?|affiliat(?:ed|ions?)?|authors?|creators?|founders?|developers?|teams?|owners?|vendors?|institutions?|universit(?:y|ies)|publishers?|locations?|headquarters|hq|cit(?:y|ies)|countr(?:y|ies)|regions?)\b", h):
        return ("{S} is affiliated with {O}.", "affiliated_with")

    # 15. Dataset, Model, Training
    if re.search(r"\b(datasets?|corp(?:us|ora)|trained\s*(?:on|for)|models?)\b", h):
        return ("{S} is trained for {O}.", "trained_for")

    # 16. Components, Subtopics
    if re.search(r"\b(consists?\s*of|components?|modules?|subtopics?|members?)\b", h):
        return ("{S} consists of {O}.", "consists_of")

    # 17. Comparison, Alternatives
    if re.search(r"\b(compared?\s*(?:to|with)?|competitors?|alternatives?|vs\.?)\b", h):
        return ("{S} is compared to {O}.", "compared_to")

    # 18. Definition, Description
    if re.search(r"\b(desc(?:riptions?)?|def(?:initions?)?|summar(?:y|ies)|meanings?|overviews?|about)\b", h):
        return ("{S} describes {O}.", "part_of")

    # Default fallback: clean statement without adjacent nouns
    return ("{S} is associated with {O}.", "co_occurs_with")


_CSV_NUMBER = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*([^\d\s].*)?$")
_CSV_HEADER_UNIT = re.compile(r"[\[(]([^]())]+)[])]\s*$")
CsvHeaderMode = Literal["auto", "header", "none"]
SOURCE_HEADERS = {"source", "subject", "from", "head", "node1", "node_1", "src", "entity1", "entity_1"}
TARGET_HEADERS = {"target", "object", "to", "tail", "node2", "node_2", "dst", "entity2", "entity_2"}
PREDICATE_HEADERS = {"relationship", "predicate", "relation", "type", "rel", "edge", "label", "link"}
ID_HEADERS = {"id", "uuid", "no", "num", "number", "index", "#", "row_id", "key", "_id"}
SUBJECT_HEADERS = {"name", "person", "employee", "project", "title", "term", "concept", "product", "item", "patient", "condition"}


def _csv_cells(row: list[str], headers: list[str], supporting: set[int]) -> tuple[list[SourceCell], bool]:
    remaining = 16_000
    cells = []
    columns = sorted(supporting) + sorted(set(range(min(128, len(row)))) - supporting)
    for index in columns:
        if index >= len(row):
            continue
        header = headers[index][:180] if index < len(headers) else None
        value = row[index]
        excerpt = value[:min(remaining, 2048)]
        remaining -= len(excerpt)
        number = _CSV_NUMBER.fullmatch(value.strip())
        header_unit = _CSV_HEADER_UNIT.search(header or "")
        cells.append(SourceCell(
            column=index + 1, header=header, text=excerpt,
            value=number[1] if number and len(number[1]) <= 64 else None,
            unit=(number[2] or (header_unit[1] if header_unit else ""))[:120] or None if number else None,
        ))
    truncated = len(cells) != len(row) or any(len(cell.text) != len(row[cell.column - 1]) for cell in cells)
    return sorted(cells, key=lambda cell: cell.column), truncated


def _csv_passages(raw_text: str, header_mode: CsvHeaderMode) -> Iterator[ParsedPassage]:
    try:
        dialect = csv.Sniffer().sniff(raw_text[:4096], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(raw_text), dialect)
    records = ((number, row) for number, row in enumerate(reader, 1) if any(cell.strip() for cell in row))
    preview = list(islice(records, 1))
    if not preview:
        return
    first = [cell.strip() for cell in preview[0][1]]
    names = {cell.casefold() for cell in first}
    recognized = bool((names & SOURCE_HEADERS and names & TARGET_HEADERS) or (
        len(first) > 1 and (first[0].casefold() in SUBJECT_HEADERS | ID_HEADERS
                            or all(_map_header_to_predicate(name)[1] != "co_occurs_with" for name in names))
    ))
    has_header = header_mode == "header" or (header_mode == "auto" and recognized)
    headers = first if has_header else []
    names = [header.casefold() for header in headers]
    source = target = predicate = None
    for index, header in enumerate(names):
        if header in SOURCE_HEADERS:
            source = index
        elif header in TARGET_HEADERS:
            target = index
        elif header in PREDICATE_HEADERS:
            predicate = index
    primary = next((index for index, header in enumerate(names) if header not in ID_HEADERS), 0)

    for number, row in chain(preview[1:] if has_header else preview, records):
        statements = []
        triple = None
        if source is not None and target is not None:
            if max(source, target) < len(row):
                left, right = row[source].strip(), row[target].strip()
                if not _is_numeric_or_trivial(left) and not _is_numeric_or_trivial(right):
                    value = row[predicate].strip() if predicate is not None and predicate < len(row) else ""
                    columns = [source, target]
                    if value and predicate is not None:
                        columns.append(predicate)
                    relation = value or "relates to"
                    triple = SourceTriple(source=left, predicate=relation, target=right)
                    statements.append((_format_triple_sentence(left, relation, right), columns))
        elif has_header:
            subject = row[primary].strip() if primary < len(row) else ""
            if not _is_numeric_or_trivial(subject):
                for index, cell in enumerate(row[:len(headers)]):
                    if index == primary or _is_numeric_or_trivial(cell.strip()):
                        continue
                    template, _ = _map_header_to_predicate(headers[index])
                    for value in _split_multivalue(cell):
                        if not _is_numeric_or_trivial(value):
                            sentence = template.format(S=subject, O=value)
                            statements.append((sentence if sentence.endswith(".") else sentence + ".", [primary, index]))
        else:
            values = [(index, cell.strip()) for index, cell in enumerate(row) if not _is_numeric_or_trivial(cell.strip())]
            if values:
                left = values[0][1]
                sentence = f"{left} is associated with {', '.join(value for _, value in values[1:])}." if len(values) > 1 else left + "."
                statements.append((sentence, [index for index, _ in values]))

        if not statements:
            statements = [(" | ".join(cell.strip() for cell in row if cell.strip()), [])]
        parts = []
        spans = []
        offset = 0
        for statement, indexes in statements:
            parts.append(statement)
            if indexes:
                spans.append(SourceSpan(start=offset, end=offset + len(statement), columns=[index + 1 for index in indexes]))
            offset += len(statement) + 1
        cells, truncated = _csv_cells(row, headers, {column - 1 for span in spans for column in span.columns})
        yield ParsedPassage(" ".join(parts), SourceLocation(kind="csv_row", row=number, columns=cells,
                                                           columns_truncated=truncated, spans=spans, triple=triple))


def extract_document(path: Path, media_type: str, *, csv_header_mode: CsvHeaderMode = "auto") -> ParsedDocument:
    settings = get_settings()
    max_chars = settings.max_extracted_characters

    try:
        if media_type == "application/pdf":
            return extract_pdf(path, settings)

        if media_type in IMAGE_MEDIA_TYPES:
            width, height = image_size(path)
            if width < 1 or height < 1 or width * height > settings.max_ocr_pixels:
                raise TextExtractionError(f"Images must contain at most {settings.max_ocr_pixels:,} pixels.")
            ocr = LocalOCR(pdf=False, max_pages=min(1, settings.max_ocr_pages),
                           timeout_seconds=settings.ocr_timeout_seconds, max_pixels=settings.max_ocr_pixels)
            result = ocr.read(path)
            text = result.text[:max_chars] if result else ""
            passages = (ParsedPassage(text, SourceLocation(kind="image", method="ocr",
                            regions=[region for region in result.regions if region.end <= max_chars])),) if result else ()
            return ParsedDocument(text, passages, page_count=1, pages_processed=1,
                                  truncated=bool(result and len(result.text) > max_chars), ocr_coverage=ocr.coverage)

        if media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            # Inspect archive dimensions before expanding the document XML.
            with zipfile.ZipFile(path) as archive:
                compressed_size = sum(info.compress_size for info in archive.infolist())
                uncompressed_size = sum(info.file_size for info in archive.infolist())
                if uncompressed_size > settings.max_docx_uncompressed_bytes:
                    raise TextExtractionError(
                        f"DOCX uncompressed size ({uncompressed_size} bytes) exceeds limit of {settings.max_docx_uncompressed_bytes} bytes"
                    )
                if compressed_size and uncompressed_size > 1024 * 1024 and uncompressed_size / compressed_size > 10:
                    raise TextExtractionError("DOCX compression ratio exceeds safety threshold (potential zip bomb)")
            return bounded_passages(word_passages(path), max_chars)

        if media_type in {"text/plain", "text/markdown"}:
            raw = path.read_text(encoding="utf-8", errors="replace")
            located = bounded_passages(text_passages(raw[:max_chars], markdown=media_type == "text/markdown"), max_chars)
            return replace(located, text=raw[:max_chars] if not located.truncated else located.text,
                           truncated=len(raw) > max_chars or located.truncated)

        if media_type in {"text/csv", "application/csv", "application/vnd.ms-excel"}:
            with path.open(encoding="utf-8-sig", errors="replace", newline="") as source:
                return bounded_passages(_csv_passages(source.read(), csv_header_mode), max_chars)

        raise TextExtractionError("The document format is not supported")
    except TextExtractionError:
        raise
    except (ValueError, OSError) as error:
        message = str(error) if media_type in IMAGE_MEDIA_TYPES and isinstance(error, ValueError) else "The document could not be read"
        raise TextExtractionError(message) from error
    except Exception as error:
        raise TextExtractionError("The document could not be read") from error
