import { AnimatePresence, motion } from "framer-motion";
import { AudioLines, MessageSquare, PanelRight, Plus, X } from "lucide-react";
import type { ThreadSummary } from "../types";

interface Props {
  threads: ThreadSummary[];
  activeThreadId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onClose: (id: string) => void;
  workspaceLabel: string;
  profile: string;
  drawerOpen: boolean;
  onToggleDrawer: () => void;
  onOpenMobileNav: () => void;
}

export function TopTabs({
  threads,
  activeThreadId,
  onSelect,
  onNew,
  onClose,
  workspaceLabel,
  profile,
  drawerOpen,
  onToggleDrawer,
  onOpenMobileNav,
}: Props) {
  return (
    <header className="topbar">
      <button type="button" className="icon-btn mobile-only" aria-label="Open navigation" onClick={onOpenMobileNav}>
        <span className="hamburger" aria-hidden="true"><span /><span /><span /></span>
      </button>
      <div className="tab-scroll" role="tablist" aria-label="Open threads">
        {threads.length === 0 && (
          <div className="tab active" role="tab" aria-selected="true">
            <MessageSquare size={13} strokeWidth={1.8} />
            <span>New thread</span>
          </div>
        )}
        {threads.map((thread) => {
          const active = thread.id === activeThreadId;
          const Icon = thread.kind === "boardroom" ? AudioLines : MessageSquare;
          return (
            <div key={thread.id} className={`tab-wrap ${active ? "active" : ""}`}>
              {active && <motion.span layoutId="tab-glow" className="tab-active-bg" transition={{ type: "tween", duration: 0.2, ease: [0.22, 1, 0.36, 1] }} />}
              <button
                type="button"
                role="tab"
                aria-selected={active}
                className={`tab ${active ? "active" : ""}`}
                onClick={() => onSelect(thread.id)}
                title={thread.title}
              >
                <Icon size={13} strokeWidth={1.8} />
                <span className="tab-title">{thread.title || "New thread"}</span>
              </button>
              <button
                type="button"
                className="tab-close"
                aria-label={`Close ${thread.title}`}
                onClick={(event) => { event.stopPropagation(); onClose(thread.id); }}
              >
                <X size={11} strokeWidth={2} />
              </button>
            </div>
          );
        })}
      </div>
      <button type="button" className="icon-btn" aria-label="New thread" data-tip="New thread" onClick={onNew}>
        <Plus size={17} strokeWidth={1.9} />
      </button>
      <span className="topbar-sep" aria-hidden="true" />
      <div className="workspace-badge" title={workspaceLabel ? `${workspaceLabel} (${profile})` : profile}>
        <span className="workspace-mark" aria-hidden="true" />
        {workspaceLabel && <span className="workspace-label">{workspaceLabel}</span>}
        {profile && <span className="workspace-profile">{profile}</span>}
      </div>
      <button
        type="button"
        className={`icon-btn drawer-toggle ${drawerOpen ? "on" : ""}`}
        aria-label={drawerOpen ? "Hide dashboard" : "Show dashboard"}
        aria-pressed={drawerOpen}
        data-tip={drawerOpen ? "Hide dashboard" : "Show dashboard"}
        onClick={onToggleDrawer}
      >
        <PanelRight size={18} strokeWidth={1.8} />
      </button>
      <AnimatePresence>
        {drawerOpen && (
          <motion.span
            key="hint"
            className="sr-only"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
          >
            Dashboard open
          </motion.span>
        )}
      </AnimatePresence>
    </header>
  );
}
