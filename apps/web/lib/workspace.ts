export const WORKSPACE_STORAGE_KEY = "nodesh.workspace-id";

export type Workspace = {
  id: string;
  created_at: string;
  last_active_at: string;
  expires_at?: string | null;
};

export type WorkspaceStorage = Pick<Storage, "getItem" | "removeItem" | "setItem">;
type FetchFunction = typeof fetch;

export class WorkspaceRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(`${message} with status ${status}`);
  }
}

function workspaceUrl(apiBaseUrl: string, workspaceId?: string): string {
  const baseUrl = apiBaseUrl.replace(/\/$/, "");
  return workspaceId ? `${baseUrl}/api/v1/workspaces/${workspaceId}` : `${baseUrl}/api/v1/workspaces`;
}

async function readWorkspace(response: Response): Promise<Workspace> {
  if (!response.ok) {
    throw new WorkspaceRequestError("Workspace request failed", response.status);
  }
  return response.json() as Promise<Workspace>;
}

export async function openSampleWorkspace(apiBaseUrl: string, signal: AbortSignal): Promise<Workspace> {
  return readWorkspace(await window.fetch(`${workspaceUrl(apiBaseUrl)}/sample`, { method: "POST", signal }));
}

export async function resumeOrCreateWorkspace({
  apiBaseUrl,
  fetchImplementation,
  storage,
  legacyStorage,
  onMissing,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  storage: WorkspaceStorage;
  legacyStorage?: WorkspaceStorage;
  onMissing?: (workspaceId: string) => void;
}): Promise<Workspace> {
  const storedWorkspaceId = storage.getItem(WORKSPACE_STORAGE_KEY) ??
    legacyStorage?.getItem(WORKSPACE_STORAGE_KEY);

  if (storedWorkspaceId) {
    const resumeResponse = await fetchImplementation(workspaceUrl(apiBaseUrl, storedWorkspaceId));
    if (resumeResponse.ok) {
      return readWorkspace(resumeResponse);
    }
    if (resumeResponse.status !== 404) {
      return readWorkspace(resumeResponse);
    }
    if (storage.getItem(WORKSPACE_STORAGE_KEY) === storedWorkspaceId) {
      storage.removeItem(WORKSPACE_STORAGE_KEY);
    }
    if (legacyStorage?.getItem(WORKSPACE_STORAGE_KEY) === storedWorkspaceId) {
      legacyStorage.removeItem(WORKSPACE_STORAGE_KEY);
    }
    onMissing?.(storedWorkspaceId);
  }

  const createdWorkspace = await readWorkspace(
    await fetchImplementation(workspaceUrl(apiBaseUrl), { method: "POST" }),
  );
  storage.setItem(WORKSPACE_STORAGE_KEY, createdWorkspace.id);
  return createdWorkspace;
}

export async function deleteWorkspace({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  workspaceId: string;
}): Promise<void> {
  const response = await fetchImplementation(workspaceUrl(apiBaseUrl, workspaceId), {
    method: "DELETE",
  });
  if (!response.ok) {
    throw new WorkspaceRequestError("Workspace deletion failed", response.status);
  }
}

export async function renewWorkspaceLease(
  apiBaseUrl: string,
  workspaceId: string,
  leaseId: string,
  action: "resume" | "heartbeat",
  signal: AbortSignal,
): Promise<Workspace> {
  return readWorkspace(await window.fetch(`${workspaceUrl(apiBaseUrl, workspaceId)}/lease`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lease_id: leaseId, action }),
    signal,
  }));
}

export function releaseWorkspaceLease(apiBaseUrl: string, workspaceId: string, leaseId: string) {
  const url = `${workspaceUrl(apiBaseUrl, workspaceId)}/lease/release?lease_id=${leaseId}`;
  if (!navigator.sendBeacon?.(url)) {
    void window.fetch(url, { method: "POST", keepalive: true }).catch(() => {});
  }
}

export function createPageLeaseId(): string {
  const bytes = window.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export type WorkspaceStats = {
  document_count: number;
  concept_count: number;
  relationship_count: number;
  total_characters: number;
};

export async function getWorkspaceStats({
  apiBaseUrl,
  fetchImplementation,
  workspaceId,
}: {
  apiBaseUrl: string;
  fetchImplementation: FetchFunction;
  workspaceId: string;
}): Promise<WorkspaceStats> {
  const response = await fetchImplementation(
    `${workspaceUrl(apiBaseUrl, workspaceId)}/stats`,
  );
  if (!response.ok) {
    throw new Error(`Workspace stats request failed with status ${response.status}`);
  }
  return response.json() as Promise<WorkspaceStats>;
}

