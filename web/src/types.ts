export type Mode = "direct" | "boardroom" | "sprint";
export type ViewKey = "home" | "boardroom" | "employees" | "board" | "worktrees" | "providers" | "integrations";
export type DrawerTab = "overview" | "tokens" | "customize";
export type AccentKey = "ice" | "ocean" | "obsidian" | "emerald";
export type Density = "comfortable" | "compact";
export type DirMode = "auto" | "ltr" | "rtl";
export type SceneKey = "clouds" | "orbital" | "aurora" | "dusk" | "starfield" | "minimal";

export interface LadderEntry {
  tier: string;
  harness: string;
  model: string;
  provider: string;
}

export interface RoleInfo {
  name: string;
  display_name: string;
  persona: string;
  preferred_harness: string;
  preferred_tier: string;
  allowed_harnesses?: string[];
  can_message?: string[];
  ladder: LadderEntry[];
}

export interface Channel {
  harness: string;
  model: string;
  provider: string;
  label: string;
  live?: boolean;
  tier?: string;
}

export interface HarnessInfo {
  name: string;
  installed: boolean;
  version?: string | null;
  path?: string | null;
}

export interface ModelsResponse {
  channels: Channel[];
  models: string[];
  source: "freellmapi" | "config" | string;
  models_count: number;
  harnesses: HarnessInfo[];
  default_channel: Channel | null;
  timestamp: string;
}

export interface ApprovalTask {
  task_id?: string;
  role: string;
  action?: string;
  title?: string;
  goal?: string;
  depends_on?: string[];
  acceptance_criteria?: Array<{ command?: string; commands?: string[] } | string>;
  language?: string;
}

export interface ApprovalCard {
  card_id: string;
  title: string;
  status: "pending" | "approved" | "rejected" | string;
  plan: {
    title?: string;
    summary?: string;
    compiled_by?: string;
    tasks?: ApprovalTask[];
  };
  created_at?: string;
  decided_at?: string | null;
  decided_by?: string | null;
}

export interface TaskItem {
  id: string;
  title: string;
  goal: string;
  role: string;
  status: string;
  priority: number;
  branch?: string | null;
  owner_agent?: string | null;
  attempt?: number;
  acceptance_criteria?: unknown[];
  depends_on?: string[];
  created_at?: string;
  updated_at?: string;
}

export interface ThreadMessage {
  id: string;
  role: "human" | "assistant" | "system";
  persona?: string;
  text: string;
  ts: string;
  pending?: boolean;
  card?: ApprovalCard;
  source?: string;
  model?: string;
  harness?: string;
  latency_ms?: number;
  error?: string | null;
  attachment?: string;
  events?: string[];
  routed_via?: string;
  provider_slug?: string;
  decisions?: BoardroomDecision[];
}

export interface ThreadSummary {
  id: string;
  title: string;
  kind: "chat" | "boardroom" | string;
  mode: Mode | string;
  role: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
}

export interface ThreadFull extends ThreadSummary {
  messages: ThreadMessage[];
}

export interface Telemetry {
  active_tasks: number;
  tasks_total: number;
  tasks_by_status: Record<string, number>;
  tokens_per_second: number;
  tokens_in: number;
  tokens_out: number;
  tokens_source: string;
  activity: Array<{ t: string; active: number }>;
  uptime_seconds: number;
  ram: { used_mb: number; total_mb: number; percent: number } | null;
  rss_mb: number;
  worktrees: number;
  models_count: number;
  cooldowns_active: number;
  services_online: number;
  services_total: number;
  services: Array<{ name: string; online: boolean; detail: string }>;
  default_channel: { harness: string; model: string; provider: string } | null;
  voice_mode?: string;
  profile: string;
  workspace: string;
  timestamp: string;
}

export interface BackendSettings {
  auto_launch: boolean;
  default_mode: Mode;
  default_role: string;
  workspace_label: string;
}

