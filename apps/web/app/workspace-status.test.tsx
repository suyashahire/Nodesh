import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// @ts-expect-error vitest / jsdom act flag
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

import { WorkspaceStatus } from "./workspace-status";
import type { AnalysisRun } from "../lib/analyze";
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

  it("previews, applies and undoes graph changes through the inspector", async () => {
    const workspace = { id: "ws-editorial-123", name: "Research Workspace", created_at: new Date().toISOString() };
    const revision = { input_revision: 2, graph_revision: 1 };
    const preview = {
      ...revision, summary: "Hide Falcon and its connections", document_count: 1, relationship_count: 0, mention_count: null,
    };
    const latest = { id: "edit-1", label: preview.summary, kind: "hide" };
    const action = { kind: "hide", target_id: "falcon" };
    let hidden = false;
    let history: { input_revision: number; graph_revision: number; latest: typeof latest | null } = { ...revision, latest: null };
    const requests: { operation: string; body: unknown }[] = [];
    vi.spyOn(window, "fetch").mockImplementation(async (url, init) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith("/graph/edits/preview")) {
        requests.push({ operation: "preview", body: JSON.parse(String(init?.body)) });
        return Response.json(preview);
      }
      if (path.endsWith("/graph/edits/undo")) {
        requests.push({ operation: "undo", body: JSON.parse(String(init?.body)) });
        hidden = false;
        history = { input_revision: 4, graph_revision: 3, latest: null };
        return Response.json(history);
      }
      if (path.endsWith("/graph/edits")) {
        if (init?.method === "POST") {
          requests.push({ operation: "apply", body: JSON.parse(String(init.body)) });
          hidden = true;
          history = { input_revision: 3, graph_revision: 2, latest };
        }
        return Response.json(history);
      }
      if (path.endsWith("/graph")) return Response.json({
        nodes: hidden ? [] : [{ id: "falcon", label: "Falcon", document_count: 1, total_occurrences: 2 }], edges: [],
      });
      if (path.endsWith("/documents") || path.endsWith("/concepts") || path.endsWith("/merge-suggestions")) {
        return Response.json([]);
      }
      if (path.endsWith("/analyze/runs/latest") || path.endsWith("/comparison") || path.endsWith("/dossier")) {
        return Response.json(null);
      }
      return Response.json(workspace);
    });
    const click = (label: string) => {
      const button = [...container.querySelectorAll<HTMLButtonElement>("button")].find((item) => item.textContent?.trim() === label);
      expect(button, label).toBeDefined();
      return act(async () => button?.click());
    };
    const root = createRoot(container);
    try {
      await act(async () => root.render(<WorkspaceStatus />));
      const node = container.querySelector(".graph-node") as SVGGElement;
      await act(async () => node.dispatchEvent(new MouseEvent("pointerup", { bubbles: true })));
      await click("Edit concept");
      const select = container.querySelector<HTMLSelectElement>(".graph-edit-field select")!;
      await act(async () => {
        select.value = "hide";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      await click("Preview edit");
      expect(requests).toEqual([{ operation: "preview", body: action }]);
      expect(container.querySelector("dialog")?.textContent).toContain(preview.summary);
      expect(container.querySelectorAll(".graph-node")).toHaveLength(1);
      await click("Apply edit");
      expect(requests.at(-1)).toEqual({ operation: "apply", body: { ...revision, action } });
      expect(container.querySelectorAll(".graph-node")).toHaveLength(0);
      await click("Undo graph edit");
      expect(container.querySelector("dialog")?.textContent).toContain(latest.label);
      await click("Undo edit");
      expect(requests.at(-1)).toEqual({
        operation: "undo", body: { input_revision: 3, graph_revision: 2, edit_id: latest.id },
      });
      expect(container.querySelectorAll(".graph-node")).toHaveLength(1);
    } finally {
      await act(async () => root.unmount());
    }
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

    const fetch = vi.spyOn(window, "fetch").mockImplementation((url) => {
      const u = String(url);
      if (u.includes("/comparison/evidence")) {
        const question = new URL(u).searchParams.get("q");
        const [left, right] = mockDocs.map((doc, index) => ({
          document_id: doc.id, original_filename: doc.original_filename,
          passage_id: `passage-${index}`, page_number: index + 2,
          passage_start: 0, passage_end: 30, quote: index === 0 ? "Latency was 12 ms." : "Latency was 18 ms.",
        }));
        return Promise.resolve(Response.json({
          pairs: question ? [{ kind: "difference", reason: "Reported values differ.", left, right }] : [],
          documents: mockDocs.map((doc) => ({ document_id: doc.id, filename: doc.original_filename, passages: [] })),
        }));
      }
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

    const dialog = container.querySelector<HTMLDialogElement>(".comparison-modal")!;
    const form = dialog.querySelector("form")!;
    const question = form.querySelector("input")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(question, "Where does latency differ?");
      question.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining("document_id=d1&document_id=d2&q=Where+does+latency+differ%3F"),
      expect.objectContaining({ cache: "no-store" }));
    expect(dialog.querySelector(".comparison-finding h4")?.textContent).toBe("Difference");
    expect(dialog.querySelector(".comparison-finding")?.textContent).toContain("Latency was 12 ms.");
    expect(dialog.querySelector(".comparison-finding")?.textContent).toContain("Latency was 18 ms.");
    expect(Array.from(dialog.querySelectorAll<HTMLAnchorElement>(".comparison-finding a")).map((anchor) => anchor.hash))
      .toEqual(["#page=2", "#page=3"]);

    // Clicking close button dismisses modal
    const closeBtn = container.querySelector(".comparison-modal .inspector-close") as HTMLButtonElement;
    await act(async () => {
      closeBtn.click();
    });
    expect(container.querySelector(".comparison-modal")).toBeNull();

    // Document filter interaction
    const firstDoc = container.querySelector(".doc-item") as HTMLElement;
    const filter = firstDoc.querySelector<HTMLButtonElement>("button.doc-item-filter")!;
    expect(filter.getAttribute("aria-pressed")).toBe("false");
    await act(async () => {
      filter.click();
    });
    expect(filter.getAttribute("aria-pressed")).toBe("true");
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

  it("opens a sample with one click and keeps the current workspace when opening fails", async () => {
    const initial: Workspace = { id: "ws-editorial-123", created_at: "", last_active_at: "" };
    const sample: Workspace = {
      ...initial, id: "sample", expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
    };
    const sampleDocument = {
      id: "doc", workspace_id: sample.id, original_filename: "Garden Notes.pdf", media_type: "application/pdf",
      size_bytes: 1000, extraction_status: "completed", extracted_characters: 80, created_at: new Date().toISOString(),
    };
    const sampleGraph = {
      nodes: [{ id: "soil", label: "soil moisture", document_count: 1, total_occurrences: 2 }], edges: [],
    };
    let failSample = true;
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url) => {
      const path = new URL(String(url)).pathname;
      if (path === "/api/v1/workspaces/sample") {
        return failSample ? new Response(null, { status: 503 }) : Response.json(sample);
      }
      if (path.endsWith("/sample/lease")) return Response.json(sample);
      if (path.endsWith(initial.id)) return Response.json(initial);
      if (path.endsWith("/sample/documents")) return Response.json([sampleDocument]);
      if (path.endsWith("/sample/graph")) return Response.json(sampleGraph);
      if (path.endsWith("/analyze/runs/latest")) return Response.json(null);
      if (path.endsWith("/graph")) return Response.json({ nodes: [], edges: [] });
      return Response.json([]);
    });
    const root = createRoot(container);
    const sampleButton = () => container.querySelector<HTMLButtonElement>(".graph-empty-state button");
    try {
      await act(async () => root.render(<WorkspaceStatus />));
      expect(sampleButton()?.textContent).toBe("Try a sample workspace");
      await act(async () => sampleButton()!.click());
      expect(container.querySelector('[role="alert"]')?.textContent).toContain("Sample workspace could not be opened");
      expect(window.localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe(initial.id);
      expect(readWorkspaceSnapshot(window.localStorage, initial.id)?.data.documents).toEqual([]);

      failSample = false;
      await act(async () => sampleButton()!.click());
      expect(sampleButton()).toBeNull();
      expect(window.sessionStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe(sample.id);
      expect(readWorkspaceSnapshot(window.sessionStorage, sample.id)?.data.graph).toEqual(sampleGraph);
      expect(container.textContent).toContain(sampleDocument.original_filename);
      expect(fetch).toHaveBeenCalledWith(
        "http://localhost:8000/api/v1/workspaces/sample", expect.objectContaining({ method: "POST" }),
      );
    } finally {
      await act(async () => root.unmount());
    }
  });

  it("searches document text, ignores a stale result, and opens a matched graph concept", async () => {
    vi.useFakeTimers();
    const workspace = { id: "ws-editorial-123", created_at: "", last_active_at: "" };
    const source = {
      id: "doc", workspace_id: workspace.id, original_filename: "Guide.pdf", media_type: "application/pdf",
      size_bytes: 100, extraction_status: "completed", extracted_characters: 30, created_at: new Date().toISOString(),
    };
    const quote = "Overview 🌿. Soil moisture remains stable.";
    const start = Array.from("Overview 🌿. ").length;
    const reply = {
      results: [{
        original_filename: source.original_filename, document_id: source.id, chunk_id: "chunk", passage_id: "page",
        page_number: 64, quote, quote_start: 0, match_offsets: [[start, start + "Soil moisture".length]], concept_ids: ["soil"],
      }], total: 1, next_offset: null,
    };
    let resolveOldRequest: (response: Response) => void = () => {};
    const oldRequest = new Promise<Response>((resolve) => { resolveOldRequest = resolve; });
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url) => {
      const target = new URL(String(url));
      if (target.pathname.endsWith("/search")) {
        if (target.searchParams.get("q") === "old") return oldRequest;
        return Response.json(reply);
      }
      if (target.pathname.endsWith("/documents")) return Response.json([source, { ...source, id: "other" }]);
      if (target.pathname.endsWith("/graph")) {
        return Response.json({ nodes: [{ id: "soil", label: "Soil moisture", document_count: 1, total_occurrences: 1 }], edges: [] });
      }
      if (target.pathname.endsWith(workspace.id)) return Response.json(workspace);
      return Response.json([]);
    });

    const root = createRoot(container);
    try {
      await act(async () => root.render(<WorkspaceStatus />));
      const open = Array.from(container.querySelectorAll("button")).find((button) => button.textContent === "Find text")!;
      await act(async () => open.click());
      const dialog = container.querySelector("dialog")!;
      const input = dialog.querySelector<HTMLInputElement>('input[type="search"]')!;
      expect(document.activeElement).toBe(input);
      expect(dialog.textContent).toContain("Guide.pdf (2 of 2)");
      const enterQuery = (query: string) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, query);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      };
      await act(async () => enterQuery("old"));
      await act(async () => vi.advanceTimersByTimeAsync(220));
      await act(async () => {
        const filter = dialog.querySelector("select")!;
        filter.value = source.id;
        filter.dispatchEvent(new Event("change", { bubbles: true }));
        enterQuery("soil moisture");
      });
      await act(async () => vi.advanceTimersByTimeAsync(220));
      expect(fetch).toHaveBeenCalledWith(expect.stringContaining("document_id=doc"), expect.objectContaining({ cache: "no-store" }));
      expect(dialog.querySelector("mark")?.textContent).toBe("Soil moisture");
      expect(dialog.querySelector('a[href$="#page=64"]')).not.toBeNull();
      await act(async () => resolveOldRequest(Response.json({ results: [], total: 0, next_offset: null })));
      expect(dialog.querySelector("mark")?.textContent).toBe("Soil moisture");
      await act(async () => input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })));
      expect(document.activeElement).toBe(dialog.querySelector("li"));

      const jump = Array.from(dialog.querySelectorAll("button")).find((button) => button.textContent === "Open Soil moisture in graph")!;
      await act(async () => jump.click());
      expect(container.querySelector("dialog")).toBeNull();
      expect(container.querySelector(".inspector-title")?.textContent).toBe("Soil moisture");
      expect(JSON.stringify(readWorkspaceSnapshot(window.localStorage, workspace.id))).not.toContain(quote);
    } finally {
      await act(async () => root.unmount());
      vi.useRealTimers();
    }
  });

  it("focuses the graph on an outline section and uploads pasted text through the document flow", async () => {
    const workspace = { id: "ws-editorial-123", created_at: "", last_active_at: "" };
    const markdown = {
      id: "doc", workspace_id: workspace.id, original_filename: "Guide.md", media_type: "text/markdown",
      size_bytes: 100, extraction_status: "completed", extracted_characters: 85, created_at: new Date().toISOString(),
    };
    const notes = "Overview.\n\nFalcon uses Harbor.";
    let pasted: File | null = null;
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url, options) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith("/analyze/runs/latest")) return Response.json(null);
      if (path.endsWith("/analyze/runs")) return Response.json({ id: "queued", status: "queued" });
      if (path.endsWith("/outline")) return Response.json([{ id: "line-1", title: "Storage", level: 1, path: ["Storage"] }]);
      if (path.endsWith("/outline/line-1")) return Response.json({ concept_ids: ["storage"], relationship_ids: [] });
      if (path.endsWith("/documents") && options?.method === "POST") {
        const form = options.body as FormData;
        expect(form.get("auto_analyze")).toBe("true");
        expect(form.get("request_id")).toMatch(/^[0-9a-f-]{36}$/);
        pasted = form.get("file") as File;
        return Response.json({ ...markdown, id: "pasted", original_filename: pasted.name, media_type: "text/plain" });
      }
      if (path.endsWith("/documents")) return Response.json([markdown]);
      if (path.endsWith("/graph")) return Response.json({ nodes: [
        { id: "storage", label: "Storage", document_count: 1, total_occurrences: 1 },
        { id: "telemetry", label: "Telemetry", document_count: 1, total_occurrences: 1 },
      ], edges: [] });
      if (path.endsWith(workspace.id)) return Response.json(workspace);
      return Response.json([]);
    });

    const root = createRoot(container);
    try {
      await act(async () => root.render(<WorkspaceStatus />));
      expect(container.querySelectorAll(".graph-node")).toHaveLength(2);
      await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="Outline for Guide.md"]')!.click());
      await act(async () => container.querySelector<HTMLButtonElement>(".source-outline button")!.click());
      expect(container.textContent).toContain("Section · Storage");
      expect(container.querySelectorAll(".graph-node")).toHaveLength(1);
      await act(async () => container.querySelector<HTMLButtonElement>(".workspace-connection-status button")!.click());
      expect(container.querySelectorAll(".graph-node")).toHaveLength(2);

      await act(async () => container.querySelector<HTMLButtonElement>(".navigator-source-actions button")!.click());
      const text = container.querySelector("textarea")!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(text, notes);
        text.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await act(async () => text.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
      expect(pasted).toMatchObject({ name: "Pasted text.txt", type: "text/plain", size: notes.length });
      expect(container.textContent).toContain("Pasted text.txt");
      expect(fetch.mock.calls.some(([url, options]) => String(url).includes("/analyze/runs")
        && options?.method === "POST")).toBe(false);
    } finally {
      await act(async () => root.unmount());
    }
  });

  it("retains the published graph while analysis runs, then applies the new graph and upload changes", async () => {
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
    const original = { ...doc, id: "original", original_filename: "original.txt" };
    let graph = graphWith(["Original concept"]);
    let uploaded = false;
    let run = 0;
    let job: AnalysisRun | null = null;
    const updateJob = (changes: Partial<AnalysisRun>) => {
      if (!job) throw new Error("No submitted analysis");
      job = { ...job, ...changes };
    };
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(window, "fetch").mockImplementation((url, options) => {
      const request = new URL(String(url));
      const path = request.pathname;
      if (path.endsWith("/analyze/runs/latest")) return Promise.resolve(Response.json(job));
      if (path.endsWith("/analyze/runs")) {
        job = { id: `run-${++run}`, status: "queued", stage: null, attempts: 0, published_revision: null,
          uploaded_document_id: request.searchParams.get("uploaded_document_id"), upload_changes: null, error: null };
        return Promise.resolve(Response.json(job));
      }
      if (path.endsWith("/cancel")) {
        updateJob({ status: "cancelled", stage: null });
        return Promise.resolve(Response.json(job));
      }
      if (path.endsWith("/concepts/merge")) {
        job = null;
        graph = graphWith(["Merged result"]);
        return Promise.resolve(Response.json({ graph }));
      }
      if (path.endsWith("/documents")) {
        if (options?.method === "POST") {
          uploaded = true;
          job = { id: `run-${++run}`, status: "queued", stage: null, attempts: 0, published_revision: null,
            uploaded_document_id: doc.id, upload_changes: null, error: null };
          return Promise.resolve(Response.json(doc));
        }
        return Promise.resolve(Response.json(uploaded ? [doc, original] : [original]));
      }
      if (path.endsWith("/graph")) return Promise.resolve(Response.json(graph));
      if (path.endsWith(workspace.id)) return Promise.resolve(Response.json(workspace));
      return Promise.resolve(Response.json([]));
    });
    const root = createRoot(container);
    const savedLabels = () => readWorkspaceSnapshot(window.localStorage, workspace.id)?.data.graph.nodes.map((node) => node.label);
    const reanalyzeButton = () => container.querySelector<HTMLButtonElement>(".navigator-footer .btn-quiet-action")!;
    const poll = async () => act(async () => vi.advanceTimersByTimeAsync(1000));
    vi.useFakeTimers();
    try {
      await act(async () => root.render(<WorkspaceStatus />));
      const input = container.querySelector("#document-upload") as HTMLInputElement;
      Object.defineProperty(input, "files", { value: [new File(["hello"], doc.original_filename)] });
      await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
      expect(container.textContent).toContain("Analysis queued");
      expect(savedLabels()).toEqual(["Original concept"]);
      expect(container.querySelector(".btn-primary-action[disabled]")).toBeNull();
      updateJob({ status: "running", stage: "ranking", attempts: 1 });
      await poll();
      expect(container.textContent).toContain("Ranking concepts and relationships");
      expect(savedLabels()).toEqual(["Original concept"]);

      graph = graphWith(["Upload result", "Alias"]);
      updateJob({ status: "succeeded", stage: null, published_revision: 2, upload_changes: {
        document_id: doc.id, new_concept_ids: ["node-0"], new_relationship_ids: [],
        concept_ids_with_new_evidence: ["node-1"], relationship_ids_with_new_evidence: [],
      } });
      await poll();
      expect(savedLabels()).toEqual(["Upload result", "Alias"]);
      expect(container.querySelector(".upload-changes-notice ul")?.textContent).toBe("Upload result");

      await act(async () => reanalyzeButton().click());
      const cancel = container.querySelector<HTMLButtonElement>(".workspace-connection-status button")!;
      await act(async () => cancel.click());
      expect(container.textContent).toContain("Analysis cancelled");
      expect(savedLabels()).toEqual(["Upload result", "Alias"]);

      await act(async () => reanalyzeButton().click());
      graph = graphWith(["Analysis result", "Alias"]);
      updateJob({ status: "succeeded", published_revision: 3 });
      await poll();
      expect(savedLabels()).toEqual(["Analysis result", "Alias"]);
      expect(container.querySelector(".upload-changes-notice")).toBeNull();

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
    } finally {
      await act(async () => root.unmount());
      vi.useRealTimers();
    }
  });
});
