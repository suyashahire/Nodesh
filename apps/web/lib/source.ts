export type SourceSection = { id: string; title: string; level: number };

export type SourceLocation = {
  kind: "pdf" | "paragraph" | "table_cell" | "csv_row" | "image";
  sections?: SourceSection[];
  paragraph?: number | null;
  line_start?: number | null;
  line_end?: number | null;
  list_item?: boolean;
  table?: number | null;
  row?: number | null;
  column?: number | null;
  columns?: { column: number; header: string | null; text: string; value?: string | null; unit?: string | null }[];
  columns_truncated?: boolean;
  spans?: { start: number; end: number; columns: number[] }[];
  method?: "native" | "ocr";
  original_available?: boolean;
  regions?: { start: number; end: number; bounds: [number, number, number, number] }[];
};

export type OutlineEntry = SourceSection & { path: string[]; passage_id: string | null; page_number: number | null };
export type SectionEvidence = { concept_ids: string[]; relationship_ids: string[] };

export type OCRCoverage = { attempted: number; readable: number; skipped: number; timed_out: number; available: boolean };

export function matchingColumns(location: SourceLocation | null | undefined, start?: number | null, end?: number | null) {
  if (start == null || end == null) return new Set<number>();
  return new Set(location?.spans?.filter((span) => span.start < end && span.end > start).flatMap((span) => span.columns));
}

export function sourceLocator(location?: SourceLocation | null, page?: number | null, start?: number | null, end?: number | null): string {
  const parts = [];
  if (page != null) parts.push(`p. ${page}`);
  if (location?.sections?.length) parts.push(location.sections.map((section) => section.title).join(" › "));
  if (location?.kind === "paragraph" && location.paragraph != null) {
    parts.push(`${location.list_item ? "list paragraph" : "paragraph"} ${location.paragraph}`);
    if (location.line_start != null) parts.push(location.line_end === location.line_start
      ? `line ${location.line_start}` : `lines ${location.line_start}–${location.line_end}`);
  }
  if (location?.kind === "csv_row" && location.row != null) {
    parts.push(`row ${location.row}`);
    const selected = matchingColumns(location, start, end);
    const columns = location.columns?.filter((cell) => selected.has(cell.column));
    if (columns?.length) parts.push(columns.map((cell) => cell.header || `column ${cell.column}`).join(" / "));
  }
  if (location?.kind === "table_cell") parts.push(`table ${location.table}, row ${location.row}, column ${location.column}`);
  if (location?.kind === "image") parts.push("image");
  if (location?.method === "ocr") parts.push("OCR");
  return parts.join(", ");
}
