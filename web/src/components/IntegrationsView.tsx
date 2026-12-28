import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  Blocks,
  CheckCircle2,
  CloudUpload,
  FileText,
  KeyRound,
  Package,
  Play,
  Plus,
  RefreshCw,
  Search,
  Server,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  Wrench,
  X,
} from "lucide-react";
import {
  connectApp,
  createMcpServer,
  deleteMcpServer,
  deleteSkill,
  disconnectApp,
  getIntegrationCatalog,
  getIntegrationsSummary,
  installSkill,
  patchApp,
  saveMcpPermissions,
  searchMcpTools,
  testMcpConfig,
  testMcpServer,
  updateMcpServer,
  updateSkill,
  uploadSkill,
} from "../api";
import type {
  AppConnectorInfo,
  IntegrationCatalog,
  IntegrationsSummary,
  McpProbeResult,
  McpServerInfo,
  McpToolInfo,
  SkillInfo,
} from "../types";
import { GlassModal } from "./GlassModal";
import { GlassSelect } from "./GlassSelect";

type TabKey = "installed" | "skills" | "hub";
type FilterKey = "all" | "mcp" | "skills" | "apps";
type Notice = { tone: "ok" | "warn" | "bad" | "info"; text: string };

interface ToolSearchHit {
  server_id: number;
  server_name: string;
  name: string;
  description: string;
  score: number;
  inputSchema: Record<string, unknown>;
}

const TABS: Array<{ key: TabKey; label: string; icon: typeof Blocks }> = [
  { key: "installed", label: "Installed", icon: Package },
  { key: "skills", label: "Skills", icon: Sparkles },
  { key: "hub", label: "MCP Hub & Apps", icon: Blocks },
];

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error ?? new Error("Could not read file"));
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

function parseArgs(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function parseKeyValue(text: string, separator: "=" | ":"): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const index = trimmed.indexOf(separator);
    if (index <= 0) continue;
    const key = trimmed.slice(0, index).trim();
    const value = trimmed.slice(index + 1).trim();
    if (key) result[key] = value;
  }
  return result;
}

function sourceLabel(source: string): string {
  if (!source) return "local";
  if (source.startsWith("upload:")) return "upload";
  if (source.startsWith("http") || source.startsWith("git@") || source.includes("/")) return "github";
  return "local";
}

function canUpdateSkill(skill: SkillInfo): boolean {
  const source = skill.source || "";
  if (!skill.locked) return false;
  if (!source || source === "local" || source.startsWith("upload:")) return false;
  return source.startsWith("http") || source.startsWith("git@") || source.includes("/");
}

function schemaFields(schema: Record<string, unknown> | undefined): string[] {
  if (!schema) return [];
  const properties = schema.properties;
  if (properties && typeof properties === "object") return Object.keys(properties as Record<string, unknown>);
  return [];
}

function healthLed(status: string, enabled = true): string {
  if (!enabled) return "";
  if (status === "ok") return "ok";
  if (status === "error") return "bad";
  if (status === "rate_limited") return "warn";
  return "";
}

