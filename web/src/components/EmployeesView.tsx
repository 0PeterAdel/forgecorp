import { useCallback, useEffect, useMemo, useState } from "react";
import {
  GitFork,
  HeartPulse,
  LayoutGrid,
  Pause,
  Play,
  RefreshCw,
  Search,
  Settings2,
  UserPlus,
  Users,
  Wallet,
} from "lucide-react";
import {
  getEmployeeRolePacks,
  getEmployees,
  triggerEmployeeHeartbeat,
  updateEmployee,
} from "../api";
import type {
  CompanyBudgetSettings,
  ConnectedAppScope,
  Employee,
  EmployeeDepartment,
  EmployeeRolePack,
} from "../types";
import { BrandLogo } from "./providers/BrandLogo";
import { OrgChartTree } from "./employees/OrgChartTree";
import { EmployeeDrawer } from "./employees/EmployeeDrawer";
import { HireEmployeeModal } from "./employees/HireEmployeeModal";
import { CompanyBudgetModal } from "./employees/CompanyBudgetModal";

interface Props {
  onEmployeesChanged?: () => void;
}

const DEFAULT_DEPARTMENTS: EmployeeDepartment[] = [
  "Executive",
  "Engineering",
  "Quality & Security",
  "Product & Research",
  "Operations",
];

function budgetTone(pct: number): string {
  if (pct >= 100) return "bad";
  if (pct >= 90) return "crit";
  if (pct >= 75) return "warn";
  if (pct >= 50) return "info";
  return "ok";
}

