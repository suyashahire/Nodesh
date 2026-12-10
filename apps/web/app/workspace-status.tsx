"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { cancelAnalysisRun, getLatestAnalysisRun, submitAnalysisRun, type AnalysisRun, type UploadChanges } from "../lib/analyze";
import { listConcepts, mergeConcepts } from "../lib/concepts";
import { deleteDocument, documentSourceUrl, getDocumentComparison, listDocuments, uploadDocument, type CsvHeaderMode, type StoredDocument } from "../lib/documents";
import { getKnowledgeGraph } from "../lib/graph";
import {
  applyGraphEdit, getGraphEditState, undoGraphEdit, type EditTarget, type GraphEditAction,
  type GraphEditPreview, type GraphEditState,
} from "../lib/graph-edits";
import {
  createPageLeaseId,
  deleteWorkspace,
  openSampleWorkspace,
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
import { ComparisonDialog } from "./comparison-dialog";
import { PassageSearch } from "./passage-search";
import { UploadChangesNotice } from "./upload-changes";
import { CsvUploadDialog, DocumentOutlineDialog, PasteTextDialog } from "./document-tools";
import { GraphEditDialog, UndoGraphEditDialog } from "./graph-edit-dialog";
import { WorkspaceFiles } from "./workspace-files";
import type { SectionEvidence } from "../lib/source";

type WorkspaceState =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; workspace: Workspace }
  | { kind: "reconnecting"; workspace: Workspace };

const fetchFresh: typeof fetch = (input, init) => window.fetch(input, { ...init, cache: "no-store" });

const ANALYSIS_STAGES = {
  preparing: "Preparing documents…",
  ranking: "Ranking concepts and relationships…",
  publishing: "Publishing the updated graph…",
};

function analysisStatus(run: AnalysisRun | null): string | null {
  switch (run?.status) {
    case "queued": return run.attempts ? "Analysis queued for retry…" : "Analysis queued…";
    case "running": return ANALYSIS_STAGES[run.stage ?? "preparing"];
    case "succeeded": return "Analysis complete";
    case "cancelled": return "Analysis cancelled";
    case "superseded": return "Workspace changed during analysis";
    default: return null;
  }
}

