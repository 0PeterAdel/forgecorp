import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  HeartPulse,
  Pause,
  Play,
  Save,
  Send,
  Shield,
  Sparkles,
  Trash2,
  Wallet,
  X,
} from "lucide-react";
import {
  deleteEmployee,
  getEmployeeDetail,
  steerEmployee,
  triggerEmployeeHeartbeat,
  updateEmployee,
} from "../../api";
import type {
  ConnectedAppScope,
  Employee,
  EmployeeDepartment,
  EmployeeSpendEvent,
  HeartbeatCadence,
  ToolPermissionLevel,
} from "../../types";
import { GlassSelect } from "../GlassSelect";
import { BrandLogo } from "../providers/BrandLogo";

interface Props {
  employee: Employee | null;
  allEmployees: Employee[];
  departments: EmployeeDepartment[];
  installedSkills: string[];
  connectedApps: ConnectedAppScope[];
  onClose: () => void;
  onUpdated: (emp: Employee) => void;
  onDeleted: (id: string) => void;
  notify: (msg: string, tone?: "ok" | "warn" | "bad") => void;
}

type DrawerTab = "overview" | "soul" | "permissions" | "budget";

const PROVIDER_OPTIONS = [
  { value: "freellmapi", label: "ORX Gateway (Free Pool)" },
  { value: "groq", label: "Groq" },
  { value: "cerebras", label: "Cerebras" },
  { value: "google-ai-studio", label: "Google AI Studio" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "anthropic", label: "Anthropic" },
  { value: "openai", label: "OpenAI" },
  { value: "deepseek", label: "DeepSeek" },
  { value: "mistral", label: "Mistral" },
  { value: "fireworks", label: "Fireworks" },
  { value: "together", label: "Together AI" },
  { value: "local-ollama", label: "Local Ollama" },
];

const CADENCE_OPTIONS: Array<{ value: HeartbeatCadence; label: string }> = [
  { value: "on_demand", label: "On-demand" },
  { value: "15m", label: "Every 15 min" },
  { value: "hourly", label: "Hourly" },
  { value: "daily", label: "Daily" },
];

const PERM_LEVELS: Array<{ value: ToolPermissionLevel; label: string }> = [
  { value: "allow", label: "Always Allow" },
  { value: "ask", label: "Ask Every Time" },
  { value: "prohibit", label: "Prohibit" },
];

function budgetTone(pct: number): string {
  if (pct >= 100) return "bad";
  if (pct >= 90) return "crit";
  if (pct >= 75) return "warn";
  if (pct >= 50) return "info";
  return "ok";
}

