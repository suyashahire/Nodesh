"use client";

import React, { useEffect, useRef, useState } from "react";

import type { StoredDocument } from "../lib/documents";
import type { KnowledgeGraph } from "../lib/graph";
import { PASSAGE_SEARCH_PAGE_SIZE, searchPassages, type PassageHit, type PassageSearchPage } from "../lib/search";
import { RelationshipSource } from "./relationship-source";

type SearchState = { key: string } & ({ page: PassageSearchPage } | { error: true });

function HighlightedQuote({ hit }: { hit: PassageHit }) {
  const characters = Array.from(hit.quote);
  const fragments: React.ReactNode[] = [];
  let cursor = 0;
  for (const [start, end] of hit.match_offsets) {
    fragments.push(characters.slice(cursor, start).join(""));
    fragments.push(<mark className="snippet-highlight" key={start}>{characters.slice(start, end).join("")}</mark>);
    cursor = end;
  }
  fragments.push(characters.slice(cursor).join(""));
  return <p className="passage-result-quote">{fragments}</p>;
}

export function PassageSearch({ apiBaseUrl, workspaceId, documents, graph, onClose, onFocusConcept }: {
  apiBaseUrl: string;
  workspaceId: string;
  documents: StoredDocument[];
  graph: KnowledgeGraph | null;
  onClose: () => void;
  onFocusConcept: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [documentId, setDocumentId] = useState("");
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState<SearchState | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const resultsRef = useRef<HTMLOListElement>(null);
  const searchQuery = query.trim();
  const requestKey = JSON.stringify([workspaceId, searchQuery, documentId, offset, retry]);
  const response = state?.key === requestKey ? state : null;
  const page = response && "page" in response ? response.page : null;
  const nextOffset = page?.next_offset ?? null;

  useEffect(() => {
    const dialog = dialogRef.current;
    const previousFocus = document.activeElement;
    if (dialog?.showModal) dialog.showModal();
    else dialog?.setAttribute("open", "");
    inputRef.current?.focus();
    return () => {
      dialog?.close?.();
      if (previousFocus instanceof HTMLElement) previousFocus.focus();
    };
  }, []);

  useEffect(() => {
    if (!searchQuery) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const page = await searchPassages(apiBaseUrl, workspaceId, searchQuery, documentId, offset, controller.signal);
        if (!controller.signal.aborted) setState({ key: requestKey, page });
      } catch {
        if (!controller.signal.aborted) setState({ key: requestKey, error: true });
      }
    }, 220);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [apiBaseUrl, documentId, offset, requestKey, searchQuery, workspaceId]);

  const labels = new Map(documents.map((document) => {
    const sameName = documents.filter((item) => item.original_filename === document.original_filename);
    const suffix = sameName.length > 1 ? ` (${sameName.indexOf(document) + 1} of ${sameName.length})` : "";
    return [document.id, document.original_filename + suffix];
  }));
  const conceptLabels = new Map(graph?.nodes.map((node) => [node.id, node.label]));

  function goToPage(next: number) {
    setOffset(next);
    inputRef.current?.focus();
  }

  return (
    <dialog
      aria-labelledby="passage-search-title"
      className="comparison-modal passage-search-dialog"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onKeyDown={(event) => {
        event.stopPropagation();
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}
      ref={dialogRef}
    >
      <div className="comparison-modal-header">
        <h3 id="passage-search-title">Find text in documents</h3>
        <button aria-label="Close passage search" className="inspector-close" onClick={onClose} type="button">×</button>
      </div>
      <div className="comparison-modal-body passage-search-body">
        <div className="passage-search-fields">
          <label>
            Search text
            <input
              maxLength={160}
              onChange={(event) => { setQuery(event.target.value); setOffset(0); }}
              onKeyDown={(event) => {
                if (event.key === "ArrowDown" || event.key === "Enter") {
                  event.preventDefault();
                  resultsRef.current?.querySelector<HTMLElement>("li")?.focus();
                }
              }}
              ref={inputRef}
              type="search"
              value={query}
            />
          </label>
          <label>
            Document
            <select onChange={(event) => { setDocumentId(event.target.value); setOffset(0); }} value={documentId}>
              <option value="">All documents</option>
              {documents.map((document) => <option key={document.id} value={document.id}>{labels.get(document.id)}</option>)}
            </select>
          </label>
        </div>
        {searchQuery && !response && <p className="inspector-meta-line" role="status">Searching…</p>}
        {response && "error" in response && (
          <div className="source-passage-actions" role="alert">
            Search is unavailable.
            <button className="btn-quiet-action" onClick={() => setRetry((value) => value + 1)} type="button">Retry</button>
          </div>
        )}
        {page && <p className="inspector-meta-line" role="status">{page.total ? `${page.total} ${page.total === 1 ? "match" : "matches"}` : "No matching passages."}</p>}
        {page && page.results.length > 0 && (
          <ol className="passage-result-list" ref={resultsRef} start={offset + 1}>
            {page.results.map((hit, index) => {
              const [start, end] = hit.match_offsets[0] ?? [0, 0];
              return (
                <li className="evidence-card" key={hit.chunk_id} tabIndex={-1}
                  onKeyDown={(event) => {
                    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
                    event.preventDefault();
                    if (event.key === "ArrowUp" && index === 0) inputRef.current?.focus();
                    else {
                      const next = event.key === "ArrowDown" ? index + 1 : index - 1;
                      (resultsRef.current?.children[next] as HTMLElement | undefined)?.focus();
                    }
                  }}>
                  <span className="doc-source-tag">
                    {labels.get(hit.document_id) ?? hit.original_filename}
                    {hit.page_number != null ? ` · Page ${hit.page_number}` : " · Extracted text"}
                  </span>
                  <HighlightedQuote hit={hit} />
                  <RelationshipSource apiBaseUrl={apiBaseUrl} workspaceId={workspaceId} quote={hit.quote} evidence={{
                    ...hit, passage_start: hit.quote_start + start, passage_end: hit.quote_start + end,
                  }} />
                  {hit.concept_ids.some((id) => conceptLabels.has(id)) && (
                    <div className="source-passage-actions">
                      {hit.concept_ids.filter((id) => conceptLabels.has(id)).map((id) => (
                        <button className="btn-quiet-action" key={id} onClick={() => onFocusConcept(id)} type="button">
                          Open {conceptLabels.get(id)} in graph
                        </button>
                      ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        )}
        {page && (offset > 0 || nextOffset != null) && (
          <div aria-label="Search result pages" className="source-passage-actions" role="group">
            {offset > 0 && <button className="btn-quiet-action" onClick={() => goToPage(Math.max(0, offset - PASSAGE_SEARCH_PAGE_SIZE))} type="button">Previous</button>}
            {nextOffset != null && <button className="btn-quiet-action" onClick={() => goToPage(nextOffset)} type="button">Next</button>}
          </div>
        )}
      </div>
    </dialog>
  );
}
