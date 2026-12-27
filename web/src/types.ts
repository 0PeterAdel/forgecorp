export type Mode = "direct" | "boardroom" | "sprint";
export type ViewKey = "home" | "boardroom" | "board" | "worktrees" | "mcp";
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
