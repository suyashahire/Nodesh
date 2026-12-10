"use client";

import React, { useEffect, useState } from "react";

import {
  listMentionPassages, previewGraphEdit, type EditKind, type EditTarget, type GraphEditAction,
  type GraphEditPreview, type MentionPassage,
} from "../lib/graph-edits";
import { sourceLocator } from "../lib/source";
import { SourceDialog } from "./document-tools";
import { RelationshipSource } from "./relationship-source";

const LABELS: Record<EditKind, string> = {
  rename: "Rename concept",
  hide: "Hide concept",
  split: "Split out another meaning",
  correct_relationship: "Correct relationship label",
  dismiss: "Dismiss relationship",
};

type Props = {
  apiBaseUrl: string;
  workspaceId: string;
  target: EditTarget;
  onClose: () => void;
  onApply: (action: GraphEditAction, preview: GraphEditPreview) => Promise<void>;
};

export function GraphEditDialog({ apiBaseUrl, workspaceId, target, onClose, onApply }: Props) {
  const options: EditKind[] = target.kind === "concept"
    ? target.canSplit ? ["rename", "hide", "split"] : ["rename", "hide"]
    : ["correct_relationship", "dismiss"];
  const [kind, setKind] = useState(options[0]);
  const [value, setValue] = useState(target.kind === "concept" ? target.label : target.predicate.replaceAll("_", " "));
  const [mentions, setMentions] = useState<MentionPassage[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [pageOffset, setPageOffset] = useState(0);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [pageRetry, setPageRetry] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  const [pageError, setPageError] = useState(false);
  const [preview, setPreview] = useState<{ action: GraphEditAction; result: GraphEditPreview } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const needsValue = kind === "rename" || kind === "split" || kind === "correct_relationship";

  useEffect(() => {
    if (kind !== "split") return;
    const controller = new AbortController();
    setIsLoading(true);
    setPageError(false);
    listMentionPassages(apiBaseUrl, workspaceId, target.id, pageOffset, controller.signal).then((page) => {
      if (controller.signal.aborted) return;
      setMentions((current) => pageOffset === 0 ? page.passages : [...current, ...page.passages]);
      setNextOffset(page.next_offset);
    }).catch(() => {
      if (!controller.signal.aborted) setPageError(true);
    }).finally(() => {
      if (!controller.signal.aborted) setIsLoading(false);
    });
    return () => controller.abort();
  }, [apiBaseUrl, kind, pageOffset, pageRetry, target.id, workspaceId]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (preview) {
        await onApply(preview.action, preview.result);
      } else {
        const action: GraphEditAction = { kind, target_id: target.id };
        if (needsValue) action.value = value.trim();
        if (kind === "split") action.passage_ids = selected;
        setPreview({ action, result: await previewGraphEdit(apiBaseUrl, workspaceId, action) });
      }
    } catch (error) {
      setError(error instanceof Error ? error.message : "The graph edit failed. Try again.");
      setPreview(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SourceDialog title={target.kind === "concept" ? "Edit concept" : "Edit relationship"} onClose={() => { if (!busy) onClose(); }}>
      <form className="graph-edit-form" onSubmit={submit}>
        <p>{target.label}</p>
        {!preview && <>
          <label className="graph-edit-field">
            Action
            <select value={kind} disabled={busy} onChange={(event) => {
              const next = event.target.value as EditKind;
              setKind(next);
              setValue(next === "rename" ? target.label : next === "correct_relationship" && target.kind === "relationship"
                ? target.predicate.replaceAll("_", " ") : "");
              setError("");
              setMentions([]);
              setSelected([]);
              setPageOffset(0);
              setNextOffset(null);
            }}>
              {options.map((item) => <option key={item} value={item}>{LABELS[item]}</option>)}
            </select>
          </label>
          {needsValue && <label className="graph-edit-field">
            {kind === "split" ? "New meaning label" : "New label"}
            <input required maxLength={kind === "correct_relationship" ? 32 : 160}
              disabled={busy} value={value} onChange={(event) => setValue(event.target.value)} />
          </label>}
          {kind === "split" && <fieldset disabled={busy} className="graph-edit-mentions">
            <legend>Passages to reassign</legend>
            <p>All matching mentions in each selected passage move to the new concept.</p>
            {mentions.map((passage) => (
              <div className="evidence-card" key={passage.passage_id}>
                <label className="graph-edit-mention">
                  <input type="checkbox" checked={selected.includes(passage.passage_id)}
                    disabled={selected.length >= 100 && !selected.includes(passage.passage_id)}
                    onChange={(event) => {
                      const checked = event.target.checked;
                      setSelected((current) => checked ? [...current, passage.passage_id] : current.filter((id) => id !== passage.passage_id));
                    }} />
                  <span>{passage.original_filename}
                    {sourceLocator(passage.location, passage.page_number) && ` · ${sourceLocator(passage.location, passage.page_number)}`}
                    {` · ${passage.count} ${passage.count === 1 ? "mention" : "mentions"}`}
                  </span>
                </label>
                <blockquote className="evidence-quote">{passage.quote}</blockquote>
                <RelationshipSource apiBaseUrl={apiBaseUrl} workspaceId={workspaceId} evidence={passage} />
              </div>
            ))}
            {isLoading && <p role="status">Loading source passages…</p>}
            {!isLoading && !pageError && !mentions.length && <p>No unassigned mentions found.</p>}
            {pageError && <button className="btn-quiet-action" type="button"
              onClick={() => setPageRetry((current) => current + 1)}>Retry loading passages</button>}
            {!pageError && !isLoading && nextOffset !== null && <button className="btn-quiet-action" type="button"
              onClick={() => setPageOffset(nextOffset)}>Load more passages</button>}
          </fieldset>}
        </>}
        {preview && <div className="evidence-card" role="status">
          <p>{preview.result.summary}</p>
          <p>{preview.result.document_count} affected {preview.result.document_count === 1 ? "document" : "documents"}
            {" · "}{preview.result.relationship_count} {preview.result.relationship_count === 1 ? "connection" : "connections"}
            {kind === "split" && " to review"}
            {preview.result.mention_count !== null && ` · ${preview.result.mention_count} mentions to move`}
          </p>
        </div>}
        {error && <p className="status status-error" role="alert">{error}</p>}
        <div className="graph-edit-actions">
          {preview && <button className="btn-quiet-action" disabled={busy}
            onClick={() => setPreview(null)} type="button">Back</button>}
          <button className="btn-quiet-action" disabled={busy || needsValue && !value.trim() || kind === "split" && !selected.length}
            type="submit">{busy ? (preview ? "Applying…" : "Loading preview…") : (preview ? "Apply edit" : "Preview edit")}</button>
        </div>
      </form>
    </SourceDialog>
  );
}

export function UndoGraphEditDialog({ label, onClose, onUndo }: {
  label: string;
  onClose: () => void;
  onUndo: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function undo() {
    setBusy(true);
    setError("");
    try {
      await onUndo();
    } catch (error) {
      setError(error instanceof Error ? error.message : "The edit could not be undone. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <SourceDialog title="Undo last graph edit" onClose={() => { if (!busy) onClose(); }}>
      <p>{label}</p>
      {error && <p className="status status-error" role="alert">{error}</p>}
      <div className="graph-edit-actions">
        <button className="btn-quiet-action" disabled={busy} onClick={onClose} type="button">Cancel</button>
        <button className="btn-quiet-action" disabled={busy} onClick={() => void undo()} type="button">
          {busy ? "Undoing…" : "Undo edit"}
        </button>
      </div>
    </SourceDialog>
  );
}
