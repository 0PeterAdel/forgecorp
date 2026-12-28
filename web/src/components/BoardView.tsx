import { useState } from "react";
import { motion } from "framer-motion";
import {
  Ban,
  CirclePause,
  CirclePlay,
  ListChecks,
  Plus,
  RefreshCw,
  Terminal,
  X,
} from "lucide-react";
import type { ApprovalCard as ApprovalCardType, FeedEntry, TaskItem } from "../types";
import { roleBadge, taskStatusLabel } from "../lib/format";
import { ApprovalCard } from "./ApprovalCard";
import { GlassSelect } from "./GlassSelect";

interface Props {
  tasks: TaskItem[];
  approvals: ApprovalCardType[];
  feed: FeedEntry[];
  connected: boolean;
  onApprove: (cardId: string) => Promise<void>;
  onReject: (cardId: string) => Promise<void>;
  onCreateTask: (payload: Record<string, unknown>) => Promise<void>;
  onControlTask: (taskId: string, action: "pause" | "retry" | "cancel") => Promise<void>;
  onRefresh: () => void;
  roles: Array<{ name: string; display_name: string }>;
}

const COLUMNS: Array<{ key: string; label: string; statuses: string[] }> = [
  { key: "ready", label: "READY", statuses: ["ready", "pending"] },
  { key: "running", label: "RUNNING", statuses: ["in_progress", "verifying"] },
  { key: "needs_human", label: "NEEDS HUMAN", statuses: ["needs_human", "blocked", "failed"] },
  { key: "paused", label: "PAUSED", statuses: ["paused"] },
  { key: "done", label: "DONE", statuses: ["done"] },
  { key: "cancelled", label: "CANCELLED", statuses: ["cancelled"] },
];