export function EmployeeDrawer({
  employee,
  allEmployees,
  departments,
  installedSkills,
  connectedApps,
  onClose,
  onUpdated,
  onDeleted,
  notify,
}: Props) {
  const [tab, setTab] = useState<DrawerTab>("overview");
  const [saving, setSaving] = useState(false);
  const [beating, setBeating] = useState(false);
  const [steering, setSteering] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [spendEvents, setSpendEvents] = useState<EmployeeSpendEvent[]>([]);
  const [heartbeatResult, setHeartbeatResult] = useState<string | null>(null);
  const [steerText, setSteerText] = useState("");

  // Editable local draft state.
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState<EmployeeDepartment>("Engineering");
  const [reportsTo, setReportsTo] = useState("");
  const [providerSlug, setProviderSlug] = useState("freellmapi");
  const [modelId, setModelId] = useState("auto:coding-tested");
  const [soulMd, setSoulMd] = useState("");
  const [heartbeatMd, setHeartbeatMd] = useState("");
  const [cadence, setCadence] = useState<HeartbeatCadence>("on_demand");
  const [skills, setSkills] = useState<string[]>([]);
  const [perms, setPerms] = useState<Record<string, ToolPermissionLevel>>({});
  const [budgetUsd, setBudgetUsd] = useState("0");
  const [tokenCap, setTokenCap] = useState("0");

  useEffect(() => {
    if (!employee) return;
    setTab("overview");
    setName(employee.name);
    setSlug(employee.slug);
    setTitle(employee.title);
    setDepartment(employee.department);
    setReportsTo(employee.reports_to_id ?? "");
    setProviderSlug(employee.provider_slug || "freellmapi");
    setModelId(employee.model_id || "auto:coding-tested");
    setSoulMd(employee.soul_md || "");
    setHeartbeatMd(employee.heartbeat_md || "");
    setCadence(employee.heartbeat_cadence || "on_demand");
    setSkills(employee.assigned_skills || []);
    setPerms({ ...(employee.tool_permissions || {}) });
    setBudgetUsd(String(employee.monthly_budget_usd ?? 0));
    setTokenCap(String(employee.monthly_token_cap ?? 0));
    setHeartbeatResult(null);
    setSteerText("");
    void getEmployeeDetail(employee.id)
      .then((res) => setSpendEvents(res.spend_events || []))
      .catch(() => setSpendEvents([]));
  }, [employee?.id]);

  useEffect(() => {
    if (!employee) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [employee, onClose]);

  if (typeof document === "undefined") return null;
  const offscreen = document.documentElement.dir === "rtl" ? "-106%" : "106%";

  const managerOptions = [
    { value: "", label: "You (Founder)" },
    ...allEmployees
      .filter((e) => e.id !== employee?.id)
      .map((e) => ({ value: e.id, label: `${e.name} (@${e.slug})` })),
  ];

  const handleSave = async (patch: Record<string, unknown>, label = "Employee saved.") => {
    if (!employee || saving) return;
    setSaving(true);
    try {
      const res = await updateEmployee(employee.id, patch);
      onUpdated(res.employee);
      notify(label, "ok");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setSaving(false);
    }
  };

  const handleHeartbeat = async () => {
    if (!employee || beating) return;
    setBeating(true);
    try {
      const res = await triggerEmployeeHeartbeat(employee.id);
      onUpdated(res.employee);
      setHeartbeatResult(res.summary);
      notify(`Heartbeat checked for @${employee.slug}`, "ok");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setBeating(false);
    }
  };

  const handleSteer = async () => {
    if (!employee || !steerText.trim() || steering) return;
    setSteering(true);
    try {
      await steerEmployee(employee.id, steerText.trim());
      setSteerText("");
      notify(`Steering instruction sent to @${employee.slug}`, "ok");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setSteering(false);
    }
  };

  const handleDelete = async () => {
    if (!employee || deleting) return;
    setDeleting(true);
    try {
      await deleteEmployee(employee.id);
      onDeleted(employee.id);
      notify(`Removed @${employee.slug} from team`, "ok");
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setDeleting(false);
    }
  };

  const pct = employee?.utilization_pct ?? 0;
  const paused = employee?.status === "paused";
  const capped = employee?.status === "budget_capped";

  return createPortal(
    <AnimatePresence>
      {employee && (
        <>
          <motion.button
            type="button"
            className="sheet-backdrop int-tools-backdrop"
            aria-label="Close employee inspector"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={onClose}
          />
          <motion.aside
            className="glass-strong int-tools-drawer emp-drawer"
            data-testid="employee-drawer"
            aria-label={`Inspect ${employee.name}`}
            initial={{ x: offscreen }}
            animate={{ x: 0 }}
            exit={{ x: offscreen, transition: { duration: 0.18 } }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            <div className="int-tools-head">
              <div className="emp-drawer-title">
                <div className="emp-drawer-brand">
                  <BrandLogo kind="provider" slug={employee.provider_slug} size={18} name={employee.provider_name || employee.provider_slug} />
                  <strong>{employee.name}</strong>
                  <span className="meta-chip mono">@{employee.slug}</span>
                </div>
                <span className="muted tiny">{employee.title} · {employee.department}</span>
              </div>
              <button type="button" className="icon-btn" aria-label="Close inspector" onClick={onClose}>
                <X size={17} strokeWidth={2} />
              </button>
            </div>

            <div className="emp-drawer-tabs" role="tablist" aria-label="Employee inspector tabs">
              {([
                { key: "overview", label: "Overview", icon: Activity },
                { key: "soul", label: "SOUL & Heartbeat", icon: Sparkles },
                { key: "permissions", label: "Permissions", icon: Shield },
                { key: "budget", label: "Budget", icon: Wallet },
              ] as const).map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.key}
                    type="button"
                    role="tab"
                    data-tab={item.key}
                    aria-selected={tab === item.key}
                    className={`emp-drawer-tab ${tab === item.key ? "active" : ""}`}
                    onClick={() => setTab(item.key)}
                  >
                    <Icon size={12} strokeWidth={1.9} />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="emp-drawer-body">
              {tab === "overview" && (
                <div className="emp-section">
                  <div className="emp-drawer-status-row">
                    <span className={`meta-chip status-chip status-${employee.status}`}>
                      <span className={`emp-status-dot status-${employee.status}`} />
                      {employee.status.replace("_", " ")}
                    </span>
                    {employee.active_task_id && (
                      <span className="meta-chip mono">Task lease: {employee.active_task_id}</span>
                    )}
                    <button
                      type="button"
                      className="btn ghost sm"
                      onClick={() => void handleSave({ status: paused ? "active" : "paused" }, paused ? `Resumed @${employee.slug}` : `Paused @${employee.slug}`)}
                      disabled={saving}
                    >
                      {paused ? <Play size={12} /> : <Pause size={12} />}
                      {paused ? "Resume" : "Pause"}
                    </button>
                  </div>

                  <div className="modal-form-grid">
                    <label className="field">
                      <span className="field-label">Name</span>
                      <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
                    </label>
                    <label className="field">
                      <span className="field-label">@handle</span>
                      <input className="input mono" value={slug} onChange={(e) => setSlug(e.target.value)} />
                    </label>
                    <label className="field span-2">
                      <span className="field-label">Title</span>
                      <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} />
                    </label>
                    <label className="field">
                      <span className="field-label">Department</span>
                      <GlassSelect
                        ariaLabel="Department"
                        value={department}
                        onChange={(v) => setDepartment(v as EmployeeDepartment)}
                        options={departments.map((d) => ({ value: d, label: d }))}
                      />
                    </label>
                    <label className="field">
                      <span className="field-label">Reports To</span>
                      <GlassSelect
                        ariaLabel="Reports to"
                        value={reportsTo}
                        onChange={setReportsTo}
                        options={managerOptions}
                      />
                    </label>
                    <label className="field">
                      <span className="field-label">Provider</span>
                      <GlassSelect
                        ariaLabel="Provider"
                        value={providerSlug}
                        onChange={setProviderSlug}
                        options={PROVIDER_OPTIONS}
                      />
                    </label>
                    <label className="field">
                      <span className="field-label">Model ID</span>
                      <input className="input mono" value={modelId} onChange={(e) => setModelId(e.target.value)} />
                    </label>
                  </div>

                  <div className="emp-action-bar">
                    <button
                      type="button"
                      className="btn primary sm"
                      disabled={saving}
                      onClick={() => void handleSave({
                        name,
                        slug,
                        title,
                        department,
                        reports_to_id: reportsTo || null,
                        provider_slug: providerSlug,
                        model_id: modelId,
                      })}
                    >
                      <Save size={13} /> {saving ? "Saving…" : "Save Profile"}
                    </button>
                    <button
                      type="button"
                      className="btn ghost sm danger-text"
                      disabled={deleting}
                      data-testid="employee-delete-btn"
                      onClick={() => void handleDelete()}
                    >
                      <Trash2 size={13} /> {deleting ? "Removing…" : "Remove"}
                    </button>
                  </div>

                  <div className="emp-steer-box glass-soft">
                    <span className="eyebrow">Direct Steering</span>
                    <textarea
                      className="input emp-textarea"
                      rows={2}
                      placeholder={`Send a steering instruction to @${employee.slug}…`}
                      value={steerText}
                      onChange={(e) => setSteerText(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn ghost sm"
                      disabled={!steerText.trim() || steering}
                      onClick={() => void handleSteer()}
                    >
                      <Send size={12} /> {steering ? "Sending…" : "Steer Employee"}
                    </button>
                  </div>
                </div>
              )}

              {tab === "soul" && (
                <div className="emp-section">
                  <div className="modal-form-grid">
                    <label className="field span-2">
                      <span className="field-label">Heartbeat Cadence</span>
                      <GlassSelect
                        ariaLabel="Heartbeat cadence"
                        value={cadence}
                        onChange={(v) => setCadence(v as HeartbeatCadence)}
                        options={CADENCE_OPTIONS}
                      />
                    </label>
                  </div>

                  <label className="field">
                    <span className="field-label">SOUL.md (Persona &amp; Anti-Slop Ethos)</span>
                    <textarea
                      className="input mono emp-md-editor"
                      data-testid="employee-soul-editor"
                      rows={8}
                      value={soulMd}
                      onChange={(e) => setSoulMd(e.target.value)}
                    />
                  </label>

                  <label className="field">
                    <span className="field-label">HEARTBEAT.md (Proactive Checklist)</span>
                    <textarea
                      className="input mono emp-md-editor"
                      data-testid="employee-heartbeat-editor"
                      rows={6}
                      value={heartbeatMd}
                      onChange={(e) => setHeartbeatMd(e.target.value)}
                    />
                  </label>

                  {heartbeatResult && (
                    <div className="emp-heartbeat-note glass-soft" data-testid="heartbeat-result">
                      <HeartPulse size={13} />
                      <span>{heartbeatResult}</span>
                    </div>
                  )}

                  <div className="emp-action-bar">
                    <button
                      type="button"
                      className="btn primary sm"
                      disabled={saving}
                      data-testid="employee-save-soul-btn"
                      onClick={() => void handleSave({
                        soul_md: soulMd,
                        heartbeat_md: heartbeatMd,
                        heartbeat_cadence: cadence,
                      }, `Saved SOUL & Heartbeat for @${employee.slug}`)}
                    >
                      <Save size={13} /> {saving ? "Saving…" : "Save SOUL & Heartbeat"}
                    </button>
                    <button
                      type="button"
                      className="btn ghost sm"
                      disabled={beating}
                      data-testid="employee-run-heartbeat-btn"
                      onClick={() => void handleHeartbeat()}
                    >
                      <HeartPulse size={13} /> {beating ? "Checking…" : "Run Heartbeat Now"}
                    </button>
                  </div>
                </div>
              )}

              {tab === "permissions" && (
                <div className="emp-section">
                  <div>
                    <span className="eyebrow">Assigned Skills</span>
                    <div className="emp-skill-chips">
                      {installedSkills.map((skill) => {
                        const active = skills.includes(skill);
                        return (
                          <button
                            key={skill}
                            type="button"
                            className={`filter-chip ${active ? "active" : ""}`}
                            aria-pressed={active}
                            onClick={() =>
                              setSkills((prev) =>
                                prev.includes(skill) ? prev.filter((s) => s !== skill) : [...prev, skill],
                              )
                            }
                          >
                            {skill}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div>
                    <span className="eyebrow">3-Level Tool Permissions</span>
                    <div className="emp-perm-matrix">
                      {connectedApps.map((app) => {
                        const current = perms[app.slug] ?? "ask";
                        return (
                          <div key={app.slug} className="emp-perm-row glass-soft" data-perm-app={app.slug}>
                            <div className="emp-perm-app">
                              <strong>{app.name}</strong>
                              <span className="mono tiny muted">{app.slug}</span>
                            </div>
                            <div className="emp-perm-seg" role="group" aria-label={`Permission for ${app.name}`}>
                              {PERM_LEVELS.map((lvl) => (
                                <button
                                  key={lvl.value}
                                  type="button"
                                  data-level={lvl.value}
                                  aria-pressed={current === lvl.value}
                                  className={`perm-seg-btn lvl-${lvl.value} ${current === lvl.value ? "active" : ""}`}
                                  onClick={() => setPerms((prev) => ({ ...prev, [app.slug]: lvl.value }))}
                                >
                                  {lvl.value === "allow" ? "Allow" : lvl.value === "ask" ? "Ask" : "Prohibit"}
                                </button>
                              ))}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="emp-action-bar">
                    <button
                      type="button"
                      className="btn primary sm"
                      disabled={saving}
                      data-testid="employee-save-perms-btn"
                      onClick={() => void handleSave({
                        assigned_skills: skills,
                        tool_permissions: perms,
                      }, `Saved permissions for @${employee.slug}`)}
                    >
                      <Save size={13} /> {saving ? "Saving…" : "Save Permissions"}
                    </button>
                  </div>
                </div>
              )}

              {tab === "budget" && (
                <div className="emp-section">
                  {capped && (
                    <div className="emp-cap-banner" role="alert">
                      <strong>Hard-Stop Triggered (100% Budget Cap)</strong>
                      <p className="tiny">Raise the monthly cap below or resume manually to allow further paid calls.</p>
                    </div>
                  )}

                  <div className="emp-budget-meter-card glass-soft">
                    <div className="emp-budget-head">
                      <span className="eyebrow">MTD Utilization</span>
                      <span className={`meta-chip mono tabular-nums tone-${budgetTone(pct)}`}>
                        {pct.toFixed(1)}% · {employee.budget_alert_level}
                      </span>
                    </div>
                    <div className="emp-bar-track" aria-label="Employee budget utilization">
                      <span className={`emp-bar-fill tone-${budgetTone(pct)}`} style={{ width: `${Math.min(100, pct)}%` }} />
                      <i className="emp-tick" style={{ insetInlineStart: "50%" }} />
                      <i className="emp-tick" style={{ insetInlineStart: "75%" }} />
                      <i className="emp-tick" style={{ insetInlineStart: "90%" }} />
                    </div>
                    <div className="emp-budget-stats mono tabular-nums">
                      <span>${employee.spent_usd_mtd.toFixed(4)} / ${employee.monthly_budget_usd.toFixed(2)} USD</span>
                      <span>{employee.tokens_used_mtd.toLocaleString()} / {employee.monthly_token_cap.toLocaleString()} tok</span>
                    </div>
                  </div>

                  <div className="modal-form-grid">
                    <label className="field">
                      <span className="field-label">Monthly Budget (USD, 0 = unlimited)</span>
                      <input
                        className="input mono"
                        type="number"
                        min={0}
                        step={1}
                        data-testid="employee-budget-usd-input"
                        value={budgetUsd}
                        onChange={(e) => setBudgetUsd(e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span className="field-label">Monthly Token Cap (0 = unlimited)</span>
                      <input
                        className="input mono"
                        type="number"
                        min={0}
                        step={10000}
                        value={tokenCap}
                        onChange={(e) => setTokenCap(e.target.value)}
                      />
                    </label>
                  </div>

                  <div className="emp-action-bar">
                    <button
                      type="button"
                      className="btn primary sm"
                      disabled={saving}
                      data-testid="employee-save-budget-btn"
                      onClick={() => void handleSave({
                        monthly_budget_usd: Math.max(0, Number(budgetUsd) || 0),
                        monthly_token_cap: Math.max(0, Math.round(Number(tokenCap) || 0)),
                      }, `Updated budget caps for @${employee.slug}`)}
                    >
                      <Save size={13} /> {saving ? "Saving…" : "Save Budget Caps"}
                    </button>
                  </div>

                  <div>
                    <span className="eyebrow">Recent Spend Ledger</span>
                    {spendEvents.length === 0 ? (
                      <p className="muted tiny" style={{ marginTop: 6 }}>No spend events recorded yet for @{employee.slug}.</p>
                    ) : (
                      <div className="emp-ledger">
                        {spendEvents.map((ev) => (
                          <div key={ev.id} className="emp-ledger-row mono tabular-nums">
                            <span>{ev.provider_slug}/{ev.model_id}</span>
                            <span>{(ev.prompt_tokens + ev.completion_tokens).toLocaleString()} tok</span>
                            <span>${ev.estimated_usd.toFixed(5)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>,
    document.body,
  );
}
