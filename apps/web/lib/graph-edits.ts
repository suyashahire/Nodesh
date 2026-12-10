import type { SourceLocation } from "./source";

export type EditKind = "rename" | "hide" | "split" | "correct_relationship" | "dismiss";

export type EditTarget =
  | { kind: "concept"; id: string; label: string; canSplit: boolean }
  | { kind: "relationship"; id: string; label: string; predicate: string };

export type GraphEditAction = {
  kind: EditKind;
  target_id: string;
  value?: string;
  passage_ids?: string[];
};

type EditRevision = { input_revision: number; graph_revision: number };

export type GraphEditState = EditRevision & { latest: { id: string; kind: EditKind; label: string } | null };
export type GraphEditPreview = EditRevision & {
  summary: string;
  document_count: number;
  relationship_count: number;
  mention_count: number | null;
};

export type MentionPassage = {
  passage_id: string;
  document_id: string;
  original_filename: string;
  quote: string;
  count: number;
  page_number: number | null;
  passage_start: number;
  passage_end: number;
  location: SourceLocation | null;
};

async function graphEditRequest<T>(apiBase: string, workspaceId: string, path: string, init?: RequestInit): Promise<T> {
  const url = `${apiBase.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/graph/edits${path}`;
  const response = await fetch(url, { cache: "no-store", ...init });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "The graph edit could not be completed. Try again.");
  }
  return response.json();
}

function post(body: object): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export function getGraphEditState(apiBase: string, workspaceId: string, signal: AbortSignal) {
  return graphEditRequest<GraphEditState>(apiBase, workspaceId, "", { signal });
}

export function listMentionPassages(apiBase: string, workspaceId: string, conceptId: string, offset: number, signal: AbortSignal) {
  const query = new URLSearchParams({ concept_id: conceptId, offset: String(offset) });
  return graphEditRequest<{ passages: MentionPassage[]; next_offset: number | null }>(apiBase, workspaceId, `/mentions?${query}`, { signal });
}

export function previewGraphEdit(apiBase: string, workspaceId: string, action: GraphEditAction) {
  return graphEditRequest<GraphEditPreview>(apiBase, workspaceId, "/preview", post(action));
}

export function applyGraphEdit(apiBase: string, workspaceId: string, action: GraphEditAction, revision: GraphEditPreview) {
  const { input_revision, graph_revision } = revision;
  return graphEditRequest<GraphEditState>(apiBase, workspaceId, "", post({ input_revision, graph_revision, action }));
}

export function undoGraphEdit(apiBase: string, workspaceId: string, state: GraphEditState) {
  const { input_revision, graph_revision, latest } = state;
  return graphEditRequest<GraphEditState>(apiBase, workspaceId, "/undo", post({ input_revision, graph_revision, edit_id: latest?.id }));
}
