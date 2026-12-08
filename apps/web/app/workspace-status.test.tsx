import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// @ts-expect-error vitest / jsdom act flag
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

import { WorkspaceStatus } from "./workspace-status";
import { readWorkspaceSnapshot, writeWorkspaceSnapshot, type WorkspaceData } from "../lib/workspace-cache";
import { WORKSPACE_STORAGE_KEY, type Workspace } from "../lib/workspace";

describe("WorkspaceStatus Editorial Shell & Navigator", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    window.sessionStorage.clear();
    container = document.createElement("div");
    document.body.appendChild(container);

    // Mock localStorage
    const storage: Record<string, string> = {
      "nodesh.workspace-id": "ws-editorial-123",
    };
    Object.defineProperty(window, "localStorage", {
      value: {
        getItem: vi.fn((key: string) => storage[key] ?? null),
        setItem: vi.fn((key: string, val: string) => {
          storage[key] = val;
        }),
        removeItem: vi.fn((key: string) => {
          delete storage[key];
        }),
        clear: vi.fn(),
      },
      writable: true,
      configurable: true,
    });
  });

  afterEach(() => {
    document.body.removeChild(container);
    vi.restoreAllMocks();
  });

  it("renders the editorial top bar and empty navigator when no documents exist", async () => {
    // Mock API responses for empty workspace
    vi.spyOn(window, "fetch").mockImplementation((url) => {
      const u = String(url);
      if (u.includes("/workspaces/ws-editorial-123/documents")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/concepts")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/relationships")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/graph")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ nodes: [], edges: [] }) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/stats")) {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              workspace_id: "ws-editorial-123",
              total_documents: 0,
              total_concepts: 0,
              total_relationships: 0,
              average_strength: 0,
              max_strength: 0,
              density: 0,
            }),
        } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/comparison")) {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              workspace_id: "ws-editorial-123",
              documents: [],
              shared_concepts: [],
              pairwise_overlap: [],
            }),
        } as Response);
      }
      // workspace fetch
      return Promise.resolve({
        ok: true,
        json: () =>
          Promise.resolve({
            id: "ws-editorial-123",
            name: "Research Workspace",
            created_at: new Date().toISOString(),
          }),
      } as Response);
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<WorkspaceStatus />);
    });

    // Top bar checks
    const wordmark = container.querySelector(".app-wordmark");
    expect(wordmark?.textContent).toBe("Nodesh");

    const topbarMeta = container.querySelectorAll(".topbar-meta");
    expect(topbarMeta.length).toBeGreaterThan(0);
    expect(container.textContent).toContain("0 documents");

    // Primary action
    const primaryBtn = container.querySelector(".btn-primary-action");
    expect(primaryBtn?.textContent).toBe("+ Add document");

    // Mode toggle
    expect(container.querySelector(".topbar-mode-toggle")).not.toBeNull();

    // Document Navigator: calm guided empty state
    expect(container.querySelector(".doc-empty-state")).not.toBeNull();
    expect(container.textContent).toContain("No documents added");
    expect(container.textContent).toContain("Drop PDF, DOCX, TXT, MD, or CSV files here");

    const documentsToggle = container.querySelector(".mobile-documents-toggle") as HTMLButtonElement;
    expect(documentsToggle.getAttribute("aria-expanded")).toBe("false");
    await act(async () => documentsToggle.click());
    expect(container.querySelector(".doc-navigator-open")).not.toBeNull();
    expect(documentsToggle.getAttribute("aria-expanded")).toBe("true");
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(container.querySelector(".doc-navigator-open")).toBeNull();
    expect(container.querySelector(".mobile-documents-backdrop")).toBeNull();
  });

  it("renders focused document list and comparison option when documents exist", async () => {
    const mockDocs = [
      {
        id: "d1",
        workspace_id: "ws-editorial-123",
        original_filename: "transformer_architectures.pdf",
        storage_path: "storage/d1.pdf",
        content_hash: "h1",
        mime_type: "application/pdf",
        size_bytes: 45200,
        concept_count: 8,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
      {
        id: "d2",
        workspace_id: "ws-editorial-123",
        original_filename: "attention_mechanisms.pdf",
        storage_path: "storage/d2.pdf",
        content_hash: "h2",
        mime_type: "application/pdf",
        size_bytes: 31200,
        concept_count: 6,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ];

    const mockGraph = {
      nodes: [
        { id: "c1", label: "Self-Attention", document_count: 2, total_occurrences: 8, tfidf_score: 3.5 },
      ],
      edges: [],
    };

    const mockComparison = {
      workspace_id: "ws-editorial-123",
      documents: [
        { document_id: "d1", filename: "transformer_architectures.pdf", total_concepts: 8, unique_concept_count: 5, unique_concepts: ["Encoder", "Decoder"] },
        { document_id: "d2", filename: "attention_mechanisms.pdf", total_concepts: 6, unique_concept_count: 3, unique_concepts: ["QKV Matrix"] },
      ],
      shared_concepts: [
        { id: "c1", name: "Self-Attention", document_count: 2, total_occurrences: 8, document_names: ["transformer_architectures.pdf", "attention_mechanisms.pdf"] },
      ],
      pairwise_overlap: [
        {
          doc_a_id: "d1",
          doc_a_name: "transformer_architectures.pdf",
          doc_b_id: "d2",
          doc_b_name: "attention_mechanisms.pdf",
          shared_concept_count: 1,
          shared_concepts: ["Self-Attention"],
          jaccard_similarity: 0.25,
        },
      ],
    };

    vi.spyOn(window, "fetch").mockImplementation((url) => {
      const u = String(url);
      if (u.includes("/comparison")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(mockComparison) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/documents")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(mockDocs) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/concepts")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/relationships")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/graph")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(mockGraph) } as Response);
      }
      if (u.includes("/workspaces/ws-editorial-123/stats")) {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              workspace_id: "ws-editorial-123",
              total_documents: 2,
              total_concepts: 1,
              total_relationships: 0,
              average_strength: 0,
              max_strength: 0,
              density: 0,
            }),
        } as Response);
      }
      return Promise.resolve({
        ok: true,
        json: () =>
          Promise.resolve({
            id: "ws-editorial-123",
            name: "Research Workspace",
            created_at: new Date().toISOString(),
          }),
      } as Response);
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<WorkspaceStatus />);
    });

    // Document Navigator list items
    const docItems = container.querySelectorAll(".doc-item");
    expect(docItems.length).toBe(2);
    expect(container.textContent).toContain("transformer_architectures.pdf");
    expect(container.textContent).toContain("attention_mechanisms.pdf");

    // Compact drop strip (no giant cards)
    expect(container.querySelector(".compact-drop-strip")).not.toBeNull();
    expect(container.textContent).toContain("+ Drop or click to add files");

    // Compare button is present when >= 2 documents
    const compareBtn = container.querySelector(".btn-nav-compare") as HTMLButtonElement;
    expect(compareBtn).not.toBeNull();

    // Clicking compare button opens the modal
    await act(async () => {
      compareBtn.click();
    });
    expect(container.querySelector(".comparison-modal")).not.toBeNull();
    expect(container.textContent).toContain("Document Pair Similarity (Jaccard Overlap)");
    expect(container.textContent).toContain("25% match");

    // Clicking close button dismisses modal
    const closeBtn = container.querySelector(".comparison-modal .inspector-close") as HTMLButtonElement;
    await act(async () => {
      closeBtn.click();
    });
    expect(container.querySelector(".comparison-modal")).toBeNull();

    // Document filter interaction
    const firstDoc = container.querySelector(".doc-item") as HTMLElement;
    await act(async () => {
      firstDoc.click();
    });
    expect(firstDoc.classList.contains("doc-item-filtered")).toBe(true);
  });

  it("renders the cached graph while reconnecting and forgets it on a 404", async () => {
    const stale: Workspace = {
      id: "ws-editorial-123", created_at: "", last_active_at: "", expires_at: null,
    };
    const cached: WorkspaceData = {
      documents: [], concepts: [], comparison: null,
      graph: { nodes: [{ id: "cached", label: "Cached concept", document_count: 1, total_occurrences: 1 }], edges: [] },
    };
    writeWorkspaceSnapshot(window.localStorage, stale, cached);
    window.localStorage.setItem(`nodesh.cache.graph.${stale.id}`, "{}");
    window.localStorage.setItem(`nodesh.cache.docs.${stale.id}`, "[]");
    let respond: (response: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => { respond = resolve; });
    vi.spyOn(window, "fetch").mockImplementation((url, options) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith(stale.id)) return pending;
      if (path.endsWith("/graph")) return Promise.resolve(Response.json({ nodes: [], edges: [] }));
      if (options?.method === "POST") return Promise.resolve(Response.json({ ...stale, id: "new-workspace" }));
      return Promise.resolve(Response.json([]));
    });
    const root = createRoot(container);
    await act(async () => root.render(<WorkspaceStatus />));
    expect(container.textContent).toContain("Cached concept");
    expect(container.textContent).toContain("Reconnecting");
    expect((container.querySelector(".btn-primary-action") as HTMLButtonElement).disabled).toBe(true);
    await act(async () => respond(new Response(null, { status: 404 })));
    expect(container.textContent).not.toContain("Cached concept");
    expect(container.textContent).toContain("Knowledge graph empty");
    expect(window.localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe("new-workspace");
    expect(readWorkspaceSnapshot(window.localStorage, stale.id)).toBeNull();
    expect(window.localStorage.getItem(`nodesh.cache.graph.${stale.id}`)).toBeNull();
    expect(window.localStorage.getItem(`nodesh.cache.docs.${stale.id}`)).toBeNull();
    await act(async () => root.unmount());
  });

  it("saves an empty snapshot after the last document is deleted and clears it on workspace deletion", async () => {
    const workspace: Workspace = {
      id: "ws-editorial-123", created_at: "", last_active_at: "", expires_at: null,
    };
    const doc = {
      id: "d1", workspace_id: workspace.id, original_filename: "notes.txt", media_type: "text/plain",
      size_bytes: 10, extraction_status: "completed", extracted_characters: 10, created_at: new Date().toISOString(),
    };
    let docs = [doc];
    let graph = { nodes: [{ id: "c1", label: "Previous concept", document_count: 1, total_occurrences: 1 }], edges: [] };
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(window, "fetch").mockImplementation((url, options) => {
      const path = new URL(String(url)).pathname;
      if (options?.method === "DELETE") {
        docs = [];
        graph = { nodes: [], edges: [] };
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (options?.method === "POST") return Promise.resolve(Response.json({ ...workspace, id: "replacement" }));
      if (path.endsWith("/graph")) return Promise.resolve(Response.json(graph));
      if (path.endsWith("/documents")) return Promise.resolve(Response.json(docs));
      if (path.endsWith(workspace.id)) return Promise.resolve(Response.json(workspace));
      return Promise.resolve(Response.json([]));
    });
    const root = createRoot(container);
    await act(async () => root.render(<WorkspaceStatus />));
    expect(container.textContent).toContain("Previous concept");
    await act(async () => (container.querySelector(".btn-doc-delete") as HTMLButtonElement).click());
    expect(readWorkspaceSnapshot(window.localStorage, workspace.id)?.data.graph.nodes).toEqual([]);

    window.localStorage.setItem(`nodesh.cache.graph.${workspace.id}`, "{}");
    window.localStorage.setItem(`nodesh.cache.docs.${workspace.id}`, "[]");
    await act(async () => (container.querySelector(".btn-quiet-danger") as HTMLButtonElement).click());
    expect(window.localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe("replacement");
    expect(readWorkspaceSnapshot(window.localStorage, workspace.id)).toBeNull();
    expect(window.localStorage.getItem(`nodesh.cache.graph.${workspace.id}`)).toBeNull();
    expect(window.localStorage.getItem(`nodesh.cache.docs.${workspace.id}`)).toBeNull();
    await act(async () => root.unmount());
  });

  it("keeps a new workspace in session storage and releases its current page lease", async () => {
    window.localStorage.removeItem(WORKSPACE_STORAGE_KEY);
    const workspace: Workspace = {
      id: "session-workspace", created_at: "", last_active_at: "",
      expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
    };
    let leaseId = "";
    const fetch = vi.spyOn(window, "fetch").mockImplementation((url, options) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith("/lease")) {
        leaseId = JSON.parse(String(options?.body)).lease_id;
        return Promise.resolve(Response.json(workspace));
      }
      if (options?.method === "POST") {
        return Promise.resolve(path.endsWith("/release") ? new Response(null, { status: 204 }) : Response.json(workspace));
      }
      if (path.endsWith("/graph")) return Promise.resolve(Response.json({ nodes: [], edges: [] }));
      return Promise.resolve(Response.json([]));
    });
    const root = createRoot(container);
    await act(async () => root.render(<WorkspaceStatus />));
    expect(window.sessionStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe(workspace.id);
    expect(window.localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBeNull();
    expect(readWorkspaceSnapshot(window.sessionStorage, workspace.id)?.workspace.expires_at).toBe(workspace.expires_at);
    await act(async () => window.dispatchEvent(new Event("pagehide")));
    expect(fetch).toHaveBeenCalledWith(
      `http://localhost:8000/api/v1/workspaces/${workspace.id}/lease/release?lease_id=${leaseId}`,
      { method: "POST", keepalive: true },
    );
    await act(async () => root.unmount());
  });

  it("refreshes the saved graph after upload, re-analysis, and merge", async () => {
    const workspace: Workspace = {
      id: "ws-editorial-123", created_at: "", last_active_at: "", expires_at: null,
    };
    const doc = {
      id: "upload", workspace_id: workspace.id, original_filename: "test.txt", media_type: "text/plain",
      size_bytes: 5, extraction_status: "completed", extracted_characters: 5, created_at: new Date().toISOString(),
    };
    const graphWith = (labels: string[]) => ({
      nodes: labels.map((label, index) => ({
        id: `node-${index}`, label, document_count: 1, total_occurrences: 1,
      })),
      edges: [],
    });
    let graph = graphWith([]);
    let uploaded = false;
    let run = 0;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(window, "fetch").mockImplementation((url, options) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith("/analyze")) {
        graph = graphWith([++run === 1 ? "Upload result" : "Analysis result", "Alias"]);
        return Promise.resolve(Response.json({ concepts: [], graph }));
      }
      if (path.endsWith("/concepts/merge")) {
        graph = graphWith(["Merged result"]);
        return Promise.resolve(Response.json({ graph }));
      }
      if (path.endsWith("/documents")) {
        if (options?.method === "POST") {
          uploaded = true;
          return Promise.resolve(Response.json(doc));
        }
        return Promise.resolve(Response.json(uploaded ? [doc] : []));
      }
      if (path.endsWith("/graph")) return Promise.resolve(Response.json(graph));
      if (path.endsWith(workspace.id)) return Promise.resolve(Response.json(workspace));
      return Promise.resolve(Response.json([]));
    });
    const root = createRoot(container);
    const savedLabels = () => readWorkspaceSnapshot(window.localStorage, workspace.id)?.data.graph.nodes.map((node) => node.label);
    await act(async () => root.render(<WorkspaceStatus />));
    const input = container.querySelector("#document-upload") as HTMLInputElement;
    Object.defineProperty(input, "files", { value: [new File(["hello"], doc.original_filename)] });
    await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
    expect(savedLabels()).toEqual(["Upload result", "Alias"]);
    await act(async () => (container.querySelector(".navigator-footer .btn-quiet-action") as HTMLButtonElement).click());
    expect(savedLabels()).toEqual(["Analysis result", "Alias"]);

    const node = container.querySelector(".graph-node") as SVGGElement;
    await act(async () => node.dispatchEvent(new MouseEvent("pointerup", { bubbles: true })));
    const toggle = Array.from(container.querySelectorAll<HTMLButtonElement>(".btn-text-toggle"))
      .find((button) => button.textContent?.includes("Merge with"));
    await act(async () => toggle?.click());
    const select = container.querySelector(".path-select-input") as HTMLSelectElement;
    await act(async () => {
      select.selectedIndex = 1;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => (container.querySelector(".btn-find-path") as HTMLButtonElement).click());
    expect(savedLabels()).toEqual(["Merged result"]);
    await act(async () => root.unmount());
  });
});
