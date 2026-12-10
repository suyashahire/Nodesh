"use client";

import React, { useEffect, useRef, useState } from "react";

import { documentSourceUrl, getDocumentPassage, pdfPageUrl, type DocumentPassage } from "../lib/documents";
import type { RelationshipEvidence } from "../lib/relationships";
import { matchingColumns, sourceLocator } from "../lib/source";

type PassageState =
  | { kind: "loading" }
  | { kind: "loaded"; passage: DocumentPassage }
  | { kind: "error" };

export function RelationshipSource({
  apiBaseUrl, workspaceId, evidence, quote,
}: {
  apiBaseUrl?: string;
  workspaceId?: string;
  evidence: Pick<RelationshipEvidence, "document_id" | "original_filename" | "passage_id" | "page_number" | "passage_start" | "passage_end" | "location">;
  quote?: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<PassageState>({ kind: "loading" });
  const [copyStatus, setCopyStatus] = useState<"copied" | "error" | null>(null);
  const highlight = useRef<HTMLElement | null>(null);
  const { document_id: documentId, passage_id: passageId, page_number: page } = evidence;
  const canOpenSource = Boolean(apiBaseUrl && workspaceId && passageId);
  const location = state.kind === "loaded" && state.passage.id === passageId
    ? state.passage.location ?? evidence.location : evidence.location;
  const { passage_start: start, passage_end: end } = evidence;
  const locator = sourceLocator(location, page, start, end);
  const originalUrl = apiBaseUrl && workspaceId && location?.original_available !== false
    ? documentSourceUrl(apiBaseUrl, workspaceId, documentId) : undefined;
  const viewLabel = { paragraph: "View paragraph", table_cell: "View table cell", csv_row: "View original row",
    image: "View image evidence", pdf: "View source text" }[location?.kind ?? "pdf"];

  useEffect(() => {
    if (!open || !apiBaseUrl || !workspaceId || !passageId) return;
    const controller = new AbortController();
    getDocumentPassage(apiBaseUrl, workspaceId, documentId, passageId, controller.signal)
      .then((passage) => {
        if (!controller.signal.aborted) setState({ kind: "loaded", passage });
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ kind: "error" });
      });
    return () => controller.abort();
  }, [apiBaseUrl, documentId, open, passageId, workspaceId]);

  useEffect(() => {
    if (state.kind === "loaded") highlight.current?.scrollIntoView?.({ block: "nearest" });
  }, [state]);

  if (!canOpenSource && !quote) return null;

  async function copyCitation() {
    try {
      await navigator.clipboard.writeText(`${evidence.original_filename}${locator ? `, ${locator}` : ""}\n“${quote}”`);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("error");
    }
  }

  let content: React.ReactNode;
  if (canOpenSource && open && state.kind === "loaded" && state.passage.id === passageId) {
    const text = Array.from(state.passage.text);
    const columns = matchingColumns(location, start, end);
    const regions = location?.regions?.filter((region) => start == null || end == null || region.start < end && region.end > start);
    content = (
      <div className="source-passage">
        {locator && location && (location.kind !== "pdf" || location.sections?.length || location.method === "ocr")
          ? <p className="source-location-label">{locator}</p> : null}
        {location?.kind === "csv_row" && location.columns?.length ? (
          <>
            <table className="source-csv-row" aria-label={`Original CSV row ${location.row}`}>
              <tbody>{location.columns.map((cell) => (
                <tr key={cell.column} className={columns.has(cell.column) ? "source-cell-highlight" : undefined}>
                  <th scope="row">{cell.header || `Column ${cell.column}`}</th>
                  <td>{cell.text}</td>
                </tr>
              ))}</tbody>
            </table>
            {location.columns_truncated && <p className="evidence-empty-note">Row preview is partial.</p>}
            {originalUrl && <a href={originalUrl}>Download original CSV</a>}
          </>
        ) : (
          <>
        {location?.kind === "image" && originalUrl && (
          <figure className="source-image-preview">
            {/* This private image is served by the workspace API. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={originalUrl} alt={evidence.original_filename} crossOrigin="anonymous" referrerPolicy="no-referrer" />
            {regions?.map(({ start: offset, bounds: [x0, y0, x1, y1] }) => (
              <span aria-hidden="true" className="source-image-region" key={offset} style={{
                left: `${100 * x0}%`, top: `${100 * y0}%`, width: `${100 * (x1 - x0)}%`, height: `${100 * (y1 - y0)}%`,
              }} />
            ))}
          </figure>
        )}
        {start != null && end != null && start >= 0 && end > start && end <= text.length ? (
          <>
            {text.slice(0, start).join("")}
            <mark className="snippet-highlight" ref={highlight}>{text.slice(start, end).join("")}</mark>
            {text.slice(end).join("")}
          </>
        ) : state.passage.text}
          </>
        )}
      </div>
    );
  } else if (canOpenSource && open && state.kind === "error") {
    content = <p className="evidence-empty-note" role="alert">Source text is unavailable. Reopen it to retry.</p>;
  } else if (canOpenSource && open) {
    content = <p className="evidence-empty-note" role="status">Loading source text…</p>;
  }

  return (
    <>
      <div className="source-passage-actions">
        {canOpenSource && (
          <button
            aria-expanded={open}
            className="btn-quiet-action"
            onClick={() => {
              if (!open) setState({ kind: "loading" });
              setOpen(!open);
            }}
            type="button"
          >
            {open ? "Hide source text" : viewLabel}
          </button>
        )}
        {apiBaseUrl && workspaceId && originalUrl && canOpenSource && page != null && (
          <a className="btn-quiet-action" href={pdfPageUrl(apiBaseUrl, workspaceId, documentId, page)}
            target="_blank" rel="noreferrer">
            Open PDF · Page {page}
          </a>
        )}
        {quote && (
          <button className="btn-quiet-action" onClick={copyCitation} type="button">Copy citation</button>
        )}
      </div>
      {copyStatus === "copied" && <p className="evidence-empty-note" role="status">Citation copied.</p>}
      {copyStatus === "error" && <p className="evidence-empty-note" role="alert">Could not copy the citation.</p>}
      {content}
    </>
  );
}