async function fetchWorkspaceData(apiBaseUrl: string, workspaceId: string, signal?: AbortSignal): Promise<WorkspaceData> {
  const fetchImplementation: typeof fetch = (input, init) => fetchFresh(input, { ...init, signal });
  const request = { apiBaseUrl, fetchImplementation, workspaceId };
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

function ocrSummary(document: StoredDocument): string | null {
  const coverage = document.ocr_coverage;
  if (!coverage) return null;
  const native = (document.pages_with_text ?? 0) - coverage.readable;
  const unreadable = (document.pages_processed ?? 0) - (document.pages_with_text ?? 0);
  return [native > 0 ? `${native} native` : null, `${coverage.readable} OCR`,
    unreadable > 0 ? `${unreadable} unreadable` : null,
    !coverage.available ? "OCR unavailable" : null,
    coverage.skipped ? `${coverage.skipped} OCR skipped` : null,
    coverage.timed_out ? `${coverage.timed_out} timed out` : null].filter(Boolean).join(" · ");
}

export function WorkspaceStatus() {
  const [state, setState] = useState<WorkspaceState>({ kind: "loading" });
  const [data, setData] = useState<WorkspaceData | null>(null);
  const [connectionError, setConnectionError] = useState(false);
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [isMutating, setIsMutating] = useState(false);
  const [isOpeningSample, setIsOpeningSample] = useState(false);
  const [sampleError, setSampleError] = useState(false);
  const sampleRequestRef = useRef<AbortController | null>(null);
  const importedWorkspaceRef = useRef<Workspace | null>(null);
  const workspaceRef = useRef<Workspace | null>(null);
  const dataRef = useRef<WorkspaceData | null>(null);
  const leaseIdRef = useRef<string | null>(null);
  const connectionEpoch = useRef(0);
  const mutationRef = useRef(false);
  const documents = data?.documents ?? null;
  const concepts = data?.concepts ?? null;
  const graph = data?.graph ?? null;
  const comparison = data?.comparison ?? null;
  const [graphEditTarget, setGraphEditTarget] = useState<EditTarget | null>(null);
  const [graphEditHistory, setGraphEditHistory] = useState<{ workspaceId: string; history: GraphEditState } | null>(null);
  const [undoTarget, setUndoTarget] = useState<GraphEditState | null>(null);
  const [graphEditNotice, setGraphEditNotice] = useState("");
  const [isWorkspaceFilesOpen, setIsWorkspaceFilesOpen] = useState(false);
  const [isComparisonOpen, setIsComparisonOpen] = useState(false);
  const [comparisonRelationshipId, setComparisonRelationshipId] = useState<string>();
  const [uploadChanges, setUploadChanges] = useState<UploadChanges | null>(null);
  const [isPassageSearchOpen, setIsPassageSearchOpen] = useState(false);
  const [isPasteOpen, setIsPasteOpen] = useState(false);
  const [outlineDocument, setOutlineDocument] = useState<StoredDocument | null>(null);
  const [sectionFocus, setSectionFocus] = useState<(SectionEvidence & { key: string; title: string }) | null>(null);
  const scopedGraph = useMemo(() => {
    if (!graph || !sectionFocus) return graph;
    const concepts = new Set(sectionFocus.concept_ids);
    const relationships = new Set(sectionFocus.relationship_ids);
    return {
      nodes: graph.nodes.filter((node) => concepts.has(node.id)),
      edges: graph.edges.filter((edge) => relationships.has(edge.id) && concepts.has(edge.source) && concepts.has(edge.target)),
    };
  }, [graph, sectionFocus]);
  const [requestedConceptId, setRequestedConceptId] = useState<string | null>(null);
  const clearConceptRequest = useCallback(() => setRequestedConceptId(null), []);
  const [activeDocFilter, setActiveDocFilter] = useState<{ id: string; name: string } | "shared" | null>(null);

  const [layoutMode, setLayoutMode] = useState<"force" | "concentric">("force");
  const [isToolbarOpen, setIsToolbarOpen] = useState(true);
  const [isDocumentsOpen, setIsDocumentsOpen] = useState(false);
  const documentsToggleRef = useRef<HTMLButtonElement>(null);
  const documentsCloseRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const narrow = window.matchMedia?.("(max-width: 900px)");
    if (narrow?.matches) setIsToolbarOpen(false);
    function closeOnDesktop(event: MediaQueryListEvent) {
      if (!event.matches) setIsDocumentsOpen(false);
    }
    narrow?.addEventListener?.("change", closeOnDesktop);
    return () => narrow?.removeEventListener?.("change", closeOnDesktop);
  }, []);

  useEffect(() => {
    if (!isDocumentsOpen) return;
    const toggle = documentsToggleRef.current;
    documentsCloseRef.current?.focus();
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.stopPropagation();
        setIsDocumentsOpen(false);
      }
    }
    window.addEventListener("keydown", closeOnEscape, true);
    return () => {
      window.removeEventListener("keydown", closeOnEscape, true);
      toggle?.focus();
    };
  }, [isDocumentsOpen]);

  const [uploadError, setUploadError] = useState<string | null>(null);
  const [pendingCsv, setPendingCsv] = useState<File | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [analysisRun, setAnalysisRun] = useState<AnalysisRun | null>(null);
  const [analysisPollVersion, setAnalysisPollVersion] = useState(0);
  const [isCancellingAnalysis, setIsCancellingAnalysis] = useState(false);
  const lastAppliedRunId = useRef<string | null>(null);
  const isAnalyzing = analysisRun?.status === "queued" || analysisRun?.status === "running";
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
    setSectionFocus(null);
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
      setComparisonRelationshipId(undefined);
      setUploadChanges(null);
      setGraphEditTarget(null);
      setGraphEditHistory(null);
      setUndoTarget(null);
      setGraphEditNotice("");
      setIsWorkspaceFilesOpen(false);
      setIsPassageSearchOpen(false);
      setIsPasteOpen(false);
      setPendingCsv(null);
      setOutlineDocument(null);
      setSectionFocus(null);
      setRequestedConceptId(null);
      setActiveDocFilter(null);
      setAnalysisError(null);
      lastAppliedRunId.current = null;
      setAnalysisRun(null);
    }
  }, []);

  const reconnect = useCallback(() => {
    sampleRequestRef.current?.abort();
    setGraphEditTarget(null);
    setUndoTarget(null);
    setIsWorkspaceFilesOpen(false);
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
        workspace = importedWorkspaceRef.current ?? await resumeOrCreateWorkspace({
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
        if (importedWorkspaceRef.current?.id === workspace.id) importedWorkspaceRef.current = null;
        setConnectionError(false);
        setState({ kind: "ready", workspace });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (workspace && error instanceof WorkspaceRequestError && error.status === 404) {
          if (importedWorkspaceRef.current?.id === workspace.id) importedWorkspaceRef.current = null;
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
      sampleRequestRef.current?.abort();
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
      sampleRequestRef.current?.abort();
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

  const analysisWorkspaceId = state.kind === "ready" ? state.workspace.id : null;
  useEffect(() => {
    if (!analysisWorkspaceId || isMutating) return;
    const controller = new AbortController();
    void getGraphEditState(apiBaseUrl, analysisWorkspaceId, controller.signal)
      .then((history) => {
        if (!controller.signal.aborted && typeof history?.graph_revision === "number") {
          setGraphEditHistory({ workspaceId: analysisWorkspaceId, history });
        }
      }).catch(() => {});
    return () => controller.abort();
  }, [analysisWorkspaceId, apiBaseUrl, graph, isMutating]);

  useEffect(() => {
    if (!analysisWorkspaceId || isMutating) return;
    const controller = new AbortController();
    const epoch = connectionEpoch.current;
    let timer: number | undefined;
    const canApply = () => !controller.signal.aborted && !mutationRef.current && connectionEpoch.current === epoch;

    async function poll(workspaceId: string) {
      try {
        const run = await getLatestAnalysisRun(apiBaseUrl, workspaceId, controller.signal);
        if (!canApply()) return;
        if (run?.status === "succeeded" && lastAppliedRunId.current !== run.id) {
          const fresh = await fetchWorkspaceData(apiBaseUrl, workspaceId, controller.signal);
          if (!canApply() || workspaceRef.current?.id !== workspaceId) return;
          applyData(workspaceRef.current, fresh);
          setUploadChanges(run.upload_changes);
          lastAppliedRunId.current = run.id;
        }
        setAnalysisRun(run);
        setAnalysisError((current) => run
          ? (run.status === "failed" ? run.error ?? "Analysis failed. You can retry it." : null)
          : (current === "Could not check analysis progress. Retrying…" ? null : current));
        if (run?.status === "queued" || run?.status === "running") {
          timer = window.setTimeout(() => void poll(workspaceId), 1000);
        }
      } catch (error) {
        if (canApply() && !(error instanceof WorkspaceRequestError && error.status === 404)) {
          setAnalysisError("Could not check analysis progress. Retrying…");
          timer = window.setTimeout(() => void poll(workspaceId), 3000);
        }
      }
    }

    void poll(analysisWorkspaceId);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [analysisPollVersion, analysisWorkspaceId, apiBaseUrl, applyData, isMutating]);

  async function mutate(
    action: (
      workspaceId: string,
      publish: (next: WorkspaceData, cache?: boolean) => void,
    ) => Promise<void>,
    { preserveSnapshot = false }: { preserveSnapshot?: boolean } = {},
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
    setUploadChanges(null);
    if (!preserveSnapshot) clearWorkspaceSnapshot(workspaceStorage(workspace), workspace.id);
    try {
      await action(workspace.id, publish);
    } finally {
      mutationRef.current = false;
      setIsMutating(false);
      setAnalysisPollVersion((version) => version + 1);
    }
  }

  async function queueAnalysis(workspaceId: string, uploadedDocumentId?: string) {
    setAnalysisError(null);
    const epoch = connectionEpoch.current;
    try {
      const run = await submitAnalysisRun(apiBaseUrl, workspaceId, uploadedDocumentId);
      if (connectionEpoch.current !== epoch || workspaceRef.current?.id !== workspaceId) return;
      setAnalysisRun(run);
    } catch {
      if (connectionEpoch.current === epoch) setAnalysisError("Could not queue analysis. Try re-analyzing.");
    }
  }

  async function stopCurrentAnalysis() {
    if (!analysisWorkspaceId || !analysisRun || !isAnalyzing || isCancellingAnalysis) return;
    setIsCancellingAnalysis(true);
    try {
      const run = await cancelAnalysisRun(apiBaseUrl, analysisWorkspaceId, analysisRun.id);
      setAnalysisRun((current) => current?.id === run.id ? run : current);
      setAnalysisPollVersion((version) => version + 1);
    } catch {
      setAnalysisError("Could not cancel analysis. Try again.");
    } finally {
      setIsCancellingAnalysis(false);
    }
  }

  async function handleFileUpload(file: File, csvHeaderMode?: CsvHeaderMode) {
    if (state.kind !== "ready" || mutationRef.current || !data) return;
    const dot = file.name.lastIndexOf(".");
    const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
    const maxBytes = 10 * 1024 * 1024;
    const allowedExtensions = [".pdf", ".docx", ".txt", ".md", ".csv", ".png", ".jpg", ".jpeg"];

    if (!allowedExtensions.includes(ext) || file.size > maxBytes || data.documents.length >= 25) {
      if (fileInputRef.current) fileInputRef.current.value = "";
      if (!allowedExtensions.includes(ext)) {
        setUploadError(`Unsupported format '${ext || "unknown"}'. Allowed formats are PDF, DOCX, TXT, MD, CSV, PNG, and JPEG.`);
      } else if (file.size > maxBytes) {
        const mbSize = (file.size / (1024 * 1024)).toFixed(1);
        setUploadError(`File is too large (${mbSize}MB). Maximum allowed document size is 10MB.`);
      } else {
        setUploadError("Workspace document limit reached (maximum 25 documents). Please remove an existing document first.");
      }
      return;
    }
    if (ext === ".csv" && !csvHeaderMode) {
      if (fileInputRef.current) fileInputRef.current.value = "";
      setPendingCsv(file);
      return;
    }

    await mutate(async (workspaceId, publish) => {
      setIsUploading(true);
      setUploadError(null);
      try {
        const doc = await uploadDocument({ apiBaseUrl, fetchImplementation: window.fetch.bind(window), file, workspaceId,
          autoAnalyze: true, requestId: createPageLeaseId(), csvHeaderMode });
        const currentDocuments = [doc, ...data.documents.filter((item) => item.id !== doc.id)];
        publish({ ...data, documents: currentDocuments });
        setIsDocumentsOpen(false);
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
        const fresh = await fetchWorkspaceData(apiBaseUrl, workspaceId).catch(() => null);
        publish(fresh ?? { documents: remaining, concepts: [], graph: { nodes: [], edges: [] }, comparison: null });
        await queueAnalysis(workspaceId);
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

  async function updateGraphEdit(request: (workspaceId: string) => Promise<GraphEditState>) {
    setGraphEditNotice("");
    await mutate(async (workspaceId, publish) => {
      const epoch = connectionEpoch.current;
      const current = () => workspaceRef.current?.id === workspaceId && connectionEpoch.current === epoch;
      const history = await request(workspaceId);
      if (!current()) return;
      setGraphEditTarget(null);
      setUndoTarget(null);
      try {
        publish(await fetchWorkspaceData(apiBaseUrl, workspaceId));
        if (current()) setGraphEditHistory({ workspaceId, history });
      } catch {
        if (current()) {
          setGraphEditNotice("Graph edit saved. Refresh to see the updated graph.");
        }
      }
    });
  }

  function handleGraphEdit(action: GraphEditAction, preview: GraphEditPreview) {
    return updateGraphEdit((workspaceId) => applyGraphEdit(apiBaseUrl, workspaceId, action, preview));
  }

  function handleGraphUndo(history: GraphEditState) {
    return updateGraphEdit((workspaceId) => undoGraphEdit(apiBaseUrl, workspaceId, history));
  }

  function openImportedWorkspace(workspace: Workspace) {
    const previous = workspaceRef.current;
    const leaseId = leaseIdRef.current;
    if (previous) {
      if (leaseId) releaseWorkspaceLease(apiBaseUrl, previous.id, leaseId);
      forgetCurrentWorkspace(previous.id);
    }
    importedWorkspaceRef.current = workspace;
    workspaceStorage(workspace).setItem(WORKSPACE_STORAGE_KEY, workspace.id);
    reconnect();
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

  async function handleOpenSample() {
    if (state.kind !== "ready" || mutationRef.current || dataRef.current?.documents.length !== 0) return;
    const previous = state.workspace;
    const previousLeaseId = leaseIdRef.current;
    const epoch = connectionEpoch.current;
    const controller = new AbortController();
    const leaseId = createPageLeaseId();
    let sample: Workspace | undefined;

    mutationRef.current = true;
    sampleRequestRef.current = controller;
    setIsMutating(true);
    setIsOpeningSample(true);
    setSampleError(false);

    try {
      sample = await openSampleWorkspace(apiBaseUrl, controller.signal);
      sample = await renewWorkspaceLease(apiBaseUrl, sample.id, leaseId, "resume", controller.signal);
      const fresh = await fetchWorkspaceData(apiBaseUrl, sample.id, controller.signal);
      if (controller.signal.aborted || connectionEpoch.current !== epoch) return;

      const storage = safeStorage("sessionStorage");
      forgetWorkspace(storage, previous.id);
      forgetWorkspace(safeStorage("localStorage"), previous.id);
      storage.setItem(WORKSPACE_STORAGE_KEY, sample.id);
      workspaceRef.current = sample;
      leaseIdRef.current = leaseId;
      setUploadError(null);
      setAnalysisError(null);
      setGraphEditNotice("");
      setIsDocumentsOpen(false);
      applyData(sample, fresh);
      setState({ kind: "ready", workspace: sample });
      if (previousLeaseId) releaseWorkspaceLease(apiBaseUrl, previous.id, previousLeaseId);
    } catch {
      if (!controller.signal.aborted && connectionEpoch.current === epoch) setSampleError(true);
    } finally {
      if (sample && workspaceRef.current?.id !== sample.id) {
        releaseWorkspaceLease(apiBaseUrl, sample.id, leaseId);
      }
      sampleRequestRef.current = null;
      mutationRef.current = false;
      setIsMutating(false);
      setIsOpeningSample(false);
    }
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
  const editHistory = graphEditHistory?.workspaceId === ws.id ? graphEditHistory.history : null;
  const runStatus = analysisStatus(analysisRun);
  const changedDocument = documents?.find((document) => document.id === uploadChanges?.document_id);

  function openComparison(relationshipId?: string) {
    setComparisonRelationshipId(relationshipId);
    setIsDocumentsOpen(false);
    setIsComparisonOpen(true);
  }
  const docCount = documents?.length ?? 0;
  const conceptCount = graph?.nodes.length ?? 0;
  const edgeCount = graph?.edges.length ?? 0;

  return (
    <div className="app-shell">
      {/* Hidden Global File Input */}
      <input
        accept=".pdf,.docx,.txt,.md,.csv,.png,.jpg,.jpeg,application/pdf,text/plain,text/markdown,text/csv,application/csv,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/png,image/jpeg"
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
        </div>

        <div className="topbar-right">
          <button
            aria-controls="document-navigator"
            aria-expanded={isDocumentsOpen}
            className="btn-topbar-secondary mobile-documents-toggle"
            ref={documentsToggleRef}
            onClick={() => setIsDocumentsOpen((open) => !open)}
            type="button"
          >
            Documents <span className="count-pill">{docCount}</span>
          </button>
          {docCount > 0 && (
            <button aria-haspopup="dialog" className="btn-topbar-secondary" disabled={!canEdit}
              onClick={() => {
                setIsDocumentsOpen(false);
                setIsPassageSearchOpen(true);
              }} type="button">
              Find text
            </button>
          )}
          {editHistory?.latest && (
            <button aria-haspopup="dialog" className="btn-topbar-secondary" disabled={!canEdit || Boolean(graphEditNotice)}
              onClick={() => setUndoTarget(editHistory)} type="button">Undo graph edit</button>
          )}
          <button aria-haspopup="dialog" className="btn-topbar-secondary" disabled={!canEdit}
            onClick={() => {
              setIsDocumentsOpen(false);
              setIsWorkspaceFilesOpen(true);
            }} type="button">Workspace files</button>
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

      {state.kind === "ready" && runStatus && (
        <div className="workspace-connection-status">
          <span role="status">{runStatus}</span>
          {isAnalyzing && (
            <button className="btn-quiet-action" disabled={isCancellingAnalysis} type="button" onClick={stopCurrentAnalysis}>
              {isCancellingAnalysis ? "Cancelling…" : "Cancel analysis"}
            </button>
          )}
        </div>
      )}
      {state.kind === "ready" && graphEditNotice && (
        <div className="workspace-connection-status" role="status">
          <span>{graphEditNotice}</span>
          <button className="btn-quiet-action" type="button" onClick={() => {
            setGraphEditNotice("");
            reconnect();
          }}>Refresh</button>
        </div>
      )}

      {state.kind === "ready" && uploadChanges && changedDocument && graph && (
        <UploadChangesNotice changes={uploadChanges} filename={changedDocument.original_filename} graph={graph}
          onDismiss={() => setUploadChanges(null)} />
      )}

      {sectionFocus && (
        <div className="workspace-connection-status">
          <span>Section · {sectionFocus.title}</span>
          <button className="btn-quiet-action" type="button" onClick={() => setSectionFocus(null)}>Show full graph</button>
        </div>
      )}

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
              ref={documentsCloseRef}
              onClick={() => setIsDocumentsOpen(false)}
              type="button"
            >×</button>
            {documents && documents.length >= 2 && (
              <button
                aria-haspopup="dialog"
                className="btn-nav-compare"
                disabled={!canEdit}
                onClick={() => openComparison()}
                title="Compare evidence across documents"
                type="button"
              >
                Compare
              </button>
            )}
          </div>

          {uploadError && <p className="nav-error-banner">{uploadError}</p>}
          <div className="navigator-source-actions">
            <button className="btn-quiet-action" disabled={!canEdit} type="button" onClick={() => setIsPasteOpen(true)}>
              Paste text
            </button>
          </div>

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
                  const format = getFileFormat(doc.original_filename);
                  const ocr = ocrSummary(doc);
                  const image = doc.media_type === "image/png" || doc.media_type === "image/jpeg";
                  const isFiltered =
                    activeDocFilter !== null &&
                    typeof activeDocFilter === "object" &&
                    activeDocFilter.id === doc.id;
                  return (
                    <li
                      className={`doc-item${isFiltered ? " doc-item-filtered" : ""}`}
                      key={doc.id}
                    >
                      <div className="doc-item-body">
                        <button aria-label={`Filter graph by ${doc.original_filename}`} aria-pressed={isFiltered}
                          className="doc-item-filter" type="button" onClick={() => {
                            setSectionFocus(null);
                            setActiveDocFilter((prev) =>
                              prev !== null && typeof prev === "object" && prev.id === doc.id
                                ? null
                                : { id: doc.id, name: doc.original_filename },
                            );
                            setIsDocumentsOpen(false);
                          }}>
                          <span className="doc-item-title-row">
                            <span className={`doc-format-tag doc-format-${format}`}>{format.toUpperCase()}</span>
                            <span className="doc-item-name">{doc.original_filename}</span>
                          </span>
                          <span className="doc-item-meta">
                            <span>{humanSize(doc.size_bytes)}</span>
                            <span className="meta-bullet">·</span>
                            <span>{relativeTime(doc.created_at)}</span>
                          </span>
                          {doc.page_count != null && (
                            <span className="doc-item-meta">
                              {image ? "Image processed" : `${doc.pages_processed} of ${doc.page_count} pages processed`}
                              {doc.pages_with_text != null && doc.pages_with_text < (doc.pages_processed ?? 0)
                                && ` · ${doc.pages_with_text} with text`}
                            </span>
                          )}
                          {doc.extraction_truncated && <span className="doc-item-meta"
                            title="Search and graph results cover the extracted portion.">Partial extraction</span>}
                          {ocr && <span className="doc-item-meta">{ocr}</span>}
                        </button>
                        <div className="source-passage-actions">
                          {["pdf", "docx", "md"].includes(format) && (
                            <button className="btn-quiet-action" disabled={!canEdit} type="button"
                              aria-label={`Outline for ${doc.original_filename}`} onClick={() => setOutlineDocument(doc)}>Outline</button>
                          )}
                          {image && doc.has_original !== false && <a href={documentSourceUrl(apiBaseUrl, ws.id, doc.id)} className="btn-quiet-action"
                            target="_blank" rel="noreferrer">Open image</a>}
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
              <button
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
                type="button"
              >
                <span>{isUploading ? "Extracting concepts…" : "+ Drop or click to add files"}</span>
              </button>
            </div>
          )}

          {/* Quiet Workspace Footer */}
          <div className="navigator-footer">
            {analysisError && <p className="nav-error-banner">{analysisError}</p>}
            <button
              className="btn-quiet-action"
              disabled={!canEdit || !documents?.length || isAnalyzing}
              onClick={() => {
                const retryDocument = analysisRun?.status === "failed" ? analysisRun.uploaded_document_id ?? undefined : undefined;
                if (documents) void mutate((id) => queueAnalysis(id, retryDocument), { preserveSnapshot: true });
              }}
              type="button"
            >
              {analysisRun?.status === "failed" ? "Retry analysis" : "Re-analyze workspace"}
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
        <main aria-label="Knowledge graph surface" className="graph-surface-panel" inert={isDocumentsOpen}>
          {scopedGraph === null ? (
            <div className="graph-loading-state">
              <div className="skeleton-graph skeleton" />
            </div>
          ) : sectionFocus && !scopedGraph.nodes.length ? (
            <div className="graph-empty-state"><p className="empty-title">No graph evidence in this section.</p></div>
          ) : (
            <KnowledgeGraphView
              activeDocumentFilter={activeDocFilter}
              apiBaseUrl={state.kind === "ready" ? apiBaseUrl : undefined}
              concepts={concepts ?? []}
              emptyAction={documents?.length === 0 && (
                <>
                  <button className="btn-quiet-action" disabled={!canEdit}
                    onClick={handleOpenSample} type="button">
                    {isOpeningSample ? "Opening sample…" : "Try a sample workspace"}
                  </button>
                  {sampleError && <span className="empty-subtitle" role="alert">Sample workspace could not be opened. Try again.</span>}
                </>
              )}
              graph={scopedGraph}
              isToolbarOpen={isToolbarOpen}
              key={`${ws.id}/${sectionFocus?.key ?? "full"}`}
              layoutMode={layoutMode}
              onCompareRelationship={canEdit && docCount >= 2 ? openComparison : undefined}
              onEditGraph={state.kind === "ready" ? setGraphEditTarget : undefined}
              graphEditsDisabled={!canEdit || Boolean(graphEditNotice)}
              graphEditRevision={editHistory?.graph_revision}
              onConceptFocusHandled={clearConceptRequest}
              onLayoutModeChange={(m) => setLayoutMode(m)}
              onMergeConcepts={canEdit ? handleMergeConcepts : undefined}
              requestedConceptId={requestedConceptId}
              workspaceId={ws.id}
            />
          )}
        </main>
      </div>

      {state.kind === "ready" && graphEditTarget && (
        <GraphEditDialog apiBaseUrl={apiBaseUrl} workspaceId={ws.id} target={graphEditTarget}
          onApply={handleGraphEdit} onClose={() => setGraphEditTarget(null)} />
      )}
      {state.kind === "ready" && isWorkspaceFilesOpen && graph && (
        <WorkspaceFiles api={apiBaseUrl} workspaceId={ws.id} graph={graph}
          onClose={() => setIsWorkspaceFilesOpen(false)} onImport={openImportedWorkspace} />
      )}
      {state.kind === "ready" && undoTarget?.latest && (
        <UndoGraphEditDialog label={undoTarget.latest.label} onClose={() => setUndoTarget(null)}
          onUndo={() => handleGraphUndo(undoTarget)} />
      )}
      {state.kind === "ready" && isPasteOpen && (
        <PasteTextDialog onClose={() => setIsPasteOpen(false)} onAdd={(file) => {
          setIsPasteOpen(false);
          void handleFileUpload(file);
        }} />
      )}
      {state.kind === "ready" && pendingCsv && (
        <CsvUploadDialog filename={pendingCsv.name} onClose={() => setPendingCsv(null)} onAdd={(mode) => {
          setPendingCsv(null);
          void handleFileUpload(pendingCsv, mode);
        }} />
      )}

      {state.kind === "ready" && outlineDocument && (
        <DocumentOutlineDialog apiBaseUrl={apiBaseUrl} workspaceId={ws.id} documentId={outlineDocument.id}
          filename={outlineDocument.original_filename} hasOriginal={outlineDocument.has_original !== false}
          onClose={() => setOutlineDocument(null)}
          onFocus={(section, evidence) => {
            setActiveDocFilter(null);
            setSectionFocus({ ...evidence, key: `${outlineDocument.id}/${section.id}`, title: section.path.join(" › ") });
            setOutlineDocument(null);
            setIsDocumentsOpen(false);
          }} />
      )}

      {isPassageSearchOpen && state.kind === "ready" && documents && (
        <PassageSearch apiBaseUrl={apiBaseUrl} documents={documents} graph={graph} workspaceId={ws.id}
          onClose={() => setIsPassageSearchOpen(false)}
          onFocusConcept={(id) => {
            setIsPassageSearchOpen(false);
            setSectionFocus(null);
            setActiveDocFilter(null);
            setRequestedConceptId(id);
          }} />
      )}

      {isComparisonOpen && state.kind === "ready" && documents && documents.length >= 2 && (
        <ComparisonDialog apiBaseUrl={apiBaseUrl} workspaceId={ws.id} documents={documents} overview={comparison}
          concepts={concepts ?? []} graph={graph} relationshipId={comparisonRelationshipId}
          onClose={() => setIsComparisonOpen(false)} />
      )}
    </div>
  );
}
