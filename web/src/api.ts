import type {
  ApprovalCard,
  BackendSettings,
  DiffsResponse,
  FleetInfo,
  McpInfo,
  ModelsResponse,
  PlaybooksResponse,
  RoleInfo,
  SettingsResponse,
  TaskItem,
  Telemetry,
  ThreadFull,
  ThreadMessage,
  ThreadSummary,
  VoiceStackResponse,
  WorktreesResponse,
} from "./types";

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers ?? {});
  if (options.body && !(options.body instanceof Blob) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") detail = data.detail;
      else if (data?.detail) detail = JSON.stringify(data.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const getStatus = () => api<Record<string, unknown>>("/api/status");
export const getRoles = () => api<{ roles: RoleInfo[] }>("/api/roles");
export const getModels = (refresh = false) => api<ModelsResponse>(`/api/models${refresh ? "?refresh=true" : ""}`);
export const getTelemetry = () => api<Telemetry>("/api/system/telemetry");
export const getFleet = (refresh = false) => api<FleetInfo>(`/api/fleet${refresh ? "?refresh=true" : ""}`);
export const getSettings = () => api<SettingsResponse>("/api/settings");
export const saveSettings = (patch: Partial<BackendSettings>) =>
  api<{ settings: BackendSettings }>("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
export const saveRolesConfig = (roles: Record<string, { preferred_harness?: string; preferred_tier?: string; model?: string }>) =>
  api<{ roles: RoleInfo[] }>("/api/roles/config", { method: "PUT", body: JSON.stringify({ roles }) });
export const getPlaybooks = () => api<PlaybooksResponse>("/api/playbooks");
export const prunePlaybookRule = (role: string, ruleId: number) =>
  api<{ pruned: boolean }>(`/api/playbooks/roles/${encodeURIComponent(role)}/rules/${ruleId}`, { method: "DELETE" });
export const getWorktrees = () => api<WorktreesResponse>("/api/worktrees");
export const getDiffs = (taskId?: string) =>
  api<DiffsResponse>(`/api/diffs${taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""}`);
export const getMcpInfo = () => api<McpInfo>("/api/mcp");
export const getVoiceStack = () => api<VoiceStackResponse>("/api/voice/stack");
export const getTasks = () => api<{ tasks: TaskItem[] }>("/api/tasks");
export const getApprovals = () => api<{ cards: ApprovalCard[] }>("/api/approvals");
export const getApproval = (cardId: string) => api<ApprovalCard>(`/api/approvals/${encodeURIComponent(cardId)}`);
export const approveCard = (cardId: string, approver = "human") =>
  api<{ approved: boolean; launched: boolean; tasks: string[] }>(`/api/approvals/${encodeURIComponent(cardId)}/approve`, {
    method: "POST",
    body: JSON.stringify({ approver }),
  });
export const rejectCard = (cardId: string, approver = "human") =>
  api<{ rejected: boolean }>(`/api/approvals/${encodeURIComponent(cardId)}/reject`, {
    method: "POST",
    body: JSON.stringify({ approver }),
  });
export const createTask = (payload: Record<string, unknown>) =>
  api<TaskItem>("/api/tasks", { method: "POST", body: JSON.stringify(payload) });
export const controlTask = (taskId: string, action: "pause" | "retry" | "cancel") =>
  api<TaskItem>(`/api/tasks/${encodeURIComponent(taskId)}/${action}`, { method: "POST", body: "{}" });
export const compileMeeting = (payload: Record<string, unknown>) =>
  api<{ card: ApprovalCard; auto_launched: boolean; launched: boolean; tasks: string[] }>("/api/meeting/compile", {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const sendChat = (payload: Record<string, unknown>) =>
  api<{
    reply: { persona: string; display_name: string; text: string };
    source: string;
    channel: string | null;
    model: string | null;
    harness: string | null;
    latency_ms: number;
    error: string | null;
  }>("/api/chat", { method: "POST", body: JSON.stringify(payload) });
export const listThreads = () => api<{ threads: ThreadSummary[] }>("/api/threads");
export const createThread = (payload: { title?: string; kind?: string; mode?: string; role?: string }) =>
  api<ThreadFull>("/api/threads", { method: "POST", body: JSON.stringify(payload) });
export const getThread = (id: string) => api<ThreadFull>(`/api/threads/${encodeURIComponent(id)}`);
export const patchThread = (
  id: string,
  payload: { title?: string; messages?: ThreadMessage[]; kind?: string; mode?: string; role?: string },
) =>
  api<ThreadFull>(`/api/threads/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
export const deleteThread = (id: string) =>
  api<{ deleted: boolean }>(`/api/threads/${encodeURIComponent(id)}`, { method: "DELETE" });
