import { useCallback, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Globe,
  KeyRound,
  Plus,
  RefreshCw,
  Save,
  Server,
  ShieldCheck,
  Trash2,
  Zap,
} from "lucide-react";
import {
  addProviderKey,
  createProvider,
  deleteProvider,
  deleteProviderKey,
  getProviders,
  patchProviderKey,
  syncProviderModels,
  testAllProviderKeys,
  testProviderKey,
  updateProvider,
  updateProviderRouter,
} from "../api";
import type { ProviderChannelInfo, ProviderKeyInfo, ProvidersResponse } from "../types";
import { GlassModal } from "./GlassModal";
import { GlassSelect } from "./GlassSelect";

interface Notice {
  tone: "ok" | "warn" | "bad" | "info";
  text: string;
}

interface KeyTestResult {
  ok: boolean;
  latency_ms: number;
  status_code: number | null;
  error: string | null;
}

const GLYPH: Record<string, string> = {
  freellmapi: "FL",
  gemini: "GM",
  groq: "GQ",
  openrouter: "OR",
  cerebras: "CB",
  openai: "OA",
  anthropic: "AN",
  ollama: "OL",
  custom: "CX",
};

const PRESET_LABELS: Record<string, string> = {
  freellmapi: "FreeLLMAPI",
  gemini: "Gemini",
  groq: "Groq",
  openrouter: "OpenRouter",
  cerebras: "Cerebras",
  openai: "OpenAI",
  anthropic: "Anthropic",
  ollama: "Ollama",
  custom: "Custom",
};

function cooldownLabel(iso: string | null): string {
  if (!iso) return "";
  const ms = new Date(iso).getTime() - Date.now();
  if (!Number.isFinite(ms) || ms <= 0) return "";
  const seconds = Math.ceil(ms / 1000);
  if (seconds >= 60) return `cooldown ${Math.ceil(seconds / 60)}m`;
  return `cooldown ${seconds}s`;
}

function healthLed(key: ProviderKeyInfo): string {
  if (!key.enabled) return "";
  if (key.cooldown_active) return "warn";
  if (key.health_status === "ok") return "ok";
  if (key.health_status === "rate_limited") return "warn";
  if (key.health_status === "error") return "bad";
  return "";
}

function healthLabel(key: ProviderKeyInfo): string {
  if (!key.enabled) return "disabled";
  if (key.cooldown_active) return cooldownLabel(key.cooldown_until) || "cooldown";
  if (key.health_status === "ok") return "healthy";
  if (key.health_status === "rate_limited") return "rate limited";
  if (key.health_status === "error") return "error";
  return "untested";
}