export function BoardView({
  tasks,
  approvals,
  feed,
  connected,
  onApprove,
  onReject,
  onCreateTask,
  onControlTask,
  onRefresh,
  roles,
}: Props) {
  const [formOpen, setFormOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [role, setRole] = useState("backend");
  const [command, setCommand] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [busyTask, setBusyTask] = useState<string | null>(null);
  const pending = approvals.filter((card) => card.status === "pending");
  const decided = approvals.filter((card) => card.status !== "pending");

  const submitTask = async () => {
    if (!title.trim() || !goal.trim()) {
      setFormError("Title and goal are required.");
      return;
    }
    setCreating(true);
    setFormError(null);
    const id = `T-${Date.now().toString(36).toUpperCase()}`;
    const criteria = command.trim() ? [{ command: command.trim() }] : [];
    try {
      await onCreateTask({
        id,
        title: title.trim(),
        goal: goal.trim(),
        role,
        priority: 0,
        acceptance_criteria: criteria,
        branch: `feat/${id.toLowerCase()}`,
      });
      setTitle("");
      setGoal("");
      setCommand("");
      setFormOpen(false);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  const runControl = async (taskId: string, action: "pause" | "retry" | "cancel") => {
    setBusyTask(`${taskId}:${action}`);
    try {
      await onControlTask(taskId, action);
    } finally {
      setBusyTask(null);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Sprint operations</p>
          <h1>Active Sprint &amp; Task Board</h1>
          <p className="muted small">Create, approve, pause, retry or cancel work. Cards update live from the event stream.</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn ghost" onClick={onRefresh}>
            <RefreshCw size={14} strokeWidth={1.8} /> Refresh
          </button>
          <button type="button" className="btn primary" onClick={() => setFormOpen((open) => !open)}>
            {formOpen ? <X size={15} strokeWidth={2} /> : <Plus size={15} strokeWidth={2} />}
            {formOpen ? "Close" : "New task"}
          </button>
        </div>
      </div>

      {formOpen && (
        <motion.section
          className="glass panel-card create-task"
          initial={{ opacity: 0, y: -6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
        >
          <div className="create-grid">
            <label className="field">
              <span className="field-label">Title</span>
              <input className="input" value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Add export endpoint" />
            </label>
            <div className="field">
              <span className="field-label">Role</span>
              <GlassSelect
                ariaLabel="Task role"
                variant="input"
                value={role}
                onChange={setRole}
                options={roles.map((item) => ({ value: item.name, label: item.display_name }))}
              />
            </div>
            <label className="field span-2">
              <span className="field-label">Goal / instructions</span>
              <textarea className="input textarea" rows={2} value={goal} onChange={(event) => setGoal(event.target.value)} placeholder="Describe the outcome and constraints." />
            </label>
            <label className="field span-2">
              <span className="field-label">Acceptance command (optional)</span>
              <input className="input mono" dir="ltr" value={command} onChange={(event) => setCommand(event.target.value)} placeholder="pytest -q" />
            </label>
          </div>
          {formError && <p className="form-error" role="alert">{formError}</p>}
          <div className="form-actions">
            <button type="button" className="btn primary" disabled={creating} onClick={() => void submitTask()}>
              <Plus size={15} strokeWidth={2} /> {creating ? "Creating…" : "Create task"}
            </button>
          </div>
        </motion.section>
      )}

      <section aria-label="Pending approvals">
        <div className="section-head">
          <h2><ListChecks size={15} strokeWidth={1.9} /> Pending approvals</h2>
          <span className="count-chip">{pending.length}</span>
        </div>
        {pending.length === 0 ? (
          <div className="glass panel-card empty-card">No sprint contract waits for approval. Send an Autonomous Sprint from the composer to compile one.</div>
        ) : (
          <div className="approval-list">
            {pending.map((card) => (
              <ApprovalCard key={card.card_id} card={card} onApprove={onApprove} onReject={onReject} />
            ))}
          </div>
        )}
        {decided.length > 0 && (
          <div className="decided-row">
            {decided.slice(-4).reverse().map((card) => (
              <span key={card.card_id} className={`meta-chip mono ${card.status}`}>
                {card.card_id} · {card.status}
              </span>
            ))}
          </div>
        )}
      </section>

      <section aria-label="Task board">
        <div className="section-head">
          <h2>Live board</h2>
          <span className="muted tiny">{tasks.length} tasks</span>
        </div>
        <div className="kanban">
          {COLUMNS.map((column) => {
            const items = tasks.filter((task) => column.statuses.includes(task.status));
            return (
              <div key={column.key} className="glass kcol" data-status={column.key}>
                <div className="kcol-head">
                  <span>{column.label}</span>
                  <span className="count-chip">{items.length}</span>
                </div>
                {items.length === 0 && <div className="kempty">—</div>}
                {items.map((task) => {
                  const canPause = ["ready", "pending", "blocked"].includes(task.status);
                  const canRetry = ["paused", "cancelled", "failed", "needs_human", "blocked"].includes(task.status);
                  const canCancel = !["done", "cancelled"].includes(task.status);
                  return (
                    <motion.div key={task.id} className="kcard" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}>
                      <div className="kcard-top">
                        <span className="role-chip">{roleBadge(task.role)}</span>
                        <span className="task-id mono">{task.id}</span>
                      </div>
                      <strong>{task.title}</strong>
                      <p className="kcard-goal">{task.goal}</p>
                      <div className="kcard-meta">
                        <span className={`status-pill ${task.status}`}>{taskStatusLabel(task.status)}</span>
                        {task.branch && <span className="meta-chip mono">{task.branch}</span>}
                      </div>
                      <div className="kcard-actions">
                        {canPause && (
                          <button type="button" className="mini-action" disabled={busyTask !== null} onClick={() => void runControl(task.id, "pause")}>
                            <CirclePause size={13} strokeWidth={1.9} /> Pause
                          </button>
                        )}
                        {canRetry && (
                          <button type="button" className="mini-action accent" disabled={busyTask !== null} onClick={() => void runControl(task.id, "retry")}>
                            <CirclePlay size={13} strokeWidth={1.9} /> {task.status === "paused" ? "Resume" : "Retry"}
                          </button>
                        )}
                        {canCancel && (
                          <button type="button" className="mini-action danger" disabled={busyTask !== null} onClick={() => void runControl(task.id, "cancel")}>
                            <Ban size={13} strokeWidth={1.9} /> Cancel
                          </button>
                        )}
                      </div>
                    </motion.div>
                  );
                })}
              </div>
            );
          })}
        </div>
      </section>

      <section aria-label="Event stream">
        <div className="section-head">
          <h2><Terminal size={15} strokeWidth={1.9} /> Event stream</h2>
          <span className="meta-chip mono"><span className={`led tiny-led ${connected ? "ok" : "warn"}`} /> WS {connected ? "live" : "offline"}</span>
        </div>
        <pre className="terminal glass" aria-live="polite">
          {feed.length === 0
            ? "waiting for live events…"
            : feed.map((entry) => `${entry.ts}  ${entry.text}`).join("\n")}
        </pre>
      </section>
    </div>
  );
}
