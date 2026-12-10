import type { WorkspaceConcept } from "./concepts";
import type { ConceptRelationship } from "./relationships";
import type { KnowledgeGraph } from "./graph";
import { WorkspaceRequestError } from "./workspace";

export type UploadChanges = {
  document_id: string;
  new_concept_ids: string[];
  new_relationship_ids: string[];
  concept_ids_with_new_evidence: string[];
  relationship_ids_with_new_evidence: string[];
};

export type AnalysisResult = {
  documents_analyzed: number;
  concepts: WorkspaceConcept[];
  relationships: ConceptRelationship[];
  graph: KnowledgeGraph;
  upload_changes?: UploadChanges | null;
};

export type AnalysisRun = {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "superseded";
  stage: "preparing" | "ranking" | "publishing" | null;
  attempts: number;
  published_revision: number | null;
  uploaded_document_id: string | null;
  upload_changes: UploadChanges | null;
  error: string | null;
};

function runsUrl(apiBaseUrl: string, workspaceId: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/analyze/runs`;
}

async function readRun(response: Response): Promise<AnalysisRun | null> {
  if (!response.ok) throw new WorkspaceRequestError("Analysis run request failed", response.status);
  const value = await response.json() as AnalysisRun | null;
  if (value === null) return null;
  if (typeof value?.id !== "string" || typeof value?.status !== "string") {
    throw new Error("Invalid analysis run response");
  }
  return value;
}

export function getLatestAnalysisRun(apiBaseUrl: string, workspaceId: string, signal: AbortSignal): Promise<AnalysisRun | null> {
  return window.fetch(`${runsUrl(apiBaseUrl, workspaceId)}/latest`, { signal, cache: "no-store" }).then(readRun);
}

export async function submitAnalysisRun(apiBaseUrl: string, workspaceId: string, uploadedDocumentId?: string): Promise<AnalysisRun> {
  const query = uploadedDocumentId ? `?${new URLSearchParams({ uploaded_document_id: uploadedDocumentId })}` : "";
  const run = await readRun(await window.fetch(`${runsUrl(apiBaseUrl, workspaceId)}${query}`, { method: "POST", cache: "no-store" }));
  if (!run) throw new Error("Analysis run was not accepted");
  return run;
}

export async function cancelAnalysisRun(apiBaseUrl: string, workspaceId: string, runId: string): Promise<AnalysisRun> {
  const run = await readRun(await window.fetch(`${runsUrl(apiBaseUrl, workspaceId)}/${runId}/cancel`, { method: "POST", cache: "no-store" }));
  if (!run) throw new Error("Analysis run was not found");
  return run;
}

export async function analyzeWorkspace({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
  uploadedDocumentId,
}: {
  apiBaseUrl: string;
  fetchImplementation: typeof fetch;
  workspaceId: string;
  uploadedDocumentId?: string;
}): Promise<AnalysisResult> {
  const query = uploadedDocumentId ? `?${new URLSearchParams({ uploaded_document_id: uploadedDocumentId })}` : "";
  const response = await fetchImplementation(
    `${apiBaseUrl.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/analyze${query}`,
    { method: "POST" },
  );
  if (!response.ok) {
    throw new WorkspaceRequestError("Analyze request failed", response.status);
  }
  return response.json() as Promise<AnalysisResult>;
}
