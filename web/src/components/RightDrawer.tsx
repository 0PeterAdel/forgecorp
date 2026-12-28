import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  Check,
  Cpu,
  Gauge,
  GitBranch,
  HardDrive,
  Layers,
  RefreshCw,
  RotateCcw,
  Save,
  Scissors,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Timer,
  X,
  Zap,
} from "lucide-react";
import type {
  AccentKey,
  BackendSettings,
  Channel,
  Density,
  DirMode,
  DrawerTab,
  FleetInfo,
  ModelsResponse,
  PlaybooksResponse,
  RoleInfo,
  SceneKey,
  SettingsResponse,
  Telemetry,
} from "../types";
import { channelLabel, contextEstimate, formatMb, formatUptime } from "../lib/format";
import { useSettings } from "../lib/settings";
import { useWallpaper } from "../lib/wallpaper";
import type { ThreadMessage } from "../types";
import { Sparkline } from "./Sparkline";
import { GlassSelect } from "./GlassSelect";

interface Props {
  open: boolean;
  tab: DrawerTab;
  onTabChange: (tab: DrawerTab) => void;
  onClose: () => void;
  isMobile: boolean;
  telemetry: Telemetry | null;
  fleet: FleetInfo | null;
  models: ModelsResponse | null;
  selectedChannel: Channel | null;
  messages: ThreadMessage[];
  roles: RoleInfo[];
  playbooks: PlaybooksResponse | null;
  settings: BackendSettings;
  settingsInfo: SettingsResponse | null;
  fleetLoading: boolean;
  onRefreshFleet: () => void;
  onRefreshPlaybooks: () => void;
  onPruneRule: (role: string, ruleId: number) => Promise<void>;
  onSaveRoles: (updates: Record<string, { preferred_harness?: string; preferred_tier?: string; model?: string }>) => Promise<void>;
  onSaveSettings: (patch: Partial<BackendSettings>) => Promise<void>;
}

const HARNESSES = ["opencode", "codex", "agy", "claude", "pi"];
const TIERS = ["1-expert", "strong", "standard", "economy"];
const ACCENTS: Array<{ key: AccentKey; label: string; color: string }> = [
  { key: "ice", label: "Ice Cyan", color: "#38BDF8" },
  { key: "ocean", label: "Deep Ocean", color: "#60A5FA" },
  { key: "emerald", label: "Emerald Pulse", color: "#34D399" },
  { key: "obsidian", label: "Obsidian Mono", color: "#CBD5E1" },
];
const SCENES: Array<{ key: SceneKey; label: string; hint: string; preview: string; kind: "Live" | "Static" }> = [
  {
    key: "clouds",
    label: "Clouds",
    hint: "Moonlit horizon",
    kind: "Live",
    preview: "linear-gradient(180deg, #081226 0%, #14305c 55%, #0a1730 100%)",
  },
  {
    key: "orbital",
    label: "Orbital",
    hint: "Slow rotating rings",
    kind: "Live",
    preview:
      "radial-gradient(circle at 50% 45%, rgba(125,211,252,0.9) 0 8%, transparent 9% 18%, rgba(125,211,252,0.55) 19% 20%, transparent 21%), linear-gradient(180deg, #060b1c, #0c1c3d)",
  },
  {
    key: "aurora",
    label: "Aurora",
    hint: "Drifting ribbons",
    kind: "Live",
    preview:
      "linear-gradient(120deg, rgba(52,211,153,0.6), rgba(56,189,248,0.5) 45%, rgba(99,102,241,0.55)), linear-gradient(180deg, #050a18, #0a1a33)",
  },
  {
    key: "dusk",
    label: "Dusk Horizon",
    hint: "Layered atmosphere",
    kind: "Static",
    preview: "linear-gradient(180deg, #070b1e 0%, #3a2f6b 46%, #c96a6f 67%, #f2a46f 72%, #0a0a18 73%)",
  },
  {
    key: "starfield",
    label: "Starfield",
    hint: "Calm night sky",
    kind: "Static",
    preview:
      "radial-gradient(circle at 30% 30%, #f8fafc 0 1px, transparent 2px), radial-gradient(circle at 70% 60%, #dbeafe 0 1px, transparent 2px), linear-gradient(180deg, #050814, #0b1226)",
  },
  {
    key: "minimal",
    label: "Minimal",
    hint: "Obsidian studio",
    kind: "Static",
    preview: "radial-gradient(circle at 50% 30%, #11182a, #04070f 70%)",
  },
];

