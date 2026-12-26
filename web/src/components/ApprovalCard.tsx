import { useState } from "react";
import { motion } from "framer-motion";
import { Check, GitMerge, ListChecks, Rocket, X } from "lucide-react";
import type { ApprovalCard as ApprovalCardType } from "../types";
import { roleBadge } from "../lib/format";

interface Props {
  card: ApprovalCardType;
  onApprove: (cardId: string) => Promise<void>;
  onReject: (cardId: string) => Promise<void>;
  compact?: boolean;
}

export function ApprovalCard({ card, onApprove, onReject, compact = false }: Props) {
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const plan = card.plan ?? {};
  const tasks = plan.tasks ?? [];
  const pending = card.status === "pending";

  const decide = async (action: "approve" | "reject") => {
    setBusy(action);
    setError(null);
    try {
      if (action === "approve") await onApprove(card.card_id);
      else await onReject(card.card_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <motion.article
      className={`glass approval-card ${pending ? "pending" : card.status} ${compact ? "compact" : ""}`}
      initial={{ opacity: 0, y: 10, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ type: "spring", stiffness: 320, damping: 28 }}
      layout
    >
      <div className="approval-head">
        <div className="approval-title">
          <span className="approval-ico" aria-hidden="true"><ListChecks size={16} strokeWidth={1.9} /></span>
          <div>
            <p className="eyebrow">Sprint contract · {card.card_id}</p>
            <h3>{card.title || plan.title || "Sprint Contract"}</h3>
          </div>
        </div>
        <span className={`status-pill ${card.status}`}>
          {card.status === "pending" ? "Awaiting approval" : card.status === "approved" ? "Approved" : "Rejected"}
        </span>
      </div>
      {plan.summary && <p className="approval-summary">{plan.summary}</p>}
      <div className="approval-meta">
        <span className="meta-chip">{tasks.length} linked tasks</span>
        {plan.compiled_by && <span className="meta-chip mono">compiled by {plan.compiled_by}</span>}
        {card.decided_by && <span className="meta-chip">decided by {card.decided_by}</span>}
      </div>
      <ul className="approval-tasks">
        {tasks.map((task, index) => (
          <li key={task.task_id ?? index}>
            <span className="role-chip">{roleBadge(task.role)}</span>
            <div className="approval-task-body">
              <strong>{task.title || task.goal}</strong>
              <span className="muted tiny">
                {task.task_id ? `${task.task_id} · ` : ""}{task.action ?? "task"}
                {task.depends_on && task.depends_on.length ? ` · after ${task.depends_on.length} task${task.depends_on.length === 1 ? "" : "s"}` : ""}
              </span>
            </div>
            {(task.depends_on?.length ?? 0) > 0 && <GitMerge size={13} strokeWidth={1.8} className="muted" aria-hidden="true" />}
          </li>
        ))}
      </ul>
      {pending ? (
        <div className="approval-actions">
          <button
            type="button"
            className="btn primary approve-btn"
            disabled={busy !== null}
            onClick={() => void decide("approve")}
          >
            <Rocket size={15} strokeWidth={1.9} /> {busy === "approve" ? "Launching…" : "Approve & Launch"}
          </button>
          <button
            type="button"
            className="btn danger"
            disabled={busy !== null}
            onClick={() => void decide("reject")}
          >
            <X size={15} strokeWidth={1.9} /> {busy === "reject" ? "Rejecting…" : "Reject"}
          </button>
        </div>
      ) : card.status === "approved" ? (
        <p className="approval-done"><Check size={14} strokeWidth={2.2} /> Approved — tasks created and queued on the board.</p>
      ) : null}
      {error && <p className="approval-error" role="alert">{error}</p>}
    </motion.article>
  );
}
