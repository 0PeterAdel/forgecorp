import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { updateCompanyBudget } from "../../api";
import type { CompanyBudgetSettings } from "../../types";
import { GlassModal } from "../GlassModal";

interface Props {
  open: boolean;
  budget: CompanyBudgetSettings | null;
  onClose: () => void;
  onUpdated: (budget: CompanyBudgetSettings) => void;
  notify: (msg: string, tone?: "ok" | "warn" | "bad") => void;
}

export function CompanyBudgetModal({ open, budget, onClose, onUpdated, notify }: Props) {
  const [capUsd, setCapUsd] = useState("100");
  const [capTok, setCapTok] = useState("50000000");
  const [hardStop, setHardStop] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !budget) return;
    setCapUsd(String(budget.monthly_cap_usd ?? 100));
    setCapTok(String(budget.monthly_token_cap ?? 50000000));
    setHardStop(Boolean(budget.hard_stop_enabled));
  }, [open, budget]);

  const handleSave = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const res = await updateCompanyBudget({
        monthly_cap_usd: Math.max(0, Number(capUsd) || 0),
        monthly_token_cap: Math.max(0, Math.round(Number(capTok) || 0)),
        hard_stop_enabled: hardStop,
      });
      onUpdated(res.company_budget);
      notify("Company spend guardrails updated.", "ok");
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setSaving(false);
    }
  };

  return (
    <GlassModal
      open={open}
      onClose={onClose}
      eyebrow="Spend Guardrails"
      title="Company Budget Settings"
      footer={
        <>
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="button" className="btn primary" disabled={saving} onClick={() => void handleSave()}>
            <ShieldCheck size={14} /> {saving ? "Saving…" : "Save Guardrails"}
          </button>
        </>
      }
    >
      <div className="modal-form-grid">
        <label className="field span-2">
          <span className="field-label">Monthly Company Cap (USD)</span>
          <input className="input mono" type="number" min={0} step={5} value={capUsd} onChange={(e) => setCapUsd(e.target.value)} />
        </label>
        <label className="field span-2">
          <span className="field-label">Monthly Token Cap (All Employees)</span>
          <input className="input mono" type="number" min={0} step={100000} value={capTok} onChange={(e) => setCapTok(e.target.value)} />
        </label>
        <div className="field span-2">
          <div className="toggle-row">
            <div>
              <strong>100% Hard-Stop Enforcement</strong>
              <p className="muted tiny">Automatically transitions employees to budget_capped and blocks further paid calls at 100% utilization.</p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={hardStop}
              className={`switch ${hardStop ? "on" : ""}`}
              onClick={() => setHardStop((v) => !v)}
            >
              <span />
            </button>
          </div>
        </div>
      </div>
    </GlassModal>
  );
}