function Meter({ label, value, display, icon: Icon, percent }: {
  label: string;
  value?: string;
  display: string;
  icon: typeof HardDrive;
  percent: number;
}) {
  const width = Math.max(0, Math.min(100, percent));
  return (
    <div className="meter">
      <div className="meter-head">
        <span className="meter-label"><Icon size={13} strokeWidth={1.8} /> {label}</span>
        <span className="meter-value" dir="ltr">{display}</span>
      </div>
      <div className="meter-track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(width)}>
        <span className="meter-fill" style={{ width: `${width}%` }} />
      </div>
      {value && <span className="meter-sub" dir="ltr">{value}</span>}
    </div>
  );
}

function OverviewTab({ telemetry, models, selectedChannel, messages }: {
  telemetry: Telemetry | null;
  models: ModelsResponse | null;
  selectedChannel: Channel | null;
  messages: ThreadMessage[];
}) {
  const primary = selectedChannel?.label || channelLabel(selectedChannel?.model) || channelLabel(models?.default_channel?.model);
  const activity = telemetry?.activity?.map((point) => point.active) ?? [0];
  const ctx = contextEstimate(messages);
  const ram = telemetry?.ram;
  const tokensPerSecond = telemetry?.tokens_per_second ?? 0;

  return (
    <div className="drawer-body">
      <div className="primary-model">
        <span className="primary-mark"><Cpu size={18} strokeWidth={1.8} /></span>
        <div className="primary-info">
          <strong>{primary || "Select a model"}</strong>
          <span className="muted tiny">
            <span className={`led tiny-led ${telemetry && telemetry.services_online > 0 ? "ok" : "warn"}`} aria-hidden="true" />
            {telemetry ? `${telemetry.services_online} / ${telemetry.services_total} services online` : "loading services…"}
          </span>
        </div>
        <span className="meta-chip mono">{selectedChannel?.harness ?? models?.default_channel?.harness ?? "local"}</span>
      </div>

      <div className="metric-block">
        <div className="metric-top">
          <span className="eyebrow">Active tasks</span>
          <span className="metric-side mono">{tokensPerSecond.toFixed(1)} tok/s</span>
        </div>
        <div className="metric-number">
          {telemetry ? telemetry.active_tasks : "—"}
          <span className="metric-unit">in flight</span>
        </div>
        <Sparkline values={activity} height={88} width={300} />
        <div className="metric-foot">
          <span>{telemetry ? `${telemetry.tasks_total} total tasks` : "awaiting telemetry"}</span>
          <span>{telemetry?.tokens_source === "runs" ? "tok/s from recorded runs" : "no token usage recorded yet"}</span>
        </div>
      </div>

      <div className="stat-pair">
        <div className="stat-cell">
          <span className="eyebrow"><Layers size={12} strokeWidth={1.8} /> Context</span>
          <strong>{ctx >= 1000 ? `${(ctx / 1000).toFixed(1)}k` : ctx} <span className="muted">/ 12k</span></strong>
          <span className="muted tiny">contract window</span>
        </div>
        <div className="stat-cell">
          <span className="eyebrow"><Timer size={12} strokeWidth={1.8} /> Uptime</span>
          <strong dir="ltr">{formatUptime(telemetry?.uptime_seconds)}</strong>
          <span className="muted tiny" dir="ltr">host · RSS {formatMb(telemetry?.rss_mb)}</span>
        </div>
      </div>

      <div className="meter-stack">
        <Meter
          label="Host RAM"
          icon={HardDrive}
          display={ram ? `${formatMb(ram.used_mb)} / ${formatMb(ram.total_mb)}` : "unavailable"}
          percent={ram?.percent ?? 0}
          value={ram ? `${ram.percent.toFixed(1)}% used` : undefined}
        />
        <Meter
          label="Active worktrees"
          icon={GitBranch}
          display={`${telemetry?.worktrees ?? 0} branches`}
          percent={Math.min(100, (telemetry?.worktrees ?? 0) * 20)}
        />
        <Meter
          label="Model pool"
          icon={Layers}
          display={`${telemetry?.models_count ?? 0} models`}
          percent={telemetry && telemetry.models_count > 0 ? 100 : 4}
          value={models?.source === "freellmapi" ? "live catalog" : "configured fallback"}
        />
        <Meter
          label="Provider cooldowns"
          icon={ShieldCheck}
          display={`${telemetry?.cooldowns_active ?? 0} active`}
          percent={Math.min(100, (telemetry?.cooldowns_active ?? 0) * 25)}
        />
      </div>

      <div className="services-block">
        <div className="section-head tight">
          <h2><Server size={13} strokeWidth={1.9} /> Services</h2>
          <span className="muted tiny">{telemetry?.services.filter((item) => item.online).length ?? 0} live</span>
        </div>
        <ul className="service-list">
          {(telemetry?.services ?? []).map((service) => (
            <li key={service.name}>
              <span className={`led ${service.online ? "ok" : "warn"}`} aria-hidden="true" />
              <span className="service-name">{service.name}</span>
              <span className="service-detail mono" title={service.detail}>{service.detail}</span>
            </li>
          ))}
          {!telemetry && <li className="muted small">Loading telemetry…</li>}
        </ul>
      </div>
    </div>
  );
}