export function IntegrationsView() {
  const [tab, setTab] = useState<TabKey>("installed");
  const [summary, setSummary] = useState<IntegrationsSummary | null>(null);
  const [catalog, setCatalog] = useState<IntegrationCatalog | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [filter, setFilter] = useState<FilterKey>("all");
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [inspect, setInspect] = useState<{ title: string; subtitle: string; tools: McpToolInfo[] } | null>(null);

  const [skillSource, setSkillSource] = useState("");
  const [dragging, setDragging] = useState(false);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [uploading, setUploading] = useState(false);

  const [toolQuery, setToolQuery] = useState("");
  const [toolHits, setToolHits] = useState<ToolSearchHit[] | null>(null);
  const [toolMeta, setToolMeta] = useState<{ matched: number; total: number } | null>(null);
  const [searchingTools, setSearchingTools] = useState(false);

  const [mcpModalOpen, setMcpModalOpen] = useState(false);
  const [mcpForm, setMcpForm] = useState({
    name: "",
    transport: "stdio",
    command: "",
    args: "",
    url: "",
    env: "",
    headers: "",
  });
  const [mcpProbe, setMcpProbe] = useState<McpProbeResult | null>(null);
  const [probing, setProbing] = useState(false);
  const [savingMcp, setSavingMcp] = useState(false);

  const [connectTarget, setConnectTarget] = useState<AppConnectorInfo | null>(null);
  const [connectConfig, setConnectConfig] = useState<Record<string, string>>({});
  const [connecting, setConnecting] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const flash = useCallback((tone: Notice["tone"], text: string) => {
    setNotice({ tone, text });
    window.setTimeout(() => {
      setNotice((current) => (current && current.text === text ? null : current));
    }, 4200);
  }, []);

  const load = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    setError(null);
    try {
      const [nextSummary, nextCatalog] = await Promise.all([getIntegrationsSummary(), getIntegrationCatalog()]);
      setSummary(nextSummary);
      setCatalog(nextCatalog);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function mutate(key: string, fn: () => Promise<void>, okText?: string) {
    setBusy((prev) => ({ ...prev, [key]: true }));
    try {
      await fn();
      if (okText) flash("ok", okText);
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  }

  /* ------------------------------------------------------------ MCP actions */
  async function handleTestServer(server: McpServerInfo) {
    await mutate(`test-${server.id}`, async () => {
      const result = await testMcpServer(server.id);
      await load(false);
      flash(
        result.probe.ok ? "ok" : "warn",
        result.probe.ok
          ? `${server.name}: connected · ${result.probe.tools.length} tools · ${result.probe.latency_ms} ms`
          : `${server.name}: ${result.probe.error ?? "connection failed"}`,
      );
    });
  }

  async function handleToggleServer(server: McpServerInfo) {
    await mutate(`toggle-${server.id}`, async () => {
      await updateMcpServer(server.id, { enabled: !server.enabled });
      await load(false);
    });
  }

  async function handleDeleteServer(server: McpServerInfo) {
    await mutate(`delete-${server.id}`, async () => {
      await deleteMcpServer(server.id);
      await load(false);
    }, `Removed MCP server ${server.name}.`);
  }

  async function handlePermission(server: McpServerInfo, role: string, access: string) {
    if (server.permissions[role] === access) return;
    setSummary((prev) =>
      prev
        ? {
            ...prev,
            mcp_servers: prev.mcp_servers.map((item) =>
              item.id === server.id ? { ...item, permissions: { ...item.permissions, [role]: access } } : item,
            ),
          }
        : prev,
    );
    try {
      await saveMcpPermissions(server.id, { [role]: access });
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
      await load(false);
    }
  }

  function mcpPayload() {
    return {
      name: mcpForm.name.trim(),
      transport: mcpForm.transport,
      command: mcpForm.command.trim() || undefined,
      args: parseArgs(mcpForm.args),
      url: mcpForm.url.trim() || undefined,
      env: parseKeyValue(mcpForm.env, "="),
      headers: parseKeyValue(mcpForm.headers, ":"),
    };
  }

  async function handleProbeMcp() {
    if (probing) return;
    setProbing(true);
    setMcpProbe(null);
    try {
      const result = await testMcpConfig({ ...mcpPayload(), name: mcpForm.name.trim() || "probe" });
      setMcpProbe(result);
    } catch (err) {
      setMcpProbe({ ok: false, latency_ms: 0, error: err instanceof Error ? err.message : String(err), tools: [] });
    } finally {
      setProbing(false);
    }
  }

  async function handleSaveMcp() {
    if (savingMcp) return;
    if (!mcpForm.name.trim()) {
      flash("warn", "Enter a server name.");
      return;
    }
    setSavingMcp(true);
    try {
      await createMcpServer(mcpPayload());
      setMcpModalOpen(false);
      setMcpForm({ name: "", transport: "stdio", command: "", args: "", url: "", env: "", headers: "" });
      setMcpProbe(null);
      await load(false);
      flash("ok", "Custom MCP server saved.");
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSavingMcp(false);
    }
  }

  async function handleToolSearch() {
    setSearchingTools(true);
    try {
      const result = await searchMcpTools(toolQuery.trim(), 10);
      setToolHits(result.tools);
      setToolMeta({ matched: result.matched, total: result.total_tools });
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSearchingTools(false);
    }
  }

  /* ---------------------------------------------------------- skill actions */
  async function handleSkillFile(file: File | null | undefined) {
    if (!file || uploading) return;
    setUploading(true);
    try {
      const base64 = await fileToBase64(file);
      const result = await uploadSkill(file.name, base64);
      await load(false);
      flash("ok", `Uploaded skill ${result.skill.name} (SHA-256 ${result.skill.sha256.slice(0, 12)}…).`);
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setUploading(false);
      setDragging(false);
      setFileInputKey((prev) => prev + 1);
    }
  }

  async function handleInstallSkill() {
    const source = skillSource.trim();
    if (!source) {
      flash("warn", "Enter a GitHub repo, owner/repo, or raw SKILL.md URL.");
      return;
    }
    await mutate("install-skill", async () => {
      const result = await installSkill(source);
      setSkillSource("");
      await load(false);
      flash("ok", `Installed skill ${result.skill.name} from ${sourceLabel(result.origin)}.`);
    });
  }

  async function handleUpdateSkill(skill: SkillInfo) {
    await mutate(`skill-update-${skill.slug}`, async () => {
      const result = await updateSkill(skill.slug);
      await load(false);
      flash("ok", `Updated skill ${result.skill.name}.`);
    });
  }

  async function handleRemoveSkill(skill: SkillInfo) {
    await mutate(`skill-remove-${skill.slug}`, async () => {
      await deleteSkill(skill.slug);
      await load(false);
    }, `Removed skill ${skill.name}.`);
  }

  /* --------------------------------------------------------- app actions */
  function openConnect(connector: AppConnectorInfo) {
    setConnectTarget(connector);
    const initial: Record<string, string> = {};
    for (const field of connector.env_fields ?? []) initial[field] = "";
    setConnectConfig(initial);
  }

  async function handleConnectApp() {
    if (!connectTarget || connecting) return;
    setConnecting(true);
    try {
      const result = await connectApp(connectTarget.id, connectConfig);
      setConnectTarget(null);
      await load(false);
      flash("ok", `${result.connector.name} connected. Secrets are stored masked.`);
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setConnecting(false);
    }
  }

  async function handleToggleApp(app: AppConnectorInfo) {
    await mutate(`app-toggle-${app.id}`, async () => {
      await patchApp(app.id, !(app.enabled ?? true));
      await load(false);
    });
  }

  async function handleDisconnectApp(app: AppConnectorInfo) {
    await mutate(`app-del-${app.id}`, async () => {
      await disconnectApp(app.id);
      await load(false);
    }, `Disconnected ${app.name}.`);
  }

  /* ------------------------------------------------------------- derived */
  const stats = summary?.stats;
  const installedTotal = (stats?.mcp_servers ?? 0) + 1 + (stats?.skills ?? 0) + (stats?.apps ?? 0);
  const counts: Record<FilterKey, number> = {
    all: installedTotal,
    mcp: (stats?.mcp_servers ?? 0) + 1,
    skills: stats?.skills ?? 0,
    apps: stats?.apps ?? 0,
  };
  const tabCounts: Record<TabKey, number> = {
    installed: installedTotal,
    skills: stats?.skills ?? 0,
    hub: (stats?.mcp_servers ?? 0) + (catalog?.connectors.length ?? 0),
  };

  const catalogConnectors = useMemo(() => catalog?.connectors ?? [], [catalog]);
  const installedApps = summary?.apps ?? [];

  const filterChips: Array<{ key: FilterKey; label: string }> = [
    { key: "all", label: "All" },
    { key: "mcp", label: "MCP" },
    { key: "skills", label: "Skills" },
    { key: "apps", label: "Apps" },
  ];

  return (
    <div className="page integrations-view">
      <div className="page-head">
        <div>
          <p className="eyebrow">Integrations hub</p>
          <h1>Integrations</h1>
          <p className="muted small">Installed MCP servers, local skills, and app connectors — with tool discovery, safe secret masking, per-role permissions, and manifest extensions.</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn ghost" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} strokeWidth={1.8} className={loading ? "spin" : ""} /> {loading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      {error && <div className="glass panel-card form-error" role="alert">{error}</div>}
      <AnimatePresence>
        {notice && (
          <motion.div
            className={`glass-strong int-notice ${notice.tone}`}
            role="status"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4, transition: { duration: 0.14 } }}
          >
            {notice.text}
          </motion.div>
        )}
      </AnimatePresence>

      <div className="int-tabs" role="tablist" aria-label="Integration sections">
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`int-tab ${active ? "active" : ""}`}
              onClick={() => setTab(item.key)}
              data-tab={item.key}
            >
              {active && (
                <motion.span
                  className="int-tab-pill"
                  layoutId="integrations-tab-pill"
                  transition={{ type: "tween", duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                />
              )}
              <span className="int-tab-inner">
                <Icon size={14} strokeWidth={1.9} />
                {item.label}
                <span className="int-tab-count">{tabCounts[item.key]}</span>
              </span>
            </button>
          );
        })}
      </div>

      <AnimatePresence mode="wait">
        {tab === "installed" && (
          <motion.section
            key="installed"
            role="tabpanel"
            aria-label="Installed integrations"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            className="int-panel"
          >
            <div className="int-summary-strip">
              <span className="meta-chip accent"><Package size={11} strokeWidth={1.9} /> {installedTotal} installed</span>
              <span className="meta-chip ok"><CheckCircle2 size={11} strokeWidth={1.9} /> {stats?.mcp_healthy ?? 0} healthy MCP</span>
              <span className="meta-chip warn"><ShieldCheck size={11} strokeWidth={1.9} /> {stats?.mcp_attention ?? 0} need attention</span>
              <span className="meta-chip mono"><Wrench size={11} strokeWidth={1.9} /> {stats?.mcp_tools ?? 0} tools</span>
              <span className="meta-chip mono"><Sparkles size={11} strokeWidth={1.9} /> {stats?.skills ?? 0} skills</span>
              <span className="meta-chip mono"><Blocks size={11} strokeWidth={1.9} /> {stats?.apps ?? 0} apps</span>
            </div>

            <div className="filter-chips" role="group" aria-label="Installed filters">
              {filterChips.map((chip) => (
                <button
                  key={chip.key}
                  type="button"
                  className={`filter-chip ${filter === chip.key ? "active" : ""}`}
                  aria-pressed={filter === chip.key}
                  onClick={() => setFilter(chip.key)}
                >
                  {chip.label} <span className="filter-count">{counts[chip.key]}</span>
                </button>
              ))}
            </div>

            <div className="installed-grid">
              {(filter === "all" || filter === "mcp") && summary && (
                <article className="glass panel-card installed-card" data-install-kind="mcp" data-install-name={summary.internal.server.name}>
                  <div className="installed-card-head">
                    <span className="install-badge mcp">MCP</span>
                    <span className="led ok" aria-hidden="true" />
                    <strong className="installed-name">{summary.internal.server.name}</strong>
                    <span className="meta-chip mono">v{summary.internal.server.version}</span>
                  </div>
                  <p className="muted small">Internal ORX MCP server exposed over Streamable HTTP and SSE. {summary.internal.auth_required ? "Bearer token required." : "Local open access."}</p>
                  <div className="installed-meta">
                    <span className="meta-chip mono"><Wrench size={11} strokeWidth={1.9} /> {summary.internal.tool_count} tools</span>
                    <span className="meta-chip mono">{summary.internal.endpoints?.streamable_http ?? "/mcp"}</span>
                  </div>
                  <div className="installed-actions">
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() =>
                        setInspect({
                          title: summary.internal.server.name,
                          subtitle: `Internal MCP server · ${summary.internal.tool_count} tools`,
                          tools: summary.internal.tools,
                        })
                      }
                    >
                      <Wrench size={13} strokeWidth={1.9} /> Inspect Tools
                    </button>
                  </div>
                </article>
              )}

              {(filter === "all" || filter === "mcp") &&
                (summary?.mcp_servers ?? []).map((server) => (
                  <article key={`mcp-${server.id}`} className={`glass panel-card installed-card ${server.enabled ? "" : "disabled"}`} data-install-kind="mcp" data-install-name={server.name}>
                    <div className="installed-card-head">
                      <span className="install-badge mcp">MCP</span>
                      <span className={`led ${healthLed(server.health_status, server.enabled)}`} aria-hidden="true" />
                      <strong className="installed-name">{server.name}</strong>
                      <span className="meta-chip mono">{server.transport}</span>
                    </div>
                    <p className="muted small mono installed-cmd">{server.transport === "stdio" ? `${server.command} ${server.args.join(" ")}`.trim() : server.url}</p>
                    <div className="installed-meta">
                      <span className="meta-chip mono"><Wrench size={11} strokeWidth={1.9} /> {server.tool_count} tools</span>
                      <span className={`meta-chip ${server.health_status === "ok" ? "ok" : server.health_status === "error" ? "bad" : ""}`}>{server.health_status}</span>
                      {server.last_tested_at && <span className="meta-chip">tested</span>}
                    </div>
                    {server.last_error && <p className="prov-key-error mono">{server.last_error}</p>}
                    <div className="installed-actions">
                      <button type="button" className="btn sm" onClick={() => void handleTestServer(server)} disabled={Boolean(busy[`test-${server.id}`])}>
                        <Play size={12} strokeWidth={2} /> {busy[`test-${server.id}`] ? "Testing…" : "Test"}
                      </button>
                      <button
                        type="button"
                        className="btn sm ghost"
                        onClick={() => setInspect({ title: server.name, subtitle: `${server.transport} MCP server · ${server.tool_count} tools`, tools: server.tools })}
                      >
                        <Wrench size={13} strokeWidth={1.9} /> Inspect Tools
                      </button>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={server.enabled}
                        aria-label={`Enable MCP server ${server.name}`}
                        className={`switch sm`}
                        onClick={() => void handleToggleServer(server)}
                      >
                        <span className="switch-knob" />
                      </button>
                    </div>
                  </article>
                ))}

              {(filter === "all" || filter === "skills") &&
                (summary?.skills ?? []).map((skill) => (
                  <article key={`skill-${skill.slug}`} className="glass panel-card installed-card" data-install-kind="skill" data-install-name={skill.slug}>
                    <div className="installed-card-head">
                      <span className="install-badge skill">Skill</span>
                      <span className={`led ${skill.error || skill.missing ? "warn" : "ok"}`} aria-hidden="true" />
                      <strong className="installed-name">{skill.name}</strong>
                      <span className="meta-chip mono">{sourceLabel(skill.source)}</span>
                    </div>
                    <p className="muted small">{skill.description || skill.error || "No description in frontmatter."}</p>
                    <div className="installed-meta">
                      {skill.sha256 && <span className="meta-chip mono" title={skill.sha256}>sha {skill.sha256.slice(0, 10)}…</span>}
                      {(skill.installed_agents ?? []).map((agent) => (
                        <span key={agent} className="meta-chip mono">{agent}</span>
                      ))}
                    </div>
                  </article>
                ))}

              {(filter === "all" || filter === "apps") &&
                installedApps.map((app) => (
                  <article key={`app-${app.id}`} className={`glass panel-card installed-card ${app.enabled === false ? "disabled" : ""}`} data-install-kind="app" data-install-name={app.id}>
                    <div className="installed-card-head">
                      <span className="install-badge app">App</span>
                      <span className={`led ${app.enabled === false ? "" : "ok"}`} aria-hidden="true" />
                      <strong className="installed-name">{app.name}</strong>
                      <span className="meta-chip">{app.auth_type}</span>
                    </div>
                    <p className="muted small">{app.description}</p>
                    <div className="installed-meta">
                      {Object.entries(app.config ?? {}).map(([key, value]) => (
                        <span key={key} className="meta-chip mono" title={key}>{value}</span>
                      ))}
                    </div>
                    <div className="installed-actions">
                      <button
                        type="button"
                        role="switch"
                        aria-checked={app.enabled !== false}
                        aria-label={`Enable connector ${app.name}`}
                        className="switch sm"
                        onClick={() => void handleToggleApp(app)}
                      >
                        <span className="switch-knob" />
                      </button>
                    </div>
                  </article>
                ))}
            </div>

            {!summary && loading && <div className="glass panel-card empty-card">Loading integrations…</div>}
          </motion.section>
        )}

        {tab === "skills" && (
          <motion.section
            key="skills"
            role="tabpanel"
            aria-label="Skills"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            className="int-panel"
          >
            <div className="skills-top">
              <div
                className={`glass panel-card skill-dropzone ${dragging ? "dragging" : ""}`}
                onDragOver={(event) => {
                  event.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragging(false);
                  void handleSkillFile(event.dataTransfer.files?.[0]);
                }}
              >
                <input
                  key={fileInputKey}
                  ref={fileInputRef}
                  id="skill-upload-input"
                  type="file"
                  className="sr-only skill-file-input"
                  aria-label="Upload SKILL.md or zipped skill"
                  accept=".md,.zip,text/markdown,application/zip"
                  onChange={(event) => void handleSkillFile(event.target.files?.[0])}
                />
                <label htmlFor="skill-upload-input" className="skill-drop-inner">
                  <span className="skill-drop-ico"><CloudUpload size={20} strokeWidth={1.8} /></span>
                  <div>
                    <strong>{uploading ? "Uploading skill…" : "Upload Skill"}</strong>
                    <p className="muted small">Drop a <span className="mono">SKILL.md</span> or zipped skill folder here, or click to browse.</p>
                  </div>
                  <span className="btn sm ghost skill-browse"><Upload size={13} strokeWidth={1.9} /> Browse</span>
                </label>
              </div>

              <div className="glass panel-card skill-install-card">
                <div className="section-head tight">
                  <h2><FileText size={15} strokeWidth={1.9} /> Install from GitHub</h2>
                </div>
                <div className="skill-install-row">
                  <input
                    className="input mono"
                    aria-label="GitHub repo or raw SKILL.md URL"
                    placeholder="owner/repo, https://github.com/owner/repo, or raw SKILL.md URL"
                    value={skillSource}
                    onChange={(event) => setSkillSource(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        void handleInstallSkill();
                      }
                    }}
                  />
                  <button type="button" className="btn primary install-skill-btn" onClick={() => void handleInstallSkill()} disabled={Boolean(busy["install-skill"]) || !skillSource.trim()}>
                    {busy["install-skill"] ? <RefreshCw size={13} strokeWidth={1.9} className="spin" /> : <Plus size={14} strokeWidth={2.1} />}
                    {busy["install-skill"] ? "Installing…" : "Install Skill"}
                  </button>
                </div>
                <p className="muted tiny">Validated safely with a timeout, path sanitization, and a SHA-256 entry in <span className="mono">skills-lock.json</span>.</p>
              </div>
            </div>

            <div className="section-head">
              <h2><Sparkles size={15} strokeWidth={1.9} /> Discovered skills</h2>
              <span className="count-chip">{summary?.skills.length ?? 0}</span>
            </div>
            {summary && summary.skills.length === 0 && (
              <div className="glass panel-card empty-card">No skills in <span className="mono">.agents/skills</span> yet. Upload a SKILL.md or install from GitHub.</div>
            )}
            <div className="skill-list">
              {(summary?.skills ?? []).map((skill) => (
                <article key={skill.slug} className="glass panel-card skill-row" data-skill={skill.slug}>
                  <div className="skill-row-main">
                    <div className="skill-row-head">
                      <strong>{skill.name}</strong>
                      <span className="meta-chip mono">{skill.slug}</span>
                      <span className={`meta-chip ${skill.locked ? "ok" : ""}`}>{sourceLabel(skill.source)}</span>
                      {skill.locked && skill.locked_sha256 === skill.sha256 && <span className="meta-chip ok">lock verified</span>}
                      {skill.error && <span className="meta-chip bad">invalid</span>}
                    </div>
                    <p className="muted small">{skill.description || skill.error || "No description."}</p>
                    <div className="skill-row-meta">
                      {skill.sha256 && <span className="mono tiny" title={skill.sha256}>sha256 {skill.sha256.slice(0, 16)}…</span>}
                      {(skill.installed_agents ?? []).map((agent) => (
                        <span key={agent} className="meta-chip mono">{agent}</span>
                      ))}
                      <span className="mono tiny muted">{skill.path}</span>
                    </div>
                  </div>
                  <div className="skill-row-actions">
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => void handleUpdateSkill(skill)}
                      disabled={!canUpdateSkill(skill) || Boolean(busy[`skill-update-${skill.slug}`])}
                      title={canUpdateSkill(skill) ? "Re-fetch from recorded source" : "No remote source recorded"}
                    >
                      <RefreshCw size={12} strokeWidth={1.9} className={busy[`skill-update-${skill.slug}`] ? "spin" : ""} /> Update
                    </button>
                    <button
                      type="button"
                      className="btn sm danger"
                      aria-label={`Remove skill ${skill.name}`}
                      onClick={() => void handleRemoveSkill(skill)}
                      disabled={Boolean(busy[`skill-remove-${skill.slug}`])}
                    >
                      <Trash2 size={12} strokeWidth={1.9} /> Remove
                    </button>
                  </div>
                </article>
              ))}
            </div>
          </motion.section>
        )}

        {tab === "hub" && (
          <motion.section
            key="hub"
            role="tabpanel"
            aria-label="MCP Hub and apps"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            className="int-panel"
          >
            <div className="section-head">
              <h2><Server size={15} strokeWidth={1.9} /> MCP servers &amp; permissions</h2>
              <button type="button" className="btn primary add-mcp-btn" onClick={() => { setMcpProbe(null); setMcpModalOpen(true); }}>
                <Plus size={14} strokeWidth={2.2} /> Add Custom MCP
              </button>
            </div>

            <div className="hub-server-list">
              {(summary?.mcp_servers ?? []).length === 0 && (
                <div className="glass panel-card empty-card">No custom MCP servers yet. Add a stdio, Streamable HTTP, or SSE server, test it live, then save.</div>
              )}
              {(summary?.mcp_servers ?? []).map((server) => (
                <article key={`hub-${server.id}`} className="glass panel-card hub-server-card" data-mcp-server={server.name}>
                  <div className="hub-server-head">
                    <div className="hub-server-title">
                      <span className={`led ${healthLed(server.health_status, server.enabled)}`} aria-hidden="true" />
                      <strong>{server.name}</strong>
                      <span className="meta-chip mono">{server.transport}</span>
                      <span className="meta-chip mono"><Wrench size={11} strokeWidth={1.9} /> {server.tool_count} tools</span>
                      <span className={`meta-chip ${server.enabled ? "ok" : ""}`}>{server.enabled ? "enabled" : "disabled"}</span>
                    </div>
                    <div className="hub-server-actions">
                      <button type="button" className="btn sm" onClick={() => void handleTestServer(server)} disabled={Boolean(busy[`test-${server.id}`])}>
                        <Play size={12} strokeWidth={2} /> {busy[`test-${server.id}`] ? "Testing…" : "Test"}
                      </button>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={server.enabled}
                        aria-label={`Enable MCP server ${server.name} in hub`}
                        className="switch sm"
                        onClick={() => void handleToggleServer(server)}
                      >
                        <span className="switch-knob" />
                      </button>
                      <button type="button" className="icon-btn" aria-label={`Delete MCP server ${server.name}`} onClick={() => void handleDeleteServer(server)}>
                        <Trash2 size={14} strokeWidth={1.8} />
                      </button>
                    </div>
                  </div>
                  <p className="mono tiny muted hub-server-cmd">{server.transport === "stdio" ? `${server.command} ${server.args.join(" ")}`.trim() : server.url}</p>
                  {(Object.keys(server.env ?? {}).length > 0 || Object.keys(server.headers ?? {}).length > 0) && (
                    <div className="installed-meta hub-server-secrets">
                      {Object.entries(server.env ?? {}).map(([key, value]) => (
                        <span key={`env-${key}`} className="meta-chip mono" title={`${key} (masked)`}>{key}={value}</span>
                      ))}
                      {Object.entries(server.headers ?? {}).map(([key, value]) => (
                        <span key={`hdr-${key}`} className="meta-chip mono" title={`${key} (masked)`}>{key}: {value}</span>
                      ))}
                    </div>
                  )}
                  <div className="perm-matrix" role="group" aria-label={`Permissions for ${server.name}`}>
                    <span className="eyebrow perm-matrix-title">Role permissions</span>
                    {(summary?.roles ?? []).map((role) => {
                      const current = server.permissions[role.name] ?? "read";
                      return (
                        <div key={role.name} className="perm-row">
                          <span className="perm-role">{role.display_name}</span>
                          <div className="perm-options">
                            {["none", "read", "write"].map((level) => (
                              <button
                                key={level}
                                type="button"
                                className={`perm-btn ${current === level ? "active" : ""} ${level}`}
                                aria-label={`${role.display_name} ${level} access for ${server.name}`}
                                aria-pressed={current === level}
                                onClick={() => void handlePermission(server, role.name, level)}
                              >
                                {level === "none" ? "None" : level === "read" ? "Read" : "Write"}
                              </button>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </article>
              ))}
            </div>

            <div className="glass panel-card tool-search-card">
              <div className="section-head tight">
                <h2><Search size={15} strokeWidth={1.9} /> Progressive tool search</h2>
                <span className="muted tiny">Load only matching tool schemas on demand</span>
              </div>
              <div className="skill-install-row">
                <input
                  className="input"
                  aria-label="Search MCP tools"
                  placeholder="Search tools, e.g. issue, mail, lease, memory"
                  value={toolQuery}
                  onChange={(event) => setToolQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      void handleToolSearch();
                    }
                  }}
                />
                <button type="button" className="btn" onClick={() => void handleToolSearch()} disabled={searchingTools}>
                  <Search size={13} strokeWidth={1.9} /> {searchingTools ? "Searching…" : "Search"}
                </button>
              </div>
              {toolMeta && (
                <p className="muted tiny tool-search-meta">{toolMeta.matched} matched of {toolMeta.total} exposed tools.</p>
              )}
              {toolHits && toolHits.length > 0 && (
                <div className="tool-hit-list">
                  {toolHits.map((hit) => (
                    <div key={`${hit.server_id}-${hit.name}`} className="tool-hit">
                      <div className="tool-hit-head">
                        <strong className="mono">{hit.name}</strong>
                        <span className="meta-chip mono">{hit.server_name}</span>
                        <span className="field-chips">
                          {schemaFields(hit.inputSchema).map((field) => (
                            <span key={field} className="meta-chip mono">{field}</span>
                          ))}
                        </span>
                      </div>
                      <p className="muted tiny">{hit.description}</p>
                    </div>
                  ))}
                </div>
              )}
              {toolHits && toolHits.length === 0 && <p className="empty-note">No tools matched that query.</p>}
            </div>

            <div className="section-head">
              <h2><Sparkles size={15} strokeWidth={1.9} /> Manifest extensions</h2>
              <span className="count-chip">{summary?.extensions.length ?? 0}</span>
            </div>
            {(summary?.extensions ?? []).length === 0 ? (
              <div className="glass panel-card empty-card">No extensions detected. Add <span className="mono">extensions/&lt;name&gt;/manifest.yaml</span> to surface local extensions automatically.</div>
            ) : (
              <div className="ext-grid">
                {(summary?.extensions ?? []).map((extension) => (
                  <article key={extension.id} className="glass panel-card ext-card" data-extension={extension.id}>
                    <div className="installed-card-head">
                      <span className="install-badge ext">Extension</span>
                      <strong className="installed-name">{extension.name}</strong>
                      <span className="meta-chip mono">v{extension.version}</span>
                    </div>
                    <p className="muted small">{extension.description || "Manifest-driven local extension."}</p>
                    <div className="installed-meta">
                      <span className="meta-chip mono">{extension.path}</span>
                      {extension.tools.map((tool) => (
                        <span key={tool} className="meta-chip mono">{tool}</span>
                      ))}
                    </div>
                  </article>
                ))}
              </div>
            )}

            <div className="section-head">
              <h2><Blocks size={15} strokeWidth={1.9} /> Starter connector catalog</h2>
              <span className="count-chip">{catalogConnectors.filter((item) => item.installed).length}/{catalogConnectors.length} connected</span>
            </div>
            <div className="catalog-grid">
              {catalogConnectors.map((connector) => (
                <article key={connector.id} className={`glass panel-card catalog-card ${connector.installed ? "installed" : ""}`} data-connector={connector.id}>
                  <div className="catalog-head">
                    <span className="catalog-glyph" aria-hidden="true">{connector.name.slice(0, 2).toUpperCase()}</span>
                    <div className="catalog-title">
                      <strong>{connector.name}</strong>
                      <div className="catalog-chips">
                        <span className="meta-chip">{connector.category}</span>
                        <span className="meta-chip mono">{connector.auth_type}</span>
                      </div>
                    </div>
                    {connector.installed && <span className="meta-chip ok installed-badge"><CheckCircle2 size={11} strokeWidth={2} /> Installed</span>}
                  </div>
                  <p className="muted small catalog-desc">{connector.description}</p>
                  <div className="catalog-actions">
                    {connector.installed ? (
                      <>
                        <button type="button" className="btn sm" onClick={() => openConnect(connector)}>
                          <KeyRound size={12} strokeWidth={1.9} /> Configure
                        </button>
                        <button type="button" className="btn sm danger" onClick={() => void handleDisconnectApp({ ...connector, enabled: true })}>
                          <Trash2 size={12} strokeWidth={1.9} /> Disconnect
                        </button>
                      </>
                    ) : (
                      <button type="button" className="btn sm primary catalog-connect-btn" onClick={() => openConnect(connector)}>
                        <Plus size={13} strokeWidth={2.1} /> Connect
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          </motion.section>
        )}
      </AnimatePresence>

      {/* Inspect tools drawer */}
      {typeof document !== "undefined" &&
        createPortal(
          <AnimatePresence>
            {inspect && (
              <>
                <motion.button
                  type="button"
                  className="int-drawer-backdrop"
                  aria-label="Close tools drawer"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.16 }}
                  onClick={() => setInspect(null)}
                />
                <motion.aside
                  className="glass-strong int-tools-drawer"
                  aria-label={`Tools for ${inspect.title}`}
                  initial={{ x: "106%" }}
                  animate={{ x: 0 }}
                  exit={{ x: "106%", transition: { duration: 0.18 } }}
                  transition={{ type: "spring", stiffness: 360, damping: 34 }}
                >
                  <div className="int-tools-head">
                    <div>
                      <p className="eyebrow">Inspect tools</p>
                      <h2>{inspect.title}</h2>
                      <p className="muted tiny">{inspect.subtitle}</p>
                    </div>
                    <button type="button" className="icon-btn" aria-label="Close tools drawer" onClick={() => setInspect(null)}>
                      <X size={17} strokeWidth={2} />
                    </button>
                  </div>
                  <div className="int-tools-list">
                    {inspect.tools.length === 0 && (
                      <div className="empty-note">No tools discovered yet. Run Test to initialize the server and list tools.</div>
                    )}
                    {inspect.tools.map((tool) => (
                      <div key={tool.name} className="int-tool-item">
                        <div className="int-tool-head">
                          <strong className="mono">{tool.name}</strong>
                          <span className="field-chips">
                            {schemaFields(tool.inputSchema).map((field) => (
                              <span key={field} className="meta-chip mono">{field}</span>
                            ))}
                          </span>
                        </div>
                        <p className="muted small">{tool.description || "No description."}</p>
                      </div>
                    ))}
                  </div>
                </motion.aside>
              </>
            )}
          </AnimatePresence>,
          document.body,
        )}

      {/* Add Custom MCP modal */}
      <GlassModal
        open={mcpModalOpen}
        onClose={() => setMcpModalOpen(false)}
        eyebrow="Custom MCP server"
        title="Add Custom MCP"
        wide
        footer={
          <>
            <button type="button" className="btn ghost" onClick={() => setMcpModalOpen(false)}>Cancel</button>
            <button type="button" className="btn probe-mcp-btn" onClick={() => void handleProbeMcp()} disabled={probing}>
              <Play size={13} strokeWidth={2} /> {probing ? "Testing…" : "Test Connection"}
            </button>
            <button type="button" className="btn primary save-mcp-btn" onClick={() => void handleSaveMcp()} disabled={savingMcp}>
              <Plus size={14} strokeWidth={2.1} /> {savingMcp ? "Saving…" : "Save Server"}
            </button>
          </>
        }
      >
        <div className="modal-form-grid">
          <label className="field">
            <span className="field-label">Server name</span>
            <input className="input" aria-label="MCP server name" value={mcpForm.name} onChange={(event) => setMcpForm((prev) => ({ ...prev, name: event.target.value }))} placeholder="GitHub Tools" />
          </label>
          <div className="field">
            <span className="field-label">Transport</span>
            <GlassSelect
              value={mcpForm.transport}
              onChange={(value) => { setMcpForm((prev) => ({ ...prev, transport: value })); setMcpProbe(null); }}
              options={[
                { value: "stdio", label: "stdio", hint: "Local command over stdin/stdout" },
                { value: "http", label: "Streamable HTTP", hint: "POST JSON-RPC to an /mcp URL" },
                { value: "sse", label: "SSE", hint: "Legacy HTTP+SSE endpoint" },
              ]}
              ariaLabel="MCP transport"
            />
          </div>
          {mcpForm.transport === "stdio" ? (
            <>
              <label className="field">
                <span className="field-label">Command</span>
                <input className="input mono" aria-label="MCP command" value={mcpForm.command} onChange={(event) => setMcpForm((prev) => ({ ...prev, command: event.target.value }))} placeholder="npx" />
              </label>
              <label className="field">
                <span className="field-label">Args <span className="muted tiny">one per line</span></span>
                <textarea className="input textarea mono" aria-label="MCP args" value={mcpForm.args} onChange={(event) => setMcpForm((prev) => ({ ...prev, args: event.target.value }))} placeholder="-y&#10;@modelcontextprotocol/server-github" />
              </label>
            </>
          ) : (
            <label className="field span-2">
              <span className="field-label">Endpoint URL</span>
              <input className="input mono" aria-label="MCP endpoint URL" value={mcpForm.url} onChange={(event) => setMcpForm((prev) => ({ ...prev, url: event.target.value }))} placeholder="https://example.com/mcp" />
            </label>
          )}
          <label className="field">
            <span className="field-label">Environment variables <span className="muted tiny">KEY=value per line, masked</span></span>
            <textarea className="input textarea mono" aria-label="MCP environment variables" value={mcpForm.env} onChange={(event) => setMcpForm((prev) => ({ ...prev, env: event.target.value }))} placeholder="GITHUB_TOKEN=ghp_..." />
          </label>
          <label className="field">
            <span className="field-label">Headers <span className="muted tiny">Header: value per line, masked</span></span>
            <textarea className="input textarea mono" aria-label="MCP headers" value={mcpForm.headers} onChange={(event) => setMcpForm((prev) => ({ ...prev, headers: event.target.value }))} placeholder="Authorization: Bearer ..." />
          </label>
        </div>
        {mcpProbe && (
          <div className={`mcp-probe-result ${mcpProbe.ok ? "ok" : "bad"}`} role="status">
            <div className="mcp-probe-head">
              <span className={`led ${mcpProbe.ok ? "ok" : "bad"}`} aria-hidden="true" />
              <strong>{mcpProbe.ok ? `Connected in ${mcpProbe.latency_ms} ms` : "Connection failed"}</strong>
              {mcpProbe.ok && <span className="meta-chip mono">{mcpProbe.tools.length} tools · {mcpProbe.protocol_version ?? "MCP"}</span>}
            </div>
            {mcpProbe.error && <p className="mono tiny">{mcpProbe.error}</p>}
            {mcpProbe.ok && mcpProbe.tools.length > 0 && (
              <div className="field-chips">
                {mcpProbe.tools.slice(0, 12).map((tool) => (
                  <span key={tool.name} className="meta-chip mono">{tool.name}</span>
                ))}
              </div>
            )}
          </div>
        )}
        <p className="muted tiny modal-hint"><ShieldCheck size={12} strokeWidth={1.9} /> Env values and headers are encrypted at rest and shown masked. Use Test Connection to discover tools before saving.</p>
      </GlassModal>

      {/* Connect connector modal */}
      <GlassModal
        open={Boolean(connectTarget)}
        onClose={() => setConnectTarget(null)}
        eyebrow={connectTarget ? `${connectTarget.category} · ${connectTarget.auth_type}` : "Connector"}
        title={connectTarget ? `Connect ${connectTarget.name}` : "Connect"}
        footer={
          <>
            <button type="button" className="btn ghost" onClick={() => setConnectTarget(null)}>Cancel</button>
            <button type="button" className="btn primary connect-app-submit" onClick={() => void handleConnectApp()} disabled={connecting}>
              <KeyRound size={13} strokeWidth={1.9} /> {connecting ? "Connecting…" : connectTarget?.installed ? "Save Configuration" : "Connect"}
            </button>
          </>
        }
      >
        {connectTarget && (
          <>
            <p className="muted small">{connectTarget.description}</p>
            {(connectTarget.env_fields ?? []).length === 0 ? (
              <p className="empty-note">No credentials are required for this local connector. Connect adds it to your installed integrations.</p>
            ) : (
              <div className="modal-form-grid">
                {(connectTarget.env_fields ?? []).map((field) => (
                  <label key={field} className="field span-2">
                    <span className="field-label mono">{field}</span>
                    <input
                      className="input"
                      type="password"
                      autoComplete="off"
                      aria-label={field}
                      placeholder="Paste secret — stored encrypted"
                      value={connectConfig[field] ?? ""}
                      onChange={(event) => setConnectConfig((prev) => ({ ...prev, [field]: event.target.value }))}
                    />
                  </label>
                ))}
              </div>
            )}
            <p className="muted tiny modal-hint"><ShieldCheck size={12} strokeWidth={1.9} /> Secrets are encrypted at rest and only masked previews are returned.</p>
          </>
        )}
      </GlassModal>
    </div>
  );
}
