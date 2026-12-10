import { WorkspaceRequestError } from "./workspace";
import type { SourceLocation } from "./source";

export const PASSAGE_SEARCH_PAGE_SIZE = 10;

export type PassageHit = {
  document_id: string;
  original_filename: string;
  chunk_id: string;
  passage_id: string | null;
  page_number: number | null;
  quote: string;
  quote_start: number;
  match_offsets: [number, number][];
  concept_ids: string[];
  location?: SourceLocation | null;
};

export type PassageSearchPage = {
  results: PassageHit[];
  total: number;
  next_offset: number | null;
};

export async function searchPassages(
  apiBaseUrl: string, workspaceId: string, query: string, documentId: string, offset: number, signal: AbortSignal,
): Promise<PassageSearchPage> {
  const parameters = new URLSearchParams({ q: query, offset: String(offset), limit: String(PASSAGE_SEARCH_PAGE_SIZE) });
  if (documentId) parameters.set("document_id", documentId);
  const url = `${apiBaseUrl.replace(/\/$/, "")}/api/v1/workspaces/${workspaceId}/search?${parameters}`;
  const response = await window.fetch(url, { signal, cache: "no-store" });
  if (!response.ok) throw new WorkspaceRequestError("Passage search failed", response.status);
  return response.json() as Promise<PassageSearchPage>;
}
