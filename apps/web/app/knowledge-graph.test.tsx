import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// @ts-expect-error vitest / jsdom act flag
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

import { KnowledgeGraphView } from "./knowledge-graph";
import { RelationshipSource } from "./relationship-source";
import type { KnowledgeGraph } from "../lib/graph";
import type { WorkspaceConcept } from "../lib/concepts";

// Mock fetch for dossiers and evidence
global.fetch = vi.fn().mockImplementation(() =>
  Promise.resolve({
    ok: true,
    json: () => Promise.resolve([]),
  } as Response),
);

describe("KnowledgeGraphView Editorial Workspace", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    document.body.removeChild(container);
  });

  const mockGraph: KnowledgeGraph = {
    nodes: [
      { id: "c1", label: "Neural Networks", document_count: 2, total_occurrences: 14, tfidf_score: 4.8 },
      { id: "c2", label: "Gradient Descent", document_count: 2, total_occurrences: 9, tfidf_score: 3.2 },
      { id: "c3", label: "Transformers", document_count: 1, total_occurrences: 5, tfidf_score: 2.1 },
    ],
    edges: [
      { id: "e1", source: "c1", target: "c2", relationship_type: "uses", strength: 5, document_count: 2, pmi: 2.4 },
      { id: "e2", source: "c1", target: "c3", relationship_type: "built_with", strength: 3, document_count: 1, pmi: 1.8 },
    ],
  };

  const mockConcepts: WorkspaceConcept[] = [
    { id: "c1", name: "Neural Networks", document_count: 2, total_occurrences: 14, tfidf_score: 4.8, created_at: "", updated_at: "" },
    { id: "c2", name: "Gradient Descent", document_count: 2, total_occurrences: 9, tfidf_score: 3.2, created_at: "", updated_at: "" },
    { id: "c3", name: "Transformers", document_count: 1, total_occurrences: 5, tfidf_score: 2.1, created_at: "", updated_at: "" },
  ];

  it("renders intentional empty state when graph contains no nodes", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={[]}
          graph={{ nodes: [], edges: [] }}
        />,
      );
    });

    expect(container.querySelector(".graph-empty-state")).not.toBeNull();
    expect(container.textContent).toContain("Knowledge graph empty");
    expect(container.textContent).toContain("Upload files in the document navigator");
  });

  it("renders the dominant canvas with attached labels and no inspector initially", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={mockConcepts}
          graph={mockGraph}
        />,
      );
    });

    // Dominant canvas surface
    const canvas = container.querySelector(".graph-canvas");
    expect(canvas).not.toBeNull();

    // Node circles rendered
    const nodeGroups = container.querySelectorAll(".graph-node");
    expect(nodeGroups.length).toBe(3);

    // Concept labels visually attached directly beneath nodes
    const labels = container.querySelectorAll(".graph-node-label");
    expect(labels.length).toBeGreaterThan(0);
    expect(container.textContent).toContain("Neural Networks");

    // Contextual right-side inspector should NOT be rendered when nothing is selected
    expect(container.querySelector(".context-inspector")).toBeNull();
  });

  it("opens the contextual right inspector when a node is clicked", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={mockConcepts}
          graph={mockGraph}
        />,
      );
    });

    const firstNode = container.querySelector(".graph-node") as SVGGElement;
    expect(firstNode).not.toBeNull();

    // Click to select node
    await act(async () => {
      firstNode.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    });

    // Inspector now opens
    const inspector = container.querySelector(".context-inspector");
    expect(inspector).not.toBeNull();

    // Inspector displays selected concept details and typography
    expect(inspector?.querySelector(".inspector-kicker")?.textContent).toBe("Concept");
    expect(inspector?.querySelector(".inspector-title")?.textContent).toBe("Neural Networks");
    expect(inspector?.textContent).toContain("14 mentions");
    expect(inspector?.textContent).toContain("Summary Dossier");
    expect(inspector?.textContent).toContain("Connected Concepts");
  });

  it("moves from the graph to a shared citation by keyboard and restores graph focus", async () => {
    const root = createRoot(container);
    try {
      await act(async () => root.render(<KnowledgeGraphView graph={mockGraph} sharedCitations={[{
        relationship_id: "e1", filename: "Notes.pdf", quote: "Neural networks use gradient descent.", locator: "page 4",
      }]} />));
      const canvas = container.querySelector<SVGSVGElement>(".graph-canvas")!;
      canvas.focus();
      const press = (key: string) => act(async () => document.activeElement?.dispatchEvent(
        new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
      ));
      await press("ArrowRight");
      expect(document.activeElement?.classList.contains("graph-node")).toBe(true);
      await press("End");
      await press("ArrowLeft");
      const edge = document.activeElement;
      expect(edge?.getAttribute("aria-label")).toBe("Neural Networks uses Gradient Descent");
      await press("Enter");
      expect(document.activeElement?.getAttribute("aria-label")).toBe("Close inspector");
      expect(container.querySelector(".context-inspector")?.textContent).toContain("Notes.pdf, page 4");
      expect(container.querySelector(".context-inspector")?.textContent).not.toContain("Edit relationship");
      await press("Escape");
      expect(container.querySelector(".context-inspector")).toBeNull();
      expect(document.activeElement).toBe(edge);
    } finally {
      await act(async () => root.unmount());
    }
  });

  it("opens the contextual right inspector when an edge is clicked", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={mockConcepts}
          graph={mockGraph}
        />,
      );
    });

    const edge = container.querySelector(".graph-edge") as SVGLineElement;
    expect(edge).not.toBeNull();

    // Click edge
    await act(async () => {
      edge.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    // Inspector opens with connection details
    const inspector = container.querySelector(".context-inspector");
    expect(inspector).not.toBeNull();
    expect(inspector?.querySelector(".inspector-kicker")?.textContent).toBe("Connection");
    expect(inspector?.textContent).toContain("Strength 5");
    expect(inspector?.textContent).toContain("PMI 2.4");
    expect(inspector?.textContent).toContain("Document Evidence");
  });

  it("renders reciprocal edges on separate lines so each can be selected", async () => {
    const forward = mockGraph.edges[0];
    const reverse = { ...forward, id: "reverse", source: forward.target, target: forward.source };
    const root = createRoot(container);
    await act(async () => root.render(
      <KnowledgeGraphView graph={{ nodes: mockGraph.nodes.slice(0, 2), edges: [forward, reverse] }}
        layoutMode="concentric" />,
    ));
    const [first, second] = container.querySelectorAll(".graph-edge");
    expect(first.getAttribute("x1")).not.toBe(second.getAttribute("x2"));
    await act(async () => first.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(container.querySelector(".spo-subject")?.textContent).toContain("Neural Networks");
    await act(async () => second.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(container.querySelector(".spo-subject")?.textContent).toContain("Gradient Descent");
    await act(async () => root.unmount());
  });

  it("expands a topic into browsable concepts and searches their aliases", async () => {
    const root = createRoot(container);
    const concepts = mockConcepts.map((concept) =>
      concept.id === "c2" ? { ...concept, aliases: ["gradient step"] } : concept,
    );
    await act(async () => root.render(<KnowledgeGraphView graph={mockGraph} concepts={concepts} />));
    const topic = container.querySelector<HTMLButtonElement>(".topic-pill[aria-expanded]");
    expect(topic?.textContent).toContain("Neural Networks");
    await act(async () => topic?.click());
    const concept = Array.from(container.querySelectorAll<HTMLButtonElement>(".topic-concepts button"))
      .find((button) => button.textContent === "Gradient Descent");
    expect(concept).toBeDefined();
    await act(async () => concept?.click());
    expect(container.querySelector(".inspector-title")?.textContent).toBe("Gradient Descent");
    expect(container.textContent).toContain("Also appears as gradient step");
    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="Close inspector"]')?.click());
    expect(container.querySelector(".inspector-title")).toBeNull();

    const search = container.querySelector<HTMLInputElement>(".toolbar-search-input")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(search, "gradient step");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => search.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
    expect(container.querySelector(".inspector-title")?.textContent).toBe("Gradient Descent");
    await act(async () => root.unmount());
  });

  it("shows page citations for concept excerpts", async () => {
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url) => {
      if (!String(url).endsWith("/dossier")) return Response.json([]);
      return Response.json({
        summary: "Neural Networks learn representations.",
        source_documents: ["guide.pdf"],
        excerpts: [{
          document_id: "guide", original_filename: "guide.pdf", quote: "Neural Networks learn representations.",
          passage_id: "p2", page_number: 2, passage_start: 10, passage_end: 48,
        }],
      });
    });
    const root = createRoot(container);
    await act(async () => root.render(
      <KnowledgeGraphView graph={mockGraph} apiBaseUrl="http://localhost:8000" workspaceId="workspace" />,
    ));
    const node = container.querySelector<SVGGElement>(".graph-node")!;
    await act(async () => node.dispatchEvent(new MouseEvent("pointerup", { bubbles: true })));
    expect(container.querySelector(".doc-source-tag")?.textContent).toBe("guide.pdf · Page 2");
    expect(container.querySelector(".source-passage-actions a")?.getAttribute("href")).toContain("/guide/source#page=2");
    await act(async () => root.unmount());
    fetch.mockRestore();
  });

  it("opens cited PDF text and highlights the exact passage using code-point offsets", async () => {
    const page = "Intro 🌿\nNeural Networks uses Gradient Descent.\nNext line.";
    const quote = "Neural Networks uses Gradient Descent.";
    const start = Array.from("Intro 🌿\n").length;
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url) => {
      const path = new URL(String(url)).pathname;
      if (path.endsWith("/evidence")) {
        return Response.json([{
          document_id: "doc", original_filename: "guide.pdf", source_occurrences: 1, target_occurrences: 1,
          snippet: quote, passage_id: "source-passage", page_number: 64,
          passage_start: start, passage_end: start + quote.length,
        }]);
      }
      if (path.endsWith("/passages/source-passage")) {
        return Response.json({ id: "source-passage", document_id: "doc", page_number: 64, text: page });
      }
      return Response.json([]);
    });
    const root = createRoot(container);
    await act(async () => root.render(
      <KnowledgeGraphView graph={mockGraph} apiBaseUrl="http://localhost:8000" workspaceId="workspace" />,
    ));
    await act(async () => container.querySelector(".graph-edge")?.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(container.querySelector(".doc-source-tag")?.textContent).toContain("guide.pdf · Page 64");
    expect(container.querySelector(".source-passage-actions a")?.getAttribute("href"))
      .toBe("http://localhost:8000/api/v1/workspaces/workspace/documents/doc/source#page=64");
    await act(async () => container.querySelector<HTMLButtonElement>(".source-passage-actions button")?.click());
    expect(container.querySelector(".source-passage mark")?.textContent).toBe(quote);
    expect(container.querySelector(".source-passage")?.textContent).toBe(page);
    await act(async () => root.unmount());
    fetch.mockRestore();
  });

  it("copies the filename, original page number, and excerpt from the inspector", async () => {
    const quote = "Neural Networks uses Gradient Descent.";
    const fetch = vi.spyOn(window, "fetch").mockImplementation(async (url) => {
      if (!String(url).endsWith("/evidence")) return Response.json([]);
      return Response.json([{
        document_id: "doc", original_filename: "guide.pdf", source_occurrences: 1, target_occurrences: 1,
        snippet: quote, passage_id: "p64", page_number: 64,
      }]);
    });
    const writeText = vi.fn().mockRejectedValueOnce(new Error("Clipboard denied")).mockResolvedValue(undefined);
    const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const root = createRoot(container);
    try {
      await act(async () => root.render(
        <KnowledgeGraphView graph={mockGraph} apiBaseUrl="http://localhost:8000" workspaceId="workspace" />,
      ));
      await act(async () => container.querySelector(".graph-edge")?.dispatchEvent(new MouseEvent("click", { bubbles: true })));
      const copy = Array.from(container.querySelectorAll<HTMLButtonElement>(".source-passage-actions button"))
        .find((button) => button.textContent === "Copy citation");
      expect(copy).toBeDefined();
      await act(async () => copy!.click());
      expect(container.querySelector('[role="alert"]')?.textContent).toBe("Could not copy the citation.");
      await act(async () => copy!.click());
      expect(writeText).toHaveBeenLastCalledWith(`guide.pdf, p. 64\n“${quote}”`);
      expect(container.textContent).toContain("Citation copied.");
    } finally {
      if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
      else Reflect.deleteProperty(navigator, "clipboard");
      await act(async () => root.unmount());
      fetch.mockRestore();
    }
  });

  it("loads the OCR preview as a CORS image and keeps its evidence region", async () => {
    const location = { kind: "image" as const, method: "ocr" as const, regions: [
      { start: 0, end: 4, bounds: [0.1, 0.2, 0.3, 0.4] as [number, number, number, number] },
    ] };
    const fetch = vi.spyOn(window, "fetch").mockResolvedValue(
      Response.json({ id: "passage", document_id: "image", page_number: null, text: "Note", location }),
    );
    const root = createRoot(container);
    try {
      await act(async () => root.render(<RelationshipSource apiBaseUrl="https://api.example.test" workspaceId="workspace"
        evidence={{ document_id: "image", original_filename: "notes.png", passage_id: "passage",
          page_number: null, passage_start: 0, passage_end: 4, location }} quote="Note" />));
      await act(async () => container.querySelector<HTMLButtonElement>(".source-passage-actions button")?.click());
      const image = container.querySelector<HTMLImageElement>(".source-image-preview img");
      expect(image?.crossOrigin).toBe("anonymous");
      expect(image?.src).toBe("https://api.example.test/api/v1/workspaces/workspace/documents/image/source");
      expect(container.querySelector(".source-image-region")).not.toBeNull();
    } finally {
      await act(async () => root.unmount());
      fetch.mockRestore();
    }
  });

  it("shows the original CSV record and highlights only the cited columns", async () => {
    const quote = "Falcon uses Harbor.";
    const location = {
      kind: "csv_row" as const, row: 2,
      columns: [
        { column: 1, header: "Source", text: "Falcon" }, { column: 2, header: "Predicate", text: "uses" },
        { column: 3, header: "Target", text: "Harbor" }, { column: 4, header: "Note", text: "Line one\nLine two" },
      ],
      spans: [{ start: 0, end: quote.length, columns: [1, 2, 3] }],
    };
    const fetch = vi.spyOn(window, "fetch").mockResolvedValue(Response.json({ id: "row", text: quote, location }));
    const root = createRoot(container);
    try {
      await act(async () => root.render(<RelationshipSource apiBaseUrl="http://localhost:8000" workspaceId="workspace"
        quote={quote} evidence={{ document_id: "doc", original_filename: "rows.csv", passage_id: "row", location,
          passage_start: 0, passage_end: quote.length }} />));
      await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
      expect(container.querySelector("table")?.getAttribute("aria-label")).toBe("Original CSV row 2");
      expect(container.querySelectorAll(".source-cell-highlight")).toHaveLength(3);
      expect(container.querySelector("tr:last-child td")?.textContent).toBe("Line one\nLine two");
    } finally {
      await act(async () => root.unmount());
      fetch.mockRestore();
    }
  });

  it("toggles the radar minimap visibility", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={mockConcepts}
          graph={mockGraph}
        />,
      );
    });

    const minimap = container.querySelector(".graph-minimap-panel");
    expect(minimap).not.toBeNull();

    const toggleBtn = minimap?.querySelector(".minimap-toggle") as HTMLButtonElement;
    expect(toggleBtn).not.toBeNull();

    // Initially minimap SVG is visible
    expect(minimap?.querySelector(".minimap-svg")).not.toBeNull();

    // Click to collapse
    await act(async () => {
      toggleBtn.click();
    });
    expect(minimap?.querySelector(".minimap-svg")).toBeNull();

    // Click to expand again
    await act(async () => {
      toggleBtn.click();
    });
    expect(minimap?.querySelector(".minimap-svg")).not.toBeNull();
  });

  it("filters concepts via quiet search in toolbar", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <KnowledgeGraphView
          concepts={mockConcepts}
          graph={mockGraph}
          isToolbarOpen={true}
        />,
      );
    });

    const searchInput = container.querySelector(".toolbar-search-input") as HTMLInputElement;
    expect(searchInput).not.toBeNull();

    await act(async () => {
      const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      nativeInputValueSetter?.call(searchInput, "Transformers");
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
      searchInput.dispatchEvent(new Event("change", { bubbles: true }));
    });

    // Non-matching nodes should be dimmed
    const dimmedNodes = container.querySelectorAll(".graph-node-dimmed");
    expect(dimmedNodes.length).toBeGreaterThan(0);
  });
  it("offers touch zoom and converts screen dragging to graph coordinates", async () => {
    const root = createRoot(container);
    await act(async () => root.render(<KnowledgeGraphView graph={mockGraph} />));
    const svg = container.querySelector(".graph-canvas") as SVGSVGElement;
    const camera = svg.querySelector("g")!;
    Object.defineProperty(svg, "getBoundingClientRect", {
      value: () => ({ width: 320, height: 400, left: 0, top: 0 }),
    });
    svg.setPointerCapture = vi.fn();
    svg.releasePointerCapture = vi.fn();
    await act(async () => {
      svg.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, clientX: 10, clientY: 10 }));
      svg.dispatchEvent(new MouseEvent("pointermove", { bubbles: true, clientX: 30, clientY: 20 }));
      svg.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    });
    expect(camera.getAttribute("transform")).toBe("translate(60, 30) scale(1)");
    await act(async () => (container.querySelector('[aria-label="Zoom in"]') as HTMLButtonElement).click());
    expect(camera.getAttribute("transform")).toContain("scale(1.25)");
    await act(async () => (container.querySelector('[aria-label="Reset graph view"]') as HTMLButtonElement).click());
    expect(camera.getAttribute("transform")).toBe("translate(0, 0) scale(1)");
    await act(async () => root.unmount());
  });

  it.each(["canvas", "node"])("pinches around the fingers when starting on a %s", async (startOn) => {
    const root = createRoot(container);
    await act(async () => root.render(<KnowledgeGraphView graph={mockGraph} />));
    const svg = container.querySelector(".graph-canvas") as SVGSVGElement;
    const node = svg.querySelector(".graph-node") as SVGGElement;
    const camera = svg.querySelector("g")!;
    Object.defineProperty(svg, "getBoundingClientRect", {
      value: () => ({ width: 320, height: 400, left: 0, top: 0 }),
    });
    svg.setPointerCapture = vi.fn();
    svg.releasePointerCapture = vi.fn();
    node.setPointerCapture = vi.fn();
    node.releasePointerCapture = vi.fn();
    async function touch(type: string, id: number, x: number, y: number, target: Element = svg) {
      await act(async () => {
        const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y });
        Object.defineProperties(event, { pointerId: { value: id }, pointerType: { value: "touch" } });
        target.dispatchEvent(event);
      });
    }
    function expectCamera(x: number, y: number, zoom: number) {
      const values = camera.getAttribute("transform")!.match(/-?\d+(?:\.\d+)?/g)!.map(Number);
      expect(values[0]).toBeCloseTo(x);
      expect(values[1]).toBeCloseTo(y);
      expect(values[2]).toBeCloseTo(zoom);
    }
    await touch("pointerdown", 1, 110, 200, startOn === "node" ? node : svg);
    await touch("pointerdown", 2, 210, 200);
    await touch("pointermove", 1, 85, 200);
    await touch("pointermove", 2, 235, 200);
    expectCamera(-240, -160, 1.5);
    // Moving the midpoint moves the graph without changing magnification.
    await touch("pointermove", 1, 105, 220);
    await touch("pointermove", 2, 255, 220);
    expectCamera(-180, -100, 1.5);
    // Pinch inward, including the lower zoom boundary.
    await touch("pointermove", 1, 175, 220);
    await touch("pointermove", 2, 185, 220);
    expectCamera(348, 252, 0.4);
    // Cancellation releases the gesture, with no accidental inspector selection.
    await touch("pointercancel", 1, 175, 220);
    await touch("pointerup", 2, 185, 220, node);
    await act(async () => node.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(container.querySelector(".context-inspector")).toBeNull();
    await touch("pointerdown", 3, 20, 20);
    await touch("pointermove", 3, 30, 30);
    await touch("pointerup", 3, 30, 30);
    expectCamera(378, 282, 0.4);
    await act(async () => root.unmount());
  });

});