function ProviderCard({
  channel,
  expanded,
  autoDisable,
  busy,
  testResults,
  sliderDraft,
  onToggleExpand,
  onToggleAutoDisable,
  onToggleEnabled,
  onSliderDraft,
  onSliderCommit,
  onRotationChange,
  onTestAll,
  onSyncModels,
  onTestKey,
  onToggleKey,
  onDeleteKey,
  onAddKey,
  onDelete,
}: {
  channel: ProviderChannelInfo;
  expanded: boolean;
  autoDisable: boolean;
  busy: Record<string, boolean>;
  testResults: Record<number, KeyTestResult>;
  sliderDraft: { priority?: number; weight?: number } | undefined;
  onToggleExpand: () => void;
  onToggleAutoDisable: () => void;
  onToggleEnabled: () => void;
  onSliderDraft: (patch: { priority?: number; weight?: number }) => void;
  onSliderCommit: (patch: { priority?: number; weight?: number }) => void;
  onRotationChange: (value: string) => void;
  onTestAll: () => void;
  onSyncModels: () => void;
  onTestKey: (key: ProviderKeyInfo) => void;
  onToggleKey: (key: ProviderKeyInfo) => void;
  onDeleteKey: (key: ProviderKeyInfo) => void;
  onAddKey: (label: string, secret: string) => Promise<boolean>;
  onDelete: () => void;
}) {
  const [keyLabel, setKeyLabel] = useState("");
  const [keySecret, setKeySecret] = useState("");
  const [addingKey, setAddingKey] = useState(false);

  const testingAll = Boolean(busy[`all-${channel.id}`]);
  const syncing = Boolean(busy[`sync-${channel.id}`]);
  const priority = sliderDraft?.priority ?? channel.priority;
  const weight = sliderDraft?.weight ?? channel.weight;
  const rotationOptions = [
    { value: "priority", label: "Priority", hint: "Use the first healthy key" },
    { value: "round_robin", label: "Round robin", hint: "Rotate keys per request" },
    { value: "random", label: "Random", hint: "Pick a random healthy key" },
  ];
  const cardLed = !channel.enabled ? "" : channel.keys_rate_limited > 0 ? "warn" : channel.keys_error > 0 ? "bad" : channel.healthy_key_count > 0 ? "ok" : "";

  async function submitKey() {
    const secret = keySecret.trim();
    if (!secret) return;
    setAddingKey(true);
    const ok = await onAddKey(keyLabel.trim(), secret);
    setAddingKey(false);
    if (ok) {
      setKeyLabel("");
      setKeySecret("");
    }
  }

  return (
    <article className={`glass panel-card prov-card ${channel.enabled ? "" : "disabled"}`} data-provider-type={channel.provider_type} data-provider-name={channel.name}>
      <header className="prov-card-head">
        <div className="prov-glyph" aria-hidden="true">{GLYPH[channel.provider_type] ?? "CX"}</div>
        <div className="prov-title">
          <div className="prov-name-row">
            <h2>{channel.name}</h2>
            <span className="meta-chip mono">{channel.provider_type}</span>
            <span className="led tiny-led" aria-hidden="true" />
            <span className={`led tiny-led ${cardLed}`} aria-hidden="true" />
            <span className="prov-status">{channel.enabled ? (channel.healthy_key_count > 0 ? "healthy" : channel.active_key_count > 0 ? "untested" : "no keys") : "disabled"}</span>
          </div>
          <p className="prov-url mono" title={channel.base_url}>{channel.base_url || "base URL not set"}</p>
        </div>
        <div className="prov-head-actions">
          <button
            type="button"
            role="switch"
            aria-checked={channel.enabled}
            aria-label={`Toggle ${channel.name}`}
            className={`switch ${channel.enabled ? "on" : ""}`}
            onClick={onToggleEnabled}
          >
            <span className="switch-knob" />
          </button>
          <button type="button" className="icon-btn prov-delete" aria-label={`Delete ${channel.name}`} data-tip="Delete provider" onClick={onDelete}>
            <Trash2 size={15} strokeWidth={1.8} />
          </button>
        </div>
      </header>

      <div className="prov-stats">
        <span className="meta-chip"><KeyRound size={11} strokeWidth={1.9} /> {channel.active_key_count}/{channel.key_count} keys active</span>
        <span className="meta-chip ok"><CheckCircle2 size={11} strokeWidth={1.9} /> {channel.keys_ok} healthy</span>
        <span className="meta-chip warn"><Activity size={11} strokeWidth={1.9} /> {channel.keys_rate_limited} cooling</span>
        <span className="meta-chip bad"><AlertCircle size={11} strokeWidth={1.9} /> {channel.keys_error} error</span>
        {channel.has_env_key && <span className="meta-chip accent"><ShieldCheck size={11} strokeWidth={1.9} /> env key present</span>}
      </div>

      <div className="prov-controls">
        <div className="field prov-rotation">
          <span className="field-label">Rotation strategy</span>
          <GlassSelect
            value={channel.rotation_strategy}
            onChange={onRotationChange}
            options={rotationOptions}
            ariaLabel={`Rotation strategy for ${channel.name}`}
            minWidth={190}
          />
        </div>
        <label className="field prov-slider">
          <span className="field-label">Priority <span className="mono prov-slider-val">{priority}</span></span>
          <input
            type="range"
            className="range"
            aria-label={`Priority for ${channel.name}`}
            min={0}
            max={100}
            step={1}
            value={priority}
            onChange={(event) => onSliderDraft({ priority: Number(event.target.value) })}
            onMouseUp={() => onSliderCommit({ priority })}
            onTouchEnd={() => onSliderCommit({ priority })}
            onKeyUp={() => onSliderCommit({ priority })}
            onBlur={() => onSliderCommit({ priority })}
          />
        </label>
        <label className="field prov-slider">
          <span className="field-label">Weight <span className="mono prov-slider-val">{weight}</span></span>
          <input
            type="range"
            className="range"
            aria-label={`Weight for ${channel.name}`}
            min={1}
            max={10}
            step={1}
            value={weight}
            onChange={(event) => onSliderDraft({ weight: Number(event.target.value) })}
            onMouseUp={() => onSliderCommit({ weight })}
            onTouchEnd={() => onSliderCommit({ weight })}
            onKeyUp={() => onSliderCommit({ weight })}
            onBlur={() => onSliderCommit({ weight })}
          />
        </label>
      </div>

      <div className="prov-actions">
        <button type="button" className="btn sm" onClick={onTestAll} disabled={testingAll || channel.active_key_count === 0}>
          <Activity size={13} strokeWidth={1.9} /> {testingAll ? "Testing…" : "Test All Keys"}
        </button>
        <button
          type="button"
          className={`btn sm ghost prov-auto-toggle ${autoDisable ? "active" : ""}`}
          aria-pressed={autoDisable}
          onClick={onToggleAutoDisable}
          data-tip="Disable failed keys after testing"
        >
          <ShieldCheck size={13} strokeWidth={1.9} /> Auto-Disable Dead
        </button>
        <button type="button" className="btn sm" onClick={onSyncModels} disabled={syncing}>
          <RefreshCw size={13} strokeWidth={1.9} className={syncing ? "spin" : ""} /> {syncing ? "Syncing…" : "Sync Models"}
        </button>
        <button type="button" className="btn sm ghost prov-pool-toggle" aria-expanded={expanded} onClick={onToggleExpand}>
          <KeyRound size={13} strokeWidth={1.9} /> Multi-Key Pool ({channel.key_count})
          {expanded ? <ChevronUp size={13} strokeWidth={2} /> : <ChevronDown size={13} strokeWidth={2} />}
        </button>
      </div>

      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            className="prov-pool"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            <div className="prov-pool-head">
              <span className="eyebrow">Multi-key pool</span>
              <span className="muted tiny">Secrets stay encrypted at rest and are shown masked only.</span>
            </div>
            {channel.keys.length === 0 && (
              <p className="empty-note">No API keys yet. Add an account below to rotate keys and track cooldowns.</p>
            )}
            <div className="prov-key-list">
              {channel.keys.map((key) => {
                const result = testResults[key.id];
                const keyBusy = Boolean(busy[`key-${key.id}`]);
                const cooling = cooldownLabel(key.cooldown_until);
                return (
                  <div key={key.id} className={`prov-key-row ${key.enabled ? "" : "disabled"}`} data-key-id={key.id}>
                    <div className="prov-key-main">
                      <span className={`led ${healthLed(key)}`} aria-hidden="true" />
                      <strong className="prov-key-label">{key.label}</strong>
                      <span className="meta-chip mono prov-key-mask">{key.masked || "••••"}</span>
                      <span className={`meta-chip prov-key-health ${key.enabled && key.health_status === "ok" ? "ok" : key.cooldown_active || key.health_status === "rate_limited" ? "warn" : key.health_status === "error" ? "bad" : ""}`}>
                        {healthLabel(key)}
                      </span>
                      {key.last_latency_ms != null && (
                        <span className="prov-latency-pill mono" title="Last latency">{key.last_latency_ms} ms</span>
                      )}
                      {cooling && <span className="prov-cooldown mono">{cooling}</span>}
                    </div>
                    <div className="prov-key-stats mono">
                      <span title="Successful requests">ok {key.requests_ok}</span>
                      <span title="Rate-limited requests (429)">429 {key.requests_429}</span>
                      <span title="Failed requests">err {key.requests_err}</span>
                    </div>
                    {key.last_error && <p className="prov-key-error mono" title={key.last_error}>{key.last_error}</p>}
                    {result && (
                      <p className={`prov-key-result ${result.ok ? "ok" : "bad"}`}>
                        {result.ok ? `Probe ok · ${result.latency_ms} ms` : `Probe failed${result.status_code ? ` · HTTP ${result.status_code}` : ""}${result.error ? ` · ${result.error}` : ""}`}
                      </p>
                    )}
                    <div className="prov-key-actions">
                      <button type="button" className="btn sm prov-test-key" onClick={() => onTestKey(key)} disabled={keyBusy}>
                        <Zap size={12} strokeWidth={2} /> {keyBusy ? "Testing…" : "Test"}
                      </button>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={key.enabled}
                        aria-label={`Enable key ${key.label}`}
                        className={`switch sm ${key.enabled ? "on" : ""}`}
                        onClick={() => onToggleKey(key)}
                      >
                        <span className="switch-knob" />
                      </button>
                      <button type="button" className="icon-btn prov-key-delete" aria-label={`Delete key ${key.label}`} onClick={() => onDeleteKey(key)}>
                        <Trash2 size={13} strokeWidth={1.8} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
            <form
              className="prov-add-key"
              onSubmit={(event) => {
                event.preventDefault();
                void submitKey();
              }}
            >
              <div className="field prov-add-key-label">
                <span className="field-label">Label</span>
                <input
                  className="input"
                  placeholder="Account name"
                  aria-label={`New key label for ${channel.name}`}
                  value={keyLabel}
                  onChange={(event) => setKeyLabel(event.target.value)}
                />
              </div>
              <div className="field prov-add-key-secret">
                <span className="field-label">API key / secret</span>
                <input
                  className="input"
                  type="password"
                  autoComplete="off"
                  placeholder="Paste secret — stored encrypted"
                  aria-label={`New key secret for ${channel.name}`}
                  value={keySecret}
                  onChange={(event) => setKeySecret(event.target.value)}
                />
              </div>
              <button type="submit" className="btn sm primary prov-add-key-btn" disabled={addingKey || !keySecret.trim()}>
                <Plus size={13} strokeWidth={2.1} /> {addingKey ? "Adding…" : "+ Add Key / Account"}
              </button>
            </form>
          </motion.div>
        )}
      </AnimatePresence>
    </article>
  );
}

export function ProvidersView() {
  const [data, setData] = useState<ProvidersResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [autoDisable, setAutoDisable] = useState<Record<number, boolean>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [testResults, setTestResults] = useState<Record<number, KeyTestResult>>({});
  const [sliderDrafts, setSliderDrafts] = useState<Record<number, { priority?: number; weight?: number }>>({});
  const [addOpen, setAddOpen] = useState(false);
  const [routerUrl, setRouterUrl] = useState("");
  const [routerStrategy, setRouterStrategy] = useState("priority");
  const [routerDirty, setRouterDirty] = useState(false);
  const [savingRouter, setSavingRouter] = useState(false);

  const [form, setForm] = useState({
    provider_type: "groq",
    name: "",
    base_url: "",
    api_key: "",
    key_label: "Primary key",
    priority: 100,
    weight: 1,
    rotation_strategy: "priority",
    cooldown_seconds: 60,
  });
  const [creating, setCreating] = useState(false);

  const flash = (tone: Notice["tone"], text: string) => {
    setNotice({ tone, text });
    window.setTimeout(() => {
      setNotice((current) => (current && current.text === text ? null : current));
    }, 4200);
  };

  const load = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    setError(null);
    try {
      const payload = await getProviders();
      setData(payload);
      setRouterUrl((current) => (routerDirty ? current : payload.router.freellmapi_base_url || payload.router.base_url));
      setRouterStrategy((current) => (routerDirty ? current : payload.router.default_rotation_strategy));
      setExpanded((prev) => {
        const next = { ...prev };
        for (const channel of payload.providers) {
          if (next[channel.id] === undefined) next[channel.id] = channel.key_count > 0 && payload.providers.length <= 2;
        }
        return next;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, [routerDirty]);

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  async function handleUpdate(channelId: number, patch: Record<string, unknown>, okText?: string) {
    await mutate(`update-${channelId}`, async () => {
      await updateProvider(channelId, patch);
      await load(false);
    }, okText);
  }

  async function handleTestAll(channel: ProviderChannelInfo) {
    const auto = Boolean(autoDisable[channel.id]);
    await mutate(`all-${channel.id}`, async () => {
      const result = await testAllProviderKeys(channel.id, auto);
      const patch: Record<number, KeyTestResult> = {};
      for (const item of result.results) {
        patch[item.key_id] = { ok: item.ok, latency_ms: item.latency_ms, status_code: item.status_code, error: item.error };
      }
      setTestResults((prev) => ({ ...prev, ...patch }));
      await load(false);
      flash(
        result.failed === 0 ? "ok" : "warn",
        `${channel.name}: ${result.passed}/${result.tested} keys healthy${result.auto_disabled ? ` · ${result.auto_disabled} auto-disabled` : ""}.`,
      );
    });
  }

  async function handleSync(channel: ProviderChannelInfo) {
    await mutate(`sync-${channel.id}`, async () => {
      const result = await syncProviderModels(channel.id);
      if (result.ok) {
        flash("ok", `${channel.name}: discovered ${result.count} models.`);
        await load(false);
      } else {
        flash("bad", `${channel.name}: model sync failed — ${result.error ?? "unknown error"}`);
      }
    });
  }

  async function handleTestKey(key: ProviderKeyInfo) {
    await mutate(`key-${key.id}`, async () => {
      const result = await testProviderKey(key.id);
      setTestResults((prev) => ({
        ...prev,
        [key.id]: { ok: result.ok, latency_ms: result.latency_ms, status_code: result.status_code, error: result.error },
      }));
      await load(false);
      flash(result.ok ? "ok" : "warn", `${key.label}: ${result.ok ? `healthy in ${result.latency_ms} ms` : `failed${result.error ? ` (${result.error})` : ""}`}.`);
    });
  }

  async function handleToggleKey(key: ProviderKeyInfo) {
    await mutate(`keyt-${key.id}`, async () => {
      await patchProviderKey(key.id, { enabled: !key.enabled });
      await load(false);
    });
  }

  async function handleDeleteKey(key: ProviderKeyInfo) {
    await mutate(`keyd-${key.id}`, async () => {
      await deleteProviderKey(key.id);
      await load(false);
    }, `Removed key ${key.label}.`);
  }

  async function handleAddKey(channel: ProviderChannelInfo, label: string, secret: string): Promise<boolean> {
    let ok = false;
    await mutate(`addkey-${channel.id}`, async () => {
      await addProviderKey(channel.id, { label: label || undefined, secret });
      await load(false);
      ok = true;
    }, `Added key to ${channel.name}.`);
    return ok;
  }

  async function handleDeleteChannel(channel: ProviderChannelInfo) {
    await mutate(`del-${channel.id}`, async () => {
      await deleteProvider(channel.id);
      await load(false);
    }, `Deleted provider ${channel.name}.`);
  }

  async function handleCreateProvider() {
    if (creating) return;
    if (!form.name.trim()) {
      flash("warn", "Enter a provider name.");
      return;
    }
    setCreating(true);
    try {
      await createProvider({
        name: form.name.trim(),
        provider_type: form.provider_type,
        base_url: form.base_url.trim(),
        api_key: form.api_key.trim() || undefined,
        key_label: form.key_label.trim() || undefined,
        priority: Number(form.priority) || 0,
        weight: Number(form.weight) || 1,
        rotation_strategy: form.rotation_strategy,
        cooldown_seconds: Number(form.cooldown_seconds) || 60,
      });
      setAddOpen(false);
      setForm((prev) => ({ ...prev, name: "", base_url: "", api_key: "" }));
      await load(false);
      flash("ok", "Provider added.");
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  }

  async function handleSaveRouter() {
    if (savingRouter) return;
    setSavingRouter(true);
    try {
      const result = await updateProviderRouter({
        base_url: routerUrl.trim(),
        default_rotation_strategy: routerStrategy,
      });
      setData(result.provider);
      setRouterDirty(false);
      flash("ok", "Router settings saved and reloaded live.");
    } catch (err) {
      flash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSavingRouter(false);
    }
  }

  const presets = useMemo(() => {
    if (!data) return [];
    const order = ["freellmapi", "gemini", "groq", "openrouter", "cerebras", "openai", "anthropic", "ollama", "custom"];
    return order
      .filter((key) => data.presets[key])
      .map((key) => ({ key, ...data.presets[key], label: PRESET_LABELS[key] ?? key }));
  }, [data]);

  function selectPreset(key: string) {
    const preset = data?.presets[key];
    if (!preset) return;
    setForm((prev) => ({
      ...prev,
      provider_type: key,
      name: preset.name,
      base_url: preset.base_url,
    }));
  }

  const stats = data?.stats;
  const kpis = [
    { key: "channels", label: "Total Channels", value: String(stats?.total_channels ?? 0), hint: `${stats?.active_channels ?? 0} enabled`, icon: Server },
    { key: "keys", label: "Active Keys", value: String(stats?.active_keys ?? 0), hint: `${stats?.total_keys ?? 0} in pool`, icon: KeyRound },
    {
      key: "health",
      label: "Healthy / Cooling",
      value: `${stats?.healthy_keys ?? 0} / ${(stats?.rate_limited_keys ?? 0) + (stats?.error_keys ?? 0)}`,
      hint: `${stats?.rate_limited_keys ?? 0} cooling · ${stats?.error_keys ?? 0} error`,
      icon: Activity,
    },
    { key: "models", label: "Discovered Models", value: String(stats?.discovered_models ?? 0), hint: data?.router.freellmapi_live ? "FreeLLMAPI live" : "FreeLLMAPI offline", icon: Globe },
  ];

  const routerOptions = [
    { value: "priority", label: "Priority", hint: "Lowest priority number first" },
    { value: "round_robin", label: "Round robin", hint: "Rotate keys per request" },
    { value: "random", label: "Random", hint: "Random healthy key" },
  ];

  return (
    <div className="page providers-view">
      <div className="page-head">
        <div>
          <p className="eyebrow">Provider control plane</p>
          <h1>Providers</h1>
          <p className="muted small">Manage upstream LLM channels, encrypted multi-key pools, rotation strategy, live probes, and authoritative cooldowns.</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn ghost" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} strokeWidth={1.8} className={loading ? "spin" : ""} /> {loading ? "Refreshing…" : "Refresh"}
          </button>
          <button type="button" className="btn primary add-provider-btn" onClick={() => setAddOpen(true)}>
            <Plus size={15} strokeWidth={2.2} /> Add Provider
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

      <section className="kpi-strip" aria-label="Provider totals">
        {kpis.map((kpi) => {
          const Icon = kpi.icon;
          return (
            <article key={kpi.key} className="glass-soft kpi-card" data-kpi={kpi.key}>
              <span className="kpi-ico"><Icon size={15} strokeWidth={1.9} /></span>
              <div className="kpi-copy">
                <span className="kpi-label">{kpi.label}</span>
                <strong className="kpi-value">{kpi.value}</strong>
                <span className="kpi-hint">{kpi.hint}</span>
              </div>
            </article>
          );
        })}
      </section>

      <section className="glass panel-card router-card" aria-label="FreeLLMAPI router settings">
        <div className="router-card-head">
          <div className="router-title">
            <span className="approval-ico"><Zap size={16} strokeWidth={1.9} /></span>
            <div>
              <p className="eyebrow">Router settings</p>
              <h2>FreeLLMAPI gateway</h2>
            </div>
            <span className={`meta-chip ${data?.router.freellmapi_live ? "ok" : "warn"}`}>
              <span className={`led tiny-led ${data?.router.freellmapi_live ? "ok" : "warn"}`} aria-hidden="true" />
              {data?.router.freellmapi_live ? `live · ${data.router.freellmapi_models_count} models` : "offline"}
            </span>
          </div>
          <span className="meta-chip mono"><ShieldCheck size={11} strokeWidth={1.9} /> {data?.secret_storage.mode ?? "encrypted"}</span>
        </div>
        <div className="router-form">
          <label className="field router-url-field">
            <span className="field-label">FreeLLMAPI base URL</span>
            <input
              className="input mono"
              aria-label="FreeLLMAPI base URL"
              value={routerUrl}
              placeholder="http://127.0.0.1:3001/v1"
              onChange={(event) => { setRouterUrl(event.target.value); setRouterDirty(true); }}
            />
          </label>
          <div className="field router-strategy-field">
            <span className="field-label">Default rotation strategy</span>
            <GlassSelect
              value={routerStrategy}
              onChange={(value) => { setRouterStrategy(value); setRouterDirty(true); }}
              options={routerOptions}
              ariaLabel="Default rotation strategy"
              minWidth={210}
            />
          </div>
          <button type="button" className="btn primary router-save-btn" onClick={() => void handleSaveRouter()} disabled={savingRouter}>
            <Save size={14} strokeWidth={1.9} /> {savingRouter ? "Saving…" : "Save & Reload"}
          </button>
        </div>
        <p className="muted tiny router-hint">
          Keys are encrypted at rest in <span className="mono">{data?.secret_storage.keyfile ?? ".orx/secret.key"}</span> ({data?.secret_storage.algorithm ?? "local"}). Raw keys never leave the server.
        </p>
      </section>

      <section className="prov-list" aria-label="Provider channels">
        <div className="section-head">
          <h2><Server size={15} strokeWidth={1.9} /> Channels</h2>
          <span className="count-chip">{data?.count ?? 0}</span>
        </div>
        {loading && !data && <div className="glass panel-card empty-card">Loading providers…</div>}
        {!loading && data && data.providers.length === 0 && (
          <div className="glass panel-card empty-card">No provider channels yet. Use Add Provider to connect your first upstream.</div>
        )}
        {(data?.providers ?? []).map((channel) => (
          <ProviderCard
            key={channel.id}
            channel={channel}
            expanded={Boolean(expanded[channel.id])}
            autoDisable={Boolean(autoDisable[channel.id])}
            busy={busy}
            testResults={testResults}
            sliderDraft={sliderDrafts[channel.id]}
            onToggleExpand={() => setExpanded((prev) => ({ ...prev, [channel.id]: !prev[channel.id] }))}
            onToggleAutoDisable={() => setAutoDisable((prev) => ({ ...prev, [channel.id]: !prev[channel.id] }))}
            onToggleEnabled={() => void handleUpdate(channel.id, { enabled: !channel.enabled })}
            onSliderDraft={(patch) => setSliderDrafts((prev) => ({ ...prev, [channel.id]: { ...prev[channel.id], ...patch } }))}
            onSliderCommit={(patch) => {
              setSliderDrafts((prev) => ({ ...prev, [channel.id]: { ...prev[channel.id], ...patch } }));
              void handleUpdate(channel.id, patch).then(() => setSliderDrafts((prev) => {
                const next = { ...prev };
                delete next[channel.id];
                return next;
              }));
            }}
            onRotationChange={(value) => void handleUpdate(channel.id, { rotation_strategy: value })}
            onTestAll={() => void handleTestAll(channel)}
            onSyncModels={() => void handleSync(channel)}
            onTestKey={(key) => void handleTestKey(key)}
            onToggleKey={(key) => void handleToggleKey(key)}
            onDeleteKey={(key) => void handleDeleteKey(key)}
            onAddKey={(label, secret) => handleAddKey(channel, label, secret)}
            onDelete={() => void handleDeleteChannel(channel)}
          />
        ))}
      </section>

      <GlassModal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        eyebrow="New upstream channel"
        title="Add Provider"
        wide
        footer={
          <>
            <button type="button" className="btn ghost" onClick={() => setAddOpen(false)}>Cancel</button>
            <button type="button" className="btn primary create-provider-submit" onClick={() => void handleCreateProvider()} disabled={creating}>
              <Plus size={14} strokeWidth={2.1} /> {creating ? "Adding…" : "Create Provider"}
            </button>
          </>
        }
      >
        <div className="preset-grid" role="group" aria-label="Provider presets">
          {presets.map((preset) => (
            <button
              key={preset.key}
              type="button"
              className={`preset-chip ${form.provider_type === preset.key ? "active" : ""}`}
              aria-pressed={form.provider_type === preset.key}
              onClick={() => selectPreset(preset.key)}
            >
              <span className="preset-glyph" aria-hidden="true">{GLYPH[preset.key] ?? "CX"}</span>
              <span className="preset-copy">
                <strong>{preset.label}</strong>
                <span>{preset.auth}</span>
              </span>
            </button>
          ))}
        </div>
        <div className="modal-form-grid">
          <label className="field">
            <span className="field-label">Name</span>
            <input className="input" aria-label="Provider name" value={form.name} onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value }))} placeholder="Groq pool" />
          </label>
          <div className="field">
            <span className="field-label">Provider type</span>
            <GlassSelect
              value={form.provider_type}
              onChange={(value) => {
                const preset = data?.presets[value];
                setForm((prev) => ({
                  ...prev,
                  provider_type: value,
                  name: prev.name ? prev.name : preset?.name ?? prev.name,
                  base_url: preset?.base_url ?? prev.base_url,
                }));
              }}
              options={(data?.provider_types ?? ["custom"]).map((type) => ({ value: type, label: PRESET_LABELS[type] ?? type }))}
              ariaLabel="Provider type"
            />
          </div>
          <label className="field span-2">
            <span className="field-label">Base URL</span>
            <input className="input mono" aria-label="Base URL" value={form.base_url} onChange={(event) => setForm((prev) => ({ ...prev, base_url: event.target.value }))} placeholder="https://api.example.com/v1" />
          </label>
          <label className="field">
            <span className="field-label">API key / secret <span className="muted tiny">optional, encrypted</span></span>
            <input className="input" type="password" autoComplete="off" aria-label="API key" value={form.api_key} onChange={(event) => setForm((prev) => ({ ...prev, api_key: event.target.value }))} placeholder="Paste key — stored encrypted" />
          </label>
          <label className="field">
            <span className="field-label">Key label</span>
            <input className="input" aria-label="Key label" value={form.key_label} onChange={(event) => setForm((prev) => ({ ...prev, key_label: event.target.value }))} placeholder="Primary key" />
          </label>
          <div className="field">
            <span className="field-label">Rotation strategy</span>
            <GlassSelect
              value={form.rotation_strategy}
              onChange={(value) => setForm((prev) => ({ ...prev, rotation_strategy: value }))}
              options={routerOptions}
              ariaLabel="New provider rotation strategy"
            />
          </div>
          <label className="field">
            <span className="field-label">Cooldown (seconds)</span>
            <input className="input" type="number" min={0} max={86400} aria-label="Cooldown seconds" value={form.cooldown_seconds} onChange={(event) => setForm((prev) => ({ ...prev, cooldown_seconds: Number(event.target.value) }))} />
          </label>
          <label className="field">
            <span className="field-label">Priority</span>
            <input className="input" type="number" min={0} max={10000} aria-label="New provider priority" value={form.priority} onChange={(event) => setForm((prev) => ({ ...prev, priority: Number(event.target.value) }))} />
          </label>
          <label className="field">
            <span className="field-label">Weight</span>
            <input className="input" type="number" min={1} max={100} aria-label="New provider weight" value={form.weight} onChange={(event) => setForm((prev) => ({ ...prev, weight: Number(event.target.value) }))} />
          </label>
        </div>
        <p className="muted tiny modal-hint"><ShieldCheck size={12} strokeWidth={1.9} /> The key is encrypted with the local keyfile and only a masked preview is returned to the browser.</p>
      </GlassModal>
    </div>
  );
}