function TokensFleetTab({
  fleet, roles, playbooks, onRefreshFleet, onRefreshPlaybooks, onPruneRule, fleetLoading,
}: {
  fleet: FleetInfo | null;
  roles: RoleInfo[];
  playbooks: PlaybooksResponse | null;
  onRefreshFleet: () => void;
  onRefreshPlaybooks: () => void;
  onPruneRule: (role: string, ruleId: number) => Promise<void>;
  fleetLoading: boolean;
}) {
  const [pruning, setPruning] = useState<number | null>(null);
  const activeCooldowns = (fleet?.cooldowns ?? []).filter((row) => row.active);

  const prune = async (role: string, ruleId: number) => {
    setPruning(ruleId);
    try {
      await onPruneRule(role, ruleId);
    } finally {
      setPruning(null);
    }
  };

  return (
    <div className="drawer-body">
      <div className="section-head tight">
        <h2><Gauge size={13} strokeWidth={1.9} /> Capability ladder</h2>
        <button type="button" className="mini-action" onClick={onRefreshFleet} disabled={fleetLoading}>
          <RefreshCw size={12} strokeWidth={1.9} /> {fleetLoading ? "…" : "Refresh"}
        </button>
      </div>
      <div className="role-ladder-list">
        {roles.map((role) => (
          <article key={role.name} className="glass-soft ladder-card">
            <div className="ladder-head">
              <strong>{role.display_name}</strong>
              <span className="meta-chip accent">{role.preferred_harness}</span>
              <span className="meta-chip mono">{role.preferred_tier}</span>
            </div>
            <ol className="ladder-steps">
              {role.ladder.map((entry, index) => (
                <li key={`${entry.harness}:${entry.model}:${index}`}>
                  <span className="ladder-index mono">{index + 1}</span>
                  <span className="ladder-model mono" dir="ltr">{channelLabel(entry.model)}</span>
                  <span className={`led tiny-led ${entry.provider === "freellmapi" ? "ok" : ""}`} aria-hidden="true" />
                  <span className="ladder-sub">{entry.harness} · {entry.provider}</span>
                </li>
              ))}
            </ol>
          </article>
        ))}
      </div>

      <div className="section-head tight">
        <h2><ShieldCheck size={13} strokeWidth={1.9} /> Active Retry-After cooldowns</h2>
        <span className="count-chip">{activeCooldowns.length}</span>
      </div>
      {activeCooldowns.length === 0 ? (
        <div className="glass-soft empty-note">No active cooldowns. All channels are clear.</div>
      ) : (
        <ul className="cooldown-list">
          {activeCooldowns.map((row) => (
            <li key={row.provider_key} className="glass-soft cooldown-row">
              <strong className="mono tiny">{row.provider_key}</strong>
              <span className="meta-chip warn">
                {row.retry_after_seconds ? `Retry-After ${row.retry_after_seconds}s` : "cooling down"}
              </span>
              {row.reason && <span className="muted tiny">{row.reason}</span>}
            </li>
          ))}
        </ul>
      )}

      <div className="section-head tight">
        <h2><Layers size={13} strokeWidth={1.9} /> ACE playbooks</h2>
        <button type="button" className="mini-action" onClick={onRefreshPlaybooks}>
          <RefreshCw size={12} strokeWidth={1.9} /> Refresh
        </button>
      </div>
      <div className="playbook-list">
        {(playbooks?.roles ?? []).map((role) => (
          <article key={role.name} className="glass-soft playbook-card">
            <div className="ladder-head">
              <strong>{role.display_name}</strong>
              <span className="meta-chip ok">{role.helpful} helpful</span>
              <span className="meta-chip bad">{role.harmful} harmful</span>
            </div>
            {role.rules.length === 0 ? (
              <p className="muted tiny">No ACE rules yet. Verified outcomes write rules here.</p>
            ) : (
              <ul className="rule-list">
                {role.rules.map((rule) => (
                  <li key={rule.id} className={`rule-row ${rule.tag} ${rule.active ? "" : "inactive"}`}>
                    <span className={`rule-dot ${rule.tag}`} aria-hidden="true" />
                    <span className="rule-text">{rule.rule}</span>
                    <span className="rule-score mono">{rule.score >= 0 ? "+" : ""}{rule.score}</span>
                    {rule.active && (
                      <button
                        type="button"
                        className="prune-btn"
                        aria-label={`Prune rule ${rule.id} for ${role.name}`}
                        title="Prune rule (deactivate)"
                        disabled={pruning === rule.id}
                        onClick={() => void prune(role.name, rule.id)}
                      >
                        <Scissors size={12} strokeWidth={1.9} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}

function CustomizeTab({
  roles, settings, settingsInfo, onSaveRoles, onSaveSettings,
}: {
  roles: RoleInfo[];
  settings: BackendSettings;
  settingsInfo: SettingsResponse | null;
  onSaveRoles: (updates: Record<string, { preferred_harness?: string; preferred_tier?: string; model?: string }>) => Promise<void>;
  onSaveSettings: (patch: Partial<BackendSettings>) => Promise<void>;
}) {
  const { ui, update, reset } = useSettings();
  const { url: wallpaperUrl, name: wallpaperName, upload: uploadWallpaper, remove: removeWallpaper } = useWallpaper();
  const wallpaperInputRef = useRef<HTMLInputElement | null>(null);
  const [drafts, setDrafts] = useState<Record<string, { harness: string; tier: string; model: string }>>({});
  const [roleSaving, setRoleSaving] = useState(false);
  const [roleMsg, setRoleMsg] = useState<string | null>(null);
  const [label, setLabel] = useState(settings.workspace_label);
  const [settingMsg, setSettingMsg] = useState<string | null>(null);

  useEffect(() => {
    const next: Record<string, { harness: string; tier: string; model: string }> = {};
    roles.forEach((role) => {
      next[role.name] = {
        harness: role.preferred_harness || "opencode",
        tier: role.preferred_tier || "strong",
        model: role.ladder?.[0]?.model ?? "",
      };
    });
    setDrafts(next);
  }, [roles]);

  useEffect(() => {
    setLabel(settings.workspace_label);
  }, [settings.workspace_label]);

  const dirty = useMemo(
    () => roles.some((role) => {
      const draft = drafts[role.name];
      if (!draft) return false;
      return draft.harness !== role.preferred_harness
        || draft.tier !== role.preferred_tier
        || draft.model !== (role.ladder?.[0]?.model ?? "");
    }),
    [drafts, roles],
  );

  const saveRoles = async () => {
    setRoleSaving(true);
    setRoleMsg(null);
    try {
      const updates: Record<string, { preferred_harness?: string; preferred_tier?: string; model?: string }> = {};
      roles.forEach((role) => {
        const draft = drafts[role.name];
        if (!draft) return;
        if (
          draft.harness !== role.preferred_harness
          || draft.tier !== role.preferred_tier
          || draft.model !== (role.ladder?.[0]?.model ?? "")
        ) {
          updates[role.name] = {
            preferred_harness: draft.harness,
            preferred_tier: draft.tier,
            ...(draft.model.trim() ? { model: draft.model.trim() } : {}),
          };
        }
      });
      await onSaveRoles(updates);
      setRoleMsg("Roles saved to config/roles.yaml");
      window.setTimeout(() => setRoleMsg(null), 2600);
    } catch (err) {
      setRoleMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setRoleSaving(false);
    }
  };

  const saveCompany = async (patch: Partial<BackendSettings>) => {
    setSettingMsg(null);
    try {
      await onSaveSettings(patch);
      setSettingMsg("Saved");
      window.setTimeout(() => setSettingMsg(null), 1600);
    } catch (err) {
      setSettingMsg(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="drawer-body">
      <section className="customize-section">
        <div className="section-head tight">
          <h2><SlidersHorizontal size={13} strokeWidth={1.9} /> Appearance</h2>
          <button type="button" className="mini-action" onClick={reset}>
            <RotateCcw size={12} strokeWidth={1.9} /> Reset
          </button>
        </div>

        <label className="field">
          <span className="field-label">Glass blur <span className="mono muted">{ui.blur}px</span></span>
          <input
            type="range"
            className="range"
            min={6}
            max={36}
            step={1}
            value={ui.blur}
            onChange={(event) => update({ blur: Number(event.target.value) })}
            aria-label="Glass blur intensity"
          />
        </label>

        <div className="field">
          <span className="field-label">Accent palette</span>
          <div className="swatch-row">
            {ACCENTS.map((accent) => (
              <button
                key={accent.key}
                type="button"
                className={`swatch ${ui.accent === accent.key ? "active" : ""}`}
                aria-pressed={ui.accent === accent.key}
                onClick={() => update({ accent: accent.key })}
              >
                <span className="swatch-dot" style={{ background: accent.color }} aria-hidden="true" />
                <span>{accent.label}</span>
                {ui.accent === accent.key && <Check size={12} strokeWidth={2.2} />}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <span className="field-label">Background scene</span>
          <div className="scene-row">
            {SCENES.map((scene) => (
              <button
                key={scene.key}
                type="button"
                className={`scene-option ${ui.scene === scene.key ? "active" : ""}`}
                aria-pressed={ui.scene === scene.key}
                aria-label={`Background scene: ${scene.label}`}
                onClick={() => update({ scene: scene.key })}
              >
                <span className="scene-thumb" style={{ background: scene.preview }} aria-hidden="true" />
                <span className="scene-meta">
                  <span className="scene-title-row">
                    <strong>{scene.label}</strong>
                    <span className={`scene-kind ${scene.kind === "Live" ? "live" : "static"}`}>{scene.kind}</span>
                  </span>
                  <small>{scene.hint}</small>
                </span>
                {ui.scene === scene.key && <Check size={12} strokeWidth={2.2} />}
              </button>
            ))}
          </div>
        </div>

        <div className="field wallpaper-field">
          <span className="field-label">Custom wallpaper</span>
          <div className="wallpaper-box">
            {wallpaperUrl ? (
              <div className="wallpaper-preview">
                <img
                  className="wallpaper-thumb"
                  src={wallpaperUrl}
                  alt={`Custom wallpaper preview${wallpaperName ? `: ${wallpaperName}` : ""}`}
                />
                <div className="wallpaper-info">
                  <strong title={wallpaperName ?? undefined}>{wallpaperName ?? "Custom wallpaper"}</strong>
                  <span className="muted tiny">Stored locally in this browser</span>
                </div>
              </div>
            ) : (
              <p className="muted tiny">PNG, JPEG, WebP or GIF. Stored only on this device.</p>
            )}
            <input
              ref={wallpaperInputRef}
              type="file"
              className="sr-only"
              accept="image/png,image/jpeg,image/webp,image/gif"
              aria-label="Upload custom wallpaper"
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (file) void uploadWallpaper(file);
              }}
            />
            <div className="wallpaper-actions">
              <button type="button" className="btn ghost sm" onClick={() => wallpaperInputRef.current?.click()}>
                {wallpaperUrl ? "Replace image" : "Upload image"}
              </button>
              {wallpaperUrl && (
                <button type="button" className="btn danger sm" onClick={() => void removeWallpaper()}>
                  Remove
                </button>
              )}
            </div>
            {wallpaperUrl && (
              <label className="field wallpaper-dim">
                <span className="field-label">
                  Wallpaper dim <span className="mono muted">{ui.wallpaperDim}%</span>
                </span>
                <input
                  type="range"
                  className="range"
                  min={0}
                  max={75}
                  step={1}
                  value={ui.wallpaperDim}
                  onChange={(event) => update({ wallpaperDim: Number(event.target.value) })}
                  aria-label="Wallpaper dim"
                />
              </label>
            )}
          </div>
        </div>

        <div className="toggle-row">
          <div>
            <strong>Ambient backdrop</strong>
            <p className="muted tiny">Atmospheric scene behind the glass. Turn off for a plain dark canvas.</p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={ui.ambient}
            aria-label="Ambient backdrop"
            className={`switch ${ui.ambient ? "on" : ""}`}
            onClick={() => update({ ambient: !ui.ambient })}
          >
            <span className="switch-knob" />
          </button>
        </div>

        <div className="field">
          <span className="field-label">Density</span>
          <div className="segmented">
            {(["comfortable", "compact"] as Density[]).map((option) => (
              <button
                key={option}
                type="button"
                className={ui.density === option ? "active" : ""}
                onClick={() => update({ density: option })}
              >
                {option === "comfortable" ? "Comfortable" : "Compact"}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <span className="field-label">Text direction</span>
          <div className="segmented">
            {(["auto", "ltr", "rtl"] as DirMode[]).map((option) => (
              <button
                key={option}
                type="button"
                className={ui.dir === option ? "active" : ""}
                onClick={() => update({ dir: option })}
              >
                {option === "auto" ? "Auto RTL" : option.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
      </section>

      <section className="customize-section">
        <div className="section-head tight">
          <h2><Zap size={13} strokeWidth={1.9} /> Company &amp; launch</h2>
          {settingMsg && <span className="saved-note">{settingMsg}</span>}
        </div>

        <div className="toggle-row">
          <div>
            <strong>Auto-Launch</strong>
            <p className="muted tiny">Launch new sprint contracts immediately instead of waiting for 1-tap approval.</p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={settings.auto_launch}
            aria-label="Auto-Launch sprint contracts"
            className={`switch ${settings.auto_launch ? "on" : ""}`}
            onClick={() => void saveCompany({ auto_launch: !settings.auto_launch })}
          >
            <span className="switch-knob" />
          </button>
        </div>

        <label className="field">
          <span className="field-label">Workspace label</span>
          <div className="inline-save">
            <input className="input" value={label} maxLength={60} onChange={(event) => setLabel(event.target.value)} />
            <button
              type="button"
              className="btn ghost sm"
              disabled={!label.trim() || label.trim() === settings.workspace_label}
              onClick={() => void saveCompany({ workspace_label: label.trim() })}
            >
              Save
            </button>
          </div>
        </label>
        <div className="info-grid">
          <span className="eyebrow">Workspace</span>
          <span className="mono tiny muted path-line" dir="ltr">{settingsInfo?.workspace ?? "—"}</span>
          <span className="eyebrow">API base</span>
          <span className="mono tiny muted" dir="ltr">{settingsInfo?.api_base ?? "/api"} · {settingsInfo?.profile ?? "minimal-vps"}</span>
        </div>
      </section>

      <section className="customize-section">
        <div className="section-head tight">
          <h2><Cpu size={13} strokeWidth={1.9} /> Roles &amp; preferred models</h2>
          {roleMsg && <span className="saved-note">{roleMsg}</span>}
        </div>
        <p className="muted tiny">Updates `config/roles.yaml` through the backend. No secrets enter the browser.</p>
        <div className="role-editor-list">
          {roles.map((role) => {
            const draft = drafts[role.name] ?? { harness: role.preferred_harness, tier: role.preferred_tier, model: role.ladder?.[0]?.model ?? "" };
            return (
              <article key={role.name} className="glass-soft role-editor">
                <strong>{role.display_name}</strong>
                <div className="role-edit-grid">
                  <div className="field">
                    <span className="field-label">Harness</span>
                    <GlassSelect
                      ariaLabel={`Harness for ${role.display_name}`}
                      variant="input"
                      value={draft.harness}
                      onChange={(next) => setDrafts((prev) => ({ ...prev, [role.name]: { ...draft, harness: next } }))}
                      options={HARNESSES.map((name) => ({ value: name, label: name }))}
                      minWidth={150}
                    />
                  </div>
                  <div className="field">
                    <span className="field-label">Tier</span>
                    <GlassSelect
                      ariaLabel={`Tier for ${role.display_name}`}
                      variant="input"
                      value={draft.tier}
                      onChange={(next) => setDrafts((prev) => ({ ...prev, [role.name]: { ...draft, tier: next } }))}
                      options={[...new Set([...TIERS, role.preferred_tier])].map((tier) => ({ value: tier, label: tier }))}
                      minWidth={150}
                    />
                  </div>
                  <label className="field span-2">
                    <span className="field-label">Preferred model</span>
                    <input
                      className="input mono"
                      dir="ltr"
                      value={draft.model}
                      onChange={(event) => setDrafts((prev) => ({ ...prev, [role.name]: { ...draft, model: event.target.value } }))}
                    />
                  </label>
                </div>
              </article>
            );
          })}
        </div>
        <button type="button" className="btn primary wide" disabled={!dirty || roleSaving} onClick={() => void saveRoles()}>
          <Save size={15} strokeWidth={1.9} /> {roleSaving ? "Saving…" : dirty ? "Save roles to roles.yaml" : "Roles saved"}
        </button>
      </section>
    </div>
  );
}

export function RightDrawer(props: Props) {
  const { open, tab, onTabChange, onClose, isMobile } = props;
  const tabs: Array<{ key: DrawerTab; label: string; icon: typeof Activity }> = [
    { key: "overview", label: "Overview", icon: Activity },
    { key: "tokens", label: "Tokens & Fleet", icon: Gauge },
    { key: "customize", label: "Customize", icon: SlidersHorizontal },
  ];

  return (
    <aside className={`glass drawer ${open ? "open" : ""} ${isMobile ? "mobile-drawer" : ""}`} aria-label="Telemetry and customization" aria-hidden={!open}>
      <div className="drawer-head">
        <div>
          <p className="eyebrow">Control</p>
          <h2>Dashboard</h2>
        </div>
        <button type="button" className="icon-btn" aria-label="Close dashboard" onClick={onClose}>
          <X size={17} strokeWidth={1.9} />
        </button>
      </div>
      <div className="drawer-tabs" role="tablist" aria-label="Dashboard tabs">
        {tabs.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`drawer-tab ${active ? "active" : ""}`}
              onClick={() => onTabChange(item.key)}
            >
              <Icon size={13} strokeWidth={1.9} />
              <span>{item.label}</span>
              {active && <span className="drawer-tab-line" aria-hidden="true" />}
            </button>
          );
        })}
      </div>
      <div className="drawer-scroll">
        {tab === "overview" && (
          <OverviewTab
            telemetry={props.telemetry}
            models={props.models}
            selectedChannel={props.selectedChannel}
            messages={props.messages}
          />
        )}
        {tab === "tokens" && (
          <TokensFleetTab
            fleet={props.fleet}
            roles={props.roles}
            playbooks={props.playbooks}
            onRefreshFleet={props.onRefreshFleet}
            onRefreshPlaybooks={props.onRefreshPlaybooks}
            onPruneRule={props.onPruneRule}
            fleetLoading={props.fleetLoading}
          />
        )}
        {tab === "customize" && (
          <CustomizeTab
            roles={props.roles}
            settings={props.settings}
            settingsInfo={props.settingsInfo}
            onSaveRoles={props.onSaveRoles}
            onSaveSettings={props.onSaveSettings}
          />
        )}
      </div>
    </aside>
  );
}