export interface SettingsResponse {
  settings: BackendSettings;
  workspace: string;
  api_base: string;
  profile: string;
}

export interface ToolInfo {
  name: string;
  description: string;
  installed?: boolean;
  version?: string | null;
  path?: string | null;
  purpose?: string;
}

export interface FleetInfo {
  freellmapi: {
    live?: boolean;
    models_count?: number;
    base_url?: string;
    hint?: string;
    error?: string;
    sample?: string[];
  };
  harnesses: ToolInfo[];
  cooldowns: Array<{
    provider_key: string;
    active?: boolean;
    cooldown_until?: string;
    retry_after_seconds?: number | null;
    reason?: string | null;
  }>;
  voice?: Record<string, string>;
  timestamp: string;
}

export interface PlaybookRule {
  id: number;
  rule: string;
  tag: string;
  score: number;
  active: boolean;
}

export interface PlaybookRole {
  name: string;
  display_name: string;
  persona?: string;
  rules: PlaybookRule[];
  helpful: number;
  harmful: number;
}

export interface PlaybooksResponse {
  roles: PlaybookRole[];
}

export interface McpInfo {
  endpoints: Record<string, string>;
  protocol_versions: string[];
  server: { name: string; version: string };
  auth_required: boolean;
  tools: Array<{ name: string; description: string; fields: string[] }>;
  skills: Array<{ name: string; kind: string; detail: string }>;
}

export interface WorktreeItem {
  path?: string;
  branch?: string;
  head?: string;
  detached?: boolean;
  task_ids?: string[];
}

export interface WorktreesResponse {
  repo: string | null;
  worktrees: WorktreeItem[];
}

export interface DiffsResponse {
  repo: string | null;
  status: string;
  diff: string;
  task_id?: string | null;
}

export interface VoiceStackResponse {
  stack: Record<string, string>;
  gemini_live: boolean;
  groq_asr: boolean;
  tts_engine: string;
  personas: Array<{ name: string; display_name: string; persona: string }>;
}

export interface FeedEntry {
  id: string;
  ts: string;
  tone: "ok" | "warn" | "bad" | "info" | "dim";
  text: string;
}

export interface PersonaInfo {
  name: string;
  display_name: string;
  persona?: string;
}

export interface StaticSettings {
  blur: number;
  accent: AccentKey;
  ambient: boolean;
  density: Density;
  dir: DirMode;
  scene: SceneKey;
  wallpaperDim: number;
}

