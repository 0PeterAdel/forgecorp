import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Globe,
  KeyRound,
  Plus,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import {
  clearProviderCooldown,
  deleteProviderKey,
  enableNoKeyProviders,
  patchProviderBySlug,
  patchProviderKey,
  testProviderKey,
} from "../../api";
import type { ProviderAccountInfo, ProviderCatalogEntry, ProvidersOverview } from "../../types";
import { GlassSelect } from "../GlassSelect";
import { BrandLogo } from "./BrandLogo";
import { FlashNotice, cooldownLabel, statusClass, statusLabel, statusLed, type Notice } from "./shared";

type StatusFilter = "all" | "healthy" | "issues" | "disabled";

const ROTATION_OPTIONS = [
  { value: "priority", label: "Priority", hint: "Lowest priority number first" },
  { value: "round_robin", label: "Round-Robin", hint: "Rotate accounts per request" },
  { value: "weighted", label: "Weighted", hint: "Prefer higher-weight accounts" },
  { value: "least_latency", label: "Least Latency", hint: "Prefer the fastest healthy account" },
];

const BADGE_ORDER = [
  "no key needed",
  "paid models only",
  "slow",
  "BYOK",
  "Custom",
  "local upstream",
  "local",
  "free tier",
];

function badgesFor(entry: ProviderCatalogEntry): string[] {
  const set = new Set<string>(entry.badges || []);
  if (entry.auth_mode === "no_key") set.add("no key needed");
  if (entry.auth_mode === "paid_only") set.add("paid models only");
  if (entry.is_custom) set.add("Custom");
  if (entry.auth_mode === "api_key" && !entry.is_custom && !set.has("BYOK") && !entry.default_base_url) set.add("BYOK");
  const ordered = BADGE_ORDER.filter((badge) => set.has(badge));
  for (const badge of set) {
    if (!ordered.includes(badge)) ordered.push(badge);
  }
  return ordered;
}

