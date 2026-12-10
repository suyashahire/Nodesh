import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

import { SharedGraph } from "./shared-graph";

it("recovers from a temporary failure and stops polling after revocation", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  window.history.replaceState(null, "", "/shared#11111111-0000-4000-8000-000000000001");
  const fetch = vi.spyOn(window, "fetch")
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ graph: { nodes: [], edges: [] }, citations: [],
      expires_at: new Date(Date.now() + 60000).toISOString() }))
    .mockResolvedValueOnce(new Response(null, { status: 404 }));
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<SharedGraph />));
    expect(container.textContent).toContain("Reconnecting");
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(container.textContent).not.toContain("Reconnecting");
    await act(async () => vi.advanceTimersByTimeAsync(10000));
    expect(container.textContent).toContain("unavailable or has expired");
    await act(async () => vi.advanceTimersByTimeAsync(15000));
    expect(fetch).toHaveBeenCalledTimes(3);
  } finally {
    await act(async () => root.unmount());
    container.remove();
    fetch.mockRestore();
    window.history.replaceState(null, "", "/");
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});