export interface ProviderKeyInfo {
  id: number;
  channel_id: number;
  label: string;
  masked: string;
  enabled: boolean;
  health_status: "unknown" | "ok" | "rate_limited" | "error" | string;
  last_latency_ms: number | null;
  last_error: string | null;
  cooldown_until: string | null;
  cooldown_active: boolean;
  requests_ok: number;
  requests_429: number;
  requests_err: number;
  last_used_at: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ProviderChannelInfo {
  id: number;
  name: string;
  provider_type: string;
  base_url: string;
  enabled: boolean;
  priority: number;
  weight: number;
  rotation_strategy: string;
  model_mapping: Record<string, string>;
  cooldown_seconds: number;
  keys: ProviderKeyInfo[];
  key_count: number;
  active_key_count: number;
  healthy_key_count: number;
  keys_ok: number;
  keys_rate_limited: number;
  keys_error: number;
  has_env_key: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface ProviderPreset {
  name: string;
  base_url: string;
  auth: string;
  key_hint: string;
}

export interface ProviderAccountInfo {
  id: number;
  channel_id: number;
  provider_slug: string;
  label: string;
  masked: string;
  enabled: boolean;
  priority: number;
  weight: number;
  rotation_strategy: string;
  protocol: string;
  custom_base_url: string;
  custom_models: string[];
  status: "healthy" | "cooling" | "error" | "disabled" | "untested" | string;
  health_status: string;
  last_latency_ms: number | null;
  latency_ms: number | null;
  last_error: string | null;
  cooldown_until: string | null;
  cooldown_active: boolean;
  requests_ok: number;
  ok_count: number;
  requests_429: number;
  rate_limit_429_count: number;
  requests_err: number;
  error_count: number;
  last_used_at: string | null;
  last_checked_at: string | null;
  quota_remaining_requests: number | null;
  quota_remaining_tokens: number | null;
  quota_reset_at: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ProviderCatalogEntry {
  slug: string;
  channel_slug?: string;
  provider_type?: string;
  name: string;
  category: "models" | "search" | string;
  protocol: string;
  default_base_url: string;
  auth_mode: "api_key" | "no_key" | "paid_only" | string;
  badges: string[];
  key_hint: string;
  docs_url: string;
  is_custom?: boolean;
  channel_id?: number | null;
  configured: boolean;
  enabled: boolean;
  base_url: string;
  rotation_strategy: string;
  priority: number;
  weight: number;
  accounts: ProviderAccountInfo[];
  key_count: number;
  healthy_count: number;
  cooling_count: number;
  error_count: number;
  status: string;
  has_env_key?: boolean;
}

export interface ProvidersOverview {
  providers: ProviderCatalogEntry[];
  models: ProviderCatalogEntry[];
  search: ProviderCatalogEntry[];
  summary: {
    configured_count: number;
    total_catalog_count: number;
    total_keys: number;
    unenabled_no_key_count: number;
    healthy_keys: number;
    cooling_keys: number;
    error_keys: number;
  };
  rotation_strategies: string[];
  secret_storage: { mode: string; algorithm: string; keyfile: string; keyfile_present: boolean; plaintext_fallback: boolean };
  timestamp: string;
}

export interface QuotaSignalInfo {
  key_id: number;
  channel_id: number;
  provider_slug: string;
  provider_name: string;
  label: string;
  masked: string;
  enabled: boolean;
  status: string;
  health_status: string;
  last_latency_ms: number | null;
  last_error: string | null;
  last_checked_at: string | null;
  cooldown_until: string | null;
  cooldown_active: boolean;
  cooldown_seconds_remaining: number;
  requests_ok: number;
  requests_429: number;
  requests_err: number;
  quota_remaining_requests: number | null;
  quota_remaining_tokens: number | null;
  quota_reset_at: string | null;
}

export interface QuotaSignalsResponse {
  signals: QuotaSignalInfo[];
  summary: {
    total_keys: number;
    active_cooldowns: number;
    keys_with_429: number;
    healthy_keys: number;
    error_keys: number;
  };
  auto_disable_dead: boolean;
  timestamp: string;
}

export interface UnifiedKeyInfo {
  masked: string;
  key_preview: string;
  require_auth_localhost: boolean;
  anthropic_aliases: Record<string, string>;
  base_url: string;
  openai_base_url: string;
  anthropic_base_url: string;
  models_url: string;
  created_at?: string;
  updated_at?: string;
}

export interface AgentInfo {
  slug: string;
  name: string;
  docs_url: string;
  web_search_supported: boolean;
  ui: string;
  seen_recently: boolean;
  last_seen_at: string | null;
  request_count: number;
  last_model: string | null;
  base_url: string;
  openai_base_url: string;
  anthropic_base_url: string;
  api_key: string;
  setup_command: string;
  manual_config: string;
  manual_fields: Record<string, string>;
}

export interface AgentsResponse {
  agents: AgentInfo[];
  count: number;
  default_model: string;
  key_revealed: boolean;
  base_url: string;
  openai_base_url: string;
  anthropic_base_url: string;
  timestamp: string;
}

export interface ImportPreviewEntry {
  provider_slug: string;
  provider_name: string;
  label: string;
  env_key: string;
  masked: string;
}

export interface ImportPreviewResponse {
  dry_run: boolean;
  format: string;
  detected?: number;
  entries: ImportPreviewEntry[];
  skipped: Array<{ name: string; reason: string }>;
  imported?: number;
  duplicates?: number;
}

export interface ProvidersResponse {
  providers: ProviderChannelInfo[];
  keys: ProviderKeyInfo[];
  count: number;
  router: {
    base_url: string;
    default_rotation_strategy: string;
    freellmapi_base_url: string;
    freellmapi_health: { live?: boolean; models_count?: number; base_url?: string; hint?: string; error?: string };
    freellmapi_live: boolean;
    freellmapi_models_count: number;
  };
  secret_storage: { mode: string; algorithm: string; keyfile: string; keyfile_present: boolean; plaintext_fallback: boolean };
  provider_types: string[];
  rotation_strategies: string[];
  presets: Record<string, ProviderPreset>;
  stats: {
    total_channels: number;
    active_channels: number;
    active_keys: number;
    total_keys: number;
    healthy_keys: number;
    rate_limited_keys: number;
    error_keys: number;
    discovered_models: number;
  };
  timestamp: string;
}

export interface McpToolInfo {
  name: string;
  description: string;
  inputSchema?: { type?: string; properties?: Record<string, unknown>; required?: string[] };
}

export interface McpServerInfo {
  id: number;
  name: string;
  transport: "stdio" | "http" | "sse" | string;
  command: string;
  args: string[];
  url: string;
  env: Record<string, string>;
  headers: Record<string, string>;
  env_keys: string[];
  header_keys: string[];
  enabled: boolean;
  health_status: string;
  last_error: string | null;
  tools: McpToolInfo[];
  tool_count: number;
  permissions: Record<string, string>;
  last_tested_at: string | null;
  created_by: string;
  created_at?: string;
  updated_at?: string;
}

export interface SkillInfo {
  name: string;
  slug: string;
  description: string;
  body_chars?: number;
  sha256: string;
  locked_sha256?: string | null;
  source: string;
  installed_at?: string | null;
  installed_agents?: string[];
  locked: boolean;
  path: string;
  error?: string;
  missing?: boolean;
}

export interface AppConnectorInfo {
  id: string;
  name: string;
  category: string;
  auth_type: string;
  description: string;
  transport: string;
  enabled?: boolean;
  installed?: boolean;
  configured?: boolean;
  status?: string;
  env_fields?: string[];
  config?: Record<string, string>;
  config_fields?: string[];
  command?: string;
  args?: string[];
  url?: string;
}

export interface IntegrationExtension {
  id: string;
  name: string;
  version: string;
  description: string;
  author?: string;
  entry?: string;
  capabilities: string[];
  tools: string[];
  path: string;
}

export interface IntegrationsSummary {
  mcp_servers: McpServerInfo[];
  skills: SkillInfo[];
  apps: AppConnectorInfo[];
  connections?: IntegrationConnection[];
  extensions: IntegrationExtension[];
  roles: Array<{ name: string; display_name: string }>;
  internal: {
    server: { name: string; version: string };
    tools: McpToolInfo[];
    tool_count: number;
    endpoints: Record<string, string>;
    protocol_versions: string[];
    auth_required: boolean;
  };
  stats: {
    mcp_servers: number;
    mcp_tools: number;
    mcp_healthy: number;
    mcp_attention: number;
    skills: number;
    apps: number;
    extensions: number;
    connections?: number;
    connected_tools?: number;
    catalog_total?: number;
    installed_total: number;
  };
  timestamp: string;
}

export interface IntegrationCatalog {
  connectors: AppConnectorInfo[];
  extensions: IntegrationExtension[];
  auth_types: string[];
  transports: string[];
}

export interface McpProbeResult {
  ok: boolean;
  latency_ms: number;
  error: string | null;
  server?: { name: string; version: string };
  protocol_version?: string | null;
  tools: McpToolInfo[];
}


/* --------------------------------------------- unified MCP gateway & app catalog */
export interface CatalogAuthField {
  key: string;
  label: string;
  placeholder?: string;
  required?: boolean;
  secret?: boolean;
  help_url?: string;
}

export interface CatalogToolPreview {
  name: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
}

export interface CatalogAppItem {
  slug: string;
  name: string;
  description: string;
  category: string;
  kind: "mcp_stdio" | "mcp_http" | "rest_spec" | string;
  auth_type: "none" | "api_key" | "bearer" | "oauth2" | "env_vars" | string;
  auth_fields: CatalogAuthField[];
  transport_config: Record<string, unknown>;
  tools_preview: CatalogToolPreview[];
  source_tags: string[];
  logo_slug: string;
  logo_url?: string;
  homepage_url?: string;
  docs_url?: string;
  featured: boolean;
  popularity_rank: number;
  connected: boolean;
  installed: boolean;
  connection?: {
    slug: string;
    enabled: boolean;
    status: string;
    tool_count: number;
    last_tested_at?: string | null;
  };
}

export interface IntegrationConnection {
  slug: string;
  id: string;
  name: string;
  category: string;
  description?: string;
  kind: string;
  auth_type: string;
  logo_slug?: string;
  enabled: boolean;
  status: string;
  last_tested_at?: string | null;
  last_error?: string | null;
  tools: McpToolInfo[];
  tool_count: number;
  config?: Record<string, string>;
  config_fields?: string[];
  role_permissions: Record<string, string>;
  permissions?: Record<string, string>;
  connected_at?: string;
  updated_at?: string;
}

export interface IntegrationCatalogResponse {
  items: CatalogAppItem[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
  categories_with_counts: Array<{ category: string; count: number }>;
  counts: { all: number; featured: number; no_key: number; mcp: number; rest: number };
  source_stats: Record<string, number>;
  connected_count: number;
  connectors: AppConnectorInfo[];
  extensions: IntegrationExtension[];
  auth_types: string[];
  transports: string[];
}

export interface GatewaySnippet {
  slug: string;
  name: string;
  ui: string;
  config: string;
  docs_url: string;
}

export interface GatewayInfo {
  mcp_url: string;
  auth_headers: string[];
  masked_key: string;
  key_revealed?: boolean;
  mode: string;
  meta_tools: string[];
  connected_apps: number;
  connected_tools: number;
  connections: Array<{ slug: string; name: string; kind: string; enabled: boolean; status: string; tool_count: number }>;
  snippets: GatewaySnippet[];
  connected_agents: string[];
  active_agents?: Array<{
    agent_slug: string;
    last_seen_at?: string | null;
    request_count: number;
    last_model?: string | null;
  }>;
  timestamp: string;
}

export interface BoardroomDecision {
  id: string;
  title: string;
  owner: string;
  rationale: string;
  status: string;
  language?: string;
  ts?: string;
}

export interface BoardroomParticipant {
  id: string;
  name: string;
  display_name: string;
  handle: string;
  role: string;
  is_human: boolean;
  status: "idle" | "thinking" | "speaking" | "muted" | string;
  provider_slug: string;
  provider_name: string;
  model_id: string;
  latency_ms: number;
  routed_via?: string;
  muted?: boolean;
}

export interface BoardroomCoordinatorInfo {
  provider_slug: string;
  provider_name: string;
  model_id: string;
  latency_ms: number;
  routed_via?: string;
  dispatch_ms?: number;
  timeout_seconds?: number;
}

export interface BoardroomParticipantsResponse {
  participants: BoardroomParticipant[];
  coordinator: BoardroomCoordinatorInfo;
  decisions: BoardroomDecision[];
  updated_at: string;
}

export interface BoardroomSettings {
  floor_coordinator_provider: string;
  floor_coordinator_model: string;
  floor_timeout_seconds: number;
  stt_language: string;
  tts_enabled: boolean;
  captions_enabled: boolean;
}

export interface ExternalBridgeState {
  provider: "google-meet" | "zoom" | null;
  url: string;
  status: "linked" | "companion_active" | "disconnected" | string;
  title: string;
  updated_at: string | null;
}

export interface ExternalBridgeResponse {
  bridge: ExternalBridgeState;
  pre_meeting_agenda: string;
  post_meeting_minutes: string;
}

export interface AudioSetupPlatform {
  label: string;
  summary: string;
  commands: string[];
  teardown: string;
}

export interface AudioSetupResponse {
  detected_os: "linux" | "macos" | "windows" | string;
  platforms: Record<string, AudioSetupPlatform>;
}

/* ----------------------------------------------------------- AI Employees Hub */
export type EmployeeDepartment =
  | "Executive"
  | "Engineering"
  | "Quality & Security"
  | "Product & Research"
  | "Operations";
export type EmployeeStatus = "active" | "working" | "idle" | "paused" | "budget_capped";
export type HeartbeatCadence = "on_demand" | "15m" | "hourly" | "daily";
export type BudgetAlertLevel = "ok" | "50" | "75" | "90" | "100";
export type ToolPermissionLevel = "allow" | "ask" | "prohibit";

export interface Employee {
  id: string;
  slug: string;
  name: string;
  title: string;
  department: EmployeeDepartment;
  reports_to_id: string | null;
  status: EmployeeStatus;
  provider_slug: string;
  provider_name?: string;
  model_id: string;
  soul_md: string;
  heartbeat_md: string;
  heartbeat_cadence: HeartbeatCadence;
  last_heartbeat_at: string | null;
  monthly_budget_usd: number;
  monthly_token_cap: number;
  spent_usd_mtd: number;
  tokens_used_mtd: number;
  budget_alert_level: BudgetAlertLevel;
  utilization_pct: number;
  usd_pct?: number;
  token_pct?: number;
  hard_stopped?: boolean;
  hard_stop_scope?: string;
  assigned_skills: string[];
  tool_permissions: Record<string, ToolPermissionLevel>;
  active_task_id: string | null;
  active_task?: TaskItem | null;
  created_at: string;
  updated_at: string;
}

export interface EmployeeRolePack {
  pack_id: string;
  slug: string;
  name: string;
  title: string;
  department: EmployeeDepartment;
  heartbeat_cadence: HeartbeatCadence;
  provider_slug: string;
  model_id: string;
  monthly_budget_usd: number;
  monthly_token_cap: number;
  summary: string;
  soul_md: string;
  heartbeat_md: string;
}

export interface EmployeeSpendEvent {
  id: number;
  employee_id: string;
  provider_slug: string;
  model_id: string;
  prompt_tokens: number;
  completion_tokens: number;
  estimated_usd: number;
  created_at: string;
}

export interface CompanyBudgetSettings {
  monthly_cap_usd: number;
  monthly_token_cap: number;
  hard_stop_enabled: boolean;
  spent_usd_mtd: number;
  tokens_used_mtd: number;
  utilization_pct: number;
  usd_pct: number;
  token_pct: number;
  alert_level: BudgetAlertLevel;
  updated_at?: string;
}

export interface ConnectedAppScope {
  slug: string;
  name: string;
  kind: string;
}

export interface EmployeesResponse {
  employees: Employee[];
  edges: Array<{ source: string; target: string }>;
  company_budget: CompanyBudgetSettings;
  summary: {
    total: number;
    active: number;
    working: number;
    idle: number;
    paused: number;
    budget_capped: number;
  };
  departments: EmployeeDepartment[];
  department_counts: Record<string, number>;
  installed_skills: string[];
  connected_apps: ConnectedAppScope[];
}

export interface EmployeeDetailResponse {
  employee: Employee;
  spend_events: EmployeeSpendEvent[];
  active_task: TaskItem | null;
}

export interface EmployeeHeartbeatResponse {
  ok: boolean;
  employee: Employee;
  checked_at: string;
  ready_tasks: Array<{ id: string; title: string; role: string; status: string }>;
  checklist_items: string[];
  budget_status: Record<string, unknown>;
  summary: string;
}
