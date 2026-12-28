import { useState } from "react";
import { motion } from "framer-motion";
import {
  Blocks,
  CheckCircle2,
  KeyRound,
  Package,
  Play,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wrench,
} from "lucide-react";
import type {
  IntegrationConnection,
  IntegrationsSummary,
  McpServerInfo,
} from "../../types";
import { AppLogo } from "../providers/BrandLogo";
import type { ToolDrawerState } from "./TryToolDrawer";

type FilterKey = "all" | "apps" | "mcp" | "skills";

function healthLed(status: string, enabled = true): string {
  if (!enabled) return "";
  if (status === "ok" || status === "connected") return "ok";
  if (status === "error") return "bad";
  if (status === "rate_limited") return "warn";
  return "";
}

function sourceLabel(source: string): string {
  if (!source) return "local";
  if (source.startsWith("upload:")) return "upload";
  if (source.startsWith("http") || source.startsWith("git@") || source.includes("/")) return "github";
  return "local";
}

function kindBadge(kind: string): string {
  if (kind === "mcp_http" || kind === "mcp_stdio") return "MCP";
  if (kind === "rest_spec") return "REST";
  return kind.toUpperCase();
}

export function InstalledTab({
  summary,
  loading,
  busy,
  onInspect,
  onTestServer,
  onToggleServer,
  onDeleteServer,
  onServerPermission,
  onTestConnection,
  onToggleConnection,
  onDisconnectConnection,
  onConnectionPermission,
  onConfigureConnection,
}: {
  summary: IntegrationsSummary | null;
  loading: boolean;
  busy: Record<string, boolean>;
  onInspect: (state: ToolDrawerState) => void;
  onTestServer: (server: McpServerInfo) => Promise<void>;
  onToggleServer: (server: McpServerInfo) => Promise<void>;
  onDeleteServer: (server: McpServerInfo) => Promise<void>;
  onServerPermission: (server: McpServerInfo, role: string, access: string) => Promise<void>;
  onTestConnection: (conn: IntegrationConnection) => Promise<void>;
  onToggleConnection: (conn: IntegrationConnection) => Promise<void>;
  onDisconnectConnection: (conn: IntegrationConnection) => Promise<void>;
  onConnectionPermission: (conn: IntegrationConnection, role: string, access: string) => Promise<void>;
  onConfigureConnection: (conn: IntegrationConnection) => void;
}) {
  const [filter, setFilter] = useState<FilterKey>("all");
  const [openPerms, setOpenPerms] = useState<Record<string, boolean>>({});

  const stats = summary?.stats;
  const connections = summary?.connections ?? [];
  const servers = summary?.mcp_servers ?? [];
  const skills = summary?.skills ?? [];
  const extensions = summary?.extensions ?? [];
  const roles = summary?.roles ?? [];

  const installedTotal = connections.length + servers.length + 1 + skills.length;
  const counts: Record<FilterKey, number> = {
    all: installedTotal,
    apps: connections.length,
    mcp: servers.length + 1,
    skills: skills.length,
  };

  const filterChips: Array<{ key: FilterKey; label: string }> = [
    { key: "all", label: "All" },
    { key: "apps", label: "Apps" },
    { key: "mcp", label: "MCP" },
    { key: "skills", label: "Skills" },
  ];

  const totalTools =
    (stats?.mcp_tools ?? 0) +
    connections.reduce((sum, item) => sum + (item.enabled ? item.tool_count : 0), 0);

  return (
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
        <span className="meta-chip accent tabular">
          <Package size={11} strokeWidth={1.9} /> {installedTotal} installed
        </span>
        <span className="meta-chip ok tabular">
          <Blocks size={11} strokeWidth={1.9} /> {connections.filter((c) => c.enabled).length} connected apps
        </span>
        <span className="meta-chip ok tabular">
          <CheckCircle2 size={11} strokeWidth={1.9} /> {stats?.mcp_healthy ?? 0} healthy MCP
        </span>
        <span className="meta-chip warn tabular">
          <ShieldCheck size={11} strokeWidth={1.9} /> {stats?.mcp_attention ?? 0} need attention
        </span>
        <span className="meta-chip mono tabular">
          <Wrench size={11} strokeWidth={1.9} /> {totalTools} tools
        </span>
        <span className="meta-chip mono tabular">
          <Sparkles size={11} strokeWidth={1.9} /> {skills.length} skills
        </span>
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
            {chip.label} <span className="filter-count tabular">{counts[chip.key]}</span>
          </button>
        ))}
      </div>

      <div className="installed-grid">
        {(filter === "all" || filter === "apps") &&
          connections.map((conn) => {
            const permsOpen = Boolean(openPerms[conn.slug]);
            const perms = conn.role_permissions ?? conn.permissions ?? {};
            return (
              <article
                key={`conn-${conn.slug}`}
                className={`glass panel-card installed-card ${conn.enabled ? "" : "disabled"}`}
                data-install-kind="app"
                data-install-name={conn.slug}
              >
                <div className="installed-card-head">
                  <AppLogo
                    slug={conn.slug}
                    logoSlug={conn.logo_slug}
                    name={conn.name}
                    category={conn.category}
                    size={20}
                  />
                  <span className={`led ${healthLed(conn.status, conn.enabled)}`} aria-hidden="true" />
                  <strong className="installed-name" title={conn.name}>{conn.name}</strong>
                  <span className={`install-badge ${conn.kind === "rest_spec" ? "app" : "mcp"}`}>
                    {kindBadge(conn.kind)}
                  </span>
                </div>
                <p className="muted small installed-desc">
                  {conn.description || `${conn.category} integration exposed through /mcp.`}
                </p>
                <div className="installed-meta">
                  <span className="meta-chip mono tabular">
                    <Wrench size={11} strokeWidth={1.9} /> {conn.tool_count} tools
                  </span>
                  <span
                    className={`meta-chip ${
                      !conn.enabled ? "" : conn.status === "connected" ? "ok" : conn.status === "error" ? "bad" : ""
                    }`}
                  >
                    {conn.enabled ? conn.status : "disabled"}
                  </span>
                  {Object.entries(conn.config ?? {}).slice(0, 2).map(([key, value]) => (
                    <span key={key} className="meta-chip mono" title={`${key} (masked)`}>{value}</span>
                  ))}
                </div>
                {conn.last_error && <p className="prov-key-error mono">{conn.last_error}</p>}

                {permsOpen && (
                  <div className="perm-matrix" role="group" aria-label={`Permissions for ${conn.name}`}>
                    <span className="eyebrow perm-matrix-title">Role permissions</span>
                    {roles.map((role) => {
                      const current = perms[role.name] ?? "read";
                      return (
                        <div key={role.name} className="perm-row">
                          <span className="perm-role">{role.display_name}</span>
                          <div className="perm-options">
                            {["none", "read", "write"].map((level) => (
                              <button
                                key={level}
                                type="button"
                                className={`perm-btn ${current === level ? "active" : ""} ${level}`}
                                aria-label={`${role.display_name} ${level} access for ${conn.name}`}
                                aria-pressed={current === level}
                                onClick={() => void onConnectionPermission(conn, role.name, level)}
                              >
                                {level === "none" ? "None" : level === "read" ? "Read" : "Write"}
                              </button>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="installed-actions">
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => void onTestConnection(conn)}
                    disabled={Boolean(busy[`conn-test-${conn.slug}`])}
                  >
                    <Play size={12} strokeWidth={2} /> {busy[`conn-test-${conn.slug}`] ? "Testing…" : "Test"}
                  </button>
                  <button
                    type="button"
                    className={`btn sm ghost ${permsOpen ? "active-toggle" : ""}`}
                    aria-expanded={permsOpen}
                    onClick={() => setOpenPerms((prev) => ({ ...prev, [conn.slug]: !prev[conn.slug] }))}
                  >
                    <ShieldCheck size={12} strokeWidth={1.9} /> Permissions
                  </button>
                  <button
                    type="button"
                    className="btn sm ghost"
                    onClick={() =>
                      onInspect({
                        title: conn.name,
                        subtitle: `${kindBadge(conn.kind)} · ${conn.tool_count} tools`,
                        tools: conn.tools,
                        appSlug: conn.slug,
                      })
                    }
                  >
                    <Wrench size={12} strokeWidth={1.9} /> Try Tool
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    title={`Configure ${conn.name}`}
                    aria-label={`Configure ${conn.name}`}
                    onClick={() => onConfigureConnection(conn)}
                  >
                    <KeyRound size={13} strokeWidth={1.9} />
                  </button>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={conn.enabled}
                    aria-label={`Enable app ${conn.name}`}
                    className="switch sm"
                    onClick={() => void onToggleConnection(conn)}
                  >
                    <span className="switch-knob" />
                  </button>
                  <button
                    type="button"
                    className="icon-btn prov-delete"
                    title={`Disconnect ${conn.name}`}
                    aria-label={`Disconnect ${conn.name}`}
                    disabled={Boolean(busy[`conn-del-${conn.slug}`])}
                    onClick={() => void onDisconnectConnection(conn)}
                  >
                    <Trash2 size={13} strokeWidth={1.8} />
                  </button>
                </div>
              </article>
            );
          })}

        {(filter === "all" || filter === "mcp") && summary && (
          <article
            className="glass panel-card installed-card"
            data-install-kind="mcp"
            data-install-name={summary.internal.server.name}
          >
            <div className="installed-card-head">
              <span className="install-badge mcp">MCP</span>
              <span className="led ok" aria-hidden="true" />
              <strong className="installed-name">{summary.internal.server.name}</strong>
              <span className="meta-chip mono">v{summary.internal.server.version}</span>
            </div>
            <p className="muted small">
              Internal ORX MCP server exposed over Streamable HTTP and SSE.{" "}
              {summary.internal.auth_required ? "Bearer token required." : "Unified ORX key auth."}
            </p>
            <div className="installed-meta">
              <span className="meta-chip mono tabular">
                <Wrench size={11} strokeWidth={1.9} /> {summary.internal.tool_count} tools
              </span>
              <span className="meta-chip mono">{summary.internal.endpoints?.streamable_http ?? "/mcp"}</span>
            </div>
            <div className="installed-actions">
              <button
                type="button"
                className="btn sm"
                onClick={() =>
                  onInspect({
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
          servers.map((server) => (
            <article
              key={`mcp-${server.id}`}
              className={`glass panel-card installed-card hub-server-card ${server.enabled ? "" : "disabled"}`}
              data-install-kind="mcp"
              data-install-name={server.name}
              data-mcp-server={server.name}
            >
              <div className="installed-card-head hub-server-head">
                <div className="hub-server-title">
                  <span className="install-badge mcp">MCP</span>
                  <span className={`led ${healthLed(server.health_status, server.enabled)}`} aria-hidden="true" />
                  <strong className="installed-name">{server.name}</strong>
                  <span className="meta-chip mono">{server.transport}</span>
                </div>
                <div className="hub-server-actions">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={server.enabled}
                    aria-label={`Enable MCP server ${server.name}`}
                    className="switch sm"
                    onClick={() => void onToggleServer(server)}
                  >
                    <span className="switch-knob" />
                  </button>
                  <button
                    type="button"
                    className="icon-btn prov-delete"
                    aria-label={`Delete MCP server ${server.name}`}
                    onClick={() => void onDeleteServer(server)}
                  >
                    <Trash2 size={13} strokeWidth={1.8} />
                  </button>
                </div>
              </div>
              <p className="muted small mono installed-cmd hub-server-cmd">
                {server.transport === "stdio" ? `${server.command} ${server.args.join(" ")}`.trim() : server.url}
              </p>
              <div className="installed-meta">
                <span className="meta-chip mono tabular">
                  <Wrench size={11} strokeWidth={1.9} /> {server.tool_count} tools
                </span>
                <span
                  className={`meta-chip ${
                    server.health_status === "ok" ? "ok" : server.health_status === "error" ? "bad" : ""
                  }`}
                >
                  {server.health_status}
                </span>
              </div>
              {(Object.keys(server.env ?? {}).length > 0 || Object.keys(server.headers ?? {}).length > 0) && (
                <div className="installed-meta hub-server-secrets">
                  {Object.entries(server.env ?? {}).map(([key, value]) => (
                    <span key={`env-${key}`} className="meta-chip mono" title={`${key} (masked)`}>
                      {key}={value}
                    </span>
                  ))}
                  {Object.entries(server.headers ?? {}).map(([key, value]) => (
                    <span key={`hdr-${key}`} className="meta-chip mono" title={`${key} (masked)`}>
                      {key}: {value}
                    </span>
                  ))}
                </div>
              )}
              {server.last_error && <p className="prov-key-error mono">{server.last_error}</p>}

              <div className="perm-matrix" role="group" aria-label={`Permissions for ${server.name}`}>
                <span className="eyebrow perm-matrix-title">Role permissions</span>
                {roles.map((role) => {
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
                            onClick={() => void onServerPermission(server, role.name, level)}
                          >
                            {level === "none" ? "None" : level === "read" ? "Read" : "Write"}
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="installed-actions">
                <button
                  type="button"
                  className="btn sm"
                  onClick={() => void onTestServer(server)}
                  disabled={Boolean(busy[`test-${server.id}`])}
                >
                  <Play size={12} strokeWidth={2} /> {busy[`test-${server.id}`] ? "Testing…" : "Test"}
                </button>
                <button
                  type="button"
                  className="btn sm ghost"
                  onClick={() =>
                    onInspect({
                      title: server.name,
                      subtitle: `${server.transport} MCP server · ${server.tool_count} tools`,
                      tools: server.tools,
                    })
                  }
                >
                  <Wrench size={13} strokeWidth={1.9} /> Inspect Tools
                </button>
              </div>
            </article>
          ))}

        {(filter === "all" || filter === "skills") &&
          skills.map((skill) => (
            <article
              key={`skill-${skill.slug}`}
              className="glass panel-card installed-card"
              data-install-kind="skill"
              data-install-name={skill.slug}
            >
              <div className="installed-card-head">
                <span className="install-badge skill">Skill</span>
                <span className={`led ${skill.error || skill.missing ? "warn" : "ok"}`} aria-hidden="true" />
                <strong className="installed-name">{skill.name}</strong>
                <span className="meta-chip mono">{sourceLabel(skill.source)}</span>
              </div>
              <p className="muted small installed-desc">
                {skill.description || skill.error || "No description in frontmatter."}
              </p>
              <div className="installed-meta">
                {skill.sha256 && (
                  <span className="meta-chip mono" title={skill.sha256}>
                    sha {skill.sha256.slice(0, 10)}…
                  </span>
                )}
                {(skill.installed_agents ?? []).map((agent) => (
                  <span key={agent} className="meta-chip mono">{agent}</span>
                ))}
              </div>
            </article>
          ))}
      </div>

      {extensions.length > 0 && (
        <>
          <div className="section-head">
            <h2><Sparkles size={15} strokeWidth={1.9} /> Manifest extensions</h2>
            <span className="count-chip tabular">{extensions.length}</span>
          </div>
          <div className="ext-grid">
            {extensions.map((extension) => (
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
        </>
      )}

      {!summary && loading && (
        <div className="glass panel-card empty-card">Loading integrations…</div>
      )}
    </motion.section>
  );
}
