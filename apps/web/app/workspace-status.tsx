"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";

import { analyzeWorkspace } from "../lib/analyze";
import { listConcepts, mergeConcepts } from "../lib/concepts";
import { deleteDocument, getDocumentComparison, listDocuments, uploadDocument } from "../lib/documents";
import { getKnowledgeGraph } from "../lib/graph";
import {
  createPageLeaseId,
  deleteWorkspace,
  releaseWorkspaceLease,
  renewWorkspaceLease,
  resumeOrCreateWorkspace,
  WORKSPACE_STORAGE_KEY,
  WorkspaceRequestError,
  type Workspace,
} from "../lib/workspace";
import {
  clearWorkspaceSnapshot,
  forgetWorkspace,
  readWorkspaceSnapshot,
  safeStorage,
  workspaceHasExpired,
  workspaceStorage,
  writeWorkspaceSnapshot,
  type WorkspaceData,
} from "../lib/workspace-cache";
import { KnowledgeGraphView } from "./knowledge-graph";

type WorkspaceState =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; workspace: Workspace }
  | { kind: "reconnecting"; workspace: Workspace };

const fetchFresh: typeof fetch = (input, init) => window.fetch(input, { ...init, cache: "no-store" });

async function fetchWorkspaceData(apiBaseUrl: string, workspaceId: string): Promise<WorkspaceData> {
  const request = { apiBaseUrl, fetchImplementation: fetchFresh, workspaceId };
  const [documents, concepts, graph, comparison] = await Promise.all([
    listDocuments(request),
    listConcepts(request),
    getKnowledgeGraph(request),
    getDocumentComparison(request).catch(() => null),
  ]);
  return { documents, concepts, graph, comparison };
}

function humanSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function relativeTime(isoString: string): string {
  const date = new Date(isoString);
  const now = new Date();
  const diffSec = Math.max(0, Math.floor((now.getTime() - date.getTime()) / 1000));
  if (diffSec < 60) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour}h ago`;
  const diffDays = Math.floor(diffHour / 24);
  return `${diffDays}d ago`;
}

function getFileFormat(filename: string): string {
  const parts = filename.split(".");
  return parts.length > 1 ? parts[parts.length - 1].toLowerCase() : "txt";
}

export function WorkspaceStatus() {
  const [state, setState] = useState<WorkspaceState>({ kind: "loading" });
  const [data, setData] = useState<WorkspaceData | null>(null);
  const [connectionError, setConnectionError] = useState(false);
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [isMutating, setIsMutating] = useState(false);
  const workspaceRef = useRef<Workspace | null>(null);
  const dataRef = useRef<WorkspaceData | null>(null);
  const leaseIdRef = useRef<string | null>(null);
  const connectionEpoch = useRef(0);
  const mutationRef = useRef(false);
  const documents = data?.documents ?? null;
  const concepts = data?.concepts ?? null;
  const graph = data?.graph ?? null;
  const comparison = data?.comparison ?? null;
  const [isComparisonOpen, setIsComparisonOpen] = useState(false);
  const [activeDocFilter, setActiveDocFilter] = useState<{ id: string; name: string } | "shared" | null>(null);

  const [layoutMode, setLayoutMode] = useState<"force" | "concentric">("force");
  const [isToolbarOpen, setIsToolbarOpen] = useState(true);
  const [isDocumentsOpen, setIsDocumentsOpen] = useState(false);

  useEffect(() => {
    if (window.matchMedia?.("(max-width: 900px)").matches) setIsToolbarOpen(false);
  }, []);

  useEffect(() => {
    if (!isDocumentsOpen) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setIsDocumentsOpen(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [isDocumentsOpen]);

  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [isDeletingWorkspace, setIsDeletingWorkspace] = useState(false);
  const [deletingDocId, setDeletingDocId] = useState<string | null>(null);
  const [isColdStarting, setIsColdStarting] = useState(false);

  // Cold start timer for free tier instances
  useEffect(() => {
    if (state.kind !== "loading") {
      setIsColdStarting(false);
      return;
    }
    const timer = setTimeout(() => {
      setIsColdStarting(true);
    }, 3200);
    return () => clearTimeout(timer);
  }, [state.kind]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

  const applyData = useCallback((workspace: Workspace, nextData: WorkspaceData, cache = true) => {
    dataRef.current = nextData;
    setData(nextData);
    if (cache) writeWorkspaceSnapshot(workspaceStorage(workspace), workspace, nextData);
  }, []);

  const forgetCurrentWorkspace = useCallback((workspaceId: string) => {
    forgetWorkspace(safeStorage("sessionStorage"), workspaceId);
    forgetWorkspace(safeStorage("localStorage"), workspaceId);
    if (workspaceRef.current?.id === workspaceId) {
      workspaceRef.current = null;
      leaseIdRef.current = null;
      dataRef.current = null;
      setData(null);
      setState({ kind: "loading" });
      setIsComparisonOpen(false);
      setActiveDocFilter(null);
      setAnalysisError(null);
    }
  }, []);

  const reconnect = useCallback(() => {
    connectionEpoch.current += 1;
    const workspace = workspaceRef.current;
    setState(workspace && dataRef.current ? { kind: "reconnecting", workspace } : { kind: "loading" });
    setConnectionError(false);
    setConnectionAttempt((attempt) => attempt + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const sessionStorage = safeStorage("sessionStorage");
    const localStorage = safeStorage("localStorage");
    const storedId = sessionStorage.getItem(WORKSPACE_STORAGE_KEY);
    const legacyId = localStorage.getItem(WORKSPACE_STORAGE_KEY);
    const candidateId = storedId ?? legacyId;
    const snapshot = candidateId && readWorkspaceSnapshot(storedId ? sessionStorage : localStorage, candidateId);
    if (snapshot && workspaceRef.current?.id !== snapshot.workspace.id) {
      workspaceRef.current = snapshot.workspace;
      applyData(snapshot.workspace, snapshot.data, false);
      setState({ kind: "reconnecting", workspace: snapshot.workspace });
    }

    // Defer the request so a development Strict Mode remount can cancel it first.
    async function connect() {
      if (controller.signal.aborted) return;
      let workspace: Workspace | undefined;
      try {
        workspace = await resumeOrCreateWorkspace({
          apiBaseUrl,
          fetchImplementation: (input, init) => fetchFresh(input, { ...init, signal: controller.signal }),
          storage: sessionStorage,
          legacyStorage: localStorage,
          onMissing: forgetCurrentWorkspace,
        });
        if (controller.signal.aborted) return;

        if (workspace.expires_at) {
          const leaseId = createPageLeaseId();
          workspace = await renewWorkspaceLease(apiBaseUrl, workspace.id, leaseId, "resume", controller.signal);
          if (controller.signal.aborted) return;
          sessionStorage.setItem(WORKSPACE_STORAGE_KEY, workspace.id);
          forgetWorkspace(localStorage, workspace.id);
          leaseIdRef.current = leaseId;
        } else {
          localStorage.setItem(WORKSPACE_STORAGE_KEY, workspace.id);
          forgetWorkspace(sessionStorage, workspace.id);
          leaseIdRef.current = null;
        }

        if (workspaceRef.current?.id !== workspace.id) {
          dataRef.current = null;
          setData(null);
        }
        workspaceRef.current = workspace;
        const fresh = await fetchWorkspaceData(apiBaseUrl, workspace.id);
        if (controller.signal.aborted) return;
        applyData(workspace, fresh);
        setConnectionError(false);
        setState({ kind: "ready", workspace });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (workspace && error instanceof WorkspaceRequestError && error.status === 404) {
          forgetCurrentWorkspace(workspace.id);
          reconnect();
          return;
        }
        const cachedWorkspace = workspaceRef.current;
        setConnectionError(true);
        setState(cachedWorkspace && dataRef.current
          ? { kind: "reconnecting", workspace: cachedWorkspace }
          : { kind: "error" });
      }
    }

    void Promise.resolve().then(connect);
    return () => controller.abort();
  }, [apiBaseUrl, applyData, connectionAttempt, forgetCurrentWorkspace, reconnect]);

  useEffect(() => {
    function handlePageHide() {
      const workspace = workspaceRef.current;
      if (workspace?.expires_at && leaseIdRef.current) {
        releaseWorkspaceLease(apiBaseUrl, workspace.id, leaseIdRef.current);
      }
    }
    function handlePageShow(event: PageTransitionEvent) {
      if (event.persisted) reconnect();
    }

    window.addEventListener("pagehide", handlePageHide);
    window.addEventListener("pageshow", handlePageShow);
    return () => {
      window.removeEventListener("pagehide", handlePageHide);
      window.removeEventListener("pageshow", handlePageShow);
    };
  }, [apiBaseUrl, reconnect]);

  const leasedWorkspaceId = state.kind === "ready" && state.workspace.expires_at ? state.workspace.id : null;
  useEffect(() => {
    if (!leasedWorkspaceId || !leaseIdRef.current) return;
    const leaseId = leaseIdRef.current;
    const workspaceId = leasedWorkspaceId;
    const controller = new AbortController();
    let inFlight = false;

    async function heartbeat() {
      if (inFlight || controller.signal.aborted) return;
      inFlight = true;
      try {
        const renewed = await renewWorkspaceLease(apiBaseUrl, workspaceId, leaseId, "heartbeat", controller.signal);
        if (controller.signal.aborted || leaseIdRef.current !== leaseId) return;
        workspaceRef.current = renewed;
        const storage = workspaceStorage(renewed);
        const snapshot = readWorkspaceSnapshot(storage, workspaceId);
        if (snapshot) writeWorkspaceSnapshot(storage, renewed, snapshot.data);
      } catch (error) {
        if (controller.signal.aborted || leaseIdRef.current !== leaseId) return;
        if (error instanceof WorkspaceRequestError && error.status === 404) {
          forgetCurrentWorkspace(workspaceId);
          reconnect();
        } else if (error instanceof WorkspaceRequestError && error.status === 409) {
          connectionEpoch.current += 1;
          const workspace = workspaceRef.current;
          setConnectionError(true);
          if (workspace) setState({ kind: "reconnecting", workspace });
        } else if (workspaceRef.current && workspaceHasExpired(workspaceRef.current)) {
          forgetCurrentWorkspace(workspaceId);
          reconnect();
        }
      } finally {
        inFlight = false;
      }
    }

    function handleVisibilityChange() {
      if (document.visibilityState === "visible") void heartbeat();
    }
    const timer = window.setInterval(() => void heartbeat(), 30_000);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [apiBaseUrl, forgetCurrentWorkspace, leasedWorkspaceId, reconnect]);

  const reconnectingWorkspace = state.kind === "reconnecting" ? state.workspace : null;
  useEffect(() => {
    if (!reconnectingWorkspace?.expires_at) return;
    const deadline = Date.parse(reconnectingWorkspace.expires_at);
    const timer = window.setTimeout(() => {
      if (workspaceRef.current && workspaceHasExpired(workspaceRef.current)) {
        forgetCurrentWorkspace(reconnectingWorkspace.id);
        reconnect();
      }
    }, Math.max(deadline - Date.now(), 0));
    return () => window.clearTimeout(timer);
  }, [forgetCurrentWorkspace, reconnect, reconnectingWorkspace]);

  async function mutate(
    action: (
      workspaceId: string,
      publish: (next: WorkspaceData, cache?: boolean) => void,
    ) => Promise<void>,
  ) {
    if (state.kind !== "ready" || mutationRef.current) return;
    const workspace = state.workspace;
    const epoch = connectionEpoch.current;
    const publish = (next: WorkspaceData, cache = true) => {
      const current = workspaceRef.current;
      if (current?.id === workspace.id && connectionEpoch.current === epoch) {
        applyData(current, next, cache);
      }
    };
    mutationRef.current = true;
    setIsMutating(true);
    clearWorkspaceSnapshot(workspaceStorage(workspace), workspace.id);
    try {
      await action(workspace.id, publish);
    } finally {
      mutationRef.current = false;
      setIsMutating(false);
    }
  }

  async function runAnalysis(
    workspaceId: string,
    currentDocuments: WorkspaceData["documents"],
    publish: (next: WorkspaceData, cache?: boolean) => void,
  ) {
    setIsAnalyzing(true);
    setAnalysisError(null);
    try {
      const request = { apiBaseUrl, fetchImplementation: fetchFresh, workspaceId };
      const result = await analyzeWorkspace(request);
      const comparison = await getDocumentComparison(request).catch(() => null);
      publish({ documents: currentDocuments, concepts: result.concepts, graph: result.graph, comparison });
    } catch (error) {
      if (error instanceof WorkspaceRequestError && error.status === 404) {
        forgetCurrentWorkspace(workspaceId);
        reconnect();
        return;
      }
      setAnalysisError("Automatic analysis failed. Try re-analyzing.");
      // The document write can succeed even when re-analysis fails.
      const fresh = await fetchWorkspaceData(apiBaseUrl, workspaceId).catch(() => null);
      if (fresh) publish(fresh);
    } finally {
      setIsAnalyzing(false);
    }
  }

  async function handleFileUpload(file: File) {
    if (state.kind !== "ready" || mutationRef.current || !data) return;
    const dot = file.name.lastIndexOf(".");
    const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
    const maxBytes = 10 * 1024 * 1024;
    const allowedExtensions = [".pdf", ".docx", ".txt", ".md", ".csv"];

    if (!allowedExtensions.includes(ext) || file.size > maxBytes || data.documents.length >= 25) {
      if (fileInputRef.current) fileInputRef.current.value = "";
      if (!allowedExtensions.includes(ext)) {
        setUploadError(`Unsupported format '${ext || "unknown"}'. Allowed formats are PDF, DOCX, TXT, MD, and CSV.`);
      } else if (file.size > maxBytes) {
        const mbSize = (file.size / (1024 * 1024)).toFixed(1);
        setUploadError(`File is too large (${mbSize}MB). Maximum allowed document size is 10MB.`);
      } else {
        setUploadError("Workspace document limit reached (maximum 25 documents). Please remove an existing document first.");
      }
      return;
    }

    await mutate(async (workspaceId, publish) => {
      setIsUploading(true);
      setUploadError(null);
      try {
        const doc = await uploadDocument({ apiBaseUrl, fetchImplementation: window.fetch.bind(window), file, workspaceId });
        const currentDocuments = [doc, ...data.documents];
        publish({ ...data, documents: currentDocuments, comparison: null }, false);
        setIsDocumentsOpen(false);
        await runAnalysis(workspaceId, currentDocuments, publish);
      } catch (error) {
        setUploadError(error instanceof Error ? error.message : "Upload failed. Please try again.");
      } finally {
        if (fileInputRef.current) fileInputRef.current.value = "";
        setIsUploading(false);
      }
    });
  }

  async function handleDeleteDocument(documentId: string, event: React.MouseEvent) {
    event.stopPropagation();
    if (!data) return;
    await mutate(async (workspaceId, publish) => {
      setDeletingDocId(documentId);
      setUploadError(null);
      try {
        await deleteDocument({ apiBaseUrl, fetchImplementation: window.fetch.bind(window), workspaceId, documentId });
        const remaining = data.documents.filter((document) => document.id !== documentId);
        setActiveDocFilter((filter) => typeof filter === "object" && filter?.id === documentId ? null : filter);
        if (remaining.length === 0) {
          setActiveDocFilter(null);
          setAnalysisError(null);
          publish({ documents: [], concepts: [], graph: { nodes: [], edges: [] }, comparison: null });
          return;
        }
        publish({ ...data, documents: remaining, comparison: null }, false);
        await runAnalysis(workspaceId, remaining, publish);
      } catch {
        setUploadError("Could not delete document. Please try again.");
      } finally {
        setDeletingDocId(null);
      }
    });
  }

  async function handleMergeConcepts(sourceConceptId: string, targetConceptId: string) {
    await mutate(async (workspaceId, publish) => {
      await mergeConcepts({
        apiBaseUrl,
        fetchImplementation: window.fetch.bind(window),
        workspaceId,
        sourceConceptId,
        targetConceptId,
      });
      publish(await fetchWorkspaceData(apiBaseUrl, workspaceId));
    });
  }

  async function handleWorkspaceDeletion() {
    if (state.kind !== "ready" || mutationRef.current) return;
    if (!window.confirm("Delete this workspace, its documents, and its graph permanently?")) return;

    await mutate(async (workspaceId) => {
      setIsDeletingWorkspace(true);
      try {
        await deleteWorkspace({ apiBaseUrl, fetchImplementation: window.fetch.bind(window), workspaceId });
        forgetCurrentWorkspace(workspaceId);
        reconnect();
      } catch (error) {
        if (error instanceof WorkspaceRequestError && (error.status === 404 || error.status === 503)) {
          forgetCurrentWorkspace(workspaceId);
          if (error.status === 503) setUploadError("Workspace access ended. File cleanup will retry.");
          reconnect();
        } else {
          setUploadError("Workspace deletion failed. Please try again.");
        }
      } finally {
        setIsDeletingWorkspace(false);
      }
    });
  }

  if (state.kind === "loading") {
    return (
      <div className="workspace-loading-state">
        <div className="skeleton-header skeleton" />
        <div className="skeleton-grid">
          <div className="skeleton-sidebar skeleton" />
          <div className="skeleton-main skeleton" />
        </div>
        {isColdStarting ? (
          <div className="cold-start-banner">
            <div className="cold-start-header">
              <span className="cold-start-pulse-dot" />
              <p className="status status-cold-start">Waking up backend service…</p>
            </div>
            <p className="cold-start-subtext">
              Free cloud instances hibernate after 15 minutes of inactivity. Initial boot takes about 45 seconds — your workspace will load automatically.
            </p>
          </div>
        ) : (
          <p className="status">Preparing your private workspace…</p>
        )}
      </div>
    );
  }

  if (state.kind === "error") {
    return (
      <div className="workspace-error-state">
        <p className="status status-error">Workspace is unavailable. Check your connection and try again.</p>
        <button className="btn-quiet-action" onClick={reconnect} type="button">Retry</button>
      </div>
    );
  }

  const ws = state.workspace;
  const canEdit = state.kind === "ready" && !isMutating;
  const docCount = documents?.length ?? 0;
  const conceptCount = graph?.nodes.length ?? 0;
  const edgeCount = graph?.edges.length ?? 0;

  return (
    <div className="app-shell">
      {/* Hidden Global File Input */}
      <input
        accept=".pdf,.docx,.txt,.md,.csv,application/pdf,text/plain,text/markdown,text/csv,application/csv,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        disabled={!canEdit}
        id="document-upload"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) handleFileUpload(file);
        }}
        ref={fileInputRef}
        style={{ display: "none" }}
        type="file"
      />

      {/* COMPACT TOP BAR */}
      <header className="app-topbar">
        <div className="topbar-left">
          <span className="app-wordmark">Nodesh</span>
          <span className="topbar-divider" />
          <span className="topbar-meta workspace-id" title={`Workspace ID: ${ws.id}`}>
            Workspace {ws.id.slice(0, 8)}
          </span>
          <span className="topbar-bullet workspace-id">·</span>
          <span className="topbar-meta">
            {docCount} document{docCount === 1 ? "" : "s"}
          </span>
          <span className="topbar-bullet">·</span>
          <span className="topbar-meta">
            {conceptCount} concepts
          </span>
          <span className="topbar-bullet">·</span>
          <span className="topbar-meta">
            {edgeCount} connections
          </span>
          {isAnalyzing && <span className="topbar-status-pulse">Analyzing…</span>}
        </div>

        <div className="topbar-right">
          <button
            aria-controls="document-navigator"
            aria-expanded={isDocumentsOpen}
            className="btn-topbar-secondary mobile-documents-toggle"
            onClick={() => setIsDocumentsOpen((open) => !open)}
            type="button"
          >
            Documents <span className="count-pill">{docCount}</span>
          </button>
          {/* Graph Layout Mode Switcher */}
          <div aria-label="Graph layout mode" className="topbar-mode-toggle" role="group">
            <button
              className={`mode-btn${layoutMode === "force" ? " mode-btn-active" : ""}`}
              onClick={() => setLayoutMode("force")}
              title="Organic force-directed layout"
              type="button"
            >
              Organic
            </button>
            <button
              className={`mode-btn${layoutMode === "concentric" ? " mode-btn-active" : ""}`}
              onClick={() => setLayoutMode("concentric")}
              title="Concentric radial hub layout"
              type="button"
            >
              Concentric
            </button>
          </div>

          {/* Controls Toggle */}
          <button
            aria-expanded={isToolbarOpen}
            className={`btn-topbar-secondary${isToolbarOpen ? " btn-topbar-secondary-active" : ""}`}
            onClick={() => setIsToolbarOpen((prev) => !prev)}
            title="Toggle secondary graph controls and filters"
            type="button"
          >
            {isToolbarOpen ? "Hide controls" : "Controls"}
          </button>

          {/* Primary Action */}
          <button
            className="btn-primary-action"
            disabled={!canEdit}
            onClick={() => fileInputRef.current?.click()}
            type="button"
          >
            {isUploading ? "Uploading…" : "+ Add document"}
          </button>
        </div>
      </header>

      {state.kind === "reconnecting" && (
        <div className="workspace-connection-status" role="status">
          <span>{connectionError ? "Workspace connection lost." : "Reconnecting…"}</span>
          {connectionError && <button className="btn-quiet-action" onClick={reconnect} type="button">Retry</button>}
        </div>
      )}

      {!isDocumentsOpen && (uploadError || analysisError) && (
        <p className="mobile-workspace-error" role="alert">{uploadError || analysisError}</p>
      )}

      {/* MAIN APPLICATION WORKSPACE */}
      <div className="app-body">
        {isDocumentsOpen && (
          <button
            aria-label="Close documents"
            className="mobile-documents-backdrop"
            onClick={() => setIsDocumentsOpen(false)}
            type="button"
          />
        )}
        {/* FOCUSED DOCUMENT NAVIGATOR (Left Column) */}
        <nav aria-label="Document navigator" className={`doc-navigator${isDocumentsOpen ? " doc-navigator-open" : ""}`} id="document-navigator">
          <div className="navigator-header">
            <div className="navigator-title-row">
              <span className="navigator-title">Documents</span>
              <span className="count-pill">{docCount}</span>
            </div>
            <button
              aria-label="Close document navigator"
              className="inspector-close mobile-documents-close"
              onClick={() => setIsDocumentsOpen(false)}
              type="button"
            >×</button>
            {documents && documents.length >= 2 && (
              <button
                className="btn-nav-compare"
                onClick={() => setIsComparisonOpen(true)}
                title="Compare concepts across documents"
                type="button"
              >
                Compare
              </button>
            )}
          </div>

          {uploadError && <p className="nav-error-banner">{uploadError}</p>}

          {/* When documents exist: clean, quiet list without giant upload box */}
          {documents === null ? (
            <div className="skeleton-doc skeleton" />
          ) : documents.length === 0 ? (
            <div
              className={`doc-empty-state${isDragOver ? " doc-empty-state-active" : ""}`}
              onClick={() => fileInputRef.current?.click()}
              onDragLeave={() => setIsDragOver(false)}
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragOver(true);
              }}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragOver(false);
                const file = e.dataTransfer.files?.[0];
                if (file) handleFileUpload(file);
              }}
              role="button"
              tabIndex={0}
            >
              <div className="empty-state-icon">
                <svg fill="none" height="24" stroke="currentColor" strokeWidth="1.5" viewBox="0 0 24 24" width="24">
                  <path d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </div>
              <p className="empty-state-title">No documents added</p>
              <p className="empty-state-desc">
                Drop PDF, DOCX, TXT, MD, or CSV files here to begin mapping concepts.
              </p>
              <span className="empty-state-btn">Browse files</span>
            </div>
          ) : (
            <div className="navigator-content">
              {/* Document List */}
              <ul className="doc-list">
                {documents.map((doc) => {
                  const isFiltered =
                    activeDocFilter !== null &&
                    typeof activeDocFilter === "object" &&
                    activeDocFilter.id === doc.id;
                  return (
                    <li
                      className={`doc-item${isFiltered ? " doc-item-filtered" : ""}`}
                      key={doc.id}
                      onClick={() => {
                        setActiveDocFilter((prev) =>
                          prev !== null && typeof prev === "object" && prev.id === doc.id
                            ? null
                            : { id: doc.id, name: doc.original_filename },
                        );
                        setIsDocumentsOpen(false);
                      }}
                      role="button"
                      tabIndex={0}
                      title="Click to isolate concepts from this document"
                    >
                      <div className="doc-item-body">
                        <div className="doc-item-title-row">
                          <span className={`doc-format-tag doc-format-${getFileFormat(doc.original_filename)}`}>
                            {getFileFormat(doc.original_filename).toUpperCase()}
                          </span>
                          <span className="doc-item-name">{doc.original_filename}</span>
                        </div>
                        <div className="doc-item-meta">
                          <span>{humanSize(doc.size_bytes)}</span>
                          <span className="meta-bullet">·</span>
                          <span>{relativeTime(doc.created_at)}</span>
                        </div>
                      </div>
                      <button
                        aria-label={`Delete ${doc.original_filename}`}
                        className="btn-doc-delete"
                        disabled={!canEdit}
                        onClick={(e) => handleDeleteDocument(doc.id, e)}
                        title="Delete document"
                        type="button"
                      >
                        {deletingDocId === doc.id ? "…" : "×"}
                      </button>
                    </li>
                  );
                })}
              </ul>

              {/* Document Filtering Bar */}
              {documents.length >= 2 && (
                <div className="doc-filter-bar">
                  <span className="doc-filter-label">Filter canvas:</span>
                  <div className="doc-filter-chips">
                    <button
                      className={`doc-chip${activeDocFilter === null ? " doc-chip-active" : ""}`}
                      onClick={() => setActiveDocFilter(null)}
                      type="button"
                    >
                      All
                    </button>
                    {comparison && comparison.shared_concepts && comparison.shared_concepts.length > 0 && (
                      <button
                        className={`doc-chip${activeDocFilter === "shared" ? " doc-chip-active" : ""}`}
                        onClick={() => setActiveDocFilter((prev) => (prev === "shared" ? null : "shared"))}
                        title="Highlight concepts shared across multiple documents"
                        type="button"
                      >
                        Shared ({comparison.shared_concepts.length})
                      </button>
                    )}
                  </div>
                </div>
              )}

              {/* Compact drop target strip at bottom of list */}
              <div
                className={`compact-drop-strip${isDragOver ? " compact-drop-strip-active" : ""}`}
                onClick={() => fileInputRef.current?.click()}
                onDragLeave={() => setIsDragOver(false)}
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragOver(true);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  setIsDragOver(false);
                  const file = e.dataTransfer.files?.[0];
                  if (file) handleFileUpload(file);
                }}
                role="button"
                tabIndex={0}
              >
                <span>{isUploading ? "Extracting concepts…" : "+ Drop or click to add files"}</span>
              </div>
            </div>
          )}

          {/* Quiet Workspace Footer */}
          <div className="navigator-footer">
            {analysisError && <p className="nav-error-banner">{analysisError}</p>}
            <button
              className="btn-quiet-action"
              disabled={!canEdit || !documents?.length}
              onClick={() => {
                if (documents) void mutate((id, publish) => runAnalysis(id, documents, publish));
              }}
              type="button"
            >
              {isAnalyzing ? "Re-analyzing…" : "Re-analyze workspace"}
            </button>
            <button
              className="btn-quiet-danger"
              disabled={!canEdit}
              onClick={handleWorkspaceDeletion}
              type="button"
            >
              {isDeletingWorkspace ? "Deleting…" : "Delete workspace"}
            </button>
          </div>
        </nav>

        {/* DOMINANT GRAPH CANVAS WITH CONTEXTUAL INSPECTOR */}
        <main aria-label="Knowledge graph surface" className="graph-surface-panel">
          {graph === null ? (
            <div className="graph-loading-state">
              <div className="skeleton-graph skeleton" />
            </div>
          ) : (
            <KnowledgeGraphView
              activeDocumentFilter={activeDocFilter}
              apiBaseUrl={state.kind === "ready" ? apiBaseUrl : undefined}
              concepts={concepts ?? []}
              graph={graph}
              isToolbarOpen={isToolbarOpen}
              layoutMode={layoutMode}
              onClearDocumentFilter={() => setActiveDocFilter(null)}
              onLayoutModeChange={(m) => setLayoutMode(m)}
              onToggleToolbar={() => setIsToolbarOpen((prev) => !prev)}
              onMergeConcepts={canEdit ? handleMergeConcepts : undefined}
              workspaceId={ws.id}
            />
          )}
        </main>
      </div>

      {/* Multi-Document Comparison Modal */}
      {isComparisonOpen && comparison && (
        <div className="modal-backdrop" onClick={() => setIsComparisonOpen(false)}>
          <div className="comparison-modal" onClick={(e) => e.stopPropagation()}>
            <div className="comparison-modal-header">
              <h3>Document Comparison</h3>
              <button
                className="inspector-close"
                onClick={() => setIsComparisonOpen(false)}
                type="button"
              >
                ×
              </button>
            </div>

            <div className="comparison-modal-body">
              {/* Pairwise Overlap Breakdown */}
              {comparison.pairwise_overlap && comparison.pairwise_overlap.length > 0 && (
                <div className="comparison-section">
                  <h4>Document Pair Similarity (Jaccard Overlap)</h4>
                  <div className="overlap-cards">
                    {comparison.pairwise_overlap.map((pair, idx) => (
                      <div className="overlap-card" key={idx}>
                        <div className="overlap-card-title">
                          <span>
                            {pair.doc_a_name} ↔ {pair.doc_b_name}
                          </span>
                          <span className="overlap-jaccard">
                            {Math.round(pair.jaccard_similarity * 100)}% match
                          </span>
                        </div>
                        <span className="overlap-shared-list">
                          {pair.shared_concept_count} shared concept
                          {pair.shared_concept_count === 1 ? "" : "s"}:{" "}
                          {pair.shared_concepts.slice(0, 4).join(", ")}
                          {pair.shared_concepts.length > 4 ? "…" : ""}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Shared Concepts */}
              <div className="comparison-section">
                <h4>
                  Shared Concepts Across Documents ({comparison.shared_concepts?.length ?? 0})
                </h4>
                {!comparison.shared_concepts || comparison.shared_concepts.length === 0 ? (
                  <p className="document-empty">No shared concepts found across documents yet.</p>
                ) : (
                  <div className="shared-concept-tags">
                    {comparison.shared_concepts.map((sc) => (
                      <span
                        className="shared-concept-tag"
                        key={sc.id}
                        title={`Appears in: ${sc.document_names.join(", ")} (${sc.total_occurrences} mentions)`}
                      >
                        {sc.name} <small>({sc.document_count} docs)</small>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* Unique concepts per document */}
              {comparison.documents && comparison.documents.length > 0 && (
                <div className="comparison-section">
                  <h4>Distinct Concepts by Document</h4>
                  <div className="overlap-cards">
                    {comparison.documents.map((doc) => (
                      <div className="doc-breakdown-card" key={doc.document_id}>
                        <span className="doc-breakdown-title">{doc.filename}</span>
                        <small className="mention-stat">
                          {doc.total_concepts} total concepts · {doc.unique_concept_count} unique to this document
                        </small>
                        <div className="shared-concept-tags" style={{ marginTop: "0.3rem" }}>
                          {doc.unique_concepts.length === 0 ? (
                            <span className="document-empty" style={{ fontSize: "0.7rem" }}>
                              All concepts in this document are shared with others.
                            </span>
                          ) : (
                            doc.unique_concepts.map((cName, idx) => (
                              <span className="unique-tag" key={idx}>
                                {cName}
                              </span>
                            ))
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
