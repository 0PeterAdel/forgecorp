import { motion } from "framer-motion";
import { AudioLines, GitBranch, ListTodo, ScanSearch, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { OrxLogo } from "./OrxLogo";

interface Props {
  composer: ReactNode;
  servicesOnline: number;
  servicesTotal: number;
  modelsCount: number;
  live: boolean;
  onQuickAction: (key: "standup" | "feature" | "diffs" | "fleet") => void;
}

const QUICK_ACTIONS = [
  { key: "standup", label: "Start Daily Standup", icon: AudioLines, hint: "Open the boardroom" },
  { key: "feature", label: "Plan & Build a Feature", icon: ListTodo, hint: "Draft an autonomous sprint" },
  { key: "diffs", label: "Inspect Active Diffs", icon: GitBranch, hint: "Worktrees & diffs" },
  { key: "fleet", label: "Audit Fleet Health", icon: ScanSearch, hint: "Providers & cooldowns" },
] as const;

export function HomeCanvas({ composer, servicesOnline, servicesTotal, modelsCount, live, onQuickAction }: Props) {
  return (
    <motion.div
      className="home"
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
    >
      <div className="home-glow" aria-hidden="true" />
      <div className="hero">
        <span className="hero-badge">
          <span className={`led ${live ? "ok" : "warn"}`} aria-hidden="true" />
          Glass Lab · {servicesOnline}/{servicesTotal} services online
          {modelsCount > 0 ? ` · ${modelsCount} models` : ""}
        </span>
        <h1 className="hero-logo-wrap">
          <span className="orx-logo-shell">
            <OrxLogo className="hero-logo" />
            <span className="orx-logo-sheen" aria-hidden="true" />
          </span>
        </h1>
        <p className="hero-tagline">Your autonomous AI engineering company.</p>
      </div>

      <div className="home-composer">{composer}</div>

      <div className="quick-actions" aria-label="Quick actions">
        {QUICK_ACTIONS.map((action, index) => {
          const Icon = action.icon;
          return (
            <motion.button
              key={action.key}
              type="button"
              className="glass quick-pill"
              title={action.hint}
              onClick={() => onQuickAction(action.key)}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.08 + index * 0.05, duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
              whileHover={{ y: -2 }}
              whileTap={{ scale: 0.98 }}
            >
              <Icon size={14} strokeWidth={1.8} />
              <span>{action.label}</span>
            </motion.button>
          );
        })}
        <span className="quick-hint">
          <Sparkles size={12} strokeWidth={1.8} /> Local control plane · zero cloud runtime
        </span>
      </div>
    </motion.div>
  );
}
