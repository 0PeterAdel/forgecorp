import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Blocks, Package, Play, Plus, RefreshCw, ShieldCheck, Sparkles } from "lucide-react";
import {
  connectCatalogApp,
  createMcpServer,
  deleteMcpServer,
  disconnectCatalogConnection,
  getGatewayInfo,
  getIntegrationCatalog,
  getIntegrationsSummary,
  patchCatalogConnection,
  saveMcpPermissions,
  syncIntegrationCatalog,
  testCatalogConnection,
  testMcpConfig,
  testMcpServer,
  updateMcpServer,
} from "../api";
import type {
  CatalogAppItem,
  GatewayInfo,
  IntegrationCatalogResponse,
  IntegrationConnection,
  IntegrationsSummary,
  McpProbeResult,
  McpServerInfo,
} from "../types";
import { GlassModal } from "./GlassModal";
import { GlassSelect } from "./GlassSelect";
import { CatalogHubTab } from "./integrations/CatalogHubTab";
import { ConnectAgentsModal } from "./integrations/ConnectAgentsModal";
import { ConnectAppModal } from "./integrations/ConnectAppModal";
import { InstalledTab } from "./integrations/InstalledTab";
import { McpGateBar } from "./integrations/McpGateBar";
import { SkillsTab } from "./integrations/SkillsTab";
import { TryToolDrawer, type ToolDrawerState } from "./integrations/TryToolDrawer";

type TabKey = "installed" | "hub" | "skills";
type Notice = { tone: "ok" | "warn" | "bad" | "info"; text: string };

const PAGE_SIZE = 24;

const TABS: Array<{ key: TabKey; label: string; icon: typeof Blocks }> = [
  { key: "installed", label: "Installed", icon: Package },
  { key: "hub", label: "Apps & MCP Hub", icon: Blocks },
  { key: "skills", label: "Skills", icon: Sparkles },
];

