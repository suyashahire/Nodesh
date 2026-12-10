import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

import { WorkspaceFiles } from "./workspace-files";
import type { KnowledgeGraph } from "../lib/graph";

// @ts-expect-error vitest / jsdom act flag
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const graph: KnowledgeGraph = {
  nodes: [
    { id: "one", label: "Falcon", total_occurrences: 2, document_count: 1 },
    { id: "two", label: "Harbor", total_occurrences: 3, document_count: 1 },
  ],
  edges: [{ id: "edge", source: "one", target: "two", relationship_type: "uses", strength: 6, document_count: 1 }],
};

it("shows an exact graph preview before publishing a share and offers revocation", async () => {
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  const methods: string[] = [];
  const fetchMock = vi.spyOn(window, "fetch").mockImplementation(async (input, init) => {
    const path = new URL(String(input)).pathname;
    methods.push(`${init?.method ?? "GET"} ${path}`);
    if (path.endsWith("/preview")) return Response.json({ graph, citations: [], digest: "reviewed" });
    if (init?.method === "POST") {
      expect(JSON.parse(String(init.body))).toEqual({ citations: [], digest: "reviewed" });
      return Response.json({ id: "shared-link", created_at: "", expires_at: "" });
    }
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    return Response.json([]);
  });
  const click = (label: string) => {
    const button = [...container.querySelectorAll("button")].find((item) => item.textContent === label);
    expect(button, label).toBeDefined();
    return act(async () => button?.click());
  };
  try {
    await act(async () => root.render(<WorkspaceFiles api="http://localhost:8000" workspaceId="workspace"
      graph={graph} onClose={() => {}} onImport={() => {}} />));
    await click("Read-only link");
    await click("Preview shared graph");
    expect(container.textContent).toContain("2 concepts and 1 connection");
    expect(methods).toEqual(["GET /api/v1/workspaces/workspace/shares", "POST /api/v1/workspaces/workspace/shares/preview"]);
    await click("Create read-only link");
    expect(container.querySelector<HTMLInputElement>("input[readonly]")?.value).toMatch(/\/shared#shared-link$/);
    await click("Revoke link");
    expect(methods.at(-1)).toBe("DELETE /api/v1/workspaces/workspace/shares/shared-link");
    expect(container.querySelector("input[readonly]")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    container.remove();
    fetchMock.mockRestore();
  }
});
