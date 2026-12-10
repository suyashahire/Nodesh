import type { ConceptExcerpt } from "./concepts";
import { WorkspaceRequestError } from "./workspace";

export type ComparisonPair = {
  kind: "agreement" | "difference" | "qualification" | "related";
  reason: string;
  left: ConceptExcerpt;
  right: ConceptExcerpt;
};

export type ComparisonEvidence = {
  pairs: ComparisonPair[];
  documents: { document_id: string; filename: string; passages: ConceptExcerpt[] }[];
};

export type ComparisonRequest = {
  documentIds: string[];
  question: string;
  conceptId: string;
  predicate: string;
  relationshipId?: string;
};

export async function compareEvidence(
  apiBaseUrl: string, workspaceId: string, request: ComparisonRequest, signal: AbortSignal,
): Promise<ComparisonEvidence> {
  const parameters = new URLSearchParams();
  for (const id of request.documentIds) parameters.append("document_id", id);
  if (request.question) parameters.set("q", request.question);
  if (request.conceptId) parameters.set("concept_id", request.conceptId);
  if (request.predicate) parameters.set("predicate", request.predicate);
  if (request.relationshipId) parameters.set("relationship_id", request.relationshipId);
  const url = `${apiBaseUrl.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/comparison/evidence?${parameters}`;
  const response = await window.fetch(url, { signal, cache: "no-store" });
  if (!response.ok) throw new WorkspaceRequestError("Evidence comparison failed", response.status);
  const evidence: ComparisonEvidence = await response.json();
  if (!Array.isArray(evidence?.pairs) || !Array.isArray(evidence?.documents)) {
    throw new Error("Invalid evidence comparison response");
  }
  return evidence;
}