function sameSnapshot(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  try {
    const clean = (value: unknown) =>
      JSON.stringify(value, (key, v) => (key === "timestamp" ? undefined : v));
    return clean(a) === clean(b);
  } catch {
    return false;
  }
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

export function IntegrationsView() {
  const [tab, setTab] = useState<TabKey>("installed");
  const [summary, setSummary] = useState<IntegrationsSummary | null>(null);
  const [gateway, setGateway] = useState<GatewayInfo | null>(null);
  const [catalog, setCatalog] = useState<IntegrationCatalogResponse | null>(null);
  const [catalogItems, setCatalogItems] = useState<CatalogAppItem[]>([]);
  const [catalogQuery, setCatalogQuery] = useState("");
  const [catalogCategory, setCatalogCategory] = useState("all");
  const [catalogKind, setCatalogKind] = useState("all");
  const [catalogPage, setCatalogPage] = useState(1);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [inspect, setInspect] = useState<ToolDrawerState | null>(null);

  const [connectAgentsOpen, setConnectAgentsOpen] = useState(false);
  const [revealingKey, setRevealingKey] = useState(false);

  const [connectTarget, setConnectTarget] = useState<CatalogAppItem | null>(null);
  const [connecting, setConnecting] = useState(false);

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

  const noticeTimer = useRef<number | null>(null);
  const catalogReqId = useRef(0);

  const flash = useCallback((tone: Notice["tone"], text: string) => {
    setNotice({ tone, text });
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => {
      setNotice((current) => (current && current.text === text ? null : current));
    }, 4200);
  }, []);

  useEffect(() => () => {
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
  }, []);

  const loadCore = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    setError(null);
    try {
      const [nextSummary, nextGateway] = await Promise.all([
        getIntegrationsSummary(),
        getGatewayInfo(false),
      ]);
      setSummary((prev) => (prev && sameSnapshot(prev, nextSummary) ? prev : nextSummary));
      setGateway((prev) => {
        if (prev?.key_revealed) return prev;
        return prev && sameSnapshot(prev, nextGateway) ? prev : nextGateway;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, []);

  const loadCatalog = useCallback(
    async ({
      q,
      cat,
      k,
      page,
      append,
    }: {
      q: string;
      cat: string;
      k: string;
      page: number;
      append: boolean;
    }) => {
      const reqId = ++catalogReqId.current;
      if (append) setLoadingMore(true);
      else setCatalogLoading(true);
      try {
        const res = await getIntegrationCatalog({
          q: q.trim() || undefined,
          category: cat === "all" ? undefined : cat,
          kind: k === "all" ? undefined : k,
          page,
          page_size: PAGE_SIZE,
        });
        if (reqId !== catalogReqId.current) return;
        setCatalog(res);
        setCatalogPage(page);
        setCatalogItems((prev) => (append ? [...prev, ...res.items] : res.items));
      } catch (err) {
        if (reqId === catalogReqId.current) {
          flash("bad", err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (reqId === catalogReqId.current) {
          setCatalogLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [flash],
  );

  useEffect(() => {
    void loadCore();
  }, [loadCore]);

  useEffect(() => {
    void loadCatalog({
      q: catalogQuery,
      cat: catalogCategory,
      k: catalogKind,
      page: 1,
      append: false,
    });
  }, [catalogQuery, catalogCategory, catalogKind, loadCatalog]);

  const mutate = useCallback(
    async (key: string, fn: () => Promise<void>, okText?: string) => {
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
    },
    [flash],
  );

  const refreshAll = useCallback(async () => {
    await Promise.all([
      loadCore(false),
      loadCatalog({
        q: catalogQuery,
        cat: catalogCategory,
        k: catalogKind,
        page: 1,
        append: false,
      }),
    ]);
  }, [loadCore, loadCatalog, catalogQuery, catalogCategory, catalogKind]);

  /* ------------------------------------------------------------ gate actions */
  async function handleSyncCatalog() {
    if (syncing) return;
    setSyncing(true);
    try {
      const result = await syncIntegrationCatalog();
      await refreshAll();
      flash(
        "ok",
        `Catalog synced (${result.mode}): ${result.total.toLocaleString("en-US")} deduplicated apps ready.`,
      );
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSyncing(false);
    }
  }

  async function handleToggleRevealKey(reveal: boolean) {
    setRevealingKey(true);
    try {
      const next = await getGatewayInfo(reveal);
      setGateway(next);
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setRevealingKey(false);
    }
  }

  /* --------------------------------------------------------- app connections */
  async function handleConnectSubmit(
    app: CatalogAppItem,
    payload: { credentials: Record<string, string>; env: Record<string, string> },
  ) {
    setConnecting(true);
    try {
      const res = await connectCatalogApp(app.slug, {
        credentials: payload.credentials,
        env: payload.env,
        enabled: true,
      });
      setConnectTarget(null);
      await refreshAll();
      flash(
        "ok",
        `${res.connection.name} enabled on /mcp (${res.discovered_tools} tools · ${res.discovery_mode}).`,
      );
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setConnecting(false);
    }
  }

  async function handleQuickConnect(app: CatalogAppItem) {
    await mutate(`quick-${app.slug}`, async () => {
      const res = await connectCatalogApp(app.slug, { enabled: true });
      await refreshAll();
      flash("ok", `${res.connection.name} enabled on /mcp in 1 click (${res.discovered_tools} tools).`);
    });
  }

  async function handleTestConnection(conn: IntegrationConnection) {
    await mutate(`conn-test-${conn.slug}`, async () => {
      const res = await testCatalogConnection(conn.slug);
      await loadCore(false);
      flash(
        res.ok ? "ok" : "warn",
        res.ok
          ? `${conn.name}: ready · ${res.tools.length} tools (${res.mode})`
          : `${conn.name}: ${res.error ?? "test failed"}`,
      );
    });
  }

  async function handleToggleConnection(conn: IntegrationConnection) {
    await mutate(`conn-toggle-${conn.slug}`, async () => {
      await patchCatalogConnection(conn.slug, { enabled: !conn.enabled });
      await refreshAll();
    });
  }

  async function handleDisconnectSlug(slug: string, name: string) {
    await mutate(
      `conn-del-${slug}`,
      async () => {
        await disconnectCatalogConnection(slug);
        await refreshAll();
      },
      `Disconnected ${name} from /mcp.`,
    );
  }

  async function handleConnectionPermission(
    conn: IntegrationConnection,
    role: string,
    access: string,
  ) {
    const current = conn.role_permissions?.[role] ?? "read";
    if (current === access) return;
    setSummary((prev) =>
      prev
        ? {
            ...prev,
            connections: (prev.connections ?? []).map((item) =>
              item.slug === conn.slug
                ? { ...item, role_permissions: { ...item.role_permissions, [role]: access } }
                : item,
            ),
          }
        : prev,
    );
    try {
      await patchCatalogConnection(conn.slug, { role_permissions: { [role]: access } });
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
      await loadCore(false);
    }
  }

  function handleConfigureConnection(conn: IntegrationConnection) {
    const fromCatalog = catalogItems.find((item) => item.slug === conn.slug);
    if (fromCatalog) {
      setConnectTarget(fromCatalog);
      return;
    }
    void getIntegrationCatalog({ q: conn.slug, page_size: 10 }).then((res) => {
      const found = res.items.find((item) => item.slug === conn.slug);
      if (found) setConnectTarget(found);
      else flash("warn", `Could not find catalog schema for ${conn.name}.`);
    });
  }

  /* ------------------------------------------------------------ custom MCP */
  async function handleTestServer(server: McpServerInfo) {
    await mutate(`test-${server.id}`, async () => {
      const result = await testMcpServer(server.id);
      await loadCore(false);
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
      await loadCore(false);
    });
  }

  async function handleDeleteServer(server: McpServerInfo) {
    await mutate(
      `delete-${server.id}`,
      async () => {
        await deleteMcpServer(server.id);
        await loadCore(false);
      },
      `Removed MCP server ${server.name}.`,
    );
  }

  async function handleServerPermission(server: McpServerInfo, role: string, access: string) {
    if (server.permissions[role] === access) return;
    setSummary((prev) =>
      prev
        ? {
            ...prev,
            mcp_servers: prev.mcp_servers.map((item) =>
              item.id === server.id
                ? { ...item, permissions: { ...item.permissions, [role]: access } }
                : item,
            ),
          }
        : prev,
    );
    try {
      await saveMcpPermissions(server.id, { [role]: access });
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
      await loadCore(false);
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
      setMcpProbe({
        ok: false,
        latency_ms: 0,
        error: err instanceof Error ? err.message : String(err),
        tools: [],
      });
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
      setTab("installed");
      await loadCore(false);
      flash("ok", "Custom MCP server saved.");
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSavingMcp(false);
    }
  }

  /* --------------------------------------------------------------- derived */
  const stats = summary?.stats;
  const catalogTotal = catalog?.counts?.all ?? stats?.catalog_total ?? 0;
  const installedCount =
    (summary?.connections?.length ?? 0) +
    (stats?.mcp_servers ?? 0) +
    1 +
    (stats?.skills ?? 0);

  const tabCounts: Record<TabKey, number> = {
    installed: installedCount,
    hub: catalogTotal,
    skills: stats?.skills ?? 0,
  };

  const existingConnection = useMemo(
    () =>
      connectTarget
        ? (summary?.connections ?? []).find((item) => item.slug === connectTarget.slug) ?? null
        : null,
    [connectTarget, summary?.connections],
  );

  return (
    <div className="page integrations-view">
      <div className="page-head">
        <div>
          <p className="eyebrow">Integrations &amp; MCP Gateway</p>
          <h1>Integrations</h1>
          <p className="muted small">
            One self-hosted MCP gate (<code className="mono">/mcp</code>) and deduplicated open-source app catalog for every coding agent — lazy startup, encrypted secrets, per-role permissions.
          </p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn ghost"
            onClick={() => void refreshAll()}
            disabled={loading}
          >
            <RefreshCw size={14} strokeWidth={1.8} className={loading ? "spin" : ""} />{" "}
            {loading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      <McpGateBar
        gateway={gateway}
        catalogTotal={catalogTotal}
        syncing={syncing}
        onConnectAgents={() => setConnectAgentsOpen(true)}
        onSyncCatalog={() => void handleSyncCatalog()}
        onAddCustomMcp={() => {
          setMcpProbe(null);
          setMcpModalOpen(true);
        }}
        onFlash={flash}
      />

      {error && (
        <div className="glass panel-card form-error" role="alert">
          {error}
        </div>
      )}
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
                <span className="int-tab-count tabular">
                  {tabCounts[item.key].toLocaleString("en-US")}
                </span>
              </span>
            </button>
          );
        })}
      </div>

      <AnimatePresence mode="wait">
        {tab === "installed" && (
          <InstalledTab
            summary={summary}
            loading={loading}
            busy={busy}
            onInspect={setInspect}
            onTestServer={handleTestServer}
            onToggleServer={handleToggleServer}
            onDeleteServer={handleDeleteServer}
            onServerPermission={handleServerPermission}
            onTestConnection={handleTestConnection}
            onToggleConnection={handleToggleConnection}
            onDisconnectConnection={(conn) => handleDisconnectSlug(conn.slug, conn.name)}
            onConnectionPermission={handleConnectionPermission}
            onConfigureConnection={handleConfigureConnection}
          />
        )}

        {tab === "hub" && (
          <CatalogHubTab
            catalog={catalog}
            items={catalogItems}
            loading={catalogLoading}
            loadingMore={loadingMore}
            query={catalogQuery}
            category={catalogCategory}
            kind={catalogKind}
            onQueryChange={setCatalogQuery}
            onCategoryChange={setCatalogCategory}
            onKindChange={setCatalogKind}
            onLoadMore={() =>
              void loadCatalog({
                q: catalogQuery,
                cat: catalogCategory,
                k: catalogKind,
                page: catalogPage + 1,
                append: true,
              })
            }
            onOpenConnect={setConnectTarget}
            onQuickConnect={handleQuickConnect}
            onDisconnect={(app) => handleDisconnectSlug(app.slug, app.name)}
            busy={busy}
            onFlash={flash}
          />
        )}

        {tab === "skills" && (
          <SkillsTab
            skills={summary?.skills ?? []}
            busy={busy}
            onMutate={mutate}
            onReload={loadCore}
            onFlash={flash}
          />
        )}
      </AnimatePresence>

      <TryToolDrawer
        state={inspect}
        roles={summary?.roles ?? []}
        onClose={() => setInspect(null)}
      />

      <ConnectAgentsModal
        open={connectAgentsOpen}
        onClose={() => {
          setConnectAgentsOpen(false);
          if (gateway?.key_revealed) void handleToggleRevealKey(false);
        }}
        gateway={gateway}
        onToggleReveal={handleToggleRevealKey}
        revealing={revealingKey}
        onFlash={flash}
      />

      <ConnectAppModal
        app={connectTarget}
        existing={existingConnection}
        onClose={() => setConnectTarget(null)}
        onSubmit={handleConnectSubmit}
        submitting={connecting}
      />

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
            <input
              className="input"
              aria-label="MCP server name"
              value={mcpForm.name}
              onChange={(event) => setMcpForm((prev) => ({ ...prev, name: event.target.value }))}
              placeholder="GitHub Tools"
            />
          </label>
          <div className="field">
            <span className="field-label">Transport</span>
            <GlassSelect
              value={mcpForm.transport}
              onChange={(value) => {
                setMcpForm((prev) => ({ ...prev, transport: value }));
                setMcpProbe(null);
              }}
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
                <input
                  className="input mono"
                  aria-label="MCP command"
                  value={mcpForm.command}
                  onChange={(event) => setMcpForm((prev) => ({ ...prev, command: event.target.value }))}
                  placeholder="npx"
                />
              </label>
              <label className="field">
                <span className="field-label">Args <span className="muted tiny">one per line</span></span>
                <textarea
                  className="input textarea mono"
                  aria-label="MCP args"
                  value={mcpForm.args}
                  onChange={(event) => setMcpForm((prev) => ({ ...prev, args: event.target.value }))}
                  placeholder={"-y\n@modelcontextprotocol/server-github"}
                />
              </label>
            </>
          ) : (
            <label className="field span-2">
              <span className="field-label">Endpoint URL</span>
              <input
                className="input mono"
                aria-label="MCP endpoint URL"
                value={mcpForm.url}
                onChange={(event) => setMcpForm((prev) => ({ ...prev, url: event.target.value }))}
                placeholder="https://example.com/mcp"
              />
            </label>
          )}
          <label className="field">
            <span className="field-label">Environment variables <span className="muted tiny">KEY=value per line, masked</span></span>
            <textarea
              className="input textarea mono"
              aria-label="MCP environment variables"
              value={mcpForm.env}
              onChange={(event) => setMcpForm((prev) => ({ ...prev, env: event.target.value }))}
              placeholder="GITHUB_TOKEN=ghp_..."
            />
          </label>
          <label className="field">
            <span className="field-label">Headers <span className="muted tiny">Header: value per line, masked</span></span>
            <textarea
              className="input textarea mono"
              aria-label="MCP headers"
              value={mcpForm.headers}
              onChange={(event) => setMcpForm((prev) => ({ ...prev, headers: event.target.value }))}
              placeholder="Authorization: Bearer ..."
            />
          </label>
        </div>
        {mcpProbe && (
          <div className={`mcp-probe-result ${mcpProbe.ok ? "ok" : "bad"}`} role="status">
            <div className="mcp-probe-head">
              <span className={`led ${mcpProbe.ok ? "ok" : "bad"}`} aria-hidden="true" />
              <strong>{mcpProbe.ok ? `Connected in ${mcpProbe.latency_ms} ms` : "Connection failed"}</strong>
              {mcpProbe.ok && (
                <span className="meta-chip mono tabular">
                  {mcpProbe.tools.length} tools · {mcpProbe.protocol_version ?? "MCP"}
                </span>
              )}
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
        <p className="muted tiny modal-hint">
          <ShieldCheck size={12} strokeWidth={1.9} /> Env values and headers are encrypted at rest and shown masked. Use Test Connection to discover tools before saving.
        </p>
      </GlassModal>
    </div>
  );
}
