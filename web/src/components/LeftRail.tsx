import { useState } from "react";
import {
  AudioLines,
  Blocks,
  GitBranch,
  KeyRound,
  ListTodo,
  SlidersHorizontal,
  SquarePen,
  UserRound,
  Users,
} from "lucide-react";
import type { ViewKey } from "../types";

interface Props {
  view: ViewKey;
  onSelect: (view: ViewKey) => void;
  onNewThread: () => void;
  onOpenCustomize: () => void;
  onNavigate?: () => void;
  profile?: string;
}

interface RailItem {
  key: ViewKey | "new" | "customize";
  label: string;
  icon: typeof SquarePen;
  action: () => void;
  active?: boolean;
}

export function LeftRail({ view, onSelect, onNewThread, onOpenCustomize, onNavigate, profile }: Props) {
  const [profileOpen, setProfileOpen] = useState(false);

  const items: RailItem[] = [
    { key: "new", label: "New thread", icon: SquarePen, action: onNewThread },
    { key: "boardroom", label: "Boardroom", icon: AudioLines, action: () => onSelect("boardroom"), active: view === "boardroom" },
    { key: "employees", label: "Employees", icon: Users, action: () => onSelect("employees"), active: view === "employees" },
    { key: "board", label: "Sprint board", icon: ListTodo, action: () => onSelect("board"), active: view === "board" },
    { key: "worktrees", label: "Worktrees & diffs", icon: GitBranch, action: () => onSelect("worktrees"), active: view === "worktrees" },
    { key: "providers", label: "Providers", icon: KeyRound, action: () => onSelect("providers"), active: view === "providers" },
    { key: "integrations", label: "Integrations", icon: Blocks, action: () => onSelect("integrations"), active: view === "integrations" },
    { key: "customize", label: "Customize", icon: SlidersHorizontal, action: onOpenCustomize },
  ];

  return (
    <aside className="glass rail" aria-label="Primary navigation">
      <button
        type="button"
        className="rail-btn rail-new"
        onClick={() => { onNewThread(); onNavigate?.(); }}
        data-tip="New thread"
        aria-label="New thread"
      >
        <SquarePen size={19} strokeWidth={1.8} />
        <span className="rail-label">New thread</span>
      </button>
      <span className="rail-divider" aria-hidden="true" />
      <nav className="rail-nav">
        {items.slice(1).map((item) => {
          const Icon = item.icon;
          const isActive = Boolean(item.active);
          return (
            <button
              key={item.key}
              type="button"
              className={`rail-btn ${isActive ? "active" : ""}`}
              onClick={() => { item.action(); onNavigate?.(); }}
              data-tip={item.label}
              aria-label={item.label}
              aria-current={isActive ? "page" : undefined}
            >
              <Icon size={19} strokeWidth={1.8} />
              <span className="rail-label">{item.label}</span>
              {isActive && <span className="rail-indicator" aria-hidden="true" />}
            </button>
          );
        })}
      </nav>
      <div className="rail-spacer" />
      <div className="rail-profile-wrap">
        <button
          type="button"
          className="rail-avatar"
          data-tip={`Profile · ${profile ?? "minimal-vps"}`}
          aria-label="Profile and settings"
          aria-expanded={profileOpen}
          onClick={() => setProfileOpen((open) => !open)}
        >
          <UserRound size={17} strokeWidth={1.8} />
        </button>
        {profileOpen && (
          <div className="popover profile-pop" role="dialog" aria-label="Profile">
            <p className="eyebrow">Local profile</p>
            <strong>{profile ?? "minimal-vps"}</strong>
            <p className="muted small">ORX runs on this machine. Secrets stay in `.env` and never enter the browser.</p>
            <button type="button" className="btn ghost sm" onClick={() => { setProfileOpen(false); onOpenCustomize(); onNavigate?.(); }}>
              Open customize
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}