function AccountRow({
  account,
  busy,
  result,
  onTest,
  onToggle,
  onClearCooldown,
  onDelete,
}: {
  account: ProviderAccountInfo;
  busy: Record<string, boolean>;
  result: { ok: boolean; text: string } | undefined;
  onTest: () => void;
  onToggle: () => void;
  onClearCooldown: () => void;
  onDelete: () => void;
}) {
  const cooling = account.cooldown_active ? cooldownLabel(Math.max(0, Math.ceil((new Date(account.cooldown_until ?? "").getTime() - Date.now()) / 1000))) : "";
  const testing = Boolean(busy[`test-${account.id}`]);
  const deleting = Boolean(busy[`delete-${account.id}`]);
  const clearing = Boolean(busy[`cooldown-${account.id}`]);
  return (
    <div className={`prov-key-row ${account.enabled ? "" : "disabled"}`} data-key-id={account.id} data-account-label={account.label}>
      <div className="prov-key-main">
        <span className={`led ${statusLed(account.status)}`} aria-hidden="true" />
        <strong className="prov-key-label">{account.label}</strong>
        <span className="meta-chip mono prov-key-mask">{account.masked || "no key"}</span>
        <span className={`meta-chip prov-key-health ${statusClass(account.status)}`}>{statusLabel(account.status)}</span>
        {account.last_latency_ms != null && (
          <span className="prov-latency-pill mono" title="Last latency">{account.last_latency_ms} ms</span>
        )}
        {cooling && <span className="prov-cooldown mono"><Clock size={10} strokeWidth={2} /> {cooling}</span>}
        {(account.quota_remaining_requests != null || account.quota_remaining_tokens != null) && (
          <span className="prov-quota-pill mono" title="Remaining quota from provider headers">
            {account.quota_remaining_requests != null ? `req ${account.quota_remaining_requests}` : ""}
            {account.quota_remaining_requests != null && account.quota_remaining_tokens != null ? " · " : ""}
            {account.quota_remaining_tokens != null ? `tok ${account.quota_remaining_tokens}` : ""}
          </span>
        )}
        <span className="meta-chip mono prov-account-rank" title="Priority and weight">p{account.priority} · w{account.weight}</span>
      </div>
      <div className="prov-key-stats mono">
        <span title="Successful requests">ok {account.requests_ok}</span>
        <span title="Rate-limited requests (429)">429 {account.requests_429}</span>
        <span title="Failed requests">err {account.requests_err}</span>
        {account.quota_remaining_requests != null && <span className="prov-quota-inline" title="Remaining requests">quota req {account.quota_remaining_requests}</span>}
        {account.quota_remaining_tokens != null && <span className="prov-quota-inline" title="Remaining tokens">quota tok {account.quota_remaining_tokens}</span>}
      </div>
      {account.last_error && <p className="prov-key-error mono" title={account.last_error}>{account.last_error}</p>}
      {result && (
        <p className={`prov-key-result ${result.ok ? "ok" : "bad"}`}>{result.text}</p>
      )}
      <div className="prov-key-actions">
        <button type="button" className="btn sm prov-test-key" onClick={onTest} disabled={testing}>
          <Zap size={12} strokeWidth={2} /> {testing ? "Testing…" : "Test"}
        </button>
        {account.cooldown_active && (
          <button
            type="button"
            className="btn sm prov-clear-cooldown-btn"
            aria-label={`Clear cooldown for ${account.label}`}
            disabled={clearing}
            onClick={onClearCooldown}
          >
            <RotateCcw size={12} strokeWidth={2} /> {clearing ? "Clearing…" : "Clear cooldown"}
          </button>
        )}
        <button
          type="button"
          role="switch"
          aria-checked={account.enabled}
          aria-label={`Enable account ${account.label}`}
          className={`switch sm ${account.enabled ? "on" : ""}`}
          onClick={onToggle}
        >
          <span className="switch-knob" />
        </button>
        <button
          type="button"
          className="icon-btn prov-key-delete"
          aria-label={`Delete account ${account.label}`}
          disabled={deleting}
          onClick={onDelete}
        >
          <Trash2 size={13} strokeWidth={1.8} />
        </button>
      </div>
    </div>
  );
}

