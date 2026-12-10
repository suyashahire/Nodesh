import { WorkspaceRequestError } from "./workspace";
import type { OCRCoverage, OutlineEntry, SectionEvidence, SourceLocation } from "./source";

export type StoredDocument = {
  id: string;
  workspace_id: string;
  original_filename: string;
  media_type: string;
  size_bytes: number;
  has_original?: boolean;
  extraction_status: string;
  extracted_characters: number;
  created_at: string;
  page_count?: number | null;
  pages_processed?: number | null;
  pages_with_text?: number | null;
  extraction_truncated?: boolean | null;
  ocr_coverage?: OCRCoverage | null;
};

export type DocumentPassage = {
  id: string;
  document_id: string;
  page_number: number | null;
  text: string;
  location?: SourceLocation | null;
};

type FetchFunction = typeof fetch;
export type CsvHeaderMode = "auto" | "header" | "none";

function documentsUrl(apiBaseUrl: string, workspaceId: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/documents`;
}

export async function getDocumentPassage(
  apiBaseUrl: string, workspaceId: string, documentId: string, passageId: string, signal: AbortSignal,
): Promise<DocumentPassage> {
  const url = `${documentsUrl(apiBaseUrl, workspaceId)}/${documentId}/passages/${passageId}`;
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) {
    throw new WorkspaceRequestError("Source passage request failed", response.status);
  }
  return response.json() as Promise<DocumentPassage>;
}

export function documentSourceUrl(apiBaseUrl: string, workspaceId: string, documentId: string): string {
  return `${documentsUrl(apiBaseUrl, workspaceId)}/${documentId}/source`;
}

export function pdfPageUrl(apiBaseUrl: string, workspaceId: string, documentId: string, page: number): string {
  return `${documentSourceUrl(apiBaseUrl, workspaceId, documentId)}#page=${page}`;
}

export async function getDocumentOutline(apiBaseUrl: string, workspaceId: string, documentId: string, signal: AbortSignal): Promise<OutlineEntry[]> {
  const response = await window.fetch(`${documentsUrl(apiBaseUrl, workspaceId)}/${documentId}/outline`, { signal, cache: "no-store" });
  if (!response.ok) throw new WorkspaceRequestError("Document outline request failed", response.status);
  return response.json() as Promise<OutlineEntry[]>;
}

export async function getSectionEvidence(
  apiBaseUrl: string, workspaceId: string, documentId: string, sectionId: string, signal: AbortSignal,
): Promise<SectionEvidence> {
  const url = `${documentsUrl(apiBaseUrl, workspaceId)}/${documentId}/outline/${encodeURIComponent(sectionId)}`;
  const response = await window.fetch(url, { signal, cache: "no-store" });
  if (!response.ok) throw new WorkspaceRequestError("Section evidence request failed", response.status);
  return response.json() as Promise<SectionEvidence>;
}

async function readDocuments(response: Response): Promise<StoredDocument[]> {
  if (!response.ok) {
    throw new WorkspaceRequestError("Document request failed", response.status);
  }
  return response.json() as Promise<StoredDocument[]>;
}

export async function listDocuments({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  workspaceId: string;
}): Promise<StoredDocument[]> {
  return readDocuments(await fetchImplementation(documentsUrl(apiBaseUrl, workspaceId)));
}

export async function uploadDocument({
  apiBaseUrl,
  fetchImplementation,
  file,
  workspaceId,
  autoAnalyze = false,
  requestId,
  csvHeaderMode,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  file: File;
  workspaceId: string;
  autoAnalyze?: boolean;
  requestId?: string;
  csvHeaderMode?: CsvHeaderMode;
}): Promise<StoredDocument> {
  const form = new FormData();
  form.append("file", file);
  if (autoAnalyze) form.append("auto_analyze", "true");
  if (requestId) form.append("request_id", requestId);
  if (csvHeaderMode) form.append("csv_header_mode", csvHeaderMode);
  const send = () => fetchImplementation(documentsUrl(apiBaseUrl, workspaceId), {
    method: "POST",
    body: form,
  });
  const response = await send().catch((error) => {
    if (requestId && error instanceof TypeError) return send();
    throw error;
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new WorkspaceRequestError(typeof body?.detail === "string" ? body.detail
      : `Document request failed with status ${response.status}`, response.status);
  }
  return response.json() as Promise<StoredDocument>;
}

export async function deleteDocument({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
  documentId,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  workspaceId: string;
  documentId: string;
}): Promise<void> {
  const response = await fetchImplementation(
    `${documentsUrl(apiBaseUrl, workspaceId)}/${documentId}`,
    { method: "DELETE" },
  );
  if (!response.ok) {
    throw new Error(`Document deletion failed with status ${response.status}`);
  }
}

export type SharedConceptOverview = {
  id: string;
  name: string;
  document_count: number;
  total_occurrences: number;
  document_ids: string[];
  document_names: string[];
};

export type DocumentConceptOverview = {
  document_id: string;
  filename: string;
  total_concepts: number;
  unique_concept_count: number;
  unique_concepts: string[];
};

export type DocumentPairOverlap = {
  doc_a_id: string;
  doc_a_name: string;
  doc_b_id: string;
  doc_b_name: string;
  shared_concept_count: number;
  jaccard_similarity: number;
  shared_concepts: string[];
};

export type WorkspaceDocumentComparison = {
  workspace_id: string;
  total_documents: number;
  documents: DocumentConceptOverview[];
  shared_concepts: SharedConceptOverview[];
  pairwise_overlap: DocumentPairOverlap[];
};

export async function getDocumentComparison({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  workspaceId: string;
}): Promise<WorkspaceDocumentComparison> {
  const response = await fetchImplementation(
    `${documentsUrl(apiBaseUrl, workspaceId)}/comparison`,
  );
  if (!response.ok) {
    throw new Error(`Document comparison failed with status ${response.status}`);
  }
  return response.json() as Promise<WorkspaceDocumentComparison>;
}

