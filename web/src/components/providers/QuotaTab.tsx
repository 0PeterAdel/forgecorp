import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Activity, AlertTriangle, CheckCircle2, Clock, RefreshCw, RotateCcw, ShieldAlert } from "lucide-react";
import { clearProviderCooldown, patchQuotaSettings } from "../../api";
import type { QuotaSignalsResponse } from "../../types";
import { FlashNotice, cooldownLabel, statusClass, statusLabel, statusLed, timeAgo, type Notice } from "./shared";

export function QuotaTab({
  data,
  loading,
  flash,
  onReload,
}: {
  data: QuotaSignalsResponse | null;
  loading: boolean;
  flash: (tone: Notice["tone"], text: string) => void;
  onReload: (showSpinner?: boolean) => Promise<void>;
}) {
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState<Notice | null>(null);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  async function mutate(key: string, fn: () => Promise<void>) {
    setBusy((prev) => ({ ...prev, [key]: true }));
    try {
      await fn();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  }

  async function handleClear(keyId: number, label: string) {
    await mutate(`clear-${keyId}`, async () => {
      await clearProviderCooldown(keyId);
      await onReload(false);
      const text = `Cleared cooldown for ${label}.`;
      setNotice({ tone: "ok", text });
      flash("ok", text);
    });
  }

  async function handleAutoDisable(value: boolean) {
    await mutate("auto-disable", async () => {
      await patchQuotaSettings(value);
      await onReload(false);
      const text = `Auto-disable dead keys ${value ? "enabled" : "disabled"}.`;
      setNotice({ tone: "ok", text });
      flash("ok", text);
    });
  }

  const summary = data?.summary;
  const signals = data?.signals ?? [];
  const hot = signals.filter((signal) => signal.cooldown_active || signal.requests_429 > 0);
  const others = signals.filter((signal) => !signal.cooldown_active && signal.requests_429 === 0);

  return (
    <motion.section
      key="quota-tab"
      role="tabpanel"
      aria-label="Quota signals"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel quota-panel"
    >
      <FlashNotice notice={notice} onClose={() => setNotice(null)} />

      <div className="int-summary-strip quota-summary">
        <span className="meta-chip bad"><Clock size={11} strokeWidth={1.9} /> {summary?.active_cooldowns ?? 0} active cooldowns</span>
        <span className="meta-chip warn"><ShieldAlert size={11} strokeWidth={1.9} /> {summary?.keys_with_429 ?? 0} keys hit 429</span>
        <span className="meta-chip ok"><CheckCircle2 size={11} strokeWidth={1.9} /> {summary?.healthy_keys ?? 0} healthy</span>
        <span className="meta-chip"><AlertTriangle size={11} strokeWidth={1.9} /> {summary?.error_keys ?? 0} error</span>
        <span className="meta-chip mono"><Activity size={11} strokeWidth={1.9} /> {summary?.total_keys ?? 0} total keys</span>
      </div>

      <div className="glass panel-card prov-quota-controls">
        <div className="prov-quota-control-copy">
          <strong>Auto-disable dead keys</strong>
          <p className="muted tiny">When a probe fails with an auth or server error, turn the account off instead of retrying it on every request.</p>
        </div>
        <div className="prov-quota-control-actions">
          <button
            type="button"
            role="switch"
            aria-checked={Boolean(data?.auto_disable_dead)}
            aria-label="Auto-disable dead keys"
            className={`switch ${data?.auto_disable_dead ? "on" : ""}`}
            disabled={Boolean(busy["auto-disable"]) || !data}
            onClick={() => void handleAutoDisable(!data?.auto_disable_dead)}
          >
            <span className="switch-knob" />
          </button>
          <button type="button" className="btn sm ghost" onClick={() => void onReload()} disabled={loading}>
            <RefreshCw size={13} strokeWidth={1.9} className={loading ? "spin" : ""} /> {loading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      {loading && !data && <div className="glass panel-card empty-card">Loading quota signals…</div>}
      {data && signals.length === 0 && (
        <div className="glass panel-card empty-card">No provider accounts yet. Add a key on the Providers tab to see live quota signals.</div>
      )}

      {hot.length > 0 && (
        <div className="prov-section">
          <div className="prov-section-head">
            <div>
              <h2><Clock size={15} strokeWidth={1.9} /> Cooldowns &amp; 429 history</h2>
              <p className="prov-section-sub">Authoritative Retry-After windows and rate-limit bursts</p>
            </div>
            <span className="count-chip">{hot.length}</span>
          </div>
          <div className="prov-signal-list">
            {hot.map((signal) => (
              <article key={signal.key_id} className="glass-soft prov-signal-row" data-quota-key-id={signal.key_id}>
                <div className="prov-signal-main">
                  <span className={`led ${statusLed(signal.status)}`} aria-hidden="true" />
                  <div className="prov-signal-title">
                    <strong>{signal.provider_name} · {signal.label}</strong>
                    <span className="mono muted tiny">{signal.masked}</span>
                  </div>
                  <span className={`meta-chip prov-key-health ${statusClass(signal.status)}`}>{statusLabel(signal.status)}</span>
                  {signal.cooldown_active && (
                    <span className="prov-cooldown mono">{cooldownLabel(signal.cooldown_seconds_remaining)}</span>
                  )}
                </div>
                <div className="prov-signal-meta mono">
                  <span>ok {signal.requests_ok}</span>
                  <span>429 {signal.requests_429}</span>
                  <span>err {signal.requests_err}</span>
                  {signal.last_latency_ms != null && <span>{signal.last_latency_ms} ms</span>}
                  {signal.quota_remaining_requests != null && <span>req left {signal.quota_remaining_requests}</span>}
                  {signal.quota_remaining_tokens != null && <span>tok left {signal.quota_remaining_tokens}</span>}
                  <span title={signal.last_checked_at ?? undefined}>checked {timeAgo(signal.last_checked_at)}</span>
                </div>
                {signal.last_error && <p className="prov-key-error mono">{signal.last_error}</p>}
                <div className="prov-signal-actions">
                  <button
                    type="button"
                    className="btn sm prov-clear-cooldown-btn"
                    aria-label={`Clear cooldown for ${signal.label}`}
                    disabled={Boolean(busy[`clear-${signal.key_id}`]) || !signal.cooldown_active}
                    onClick={() => void handleClear(signal.key_id, signal.label)}
                  >
                    <RotateCcw size={12} strokeWidth={2} /> {busy[`clear-${signal.key_id}`] ? "Clearing…" : "Clear cooldown"}
                  </button>
                </div>
              </article>
            ))}
          </div>
        </div>
      )}

      {others.length > 0 && (
        <div className="prov-section">
          <div className="prov-section-head">
            <div>
              <h2><Activity size={15} strokeWidth={1.9} /> Account telemetry</h2>
              <p className="prov-section-sub">Live status, latency, and remaining quota headers</p>
            </div>
            <span className="count-chip">{others.length}</span>
          </div>
          <div className="prov-signal-list">
            {others.map((signal) => (
              <article key={signal.key_id} className="glass-soft prov-signal-row" data-quota-key-id={signal.key_id}>
                <div className="prov-signal-main">
                  <span className={`led ${statusLed(signal.status)}`} aria-hidden="true" />
                  <div className="prov-signal-title">
                    <strong>{signal.provider_name} · {signal.label}</strong>
                    <span className="mono muted tiny">{signal.masked}</span>
                  </div>
                  <span className={`meta-chip prov-key-health ${statusClass(signal.status)}`}>{statusLabel(signal.status)}</span>
                  {signal.last_latency_ms != null && <span className="prov-latency-pill mono">{signal.last_latency_ms} ms</span>}
                </div>
                <div className="prov-signal-meta mono">
                  <span>ok {signal.requests_ok}</span>
                  <span>429 {signal.requests_429}</span>
                  <span>err {signal.requests_err}</span>
                  {signal.quota_remaining_requests != null && <span>req left {signal.quota_remaining_requests}</span>}
                  {signal.quota_remaining_tokens != null && <span>tok left {signal.quota_remaining_tokens}</span>}
                  <span title={signal.last_checked_at ?? undefined}>checked {timeAgo(signal.last_checked_at)}</span>
                </div>
                {signal.last_error && <p className="prov-key-error mono">{signal.last_error}</p>}
              </article>
            ))}
          </div>
        </div>
      )}
    </motion.section>
  );
}