function ProviderCard({
  entry,
  expanded,
  busy,
  testResults,
  onToggleExpand,
  onToggleEnabled,
  onRotationChange,
  onTestAccount,
  onToggleAccount,
  onClearCooldown,
  onClearCardCooldown,
  onDeleteAccount,
  onAddAccount,
}: {
  entry: ProviderCatalogEntry;
  expanded: boolean;
  busy: Record<string, boolean>;
  testResults: Record<number, { ok: boolean; text: string }>;
  onToggleExpand: () => void;
  onToggleEnabled: () => void;
  onRotationChange: (value: string) => void;
  onTestAccount: (account: ProviderAccountInfo) => void;
  onToggleAccount: (account: ProviderAccountInfo) => void;
  onClearCooldown: (account: ProviderAccountInfo) => void;
  onClearCardCooldown: () => void;
  onDeleteAccount: (account: ProviderAccountInfo) => void;
  onAddAccount: () => void;
}) {
  const badges = badgesFor(entry);
  const status = entry.configured ? entry.status : entry.enabled ? "untested" : "unconfigured";
  const needsKeyToEnable = !entry.configured && entry.auth_mode !== "no_key";
  const rotationSelectLabel = entry.name;
  const toggling = Boolean(busy[`toggle-${entry.slug}`]);

  return (
    <article
      className={`glass panel-card prov-card ${entry.enabled ? "" : "disabled"} ${expanded ? "expanded" : ""}`}
      data-provider-slug={entry.slug}
      data-provider-name={entry.name}
      data-provider-category={entry.category}
    >
      <header className="prov-card-head">
        <div className="prov-glyph" aria-hidden="true">
          <BrandLogo kind="provider" slug={entry.slug} name={entry.name} size={22} decorative />
        </div>
        <div className="prov-title">
          <div className="prov-name-row">
            <h2>{entry.name}</h2>
            <span className="led tiny-led" aria-hidden="true" />
            <span className={`led tiny-led ${statusLed(status)}`} aria-hidden="true" />
            <span className="prov-status">{statusLabel(status)}</span>
          </div>
          <div className="prov-badges">
            {badges.map((badge) => (
              <span
                key={badge}
                className={`meta-chip prov-badge ${badge === "Custom" ? "accent" : badge === "no key needed" ? "ok" : badge === "slow" || badge === "paid models only" ? "warn" : ""}`}
              >
                {badge}
              </span>
            ))}
          </div>
        </div>
        <div className="prov-head-actions">
          <button
            type="button"
            className="btn sm primary prov-add-account-btn"
            aria-label={`Add account to ${entry.name}`}
            onClick={onAddAccount}
          >
            <Plus size={12} strokeWidth={2.1} /> Add account
          </button>
          <button
            type="button"
            role="switch"
            aria-checked={entry.enabled}
            aria-label={`Toggle ${entry.name}`}
            className={`switch ${entry.enabled ? "on" : ""}`}
            disabled={toggling}
            onClick={onToggleEnabled}
            title={needsKeyToEnable ? "Add a key to activate this provider" : undefined}
          >
            <span className="switch-knob" />
          </button>
        </div>
      </header>

      <div className="prov-stats">
        <span className="meta-chip"><KeyRound size={11} strokeWidth={1.9} /> {entry.key_count} {entry.key_count === 1 ? "key" : "keys"}</span>
        {entry.configured && (
          <>
            <span className="meta-chip ok"><CheckCircle2 size={11} strokeWidth={1.9} /> {entry.healthy_count} healthy</span>
            {entry.cooling_count > 0 ? (
              <span className="meta-chip warn prov-cooling-chip"><Clock size={11} strokeWidth={1.9} /> {entry.cooling_count} cooling · 429</span>
            ) : (
              <span className="meta-chip warn"><Activity size={11} strokeWidth={1.9} /> 0 cooling</span>
            )}
            <span className="meta-chip bad"><CheckCircle2 size={11} strokeWidth={1.9} /> {entry.error_count} error</span>
            {entry.cooling_count > 0 && (
              <button type="button" className="btn sm ghost prov-clear-card-cooldown" onClick={onClearCardCooldown}>
                <RotateCcw size={11} strokeWidth={2} /> Clear cooldown
              </button>
            )}
          </>
        )}
        {entry.protocol && (
          <span className="meta-chip mono"><Globe size={11} strokeWidth={1.9} /> {entry.protocol}</span>
        )}
        {entry.base_url && <span className="prov-url mono" title={entry.base_url}>{entry.base_url}</span>}
      </div>

      <div className="prov-actions">
        <button
          type="button"
          className="btn sm ghost prov-pool-toggle"
          aria-expanded={expanded}
          aria-label={`${expanded ? "Hide" : "Show"} account pool for ${entry.name}`}
          onClick={onToggleExpand}
        >
          <KeyRound size={13} strokeWidth={1.9} /> Multi-Account Pool ({entry.key_count})
          {expanded ? <ChevronUp size={13} strokeWidth={2} /> : <ChevronDown size={13} strokeWidth={2} />}
        </button>
        {entry.auth_mode === "api_key" && (
          <span className="meta-chip prov-auth-chip"><ShieldCheck size={11} strokeWidth={1.9} /> encrypted at rest</span>
        )}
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
              <span className="eyebrow">Multi-account pool</span>
              <div className="prov-rotation">
                <GlassSelect
                  value={entry.rotation_strategy || "priority"}
                  onChange={onRotationChange}
                  options={ROTATION_OPTIONS}
                  ariaLabel={`Rotation strategy for ${rotationSelectLabel}`}
                  minWidth={190}
                  variant="chip"
                />
              </div>
            </div>
            {entry.accounts.length === 0 && (
              <p className="empty-note">
                {entry.auth_mode === "no_key"
                  ? entry.enabled
                    ? "No key needed — this provider is active without an account."
                    : "No key needed — enable this provider to activate it."
                  : "No accounts yet. Use Add account to connect one, or paste several keys at once."}
              </p>
            )}
            <div className="prov-key-list">
              {entry.accounts.map((account) => (
                <AccountRow
                  key={account.id}
                  account={account}
                  busy={busy}
                  result={testResults[account.id]}
                  onTest={() => onTestAccount(account)}
                  onToggle={() => onToggleAccount(account)}
                  onClearCooldown={() => onClearCooldown(account)}
                  onDelete={() => onDeleteAccount(account)}
                />
              ))}
            </div>
            {entry.accounts.length === 0 && entry.auth_mode !== "no_key" && (
              <div className="prov-pool-empty-action">
                <button type="button" className="btn sm primary" onClick={onAddAccount}>
                  <Plus size={13} strokeWidth={2.1} /> Add first account
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </article>
  );
}

export function ProvidersTab({
  overview,
  flash,
  onReload,
  onQuotaReload,
  onOverview,
  onAddAccount,
}: {
  overview: ProvidersOverview;
  flash: (tone: Notice["tone"], text: string) => void;
  onReload: (showSpinner?: boolean) => Promise<void>;
  onQuotaReload?: () => Promise<void>;
  onOverview: (overview: ProvidersOverview) => void;
  onAddAccount: (slug?: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [bannerDismissed, setBannerDismissed] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [testResults, setTestResults] = useState<Record<number, { ok: boolean; text: string }>>({});
  const [notice, setNotice] = useState<Notice | null>(null);

  const localFlash = (tone: Notice["tone"], text: string) => {
    setNotice({ tone, text });
    flash(tone, text);
    window.setTimeout(() => setNotice((current) => (current && current.text === text ? null : current)), 4200);
  };

  async function mutate(key: string, fn: () => Promise<void>) {
    setBusy((prev) => ({ ...prev, [key]: true }));
    try {
      await fn();
    } catch (err) {
      localFlash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  }

  async function handleToggleEnabled(entry: ProviderCatalogEntry) {
    const needsKeyToEnable = !entry.configured && entry.auth_mode !== "no_key";
    if (needsKeyToEnable) {
      onAddAccount(entry.slug);
      return;
    }
    await mutate(`toggle-${entry.slug}`, async () => {
      await patchProviderBySlug(entry.slug, { enabled: !entry.enabled });
      await onReload(false);
      localFlash("ok", `${entry.name} ${entry.enabled ? "disabled" : "enabled"}.`);
    });
  }

  async function handleRotation(entry: ProviderCatalogEntry, value: string) {
    await mutate(`rotation-${entry.slug}`, async () => {
      await patchProviderBySlug(entry.slug, { rotation_strategy: value });
      await onReload(false);
      localFlash("ok", `${entry.name}: rotation set to ${ROTATION_OPTIONS.find((item) => item.value === value)?.label ?? value}.`);
    });
  }

  async function handleTestAccount(account: ProviderAccountInfo) {
    await mutate(`test-${account.id}`, async () => {
      const result = await testProviderKey(account.id);
      setTestResults((prev) => ({
        ...prev,
        [account.id]: {
          ok: result.ok,
          text: result.ok
            ? `Probe ok · ${result.latency_ms} ms`
            : `Probe failed${result.status_code ? ` · HTTP ${result.status_code}` : ""}${result.error ? ` · ${result.error}` : ""}`,
        },
      }));
      await onReload(false);
      localFlash(result.ok ? "ok" : "warn", `${account.label}: ${result.ok ? `healthy in ${result.latency_ms} ms` : "probe failed"}.`);
    });
  }

  async function handleClearCooldown(account: ProviderAccountInfo) {
    await mutate(`cooldown-${account.id}`, async () => {
      await clearProviderCooldown(account.id);
      await Promise.all([onReload(false), onQuotaReload?.()]);
      localFlash("ok", `Cleared cooldown for ${account.label}.`);
    });
  }

  async function handleClearCardCooldown(entry: ProviderCatalogEntry) {
    const coolingAccounts = entry.accounts.filter((account) => account.cooldown_active);
    if (coolingAccounts.length === 0) return;
    await mutate(`cooldown-card-${entry.slug}`, async () => {
      for (const account of coolingAccounts) {
        await clearProviderCooldown(account.id);
      }
      await Promise.all([onReload(false), onQuotaReload?.()]);
      localFlash("ok", `Cleared ${coolingAccounts.length} cooldown${coolingAccounts.length === 1 ? "" : "s"} for ${entry.name}.`);
    });
  }

  async function handleToggleAccount(account: ProviderAccountInfo) {
    await mutate(`toggle-account-${account.id}`, async () => {
      await patchProviderKey(account.id, { enabled: !account.enabled });
      await onReload(false);
    });
  }

  async function handleDeleteAccount(account: ProviderAccountInfo) {
    await mutate(`delete-${account.id}`, async () => {
      await deleteProviderKey(account.id);
      await onReload(false);
      localFlash("ok", `Removed account ${account.label}.`);
    });
  }

  async function handleEnableNoKey() {
    await mutate("enable-no-key", async () => {
      const result = await enableNoKeyProviders();
      onOverview(result.overview);
      localFlash("ok", `Enabled ${result.enabled} no-key providers.`);
    });
  }

  function matches(entry: ProviderCatalogEntry): boolean {
    const q = query.trim().toLowerCase();
    if (q) {
      const haystack = [
        entry.name,
        entry.slug,
        entry.provider_type ?? "",
        entry.key_hint,
        entry.base_url,
        ...entry.accounts.flatMap((account) => [account.label, account.masked]),
      ].join(" ").toLowerCase();
      if (!haystack.includes(q)) return false;
    }
    if (statusFilter === "healthy") {
      return entry.configured && (entry.status === "healthy" || entry.healthy_count > 0);
    }
    if (statusFilter === "issues") {
      return entry.status === "cooling" || entry.status === "error" || entry.cooling_count > 0 || entry.error_count > 0;
    }
    if (statusFilter === "disabled") {
      return entry.configured && !entry.enabled;
    }
    return true;
  }

  const filteredModels = useMemo(() => overview.models.filter(matches), [overview.models, query, statusFilter]);
  const filteredSearch = useMemo(() => overview.search.filter(matches), [overview.search, query, statusFilter]);
  const visibleKeys = [...filteredModels, ...filteredSearch].reduce((total, entry) => total + entry.key_count, 0);
  const statusChips: Array<{ key: StatusFilter; label: string }> = [
    { key: "all", label: "All" },
    { key: "healthy", label: "Healthy" },
    { key: "issues", label: "Issues" },
    { key: "disabled", label: "Disabled" },
  ];

  function renderCards(entries: ProviderCatalogEntry[]) {
    return entries.map((entry) => (
      <ProviderCard
        key={`${entry.category}-${entry.channel_slug ?? entry.provider_type ?? entry.slug}`}
        entry={entry}
        expanded={Boolean(expanded[entry.channel_slug ?? entry.provider_type ?? entry.slug])}
        busy={busy}
        testResults={testResults}
        onToggleExpand={() => {
          const key = entry.channel_slug ?? entry.provider_type ?? entry.slug;
          setExpanded((prev) => ({ ...prev, [key]: !prev[key] }));
        }}
        onToggleEnabled={() => void handleToggleEnabled(entry)}
        onRotationChange={(value) => void handleRotation(entry, value)}
        onTestAccount={(account) => void handleTestAccount(account)}
        onToggleAccount={(account) => void handleToggleAccount(account)}
        onClearCooldown={(account) => void handleClearCooldown(account)}
        onClearCardCooldown={() => void handleClearCardCooldown(entry)}
        onDeleteAccount={(account) => void handleDeleteAccount(account)}
        onAddAccount={() => onAddAccount(entry.channel_slug ?? entry.provider_type ?? entry.slug)}
      />
    ));
  }

  const noKeyCount = overview.summary.unenabled_no_key_count;

  return (
    <motion.section
      key="providers-tab"
      role="tabpanel"
      aria-label="Providers"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel providers-panel"
    >
      <FlashNotice notice={notice} onClose={() => setNotice(null)} />

      <AnimatePresence>
        {noKeyCount > 0 && !bannerDismissed && (
          <motion.div
            className="glass-strong prov-banner"
            role="status"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4, transition: { duration: 0.14 } }}
          >
            <span className="prov-banner-copy">
              <Zap size={14} strokeWidth={1.9} />
              No-key providers available ({noKeyCount})
            </span>
            <span className="prov-banner-actions">
              <button type="button" className="btn sm primary enable-nokey-btn" onClick={() => void handleEnableNoKey()} disabled={Boolean(busy["enable-no-key"])}>
                {busy["enable-no-key"] ? "Enabling…" : "Enable all"}
              </button>
              <button
                type="button"
                className="icon-btn prov-banner-dismiss"
                aria-label="Dismiss no-key notice"
                onClick={() => setBannerDismissed(true)}
              >
                <X size={14} strokeWidth={2} />
              </button>
            </span>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="prov-filterbar">
        <label className="prov-search">
          <Search size={14} strokeWidth={1.9} aria-hidden="true" />
          <input
            className="input"
            type="search"
            aria-label="Filter providers or keys"
            placeholder="Filter providers or keys"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="filter-chips" role="group" aria-label="Provider status filters">
          {statusChips.map((chip) => (
            <button
              key={chip.key}
              type="button"
              className={`filter-chip ${statusFilter === chip.key ? "active" : ""}`}
              aria-pressed={statusFilter === chip.key}
              data-filter={chip.key}
              onClick={() => setStatusFilter(chip.key)}
            >
              {chip.label}
            </button>
          ))}
        </div>
        <span className="prov-count-label mono">{filteredModels.length + filteredSearch.length} providers · {visibleKeys} keys</span>
      </div>

      <div className="prov-section" data-provider-section="search">
        <div className="prov-section-head">
          <div>
            <h2><Search size={15} strokeWidth={1.9} /> Search</h2>
            <p className="prov-section-sub">Web search keys — used for research tools, never for chat</p>
          </div>
          <span className="count-chip">{filteredSearch.length}</span>
        </div>
        {filteredSearch.length === 0 ? (
          <div className="glass panel-card empty-card">No search providers match this filter.</div>
        ) : (
          <div className="prov-provider-grid">{renderCards(filteredSearch)}</div>
        )}
      </div>

      <div className="prov-section" data-provider-section="models">
        <div className="prov-section-head">
          <div>
            <h2><Globe size={15} strokeWidth={1.9} /> Models</h2>
            <p className="prov-section-sub">Chat, completion, and reasoning providers — BYOK, custom endpoints, and no-key pools</p>
          </div>
          <span className="count-chip">{filteredModels.length}</span>
        </div>
        {filteredModels.length === 0 ? (
          <div className="glass panel-card empty-card">No model providers match this filter.</div>
        ) : (
          <div className="prov-provider-grid">{renderCards(filteredModels)}</div>
        )}
      </div>
    </motion.section>
  );
}
