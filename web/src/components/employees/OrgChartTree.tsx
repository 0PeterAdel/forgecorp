import { Crown } from "lucide-react";
import type { Employee } from "../../types";
import { BrandLogo } from "../providers/BrandLogo";

interface Props {
  employees: Employee[];
  selectedId: string | null;
  onSelect: (emp: Employee) => void;
}

const STATUS_LABEL: Record<string, string> = {
  active: "Active",
  working: "Working",
  idle: "Idle",
  paused: "Paused",
  budget_capped: "Budget Cap",
};

function initialsFor(name: string): string {
  const parts = name.replace(/^@/, "").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "AI";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

function OrgNode({
  employee,
  childrenMap,
  selectedId,
  onSelect,
}: {
  employee: Employee;
  childrenMap: Map<string, Employee[]>;
  selectedId: string | null;
  onSelect: (emp: Employee) => void;
}) {
  const children = childrenMap.get(employee.id) ?? [];
  const selected = selectedId === employee.id;
  return (
    <li className="org-tree-item">
      <button
        type="button"
        className={`org-node glass-soft ${selected ? "selected" : ""} status-${employee.status}`}
        data-testid={`org-node-${employee.slug}`}
        onClick={() => onSelect(employee)}
      >
        <div className="org-node-head">
          <span className="emp-avatar sm">{initialsFor(employee.name)}</span>
          <div className="org-node-id">
            <strong>{employee.name}</strong>
            <span className="mono tiny muted">@{employee.slug}</span>
          </div>
          <span className={`emp-status-dot status-${employee.status}`} title={STATUS_LABEL[employee.status] ?? employee.status} />
        </div>
        <p className="org-node-title">{employee.title}</p>
        <div className="org-node-foot">
          <span className="meta-chip">{employee.department}</span>
          <span className="emp-provider-mini" title={`${employee.provider_name || employee.provider_slug} · ${employee.model_id}`}>
            <BrandLogo kind="provider" slug={employee.provider_slug} size={14} name={employee.provider_name || employee.provider_slug} />
          </span>
        </div>
      </button>

      {children.length > 0 && (
        <ul className="org-tree-children">
          {children.map((child) => (
            <OrgNode
              key={child.id}
              employee={child}
              childrenMap={childrenMap}
              selectedId={selectedId}
              onSelect={onSelect}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export function OrgChartTree({ employees, selectedId, onSelect }: Props) {
  const idSet = new Set(employees.map((e) => e.id));
  const childrenMap = new Map<string, Employee[]>();
  const roots: Employee[] = [];

  for (const emp of employees) {
    if (!emp.reports_to_id || !idSet.has(emp.reports_to_id)) {
      roots.push(emp);
    } else {
      const list = childrenMap.get(emp.reports_to_id) ?? [];
      list.push(emp);
      childrenMap.set(emp.reports_to_id, list);
    }
  }

  return (
    <div className="org-chart-wrap glass panel-card" data-testid="employees-org-chart">
      <div className="org-root-node">
        <div className="org-founder-card glass-strong">
          <span className="org-founder-icon" aria-hidden="true"><Crown size={15} strokeWidth={2} /></span>
          <div>
            <strong>You (Founder)</strong>
            <span className="tiny muted mono">@founder · Root Authority</span>
          </div>
        </div>

        {roots.length > 0 && (
          <ul className="org-tree-children org-root-children">
            {roots.map((root) => (
              <OrgNode
                key={root.id}
                employee={root}
                childrenMap={childrenMap}
                selectedId={selectedId}
                onSelect={onSelect}
              />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
