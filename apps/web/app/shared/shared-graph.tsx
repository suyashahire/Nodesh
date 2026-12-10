"use client";

import React, { useEffect, useState } from "react";

import { PortabilityRequestError, readSharedGraph, type SnapshotPayload } from "../../lib/portability";
import { KnowledgeGraphView } from "../knowledge-graph";

export function SharedGraph() {
  const [state, setState] = useState<SnapshotPayload | "loading" | "unavailable" | "retrying">("loading");
  const [retry, setRetry] = useState(0);
  const [id, setId] = useState<string>();

  useEffect(() => {
    function updateLink() {
      setState("loading");
      setId(window.location.hash.slice(1));
    }
    updateLink();
    window.addEventListener("hashchange", updateLink);
    return () => window.removeEventListener("hashchange", updateLink);
  }, []);

  useEffect(() => {
    if (id === undefined) return;
    const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
    const identifier = id;
    const controller = new AbortController();
    let timer: number | undefined;
    let expiryTimer: number | undefined;
    let failures = 0;
    let expiresAt = Infinity;
    let lastSuccess = 0;
    function unavailable() {
      setState("unavailable");
      window.clearTimeout(timer);
      window.clearTimeout(expiryTimer);
    }
    async function check() {
      if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(identifier)) {
        unavailable();
        return;
      }
      try {
        const snapshot = await readSharedGraph(api, identifier, controller.signal);
        if (controller.signal.aborted) return;
        failures = 0;
        lastSuccess = Date.now();
        expiresAt = Date.parse(snapshot.expires_at ?? "") || Infinity;
        if (expiresAt <= lastSuccess) {
          unavailable();
          return;
        }
        window.clearTimeout(expiryTimer);
        if (Number.isFinite(expiresAt)) expiryTimer = window.setTimeout(unavailable, expiresAt - lastSuccess);
        setState((current) => typeof current === "string" ? snapshot : current);
        timer = window.setTimeout(() => void check(), 10000);
      } catch (error) {
        if (controller.signal.aborted) return;
        if (Date.now() >= expiresAt ||
            (error instanceof PortabilityRequestError && [400, 403, 404, 410, 422].includes(error.status))) {
          unavailable();
          return;
        }
        setState((current) => typeof current === "string" || Date.now() - lastSuccess >= 20000 ? "retrying" : current);
        const retryAfter = error instanceof PortabilityRequestError ? error.retryAfter : null;
        const seconds = retryAfter ? Number(retryAfter) : NaN;
        const requestedDelay = Number.isFinite(seconds) ? seconds * 1000 : Date.parse(retryAfter ?? "") - Date.now();
        const backoff = Math.min(30000, 1000 * 2 ** Math.min(failures++, 5));
        timer = window.setTimeout(() => void check(), Math.min(60000, Math.max(backoff, requestedDelay || 0)));
      }
    }
    void check();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.clearTimeout(expiryTimer);
    };
  }, [id, retry]);

  return (
    <div className="app-shell">
      <header className="app-topbar">
        <div className="topbar-left">
          <span className="app-wordmark">Nodesh</span>
          <span className="topbar-meta">Read-only shared graph</span>
        </div>
      </header>
      <main className="graph-surface-panel shared-graph-surface" aria-label="Shared knowledge graph">
        {state === "loading" ? <p role="status">Loading shared graph…</p>
          : state === "unavailable" ? <p role="status">This shared graph is unavailable or has expired.</p>
          : state === "retrying" ? <div>
            <p role="status">Could not verify this shared graph. Reconnecting…</p>
            <button className="btn-quiet-action" type="button" onClick={() => setRetry((value) => value + 1)}>Retry now</button>
          </div>
          : <KnowledgeGraphView graph={state.graph} sharedCitations={state.citations} />}
      </main>
    </div>
  );
}