function initialsFor(name: string): string {
  const parts = name.replace(/^@/, "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "AI";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

export function EmployeesView({ onEmployeesChanged }: Props) {
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [departments, setDepartments] = useState<EmployeeDepartment[]>(DEFAULT_DEPARTMENTS);
  const [companyBudget, setCompanyBudget] = useState<CompanyBudgetSettings | null>(null);
  const [installedSkills, setInstalledSkills] = useState<string[]>([]);
  const [connectedApps, setConnectedApps] = useState<ConnectedAppScope[]>([]);
  const [packs, setPacks] = useState<EmployeeRolePack[]>([]);
  const [loading, setLoading] = useState(true);
  const [viewMode, setViewMode] = useState<"roster" | "org">("roster");
  const [deptFilter, setDeptFilter] = useState<string>("All");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hireOpen, setHireOpen] = useState(false);
  const [budgetModalOpen, setBudgetModalOpen] = useState(false);
  const [busyMap, setBusyMap] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "warn" | "bad" } | null>(null);

  const notify = useCallback((text: string, tone: "ok" | "warn" | "bad" = "ok") => {
    setNotice({ text, tone });
    window.setTimeout(() => {
      setNotice((prev) => (prev?.text === text ? null : prev));
    }, 3200);
  }, []);

  const loadData = useCallback(async () => {
    try {
      const [empRes, packRes] = await Promise.all([getEmployees(), getEmployeeRolePacks()]);
      setEmployees(empRes.employees || []);
      setCompanyBudget(empRes.company_budget || null);
      setDepartments((empRes.departments as EmployeeDepartment[]) || DEFAULT_DEPARTMENTS);
      setInstalledSkills(empRes.installed_skills || []);
      setConnectedApps(empRes.connected_apps || []);
      setPacks(packRes.packs || []);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const activeCount = employees.filter((e) => e.status === "active" || e.status === "idle").length;
  const workingCount = employees.filter((e) => e.status === "working").length;
  const pausedCount = employees.filter((e) => e.status === "paused" || e.status === "budget_capped").length;

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return employees.filter((emp) => {
      if (deptFilter !== "All" && emp.department !== deptFilter) return false;
      if (!q) return true;
      return `${emp.name} ${emp.slug} ${emp.title} ${emp.department} ${emp.model_id}`.toLowerCase().includes(q);
    });
  }, [employees, deptFilter, query]);

  const selectedEmployee = employees.find((e) => e.id === selectedId) ?? null;

  const handleTogglePause = async (emp: Employee) => {
    const nextStatus = emp.status === "paused" ? "active" : "paused";
    setBusyMap((prev) => ({ ...prev, [`pause-${emp.id}`]: true }));
    try {
      const res = await updateEmployee(emp.id, { status: nextStatus });
      setEmployees((prev) => prev.map((e) => (e.id === emp.id ? res.employee : e)));
      onEmployeesChanged?.();
      notify(`${nextStatus === "paused" ? "Paused" : "Resumed"} @${emp.slug}`, "ok");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setBusyMap((prev) => ({ ...prev, [`pause-${emp.id}`]: false }));
    }
  };

  const handleHeartbeat = async (emp: Employee) => {
    setBusyMap((prev) => ({ ...prev, [`hb-${emp.id}`]: true }));
    try {
      const res = await triggerEmployeeHeartbeat(emp.id);
      setEmployees((prev) => prev.map((e) => (e.id === emp.id ? res.employee : e)));
      notify(res.summary, "ok");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setBusyMap((prev) => ({ ...prev, [`hb-${emp.id}`]: false }));
    }
  };

  const compPct = companyBudget?.utilization_pct ?? 0;

  return (
    <section className="page employees-view" aria-label="AI Employees Hub">
      {notice && (
        <div className={`int-notice glass-strong tone-${notice.tone}`} role="status">
          {notice.text}
        </div>
      )}

      <div className="page-head">
        <div>
          <p className="eyebrow">AI Organization</p>
          <h1>Employees</h1>
          <p className="muted small tabular-nums">
            {activeCount} active · {workingCount} working · {pausedCount} paused
          </p>
        </div>
        <div className="page-actions emp-head-actions">
          <div className="int-tabs emp-view-tabs" role="tablist" aria-label="Employees view mode">
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "roster"}
              data-testid="employees-view-roster"
              className={`int-tab ${viewMode === "roster" ? "active" : ""}`}
              onClick={() => setViewMode("roster")}
            >
              <span className="int-tab-inner"><LayoutGrid size={13} /> Roster</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "org"}
              data-testid="employees-view-org"
              className={`int-tab ${viewMode === "org" ? "active" : ""}`}
              onClick={() => setViewMode("org")}
            >
              <span className="int-tab-inner"><GitFork size={13} /> Org Chart</span>
            </button>
          </div>
          <button type="button" className="btn ghost sm emp-refresh-btn" onClick={() => void loadData()} title="Refresh employees" aria-label="Refresh employees">
            <RefreshCw size={14} className={loading ? "spin" : ""} />
          </button>
          <button
            type="button"
            className="btn primary"
            data-testid="hire-employee-btn"
            onClick={() => setHireOpen(true)}
          >
            <UserPlus size={14} /> Hire Employee
          </button>
        </div>
      </div>

      {/* Company Spend & Guardrail Strip */}
      <div className="emp-guardrail-bar glass panel-card">
        <div className="emp-guardrail-info">
          <span className="eyebrow"><Wallet size={11} /> Company Spend Guardrail</span>
          <div className="emp-guardrail-nums mono tabular-nums">
            <strong>${(companyBudget?.spent_usd_mtd ?? 0).toFixed(2)}</strong>
            <span className="muted">/ ${(companyBudget?.monthly_cap_usd ?? 100).toFixed(2)} USD</span>
            <span className={`meta-chip tone-${budgetTone(compPct)}`}>{compPct.toFixed(1)}%</span>
            <span className="meta-chip">{companyBudget?.hard_stop_enabled ? "100% hard-stop on" : "Alerts only"}</span>
          </div>
        </div>
        <div className="emp-bar-track wide" aria-label="Company spend utilization">
          <span className={`emp-bar-fill tone-${budgetTone(compPct)}`} style={{ width: `${Math.min(100, compPct)}%` }} />
          <i className="emp-tick" style={{ insetInlineStart: "50%" }} title="50% info threshold" />
          <i className="emp-tick" style={{ insetInlineStart: "75%" }} title="75% warning threshold" />
          <i className="emp-tick" style={{ insetInlineStart: "90%" }} title="90% critical threshold" />
        </div>
        <button
          type="button"
          className="btn ghost sm"
          onClick={() => setBudgetModalOpen(true)}
        >
          <Settings2 size={13} /> Budget Settings
        </button>
      </div>

      {/* Filter Toolbar */}
      <div className="emp-toolbar">
        <label className="prov-search">
          <Search size={14} />
          <input
            className="input"
            type="search"
            placeholder="Search employees by name, @handle, title, or model…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <div className="filter-chips" role="group" aria-label="Filter by department">
          {["All", ...departments].map((dept) => (
            <button
              key={dept}
              type="button"
              className={`filter-chip ${deptFilter === dept ? "active" : ""}`}
              onClick={() => setDeptFilter(dept)}
            >
              {dept}
              {dept !== "All" && (
                <span className="filter-count tabular-nums">
                  {employees.filter((e) => e.department === dept).length}
                </span>
              )}
            </button>
          ))}
        </div>
      </div>

      {loading && employees.length === 0 ? (
        <div className="glass panel-card empty-card">Loading AI Employees…</div>
      ) : viewMode === "org" ? (
        <OrgChartTree
          employees={filtered}
          selectedId={selectedId}
          onSelect={(emp) => setSelectedId(emp.id)}
        />
      ) : filtered.length === 0 ? (
        <div className="glass panel-card empty-card">
          <Users size={16} /> No employees match this filter.
        </div>
      ) : (
        <div className="emp-roster-grid" data-testid="employees-roster-grid">
          {filtered.map((emp) => {
            const pct = emp.utilization_pct ?? 0;
            const paused = emp.status === "paused";
            return (
              <article
                key={emp.id}
                className={`emp-card glass panel-card status-${emp.status}`}
                data-employee-slug={emp.slug}
              >
                <div className="emp-card-head">
                  <span className="emp-avatar">{initialsFor(emp.name)}</span>
                  <div className="emp-card-id">
                    <div className="emp-name-row">
                      <strong>{emp.name}</strong>
                      <span className={`emp-status-dot status-${emp.status}`} title={emp.status} />
                    </div>
                    <span className="mono tiny muted">@{emp.slug}</span>
                  </div>
                  <span className="meta-chip emp-dept-chip">{emp.department}</span>
                </div>

                <p className="emp-card-title">{emp.title}</p>

                <div className="emp-card-runtime">
                  <span className="emp-provider-chip" title={`${emp.provider_name || emp.provider_slug} · ${emp.model_id}`}>
                    <BrandLogo kind="provider" slug={emp.provider_slug} size={16} name={emp.provider_name || emp.provider_slug} />
                    <span className="mono tiny emp-model-text">{emp.model_id}</span>
                  </span>
                  <span className="meta-chip mono tiny">{emp.heartbeat_cadence}</span>
                </div>

                <div className="emp-card-budget">
                  <div className="emp-budget-mini mono tabular-nums">
                    <span>Budget</span>
                    <span className={`tone-text-${budgetTone(pct)}`}>
                      {emp.monthly_budget_usd > 0 ? `$${emp.spent_usd_mtd.toFixed(2)} / $${emp.monthly_budget_usd.toFixed(0)} (${pct.toFixed(0)}%)` : "Free / Unlimited"}
                    </span>
                  </div>
                  <div className="emp-bar-track sm">
                    <span className={`emp-bar-fill tone-${budgetTone(pct)}`} style={{ width: `${Math.min(100, pct)}%` }} />
                  </div>
                </div>

                <div className="emp-card-actions">
                  <button
                    type="button"
                    className="btn ghost sm"
                    disabled={Boolean(busyMap[`pause-${emp.id}`])}
                    onClick={() => void handleTogglePause(emp)}
                    title={paused ? "Resume employee" : "Pause employee"}
                  >
                    {paused ? <Play size={12} /> : <Pause size={12} />}
                    {paused ? "Resume" : "Pause"}
                  </button>
                  <button
                    type="button"
                    className="btn ghost sm"
                    disabled={Boolean(busyMap[`hb-${emp.id}`])}
                    onClick={() => void handleHeartbeat(emp)}
                    title="Trigger manual heartbeat"
                  >
                    <HeartPulse size={12} />
                    Heartbeat
                  </button>
                  <button
                    type="button"
                    className="btn primary sm emp-inspect-btn"
                    data-testid={`inspect-emp-${emp.slug}`}
                    onClick={() => setSelectedId(emp.id)}
                  >
                    Inspect
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <EmployeeDrawer
        employee={selectedEmployee}
        allEmployees={employees}
        departments={departments}
        installedSkills={installedSkills}
        connectedApps={connectedApps}
        onClose={() => setSelectedId(null)}
        onUpdated={(updated) => {
          setEmployees((prev) => prev.map((e) => (e.id === updated.id ? updated : e)));
          onEmployeesChanged?.();
        }}
        onDeleted={(id) => {
          setEmployees((prev) => prev.filter((e) => e.id !== id));
          onEmployeesChanged?.();
        }}
        notify={notify}
      />

      <HireEmployeeModal
        open={hireOpen}
        packs={packs}
        departments={departments}
        existingEmployees={employees}
        onClose={() => setHireOpen(false)}
        onHired={(emp) => {
          setEmployees((prev) => [...prev, emp]);
          onEmployeesChanged?.();
        }}
        notify={notify}
      />

      <CompanyBudgetModal
        open={budgetModalOpen}
        budget={companyBudget}
        onClose={() => setBudgetModalOpen(false)}
        onUpdated={(updated) => {
          setCompanyBudget(updated);
          void loadData();
        }}
        notify={notify}
      />
    </section>
  );
}
