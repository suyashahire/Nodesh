import { deriveClusterTopics, detectClusters, type KnowledgeGraph } from "./graph";
import { formatPredicate } from "./relationships";
import type { Workspace } from "./workspace";

export type CitationSelection = { relationship_id: string; document_id: string };

export type SnapshotCitation = { relationship_id: string; filename: string; quote: string; locator: string };
export type SnapshotPayload = { graph: KnowledgeGraph; citations: SnapshotCitation[] };
export type SharedSnapshot = SnapshotPayload & { expires_at?: string };
export type SnapshotPreview = SnapshotPayload & { digest: string };
export type SnapshotLink = { id: string; created_at: string; expires_at: string };
export type ArchivePreview = {
  input_revision: number; graph_revision: number;
  documents: number; passages: number; concepts: number; relationships: number; citations: number; edits: number;
};

const ARCHIVE_TYPE = "application/vnd.nodesh.workspace+json";
const ARCHIVE_BYTES = 64 * 1024 * 1024;

export class PortabilityRequestError extends Error {
  constructor(message: string, readonly status: number, readonly retryAfter: string | null) {
    super(message);
  }
}

async function request(api: string, path: string, init?: RequestInit) {
  const response = await fetch(`${api.replace(/\/$/, "")}/api/v1${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new PortabilityRequestError(
      typeof body?.detail === "string" ? body.detail : "The request could not be completed.",
      response.status, response.headers.get("Retry-After"),
    );
  }
  return response;
}

function post(body: object): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export async function inspectArchive(api: string, id: string, signal: AbortSignal): Promise<ArchivePreview> {
  return (await request(api, `/workspaces/${id}/archive/preview`, { signal })).json();
}

export async function exportArchive(api: string, id: string, preview: ArchivePreview): Promise<Blob> {
  const { input_revision, graph_revision } = preview;
  return (await request(api, `/workspaces/${id}/archive`, post({ input_revision, graph_revision }))).blob();
}

export async function importArchive(api: string, archive: File): Promise<Workspace> {
  if (archive.size > ARCHIVE_BYTES) throw new Error("Choose a Nodesh archive up to 64 MiB.");
  return (await request(api, "/workspace-import", {
    method: "POST", headers: { "Content-Type": ARCHIVE_TYPE }, body: archive,
  })).json();
}

export async function previewSnapshot(api: string, id: string, citations: CitationSelection[]): Promise<SnapshotPreview> {
  return (await request(api, `/workspaces/${id}/shares/preview`, post({ citations }))).json();
}

export async function publishSnapshot(api: string, id: string, citations: CitationSelection[], digest: string): Promise<SnapshotLink> {
  return (await request(api, `/workspaces/${id}/shares`, post({ citations, digest }))).json();
}

export async function readSharedGraph(api: string, id: string, signal: AbortSignal): Promise<SharedSnapshot> {
  return (await request(api, "/shared/read", { ...post({ id }), signal })).json();
}

export async function listSharedGraphs(api: string, id: string, signal: AbortSignal): Promise<SnapshotLink[]> {
  return (await request(api, `/workspaces/${id}/shares`, { signal })).json();
}

export async function revokeSharedGraph(api: string, id: string, snapshotId: string) {
  await request(api, `/workspaces/${id}/shares/${snapshotId}`, { method: "DELETE" });
}

export function downloadFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function markdownText(text: string): string {
  return text.replace(/[\r\n]+/g, " ").replace(/[\\`*_{}[\]()#+.!<>|~&]/g, "\\$&");
}

export function readingBrief({ graph, citations }: SnapshotPayload): string {
  const topics = deriveClusterTopics(graph.nodes, graph.edges, detectClusters(graph.nodes, graph.edges));
  const labels = new Map(graph.nodes.map((node) => [node.id, node.label]));
  const output = ["# Nodesh reading brief", "", "## Main topics", ""];
  for (const topic of topics) {
    output.push(`- **${markdownText(topic.name)}** — ${topic.topConceptNames.map(markdownText).join(", ")}`);
  }
  if (citations.length) output.push("", "## Cited connections");
  const edges = new Map(graph.edges.map((edge) => [edge.id, edge]));
  for (const id of new Set(citations.map((citation) => citation.relationship_id))) {
    const edge = edges.get(id);
    if (!edge) continue;
    const title = `${labels.get(edge.source)} ${formatPredicate(edge.relationship_type)} ${labels.get(edge.target)}`;
    output.push("", `### ${markdownText(title)}`, "");
    for (const citation of citations.filter((item) => item.relationship_id === id)) {
      const source = [citation.filename, citation.locator].filter(Boolean).map(markdownText).join(", ");
      output.push(`> ${markdownText(citation.quote)}`, ">", `> — ${source}`, "");
    }
  }
  return output.join("\n") + "\n";
}
