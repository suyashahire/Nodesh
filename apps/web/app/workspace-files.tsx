"use client";

import React, { useEffect, useMemo, useState } from "react";

import type { KnowledgeGraph } from "../lib/graph";
import {
  downloadFile, exportArchive, importArchive, inspectArchive, listSharedGraphs, previewSnapshot,
  publishSnapshot, readingBrief, revokeSharedGraph, type ArchivePreview, type CitationSelection,
  type SnapshotLink, type SnapshotPayload, type SnapshotPreview,
} from "../lib/portability";
import { formatPredicate, getRelationshipEvidence, type RelationshipEvidence } from "../lib/relationships";
import { sourceLocator } from "../lib/source";
import type { Workspace } from "../lib/workspace";
import { SourceDialog } from "./document-tools";

type Mode = "brief" | "archive" | "open" | "share";

function shareUrl(identifier: string) {
  return new URL(`/shared#${identifier}`, window.location.href).href;
}

function connectionLabel(graph: KnowledgeGraph, edgeId: string, labels: Map<string, string>) {
  const edge = graph.edges.find((item) => item.id === edgeId);
  return edge ? `${labels.get(edge.source)} ${formatPredicate(edge.relationship_type)} ${labels.get(edge.target)}` : "";
}

export function SnapshotContents({ graph, citations }: SnapshotPayload) {
  const labels = new Map(graph.nodes.map((node) => [node.id, node.label]));
  return (
    <div className="workspace-file-preview">
      <details>
        <summary>{graph.nodes.length} {graph.nodes.length === 1 ? "concept" : "concepts"} and {graph.edges.length}{" "}
          {graph.edges.length === 1 ? "connection" : "connections"}</summary>
        <ul>
          {graph.nodes.map((node) => <li key={node.id}>{node.label} · {node.total_occurrences} mentions</li>)}
        </ul>
        <ul>
          {graph.edges.map((edge) => <li key={edge.id}>
            {labels.get(edge.source)} {formatPredicate(edge.relationship_type)} {labels.get(edge.target)}
            {" · "}{edge.document_count} supporting {edge.document_count === 1 ? "document" : "documents"}
          </li>)}
        </ul>
      </details>
      <h4>{citations.length} selected {citations.length === 1 ? "citation" : "citations"}</h4>
      {citations.map((citation, index) => (
        <article className="evidence-card" key={index}>
          <strong>{connectionLabel(graph, citation.relationship_id, labels)}</strong>
          <blockquote className="evidence-quote">{citation.quote}</blockquote>
          <p>{[citation.filename, citation.locator].filter(Boolean).join(", ")}</p>
        </article>
      ))}
    </div>
  );
}

