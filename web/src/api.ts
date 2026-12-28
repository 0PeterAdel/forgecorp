import type {
  AgentsResponse,
  AppConnectorInfo,
  ApprovalCard,
  AudioSetupResponse,
  BackendSettings,
  BoardroomDecision,
  BoardroomParticipantsResponse,
  BoardroomSettings,
  CompanyBudgetSettings,
  DiffsResponse,
  Employee,
  EmployeeDetailResponse,
  EmployeeHeartbeatResponse,
  EmployeeRolePack,
  EmployeesResponse,
  ExternalBridgeResponse,
  FleetInfo,
  IntegrationCatalogResponse,
  IntegrationConnection,
  GatewayInfo,
  IntegrationsSummary,
  McpInfo,
  McpProbeResult,
  McpToolInfo,
  McpServerInfo,
  ModelsResponse,
  PlaybooksResponse,
  ProviderAccountInfo,
  ProviderCatalogEntry,
  ProviderChannelInfo,
  ProviderKeyInfo,
  ProvidersOverview,
  ProvidersResponse,
  QuotaSignalsResponse,
  UnifiedKeyInfo,
  ImportPreviewResponse,
  RoleInfo,
  SettingsResponse,
  SkillInfo,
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

/* ------------------------------------------------------------------ providers */
export const getProviders = () => api<ProvidersResponse>("/api/providers");
export const createProvider = (payload: Record<string, unknown>) =>
  api<{ provider: ProviderChannelInfo }>("/api/providers", { method: "POST", body: JSON.stringify(payload) });
export const updateProvider = (id: number, payload: Record<string, unknown>) =>
  api<{ provider: ProviderChannelInfo }>(`/api/providers/${id}`, { method: "PUT", body: JSON.stringify(payload) });
export const deleteProvider = (id: number) =>
  api<{ deleted: boolean }>(`/api/providers/${id}`, { method: "DELETE" });
export const addProviderKey = (channelId: number, payload: { label?: string; secret: string; enabled?: boolean }) =>
  api<{ key: ProviderKeyInfo }>(`/api/providers/${channelId}/keys`, { method: "POST", body: JSON.stringify(payload) });
export const patchProviderKey = (keyId: number, payload: { label?: string; secret?: string; enabled?: boolean; reset_health?: boolean }) =>
  api<{ key: ProviderKeyInfo }>(`/api/providers/keys/${keyId}`, { method: "PATCH", body: JSON.stringify(payload) });
export const deleteProviderKey = (keyId: number) =>
  api<{ deleted: boolean }>(`/api/providers/keys/${keyId}`, { method: "DELETE" });
export const testProviderKey = (keyId: number) =>
  api<{ key_id: number; key: ProviderKeyInfo; ok: boolean; latency_ms: number; status_code: number | null; error: string | null }>(
    `/api/providers/keys/${keyId}/test`,
    { method: "POST", body: "{}" },
  );
export const testAllProviderKeys = (channelId: number, autoDisable = false) =>
  api<{
    channel_id: number;
    tested: number;
    passed: number;
    failed: number;
    auto_disabled: number;
    results: Array<{ key_id: number; label: string; masked: string; ok: boolean; latency_ms: number; status_code: number | null; error: string | null; auto_disabled: boolean }>;
    provider: ProviderChannelInfo;
  }>(`/api/providers/${channelId}/test-all`, { method: "POST", body: JSON.stringify({ auto_disable_failed: autoDisable }) });
export const syncProviderModels = (channelId: number) =>
  api<{ channel_id: number; ok: boolean; status_code: number | null; models: string[]; count: number; error: string | null; url: string }>(
    `/api/providers/${channelId}/sync-models`,
    { method: "POST", body: "{}" },
  );
export const updateProviderRouter = (payload: { base_url?: string; default_rotation_strategy?: string }) =>
  api<{ router: ProvidersResponse["router"]; provider: ProvidersResponse }>("/api/providers/router", {
    method: "PUT",
    body: JSON.stringify(payload),
  });

/* ------------------------------------------------ ORX provider control plane v4 */
export const getProvidersOverview = () => api<ProvidersOverview>("/api/providers/overview");
export const addProviderAccounts = (payload: {
  provider_slug: string;
  secret?: string;
  keys?: string[];
  label?: string;
  custom_base_url?: string;
  protocol?: string;
}) =>
  api<{ added: ProviderAccountInfo[]; key: ProviderAccountInfo | null; enabled_no_key?: boolean; provider: unknown }>(
    "/api/providers/keys",
    { method: "POST", body: JSON.stringify(payload) },
  );
export const importProviderKeys = (payload: { content?: string; content_base64?: string; filename?: string; dry_run: boolean }) =>
  api<ImportPreviewResponse>("/api/providers/keys/import", { method: "POST", body: JSON.stringify(payload) });
export const createCustomProvider = (payload: {
  name: string;
  base_url: string;
  protocol: string;
  api_key?: string;
  models: string;
  label?: string;
}) => api<{ provider: unknown; endpoint: { slug: string; name: string; base_url: string; protocol: string; models: string[] } }>(
  "/api/providers/custom",
  { method: "POST", body: JSON.stringify(payload) },
);
export const enableNoKeyProviders = () =>
  api<{ enabled: number; slugs: string[]; overview: ProvidersOverview }>("/api/providers/enable-no-key", { method: "POST", body: "{}" });
export const checkAllProviders = (autoDisableFailed = false) =>
  api<{
    tested: number;
    passed: number;
    failed: number;
    auto_disabled: number;
    results: Array<{ key_id: number; channel_id: number; provider_slug: string; label: string; masked: string; ok: boolean; latency_ms: number; status_code: number | null; error: string | null; auto_disabled: boolean }>;
  }>("/api/providers/check-all", { method: "POST", body: JSON.stringify({ auto_disable_failed: autoDisableFailed }) });
export const patchProviderBySlug = (slug: string, payload: {
  enabled?: boolean; rotation_strategy?: string; base_url?: string; name?: string; priority?: number; weight?: number;
}) => api<{ provider: ProviderCatalogEntry | null }>(`/api/providers/${encodeURIComponent(slug)}`, {
  method: "PATCH", body: JSON.stringify(payload),
});
export const getProvidersExport = () => api<Record<string, unknown>>("/api/providers/export");
export const getQuotaSignals = () => api<QuotaSignalsResponse>("/api/providers/quota-signals");
export const patchQuotaSettings = (autoDisableDead: boolean) =>
  api<{ auto_disable_dead: boolean }>("/api/providers/quotas/settings", {
    method: "PATCH", body: JSON.stringify({ auto_disable_dead: autoDisableDead }),
  });
export const clearProviderCooldown = (keyId: number) =>
  api<{ cleared: boolean; key: ProviderAccountInfo }>(`/api/providers/keys/${keyId}/clear-cooldown`, {
    method: "POST", body: "{}",
  });
export const getUnifiedKey = () => api<UnifiedKeyInfo>("/api/providers/unified-key");
export const revealUnifiedKey = () =>
  api<{ key: string; masked: string; unified_key: UnifiedKeyInfo }>("/api/providers/unified-key/reveal", {
    method: "POST", body: "{}",
  });
export const regenerateUnifiedKey = () =>
  api<{ key: string; masked: string; unified_key: UnifiedKeyInfo }>("/api/providers/unified-key/regenerate", {
    method: "POST", body: "{}",
  });
export const patchUnifiedKey = (payload: { require_auth_localhost?: boolean }) =>
  api<UnifiedKeyInfo>("/api/providers/unified-key", { method: "PATCH", body: JSON.stringify(payload) });
export const patchAnthropicConfig = (payload: { aliases?: Record<string, string>; require_auth_localhost?: boolean }) =>
  api<UnifiedKeyInfo>("/api/providers/anthropic-config", { method: "PATCH", body: JSON.stringify(payload) });
export const getProviderAgents = (reveal = false) =>
  api<AgentsResponse>(`/api/providers/agents${reveal ? "?reveal=true" : ""}`);

/* --------------------------------------------------------------- integrations */
export const getIntegrationsSummary = () => api<IntegrationsSummary>("/api/integrations/summary");
export const getIntegrationCatalog = (params: {
  q?: string; category?: string; kind?: string; auth_type?: string;
  connected_only?: boolean; page?: number; page_size?: number;
} = {}) => {
  const query = new URLSearchParams();
  if (params.q) query.set("q", params.q);
  if (params.category && params.category !== "all") query.set("category", params.category);
  if (params.kind && params.kind !== "all") query.set("kind", params.kind);
  if (params.auth_type && params.auth_type !== "all") query.set("auth_type", params.auth_type);
  if (params.connected_only) query.set("connected_only", "true");
  if (params.page && params.page > 1) query.set("page", String(params.page));
  if (params.page_size) query.set("page_size", String(params.page_size));
  const qs = query.toString();
  return api<IntegrationCatalogResponse>(`/api/integrations/catalog${qs ? `?${qs}` : ""}`);
};
export const syncIntegrationCatalog = () =>
  api<{ ok: boolean; mode: string; synced: number; total: number; source_stats: Record<string, unknown> }>(
    "/api/integrations/catalog/sync", { method: "POST", body: "{}" },
  );
export const getGatewayInfo = (reveal = false) =>
  api<GatewayInfo>(`/api/integrations/gateway-info${reveal ? "?reveal=true" : ""}`);
export const connectCatalogApp = (
  slug: string,
  payload: { credentials?: Record<string, string>; config?: Record<string, string>; env?: Record<string, string>; enabled?: boolean },
) => api<{ connection: IntegrationConnection; connector: IntegrationConnection; discovered_tools: number; discovery_mode: string }>(
  `/api/integrations/connect/${encodeURIComponent(slug)}`,
  { method: "POST", body: JSON.stringify(payload) },
);
export const patchCatalogConnection = (slug: string, payload: { enabled?: boolean; role_permissions?: Record<string, string> }) =>
  api<{ connection: IntegrationConnection; connector: IntegrationConnection }>(
    `/api/integrations/connect/${encodeURIComponent(slug)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
export const disconnectCatalogConnection = (slug: string) =>
  api<{ deleted: boolean; slug: string }>(`/api/integrations/connect/${encodeURIComponent(slug)}`, { method: "DELETE" });
export const testCatalogConnection = (slug: string) =>
  api<{ ok: boolean; tools: McpToolInfo[]; mode: string; error: string | null; connection: IntegrationConnection }>(
    `/api/integrations/connect/${encodeURIComponent(slug)}/test`, { method: "POST", body: "{}" },
  );
export const callCatalogConnectionTool = (slug: string, payload: { tool_name: string; arguments: Record<string, unknown>; role?: string }) =>
  api<{ slug: string; role: string; ok: boolean; status_code: number | null; data: unknown; error: string | null; duration_ms: number }>(
    `/api/integrations/connect/${encodeURIComponent(slug)}/tools/call`,
    { method: "POST", body: JSON.stringify(payload) },
  );
export const getMcpServers = () =>
  api<{ servers: McpServerInfo[]; transports: string[]; roles: Array<{ name: string; display_name: string }> }>("/api/integrations/mcp");
export const createMcpServer = (payload: Record<string, unknown>) =>
  api<{ server: McpServerInfo }>("/api/integrations/mcp", { method: "POST", body: JSON.stringify(payload) });
export const updateMcpServer = (id: number, payload: Record<string, unknown>) =>
  api<{ server: McpServerInfo }>(`/api/integrations/mcp/${id}`, { method: "PUT", body: JSON.stringify(payload) });
export const deleteMcpServer = (id: number) =>
  api<{ deleted: boolean }>(`/api/integrations/mcp/${id}`, { method: "DELETE" });
export const testMcpConfig = (payload: Record<string, unknown>) =>
  api<McpProbeResult>("/api/integrations/mcp/test", { method: "POST", body: JSON.stringify(payload) });
export const testMcpServer = (id: number) =>
  api<{ server: McpServerInfo; probe: McpProbeResult }>(`/api/integrations/mcp/${id}/test`, { method: "POST", body: "{}" });
export const saveMcpPermissions = (id: number, permissions: Record<string, string>) =>
  api<{ server_id: number; permissions: Record<string, string> }>(`/api/integrations/mcp/${id}/permissions`, {
    method: "PUT",
    body: JSON.stringify({ permissions }),
  });
export const searchMcpTools = (q: string, limit = 8) =>
  api<{ query: string; total_tools: number; matched: number; tools: Array<{ server_id: number; server_name: string; name: string; description: string; score: number; inputSchema: Record<string, unknown> }> }>(
    `/api/integrations/mcp/tools/search?q=${encodeURIComponent(q)}&limit=${limit}`,
  );
export const uploadSkill = (filename: string, contentBase64: string) =>
  api<{ skill: SkillInfo }>("/api/integrations/skills/upload", {
    method: "POST",
    body: JSON.stringify({ filename, content_base64: contentBase64 }),
  });
export const installSkill = (source: string) =>
  api<{ skill: SkillInfo; origin: string }>("/api/integrations/skills/install", {
    method: "POST",
    body: JSON.stringify({ source }),
  });
export const updateSkill = (name: string) =>
  api<{ skill: SkillInfo; origin: string }>(`/api/integrations/skills/${encodeURIComponent(name)}/update`, {
    method: "POST",
    body: "{}",
  });
export const deleteSkill = (name: string) =>
  api<{ deleted: boolean }>(`/api/integrations/skills/${encodeURIComponent(name)}`, { method: "DELETE" });
export const connectApp = (connectorId: string, config: Record<string, string>) =>
  api<{ connector: AppConnectorInfo }>(`/api/integrations/catalog/${encodeURIComponent(connectorId)}/connect`, {
    method: "POST",
    body: JSON.stringify({ config }),
  });
export const patchApp = (connectorId: string, enabled: boolean) =>
  api<{ connector: AppConnectorInfo }>(`/api/integrations/catalog/${encodeURIComponent(connectorId)}`, {
    method: "PATCH",
    body: JSON.stringify({ enabled }),
  });
export const disconnectApp = (connectorId: string) =>
  api<{ deleted: boolean }>(`/api/integrations/catalog/${encodeURIComponent(connectorId)}`, { method: "DELETE" });

/* ------------------------------------------------------------------ boardroom */
export const getBoardroomParticipants = () =>
  api<BoardroomParticipantsResponse>("/api/boardroom/participants");
export const getBoardroomSettings = () =>
  api<{ settings: BoardroomSettings }>("/api/boardroom/settings");
export const patchBoardroomSettings = (patch: Partial<BoardroomSettings>) =>
  api<{ settings: BoardroomSettings }>("/api/boardroom/settings", {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
export const compileBoardroomSprint = (payload: {
  transcript?: string;
  messages?: ThreadMessage[];
  decisions?: BoardroomDecision[];
  title?: string;
  use_llm?: boolean;
  auto_launch?: boolean;
}) =>
  api<{
    card: ApprovalCard;
    decisions: BoardroomDecision[];
    auto_launched: boolean;
    launched: boolean;
    tasks: string[];
    language: string;
  }>("/api/boardroom/compile-sprint", {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const getExternalBridge = () =>
  api<ExternalBridgeResponse>("/api/boardroom/external-bridge");
export const saveExternalBridge = (payload: {
  url?: string;
  provider?: string;
  status?: string;
  title?: string;
  messages?: ThreadMessage[];
  decisions?: BoardroomDecision[];
}) =>
  api<ExternalBridgeResponse>("/api/boardroom/external-bridge", {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const getBridgeAudioSetup = () =>
  api<AudioSetupResponse>("/api/boardroom/external-bridge/audio-setup");

/* ----------------------------------------------------------- AI Employees Hub */
export const getEmployees = () => api<EmployeesResponse>("/api/employees");
export const getEmployeeRolePacks = () =>
  api<{ packs: EmployeeRolePack[]; departments: string[] }>("/api/employees/role-packs");
export const getEmployeeDetail = (id: string) =>
  api<EmployeeDetailResponse>(`/api/employees/${encodeURIComponent(id)}`);
export const hireEmployee = (payload: Record<string, unknown>) =>
  api<{ employee: Employee }>("/api/employees", {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const updateEmployee = (id: string, patch: Record<string, unknown>) =>
  api<{ employee: Employee }>(`/api/employees/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
export const deleteEmployee = (id: string) =>
  api<{ deleted: boolean; id: string; slug: string }>(`/api/employees/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
export const updateCompanyBudget = (patch: {
  monthly_cap_usd?: number;
  monthly_token_cap?: number;
  hard_stop_enabled?: boolean;
}) =>
  api<{ company_budget: CompanyBudgetSettings }>("/api/employees/company-budget", {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
export const triggerEmployeeHeartbeat = (id: string) =>
  api<EmployeeHeartbeatResponse>(`/api/employees/${encodeURIComponent(id)}/heartbeat`, {
    method: "POST",
    body: "{}",
  });
export const steerEmployee = (id: string, instruction: string) =>
  api<{ ok: boolean; mail_id: number; instruction: string; created_at: string }>(
    `/api/employees/${encodeURIComponent(id)}/steer`,
    { method: "POST", body: JSON.stringify({ instruction }) },
  );
export const checkoutEmployeeTask = (id: string, task_id: string, lease_seconds = 1800) =>
  api<{ checked_out: boolean; employee: Employee; task: TaskItem }>(
    `/api/employees/${encodeURIComponent(id)}/checkout-task`,
    { method: "POST", body: JSON.stringify({ task_id, lease_seconds }) },
  );
