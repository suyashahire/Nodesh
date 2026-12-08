import type { WorkspaceConcept } from "./concepts";
import type { StoredDocument, WorkspaceDocumentComparison } from "./documents";
import type { KnowledgeGraph } from "./graph";
import { WORKSPACE_STORAGE_KEY, type Workspace, type WorkspaceStorage } from "./workspace";

export type WorkspaceData = {
  documents: StoredDocument[];
  concepts: WorkspaceConcept[];
  graph: KnowledgeGraph;
  comparison: WorkspaceDocumentComparison | null;
};

type WorkspaceSnapshot = { workspace: Workspace; data: WorkspaceData };

const snapshotKey = (id: string) => `nodesh.cache.workspace.v1.${id}`;
const oldGraphKey = (id: string) => `nodesh.cache.graph.${id}`;
const oldDocsKey = (id: string) => `nodesh.cache.docs.${id}`;

type BrowserStorage = "localStorage" | "sessionStorage";

export function safeStorage(name: BrowserStorage): WorkspaceStorage {
  return {
    getItem(key) {
      try { return window[name].getItem(key); } catch { return null; }
    },
    setItem(key, value) {
      try { window[name].setItem(key, value); } catch { /* Storage is optional. */ }
    },
    removeItem(key) {
      try { window[name].removeItem(key); } catch { /* Storage is optional. */ }
    },
  };
}

export function workspaceHasExpired(workspace: Workspace): boolean {
  return Boolean(workspace.expires_at && Date.parse(workspace.expires_at) <= Date.now());
}

function isGraph(value: KnowledgeGraph | undefined): value is KnowledgeGraph {
  return Boolean(value && Array.isArray(value.nodes) && Array.isArray(value.edges) &&
    value.nodes.every((node) => node && typeof node.id === "string" && typeof node.label === "string" &&
      Number.isFinite(node.total_occurrences) && Number.isFinite(node.document_count)) &&
    value.edges.every((edge) => edge && typeof edge.id === "string" &&
      typeof edge.source === "string" && typeof edge.target === "string" && Number.isFinite(edge.strength)));
}

function isDocumentList(value: StoredDocument[] | undefined): value is StoredDocument[] {
  return Array.isArray(value) && value.every((doc) => doc &&
    typeof doc.id === "string" && typeof doc.original_filename === "string" &&
    typeof doc.created_at === "string" && Number.isFinite(doc.size_bytes));
}

export function readWorkspaceSnapshot(storage: WorkspaceStorage, id: string): WorkspaceSnapshot | null {
  try {
    const snapshot: WorkspaceSnapshot | null = JSON.parse(storage.getItem(snapshotKey(id)) ?? "null");
    if (snapshot) {
      if (snapshot.workspace?.id === id && !workspaceHasExpired(snapshot.workspace) &&
          isDocumentList(snapshot.data?.documents) && Array.isArray(snapshot.data?.concepts) &&
          snapshot.data.concepts.every((concept) => concept && typeof concept.id === "string") &&
          isGraph(snapshot.data?.graph)) return snapshot;
      return null;
    }
    const graph: KnowledgeGraph = JSON.parse(storage.getItem(oldGraphKey(id)) ?? "null");
    const documents: StoredDocument[] = JSON.parse(storage.getItem(oldDocsKey(id)) ?? "null");
    if (isGraph(graph) && isDocumentList(documents)) {
      return {
        workspace: { id, created_at: "", last_active_at: "" },
        data: { documents, concepts: [], graph, comparison: null },
      };
    }
  } catch {
    // Rebuild from server data when an older or damaged entry cannot be read.
  }
  return null;
}

export function writeWorkspaceSnapshot(storage: WorkspaceStorage, workspace: Workspace, data: WorkspaceData) {
  storage.setItem(snapshotKey(workspace.id), JSON.stringify({ workspace, data }));
  storage.removeItem(oldGraphKey(workspace.id));
  storage.removeItem(oldDocsKey(workspace.id));
}

export function clearWorkspaceSnapshot(storage: WorkspaceStorage, id: string) {
  storage.removeItem(snapshotKey(id));
  storage.removeItem(oldGraphKey(id));
  storage.removeItem(oldDocsKey(id));
}

export function forgetWorkspace(storage: WorkspaceStorage, id: string) {
  clearWorkspaceSnapshot(storage, id);
  if (storage.getItem(WORKSPACE_STORAGE_KEY) === id) storage.removeItem(WORKSPACE_STORAGE_KEY);
}

export function workspaceStorage(workspace: Workspace): WorkspaceStorage {
  return safeStorage(workspace.expires_at ? "sessionStorage" : "localStorage");
}