export function WorkspaceFiles({ api, workspaceId, graph, onClose, onImport }: {
  api: string;
  workspaceId: string;
  graph: KnowledgeGraph;
  onClose: () => void;
  onImport: (workspace: Workspace) => void;
}) {
  const [mode, setMode] = useState<Mode>(() => graph.nodes.length ? "brief" : "open");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [previewVersion, setPreviewVersion] = useState(0);
  const [archive, setArchive] = useState<ArchivePreview | null>(null);
  const [snapshot, setSnapshot] = useState<SnapshotPreview | null>(null);
  const [links, setLinks] = useState<SnapshotLink[]>([]);
  const [connectionId, setConnectionId] = useState("");
  const [evidence, setEvidence] = useState<RelationshipEvidence[] | null>(null);
  const [citations, setCitations] = useState<CitationSelection[]>([]);
  const labels = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node.label])), [graph.nodes]);
  const options = [
    ["brief", "Reading brief"], ["archive", "Download archive"], ["open", "Open archive"], ["share", "Read-only link"],
  ] as const;
  const choosesCitations = mode === "brief" || mode === "share";

  useEffect(() => {
    const controller = new AbortController();
    if (mode === "archive") {
      setArchive(null);
      void inspectArchive(api, workspaceId, controller.signal).then((preview) => {
        if (!controller.signal.aborted) setArchive(preview);
      }).catch((error) => {
        if (!controller.signal.aborted) setError(error.message);
      });
    } else if (mode === "share") {
      void listSharedGraphs(api, workspaceId, controller.signal).then((list) => {
        if (!controller.signal.aborted) setLinks(list);
      }).catch((error) => {
        if (!controller.signal.aborted) setError(error.message);
      });
    }
    return () => controller.abort();
  }, [api, workspaceId, mode, previewVersion]);

  useEffect(() => {
    if (!connectionId) return;
    let current = true;
    void getRelationshipEvidence({ apiBaseUrl: api, workspaceId, relationshipId: connectionId,
      fetchImplementation: (input, init) => fetch(input, { ...init, cache: "no-store" }) })
      .then((items) => { if (current) setEvidence(items.filter((item) => item.snippet)); })
      .catch(() => { if (current) setError("Could not load citations for this connection."); });
    return () => { current = false; };
  }, [api, workspaceId, connectionId]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setStatus("");
    try {
      await action();
    } catch (error) {
      setError(error instanceof Error ? error.message : "The request failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <SourceDialog title="Workspace files and sharing" onClose={() => { if (!busy) onClose(); }}>
      <div className="workspace-file-actions" role="group" aria-label="Workspace file actions">
        {options.map(([value, label]) => <button type="button" key={value} className="btn-quiet-action"
          aria-pressed={mode === value} disabled={busy || !graph.nodes.length && value === "brief"}
          onClick={() => {
            setMode(value);
            setFile(null);
            setSnapshot(null);
            setError("");
            setStatus("");
          }}>{label}</button>)}
      </div>

      {mode === "archive" && (
        <div className="workspace-file-preview">
          <p>The archive contains extracted text and saved graph data. Original uploaded files stay in this session.</p>
          {archive ? <>
            <ul>
              <li>{archive.documents} documents and {archive.passages} extracted passages</li>
              <li>{archive.concepts} concepts and {archive.relationships} connections</li>
              <li>{archive.citations} evidence records and {archive.edits} graph edits</li>
            </ul>
            <button className="btn-quiet-action" disabled={busy} type="button" onClick={() => void run(async () => {
              downloadFile(await exportArchive(api, workspaceId, archive), "nodesh-workspace.nodesh.json");
              setStatus("Workspace archive downloaded.");
            })}>Download workspace archive</button>
          </> : !error && <p role="status">Preparing archive preview…</p>}
          {error && <button className="btn-quiet-action" disabled={busy} type="button" onClick={() => {
            setError("");
            setPreviewVersion((value) => value + 1);
          }}>Refresh archive preview</button>}
        </div>
      )}

      {mode === "open" && (
        <div className="workspace-file-preview">
          <a className="btn-quiet-action" href="/workspace-import" target="_blank" rel="noopener noreferrer">Open archive in a new tab</a>
          <details>
            <summary>Replace this workspace</summary>
            <p>The current workspace and its original uploads will expire. Saved archives contain extracted data.</p>
            <label className="graph-edit-field">Workspace archive
              <input accept=".json,application/json" disabled={busy} type="file"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
            </label>
            <button className="btn-quiet-action" disabled={busy || !file} type="button"
              onClick={() => {
                if (file && window.confirm("Replace this workspace? The current workspace and its original uploads will expire.")) {
                  void run(async () => onImport(await importArchive(api, file)));
                }
              }}>
              {busy ? "Opening archive…" : "Replace current workspace"}
            </button>
          </details>
        </div>
      )}

      {choosesCitations && !snapshot && (
        <div className="workspace-file-preview">
          <label className="graph-edit-field">Choose a connection to find its citations
            <select value={connectionId} disabled={busy} onChange={(event) => {
              setEvidence(null);
              setError("");
              setConnectionId(event.target.value);
            }}>
              <option value="">Select a connection</option>
              {graph.edges.map((edge) => <option key={edge.id} value={edge.id}>
                {labels.get(edge.source)} {formatPredicate(edge.relationship_type)} {labels.get(edge.target)}
              </option>)}
            </select>
          </label>
          {connectionId && evidence === null && !error && <p role="status">Loading excerpts…</p>}
          {evidence?.length === 0 && <p>No saved excerpts for this connection.</p>}
          {evidence?.map((item) => {
            const selected = citations.some((citation) => citation.relationship_id === connectionId && citation.document_id === item.document_id);
            return <label className="evidence-card workspace-file-citation" key={item.document_id}>
              <input type="checkbox" checked={selected} disabled={busy || citations.length >= 50 && !selected}
                onChange={() => setCitations((current) => selected
                  ? current.filter((citation) => citation.relationship_id !== connectionId || citation.document_id !== item.document_id)
                  : [...current, { relationship_id: connectionId, document_id: item.document_id }])} />
              <span>{item.original_filename}
                {sourceLocator(item.location, item.page_number) && ` · ${sourceLocator(item.location, item.page_number)}`}
                <blockquote className="evidence-quote">{item.snippet}</blockquote>
              </span>
            </label>;
          })}
          {citations.length > 0 && <div className="workspace-file-actions">
            <span>{citations.length} selected</span>
            <button className="btn-quiet-action" type="button" disabled={busy}
              onClick={() => setCitations([])}>Clear selections</button>
          </div>}
          <button className="btn-quiet-action" type="button" disabled={busy || !graph.nodes.length}
            onClick={() => void run(async () => setSnapshot(await previewSnapshot(api, workspaceId, citations)))}>
            {mode === "brief" ? "Preview reading brief" : "Preview shared graph"}
          </button>
        </div>
      )}

      {choosesCitations && snapshot && <>
        {mode === "share" ? <SnapshotContents graph={snapshot.graph} citations={snapshot.citations} />
          : <pre className="workspace-file-markdown">{readingBrief(snapshot)}</pre>}
        {mode === "share" && <p>Anyone with the link can view this graph and the selected excerpts for up to 30 minutes, while this workspace is active.</p>}
        <div className="workspace-file-actions">
          <button className="btn-quiet-action" disabled={busy} type="button" onClick={() => setSnapshot(null)}>Back to selection</button>
          <button className="btn-quiet-action" disabled={busy} type="button" onClick={() => void run(async () => {
            if (mode === "brief") {
              downloadFile(new Blob([readingBrief(snapshot)], { type: "text/markdown" }), "nodesh-reading-brief.md");
              setStatus("Reading brief downloaded.");
            } else {
              const link = await publishSnapshot(api, workspaceId, citations, snapshot.digest);
              setLinks((current) => [link, ...current]);
              setSnapshot(null);
              setStatus("Read-only link created.");
            }
          })}>{mode === "brief" ? "Download Markdown" : "Create read-only link"}</button>
        </div>
      </>}

      {mode === "share" && links.length > 0 && (
        <div className="workspace-file-preview">
          <h4>Shared links</h4>
          {links.map((link) => <div className="evidence-card workspace-file-preview" key={link.id}>
            <label className="graph-edit-field">Read-only link
              <input readOnly value={shareUrl(link.id)} onFocus={(event) => event.target.select()} />
            </label>
            <div className="workspace-file-actions">
              <button className="btn-quiet-action" type="button" disabled={busy}
                onClick={() => void run(async () => {
                  await navigator.clipboard.writeText(shareUrl(link.id));
                  setStatus("Link copied.");
                })}>Copy link</button>
              <a className="btn-quiet-action" href={shareUrl(link.id)} target="_blank" rel="noreferrer">Open shared graph</a>
              <button className="btn-quiet-action" type="button" disabled={busy} onClick={() => void run(async () => {
                await revokeSharedGraph(api, workspaceId, link.id);
                setLinks((current) => current.filter((item) => item.id !== link.id));
                setStatus("Link revoked.");
              })}>Revoke link</button>
            </div>
          </div>)}
        </div>
      )}
      {error && <p className="status status-error" role="alert">{error}</p>}
      {status && <p role="status">{status}</p>}
    </SourceDialog>
  );
}
