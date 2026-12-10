"use client";

import React, { useEffect, useRef, useState } from "react";

import { getDocumentOutline, getSectionEvidence, pdfPageUrl, type CsvHeaderMode } from "../lib/documents";
import type { OutlineEntry, SectionEvidence } from "../lib/source";

export function SourceDialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const root = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = root.current;
    const previousFocus = document.activeElement;
    if (dialog?.showModal) dialog.showModal();
    else dialog?.setAttribute("open", "");
    (dialog?.querySelector("textarea") ?? dialog?.querySelector("button"))?.focus();
    return () => {
      dialog?.close?.();
      if (previousFocus instanceof HTMLElement) previousFocus.focus();
    };
  }, []);
  return (
    <dialog aria-labelledby="document-tool-title" className="comparison-modal passage-search-dialog" ref={root}
      onCancel={(event) => { event.preventDefault(); onClose(); }} onKeyDown={(event) => {
        event.stopPropagation();
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}>
      <div className="comparison-modal-header">
        <h3 id="document-tool-title">{title}</h3>
        <button aria-label="Close dialog" className="inspector-close" type="button" onClick={onClose}>×</button>
      </div>
      <div className="comparison-modal-body">{children}</div>
    </dialog>
  );
}

export function PasteTextDialog({ onClose, onAdd }: { onClose: () => void; onAdd: (file: File) => void }) {
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  return (
    <SourceDialog title="Paste text" onClose={onClose}>
      <form className="document-tool-fields" onSubmit={(event) => {
        event.preventDefault();
        if (!text.trim()) return;
        const filename = title.trim() || "Pasted text";
        onAdd(new File([text], filename.toLowerCase().endsWith(".txt") ? filename : `${filename}.txt`, { type: "text/plain" }));
      }}>
        <label>Title (optional)<input maxLength={120} value={title} onChange={(event) => setTitle(event.target.value)} /></label>
        <label>Text<textarea required rows={10} maxLength={300000} value={text}
          onChange={(event) => setText(event.target.value)} /></label>
        <button className="btn-primary-action" disabled={!text.trim()} type="submit">Add pasted text</button>
      </form>
    </SourceDialog>
  );
}

export function CsvUploadDialog({ filename, onClose, onAdd }: {
  filename: string; onClose: () => void; onAdd: (mode: CsvHeaderMode) => void;
}) {
  const [mode, setMode] = useState<CsvHeaderMode>("auto");
  return (
    <SourceDialog title="Upload CSV" onClose={onClose}>
      <form className="document-tool-fields" onSubmit={(event) => { event.preventDefault(); onAdd(mode); }}>
        <p>{filename}</p>
        <label>First row<select value={mode} onChange={(event) => setMode(event.target.value as CsvHeaderMode)}>
          <option value="auto">Detect automatically</option>
          <option value="header">Column headers</option>
          <option value="none">Data with no headers</option>
        </select></label>
        <button className="btn-primary-action" type="submit">Upload CSV</button>
      </form>
    </SourceDialog>
  );
}

export function DocumentOutlineDialog({ apiBaseUrl, workspaceId, documentId, filename, hasOriginal, onClose, onFocus }: {
  apiBaseUrl: string;
  workspaceId: string;
  documentId: string;
  filename: string;
  hasOriginal: boolean;
  onClose: () => void;
  onFocus: (section: OutlineEntry, evidence: SectionEvidence) => void;
}) {
  const [outline, setOutline] = useState<OutlineEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const detail = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getDocumentOutline(apiBaseUrl, workspaceId, documentId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setOutline(value); })
      .catch(() => { if (!controller.signal.aborted) setError("The document outline could not be loaded."); });
    return () => {
      controller.abort();
      detail.current?.abort();
    };
  }, [apiBaseUrl, documentId, workspaceId]);

  async function focus(section: OutlineEntry) {
    const controller = new AbortController();
    detail.current?.abort();
    detail.current = controller;
    setError(null);
    setSelected(section.id);
    try {
      const evidence = await getSectionEvidence(apiBaseUrl, workspaceId, documentId, section.id, controller.signal);
      if (!controller.signal.aborted) onFocus(section, evidence);
    } catch {
      if (!controller.signal.aborted) setError("Section evidence could not be loaded. Try selecting it again.");
    } finally {
      if (!controller.signal.aborted) setSelected(null);
    }
  }

  return (
    <SourceDialog title="Document outline" onClose={onClose}>
      <p className="inspector-meta-line">{filename}</p>
      {error && <p className="document-empty" role="alert">{error}</p>}
      {!outline && !error && <p className="inspector-meta-line" role="status">Loading outline…</p>}
      {outline?.length === 0 && <p className="document-empty">No headings or bookmarks are available for this document.</p>}
      {!!outline?.length && <ol className="source-outline">
        {outline.map((section) => (
          <li key={section.id} style={{ marginInlineStart: `${(section.path.length - 1) * .8}rem` }}>
            <button className="btn-quiet-action" disabled={selected !== null} type="button" onClick={() => focus(section)}>
              {section.title}{section.page_number != null && ` · Page ${section.page_number}`}
              {selected === section.id && " · Loading…"}
            </button>
            {hasOriginal && section.page_number != null && (
              <a className="btn-quiet-action" href={pdfPageUrl(apiBaseUrl, workspaceId, documentId, section.page_number)}
                aria-label={`Open PDF page ${section.page_number} for ${section.title}`} target="_blank" rel="noreferrer">Open PDF</a>
            )}
          </li>
        ))}
      </ol>}
    </SourceDialog>
  );
}
