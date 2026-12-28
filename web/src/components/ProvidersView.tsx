import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Bot, Download, Plus, RefreshCw, Server } from "lucide-react";
import {
  checkAllProviders,
  getProviderAgents,
  getProvidersExport,
  getProvidersOverview,
  getQuotaSignals,
  getUnifiedKey,
  regenerateUnifiedKey,
  revealUnifiedKey,
} from "../api";
import type { AgentsResponse, ProvidersOverview, QuotaSignalsResponse, UnifiedKeyInfo } from "../types";
import { AddKeyModal } from "./providers/AddKeyModal";
import { AgentsTab } from "./providers/AgentsTab";
import { ProvidersTab } from "./providers/ProvidersTab";
import type { Notice } from "./providers/shared";

type TabKey = "providers" | "agents";

const TABS: Array<{ key: TabKey; label: string; icon: typeof Server }> = [
  { key: "providers", label: "Providers", icon: Server },
  { key: "agents", label: "Agents", icon: Bot },
];

/** Compare snapshots while ignoring volatile server timestamps. */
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

export function ProvidersView() {
  const [tab, setTab] = useState<TabKey>("providers");
  const [overview, setOverview] = useState<ProvidersOverview | null>(null);
  const [quota, setQuota] = useState<QuotaSignalsResponse | null>(null);
  const [unifiedKey, setUnifiedKey] = useState<UnifiedKeyInfo | null>(null);
  const [agents, setAgents] = useState<AgentsResponse | null>(null);
  const [agentsReveal, setAgentsReveal] = useState(false);
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [agentsLoading, setAgentsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [addOpen, setAddOpen] = useState(false);
  const [addInitialSlug, setAddInitialSlug] = useState<string | undefined>(undefined);
  const noticeTimer = useRef<number | null>(null);

  const flash = useCallback((tone: Notice["tone"], text: string) => {
    setNotice({ tone, text });
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => {
      setNotice((current) => (current && current.text === text ? null : current));
    }, 4600);
  }, []);

  useEffect(() => () => {
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
  }, []);

  const loadOverview = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    setError(null);
    try {
      const payload = await getProvidersOverview();
      setOverview((prev) => (prev && sameSnapshot(prev, payload) ? prev : payload));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, []);

  const loadQuota = useCallback(async (_showSpinner = true) => {
    try {
      const payload = await getQuotaSignals();
      setQuota((prev) => (prev && sameSnapshot(prev, payload) ? prev : payload));
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    }
  }, [flash]);

  const loadUnified = useCallback(async () => {
    try {
      const payload = await getUnifiedKey();
      setUnifiedKey((prev) => (prev && sameSnapshot(prev, payload) ? prev : payload));
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    }
  }, [flash]);

  const loadAgents = useCallback(async (reveal = false, showSpinner = true) => {
    if (showSpinner) setAgentsLoading(true);
    try {
      const payload = await getProviderAgents(reveal);
      setAgents((prev) => (prev && sameSnapshot(prev, payload) ? prev : payload));
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setAgentsLoading(false);
    }
  }, [flash]);

  useEffect(() => {
    void loadOverview();
    void loadUnified();
    void loadQuota(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (tab === "agents" && !agents) void loadAgents(agentsReveal);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  const hideKey = useCallback(() => setRevealedKey(null), []);

  const revealKey = useCallback(async (): Promise<string> => {
    const result = await revealUnifiedKey();
    setUnifiedKey(result.unified_key);
    setRevealedKey(result.key);
    return result.key;
  }, []);

  const rotateKey = useCallback(async (): Promise<string> => {
    const result = await regenerateUnifiedKey();
    setUnifiedKey(result.unified_key);
    setRevealedKey(result.key);
    setAgentsReveal(false);
    if (agents) {
      await loadAgents(false, false);
    }
    return result.key;
  }, [agents, loadAgents]);

  async function handleCheckAll() {
    setBusy((prev) => ({ ...prev, check: true }));
    try {
      const result = await checkAllProviders(Boolean(quota?.auto_disable_dead));
      flash(
        result.failed === 0 ? "ok" : "warn",
        `Checked ${result.tested} keys: ${result.passed} healthy, ${result.failed} failed${result.auto_disabled ? `, ${result.auto_disabled} auto-disabled` : ""}.`,
      );
      await Promise.all([loadOverview(false), loadQuota(false)]);
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy((prev) => ({ ...prev, check: false }));
    }
  }

  async function handleExport() {
    setBusy((prev) => ({ ...prev, export: true }));
    try {
      const payload = await getProvidersExport();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "orx-providers-export.json";
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      flash("ok", "Exported sanitized provider configuration (no secrets).");
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy((prev) => ({ ...prev, export: false }));
    }
  }

  async function handleAdded() {
    await Promise.all([loadOverview(false), loadQuota(false), loadUnified()]);
    if (agents) await loadAgents(agentsReveal, false);
  }

  async function handleAgentsReveal(next: boolean) {
    setAgentsReveal(next);
    const payload = await getProviderAgents(next);
    setAgents(payload);
  }

  const anthropicModels = useMemo(() => {
    const models = new Set<string>(["auto", "claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5"]);
    for (const entry of overview?.providers ?? []) {
      for (const account of entry.accounts) {
        for (const modelId of account.custom_models) models.add(modelId);
      }
    }
    return Array.from(models);
  }, [overview]);

  const summary = overview?.summary;
  const seenAgents = agents?.agents.filter((agent) => agent.seen_recently).length ?? 0;
  const tabCounts: Partial<Record<TabKey, number>> = {
    providers: summary?.configured_count,
    agents: agents ? seenAgents : undefined,
  };

  return (
    <div className="page providers-view" data-loading={loading ? "true" : "false"} aria-busy={loading}>
      <div className="page-head">
        <div>
          <p className="eyebrow">Provider control plane</p>
          <h1>Providers</h1>
          <p className="muted small prov-subtitle" data-provider-stats>
            {summary
              ? `${summary.configured_count} of ${summary.total_catalog_count} providers configured · ${summary.total_keys} ${summary.total_keys === 1 ? "key" : "keys"}`
              : "Loading provider catalog…"}
          </p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn ghost prov-check-all-btn"
            onClick={() => void handleCheckAll()}
            disabled={Boolean(busy.check)}
          >
            <RefreshCw size={14} strokeWidth={1.9} className={busy.check ? "spin" : ""} />
            {busy.check ? "Checking…" : "Check all"}
          </button>
          <button
            type="button"
            className="btn ghost prov-export-btn"
            onClick={() => void handleExport()}
            disabled={Boolean(busy.export)}
          >
            <Download size={14} strokeWidth={1.9} />
            {busy.export ? "Exporting…" : "Export"}
          </button>
          <button
            type="button"
            className="btn primary add-provider-btn add-key-btn"
            onClick={() => {
              setAddInitialSlug(undefined);
              setAddOpen(true);
            }}
          >
            <Plus size={15} strokeWidth={2.2} /> Add key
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

      <div className="int-tabs prov-tabs" role="tablist" aria-label="Provider sections">
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          const count = tabCounts[item.key];
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`int-tab prov-tab ${active ? "active" : ""}`}
              onClick={() => setTab(item.key)}
              data-tab={item.key}
            >
              {active && (
                <motion.span
                  className="int-tab-pill"
                  layoutId="providers-tab-pill"
                  transition={{ type: "tween", duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                />
              )}
              <span className="int-tab-inner">
                <Icon size={14} strokeWidth={1.9} />
                {item.label}
                {count !== undefined && <span className="int-tab-count">{count}</span>}
              </span>
            </button>
          );
        })}
      </div>

      <AnimatePresence mode="wait">
        {tab === "providers" && overview && (
          <ProvidersTab
            key="providers-tab"
            overview={overview}
            flash={flash}
            onReload={loadOverview}
            onQuotaReload={() => loadQuota(false)}
            onOverview={setOverview}
            onAddAccount={(slug) => {
              setAddInitialSlug(slug);
              setAddOpen(true);
            }}
          />
        )}
        {tab === "providers" && !overview && (
          <div key="providers-loading" className="glass panel-card empty-card">Loading providers…</div>
        )}

        {tab === "agents" && (
          <AgentsTab
            key="agents-tab"
            agents={agents}
            loading={agentsLoading}
            reveal={agentsReveal}
            onToggleReveal={handleAgentsReveal}
            onReload={loadAgents}
            flash={flash}
            unifiedKey={unifiedKey}
            revealedKey={revealedKey}
            onRevealKey={revealKey}
            onHideKey={hideKey}
            onRotateKey={rotateKey}
            onUpdatedInfo={setUnifiedKey}
            anthropicModels={anthropicModels}
          />
        )}
      </AnimatePresence>

      <AddKeyModal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        initialSlug={addInitialSlug}
        overview={overview}
        flash={flash}
        onAdded={handleAdded}
      />
    </div>
  );
}
