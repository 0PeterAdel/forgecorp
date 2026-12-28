import { useMemo, useState } from "react";
import { Search, Sparkles, UserPlus } from "lucide-react";
import { hireEmployee } from "../../api";
import type { Employee, EmployeeDepartment, EmployeeRolePack, HeartbeatCadence } from "../../types";
import { GlassModal } from "../GlassModal";
import { GlassSelect } from "../GlassSelect";

interface Props {
  open: boolean;
  packs: EmployeeRolePack[];
  departments: EmployeeDepartment[];
  existingEmployees: Employee[];
  onClose: () => void;
  onHired: (emp: Employee) => void;
  notify: (msg: string, tone?: "ok" | "warn" | "bad") => void;
}

const PROVIDER_OPTIONS = [
  { value: "freellmapi", label: "ORX Gateway (Free Pool)" },
  { value: "groq", label: "Groq" },
  { value: "cerebras", label: "Cerebras" },
  { value: "google-ai-studio", label: "Google AI Studio" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "anthropic", label: "Anthropic" },
  { value: "openai", label: "OpenAI" },
  { value: "deepseek", label: "DeepSeek" },
  { value: "local-ollama", label: "Local Ollama" },
];

export function HireEmployeeModal({
  open,
  packs,
  departments,
  existingEmployees,
  onClose,
  onHired,
  notify,
}: Props) {
  const [tab, setTab] = useState<"packs" | "custom">("packs");
  const [deptFilter, setDeptFilter] = useState<string>("All");
  const [query, setQuery] = useState("");
  const [selectedPackId, setSelectedPackId] = useState<string | null>(null);
  const [hiring, setHiring] = useState(false);

  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState<EmployeeDepartment>("Engineering");
  const [reportsTo, setReportsTo] = useState<string>(existingEmployees.find((e) => e.slug === "cto")?.id ?? "");
  const [providerSlug, setProviderSlug] = useState("freellmapi");
  const [modelId, setModelId] = useState("auto:coding-tested");
  const [cadence, setCadence] = useState<HeartbeatCadence>("hourly");
  const [budgetUsd, setBudgetUsd] = useState("12");
  const [soulMd, setSoulMd] = useState("");
  const [heartbeatMd, setHeartbeatMd] = useState("");

  const filteredPacks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return packs.filter((p) => {
      if (deptFilter !== "All" && p.department !== deptFilter) return false;
      if (!q) return true;
      return `${p.name} ${p.title} ${p.slug} ${p.summary} ${p.department}`.toLowerCase().includes(q);
    });
  }, [packs, deptFilter, query]);

  const managerOptions = [
    { value: "", label: "You (Founder)" },
    ...existingEmployees.map((e) => ({ value: e.id, label: `${e.name} (@${e.slug})` })),
  ];

  const applyPack = (pack: EmployeeRolePack) => {
    setSelectedPackId(pack.pack_id);
    setName(pack.name);
    const taken = new Set(existingEmployees.map((e) => e.slug));
    setSlug(taken.has(pack.slug) ? `${pack.slug}-2` : pack.slug);
    setTitle(pack.title);
    setDepartment(pack.department);
    setProviderSlug(pack.provider_slug || "freellmapi");
    setModelId(pack.model_id || "auto:coding-tested");
    setCadence(pack.heartbeat_cadence);
    setBudgetUsd(String(pack.monthly_budget_usd));
    setSoulMd(pack.soul_md);
    setHeartbeatMd(pack.heartbeat_md);
    setTab("custom");
  };

  const handleSubmit = async () => {
    if (!name.trim() || !slug.trim() || hiring) {
      notify("Name and @handle slug are required.", "warn");
      return;
    }
    setHiring(true);
    try {
      const res = await hireEmployee({
        pack_id: selectedPackId || undefined,
        name: name.trim(),
        slug: slug.trim().replace(/^@/, ""),
        title: title.trim() || name.trim(),
        department,
        reports_to_id: reportsTo || null,
        provider_slug: providerSlug,
        model_id: modelId.trim() || "auto:coding-tested",
        heartbeat_cadence: cadence,
        monthly_budget_usd: Math.max(0, Number(budgetUsd) || 0),
        soul_md: soulMd,
        heartbeat_md: heartbeatMd,
      });
      onHired(res.employee);
      notify(`Hired ${res.employee.name} (@${res.employee.slug})`, "ok");
      setSelectedPackId(null);
      setName("");
      setSlug("");
      setTitle("");
      setSoulMd("");
      setHeartbeatMd("");
      setTab("packs");
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setHiring(false);
    }
  };

  return (
    <GlassModal
      open={open}
      onClose={onClose}
      wide
      eyebrow="AI Employees"
      title="Hire Employee"
      dialogClass="hire-emp-modal"
      footer={
        tab === "custom" ? (
          <>
            <button type="button" className="btn ghost" onClick={() => setTab("packs")}>Back to Packs</button>
            <button
              type="button"
              className="btn primary"
              disabled={hiring}
              data-testid="hire-submit-btn"
              onClick={() => void handleSubmit()}
            >
              <UserPlus size={14} /> {hiring ? "Hiring…" : "Hire & Add to Team"}
            </button>
          </>
        ) : (
          <button type="button" className="btn ghost" onClick={onClose}>Close</button>
        )
      }
    >
      <div className="hire-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "packs"}
          className={`int-tab ${tab === "packs" ? "active" : ""}`}
          onClick={() => setTab("packs")}
        >
          <span className="int-tab-inner"><Sparkles size={13} /> Role Packs <span className="int-tab-count">{packs.length}</span></span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "custom"}
          className={`int-tab ${tab === "custom" ? "active" : ""}`}
          onClick={() => setTab("custom")}
        >
          <span className="int-tab-inner"><UserPlus size={13} /> Custom Employee</span>
        </button>
      </div>

      {tab === "packs" ? (
        <div className="hire-packs-pane">
          <div className="hire-filter-row">
            <label className="prov-search">
              <Search size={14} />
              <input
                className="input"
                type="search"
                placeholder="Search 16 anti-slop role packs…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
          </div>
          <div className="filter-chips">
            {["All", ...departments].map((dept) => (
              <button
                key={dept}
                type="button"
                className={`filter-chip ${deptFilter === dept ? "active" : ""}`}
                onClick={() => setDeptFilter(dept)}
              >
                {dept}
              </button>
            ))}
          </div>
          <div className="hire-pack-grid">
            {filteredPacks.map((pack) => (
              <button
                key={pack.pack_id}
                type="button"
                className="hire-pack-card glass-soft"
                data-pack-id={pack.pack_id}
                onClick={() => applyPack(pack)}
              >
                <div className="hire-pack-head">
                  <strong>{pack.name}</strong>
                  <span className="meta-chip mono">@{pack.slug}</span>
                </div>
                <span className="tiny muted">{pack.title}</span>
                <p className="hire-pack-summary">{pack.summary}</p>
                <div className="hire-pack-foot">
                  <span className="meta-chip">{pack.department}</span>
                  <span className="tiny mono muted">{pack.heartbeat_cadence}</span>
                </div>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="modal-form-grid">
          <label className="field">
            <span className="field-label">Name</span>
            <input className="input" data-testid="hire-name-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. AppSec Lead" />
          </label>
          <label className="field">
            <span className="field-label">@handle</span>
            <input className="input mono" data-testid="hire-slug-input" value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="e.g. appsec" />
          </label>
          <label className="field span-2">
            <span className="field-label">Title</span>
            <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. AppSec & Threat Modeling Engineer" />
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
          <label className="field">
            <span className="field-label">Heartbeat Cadence</span>
            <GlassSelect
              ariaLabel="Heartbeat cadence"
              value={cadence}
              onChange={(v) => setCadence(v as HeartbeatCadence)}
              options={[
                { value: "on_demand", label: "On-demand" },
                { value: "15m", label: "Every 15 min" },
                { value: "hourly", label: "Hourly" },
                { value: "daily", label: "Daily" },
              ]}
            />
          </label>
          <label className="field">
            <span className="field-label">Monthly Budget (USD)</span>
            <input className="input mono" type="number" min={0} step={1} value={budgetUsd} onChange={(e) => setBudgetUsd(e.target.value)} />
          </label>
          <label className="field span-2">
            <span className="field-label">SOUL.md</span>
            <textarea className="input mono emp-md-editor" rows={5} value={soulMd} onChange={(e) => setSoulMd(e.target.value)} placeholder="Persona, engineering ethos, anti-slop rules…" />
          </label>
          <label className="field span-2">
            <span className="field-label">HEARTBEAT.md</span>
            <textarea className="input mono emp-md-editor" rows={4} value={heartbeatMd} onChange={(e) => setHeartbeatMd(e.target.value)} placeholder="- [ ] Checklist item…" />
          </label>
        </div>
      )}
    </GlassModal>
  );
}
