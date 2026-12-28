import { useLayoutEffect, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowUp,
  ChevronDown,
  FolderClosed,
  LoaderCircle,
  Mic,
  Paperclip,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  X,
  Zap,
} from "lucide-react";
import type { BoardroomParticipant, Channel, Mode, ModelsResponse, RoleInfo } from "../types";
import { ModelSelector } from "./ModelSelector";
import { GlassSelect } from "./GlassSelect";
import { BrandLogo } from "./providers/BrandLogo";

interface Props {
  workspaceLabel: string;
  workspacePath: string;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
  targetRole: string;
  onTargetRoleChange: (role: string) => void;
  roles: RoleInfo[];
  participants?: BoardroomParticipant[];
  detail: "concise" | "detailed";
  onDetailChange: (detail: "concise" | "detailed") => void;
  models: ModelsResponse | null;
  selectedChannel: Channel | null;
  onSelectChannel: (channel: Channel) => void;
  autoLaunch: boolean;
  onToggleAutoLaunch: () => void;
  sending: boolean;
  onSend: (text: string, attachment?: { name: string; text: string }) => void;
  recording: boolean;
  onToggleMic: () => void;
  prefill?: { text: string; seq: number; append?: boolean } | null;
  inputRef?: React.RefObject<HTMLTextAreaElement | null>;
}

export function Composer({
  workspaceLabel,
  workspacePath,
  mode,
  onModeChange,
  targetRole,
  onTargetRoleChange,
  roles,
  participants = [],
  detail,
  onDetailChange,
  models,
  selectedChannel,
  onSelectChannel,
  autoLaunch,
  onToggleAutoLaunch,
  sending,
  onSend,
  recording,
  onToggleMic,
  prefill,
  inputRef,
}: Props) {
  const [value, setValue] = useState("");
  const [attachment, setAttachment] = useState<{ name: string; text: string } | null>(null);
  const [attachError, setAttachError] = useState<string | null>(null);
  const [tuningOpen, setTuningOpen] = useState(false);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const localRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const tuningRef = useRef<HTMLDivElement | null>(null);
  const workspaceRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = inputRef ?? localRef;

  const mentionCandidates = [
    ...roles.map((role) => {
      const part = participants.find((p) => p.name === role.name);
      return {
        handle: `@${role.name}`,
        label: role.display_name,
        hint: part?.provider_name || role.preferred_tier || "agent",
        providerSlug: part?.provider_slug || "freellmapi",
      };
    }),
    {
      handle: "@all",
      label: "All Team",
      hint: "Broadcast to every role",
      providerSlug: "freellmapi",
    },
  ].filter((item) => {
    if (mentionQuery === null) return false;
    const q = mentionQuery.toLowerCase();
    return !q || item.handle.toLowerCase().includes(q) || item.label.toLowerCase().includes(q);
  });

  const updateMentionFromCursor = (text: string, cursorPos: number | null) => {
    const pos = cursorPos ?? text.length;
    const before = text.slice(0, pos);
    const match = before.match(/(?:^|\s)@([\w\u0600-\u06FF_]*)$/);
    if (match) {
      setMentionQuery(match[1]);
      setMentionIndex(0);
    } else {
      setMentionQuery(null);
    }
  };

  const insertMention = (handle: string) => {
    const el = textareaRef.current;
    const pos = el?.selectionStart ?? value.length;
    const before = value.slice(0, pos);
    const after = value.slice(pos);
    const replaced = before.replace(/@([\w\u0600-\u06FF_]*)$/, `${handle} `);
    setValue(`${replaced}${after}`);
    setMentionQuery(null);
    if (el) {
      window.setTimeout(() => {
        el.focus();
        el.setSelectionRange(replaced.length, replaced.length);
      }, 10);
    }
  };

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(190, Math.max(46, el.scrollHeight))}px`;
  }, [value, textareaRef]);

  useEffect(() => {
    if (!prefill) return;
    if (prefill.append) {
      setValue((prev) => {
        const base = prev.trimEnd();
        return base ? `${base} ${prefill.text}` : prefill.text;
      });
    } else {
      setValue(prefill.text);
    }
    const el = textareaRef.current;
    if (el) {
      el.focus();
      window.setTimeout(() => {
        const end = el.value.length;
        el.setSelectionRange(end, end);
      }, 30);
    }
  }, [prefill, textareaRef]);

  useEffect(() => {
    if (!tuningOpen && !workspaceOpen) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (tuningOpen && tuningRef.current && !tuningRef.current.contains(target)) setTuningOpen(false);
      if (workspaceOpen && workspaceRef.current && !workspaceRef.current.contains(target)) setWorkspaceOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setTuningOpen(false); setWorkspaceOpen(false); }
    };
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [tuningOpen, workspaceOpen]);

  const submit = () => {
    const text = value.trim();
    if (!text || sending) return;
    onSend(text, attachment ?? undefined);
    setValue("");
    setAttachment(null);
    setAttachError(null);
    const el = textareaRef.current;
    if (el) el.style.height = "46px";
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setAttachError(null);
    if (file.size > 120_000) {
      setAttachError("File is larger than 120 KB. Attach a smaller text file.");
      return;
    }
    try {
      const text = await file.text();
      setAttachment({ name: file.name, text: text.slice(0, 8000) });
    } catch {
      setAttachError("Could not read that file as text.");
    }
    if (fileRef.current) fileRef.current.value = "";
  };

  return (
    <form
      className="composer glass-strong"
      onSubmit={(event) => { event.preventDefault(); submit(); }}
    >
      {attachment && (
        <div className="attachment-chip">
          <Paperclip size={12} strokeWidth={1.8} />
          <span>{attachment.name}</span>
          <button type="button" aria-label="Remove attachment" onClick={() => setAttachment(null)}>
            <X size={12} strokeWidth={2} />
          </button>
        </div>
      )}
      {attachError && <p className="composer-warn" role="status">{attachError}</p>}

      <div className="composer-top">
        <div className="composer-drop" ref={workspaceRef}>
          <button
            type="button"
            className="ghost-chip"
            aria-expanded={workspaceOpen}
            onClick={() => { setWorkspaceOpen((open) => !open); setTuningOpen(false); }}
          >
            <FolderClosed size={13} strokeWidth={1.8} />
            <span>Workspace</span>
            <ChevronDown size={12} strokeWidth={2} className={`chev ${workspaceOpen ? "flip" : ""}`} />
          </button>
          <AnimatePresence>
            {workspaceOpen && (
              <motion.div
                className="popover workspace-pop"
                initial={{ opacity: 0, scale: 0.97, y: 4 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.98, transition: { duration: 0.12 } }}
                transition={{ type: "spring", stiffness: 460, damping: 34 }}
              >
                <p className="eyebrow">Active workspace</p>
                <strong>{workspaceLabel}</strong>
                <p className="mono tiny muted path-line" dir="ltr">{workspacePath || "local workspace"}</p>
                <p className="muted small">All tasks, worktrees and threads bind to this local repository.</p>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <GlassSelect
          ariaLabel="Conversation mode"
          variant="chip"
          value={mode}
          onChange={(next) => onModeChange(next as Mode)}
          options={[
            { value: "direct", label: "Mode: Direct Chat" },
            { value: "boardroom", label: "Mode: Boardroom Meet" },
            { value: "sprint", label: "Mode: Autonomous Sprint" },
          ]}
          minWidth={236}
        />

        <GlassSelect
          ariaLabel="Target role"
          variant="chip"
          value={targetRole}
          onChange={onTargetRoleChange}
          options={[
            { value: "all", label: "Target: All Team" },
            ...roles.map((role) => ({ value: role.name, label: `Target: ${role.display_name}` })),
          ]}
          minWidth={210}
        />
      </div>

      <div className="composer-input-wrap">
        <AnimatePresence>
          {mentionQuery !== null && mentionCandidates.length > 0 && (
            <motion.div
              className="popover mention-pop glass-strong"
              role="listbox"
              aria-label="Mention agent"
              data-testid="mention-popover"
              initial={{ opacity: 0, y: 6, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 4, scale: 0.98, transition: { duration: 0.1 } }}
              transition={{ duration: 0.14 }}
            >
              {mentionCandidates.map((item, idx) => (
                <button
                  key={item.handle}
                  type="button"
                  role="option"
                  aria-selected={idx === mentionIndex}
                  className={`mention-row ${idx === mentionIndex ? "active" : ""}`}
                  onMouseDown={(event) => {
                    event.preventDefault();
                    insertMention(item.handle);
                  }}
                >
                  <span className="mention-logo-wrap">
                    <BrandLogo kind="provider" slug={item.providerSlug} name={item.hint} size={15} decorative />
                  </span>
                  <span className="mention-handle mono" dir="ltr">{item.handle}</span>
                  <span className="mention-label">{item.label}</span>
                </button>
              ))}
            </motion.div>
          )}
        </AnimatePresence>
        <textarea
          ref={textareaRef}
          className="composer-input"
          rows={1}
          dir="auto"
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            updateMentionFromCursor(event.target.value, event.target.selectionStart);
          }}
          onKeyDown={(event) => {
            if (mentionQuery !== null && mentionCandidates.length > 0) {
              if (event.key === "ArrowDown") {
                event.preventDefault();
                setMentionIndex((idx) => (idx + 1) % mentionCandidates.length);
                return;
              }
              if (event.key === "ArrowUp") {
                event.preventDefault();
                setMentionIndex((idx) => (idx - 1 + mentionCandidates.length) % mentionCandidates.length);
                return;
              }
              if (event.key === "Enter" || event.key === "Tab") {
                event.preventDefault();
                insertMention(mentionCandidates[mentionIndex].handle);
                return;
              }
              if (event.key === "Escape") {
                event.preventDefault();
                setMentionQuery(null);
                return;
              }
            }
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              submit();
            }
          }}
          placeholder="Message ORX, assign a sprint, or @mention a role..."
          aria-label="Message ORX"
        />
      </div>

      <div className="composer-tools">
        <input
          ref={fileRef}
          type="file"
          className="sr-only"
          accept=".txt,.md,.json,.yaml,.yml,.py,.ts,.tsx,.js,.jsx,.css,.html,.log,.csv,.toml"
          onChange={(event) => { void onFile(event.target.files?.[0]); }}
          aria-label="Attach a text file as context"
        />
        <button
          type="button"
          className="tool-btn"
          data-tip="Attach context"
          aria-label="Attach a text file as context"
          onClick={() => fileRef.current?.click()}
        >
          <Paperclip size={16} strokeWidth={1.8} />
        </button>

        <div className="composer-drop" ref={tuningRef}>
          <button
            type="button"
            className={`tool-btn ${tuningOpen ? "on" : ""}`}
            data-tip="Quick tuning"
            aria-label="Quick tuning"
            aria-expanded={tuningOpen}
            onClick={() => { setTuningOpen((open) => !open); setWorkspaceOpen(false); }}
          >
            <SlidersHorizontal size={16} strokeWidth={1.8} />
          </button>
          <AnimatePresence>
            {tuningOpen && (
              <motion.div
                className="popover tune-pop"
                initial={{ opacity: 0, scale: 0.97, y: 6 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.98, y: 4, transition: { duration: 0.12 } }}
                transition={{ type: "spring", stiffness: 460, damping: 34 }}
              >
                <p className="eyebrow">Quick tuning</p>
                <div className="field">
                  <span className="field-label">Reply style</span>
                  <div className="segmented">
                    {(["concise", "detailed"] as const).map((option) => (
                      <button
                        key={option}
                        type="button"
                        className={detail === option ? "active" : ""}
                        onClick={() => onDetailChange(option)}
                      >
                        {option === "concise" ? "Concise" : "Detailed"}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="field">
                  <span className="field-label">Target role</span>
                  <div className="mini-chips wrap">
                    <button
                      type="button"
                      className={`mini-chip ${targetRole === "all" ? "active" : ""}`}
                      onClick={() => onTargetRoleChange("all")}
                    >
                      All team
                    </button>
                    {roles.map((role) => (
                      <button
                        key={role.name}
                        type="button"
                        className={`mini-chip ${targetRole === role.name ? "active" : ""}`}
                        onClick={() => onTargetRoleChange(role.name)}
                      >
                        {role.display_name}
                      </button>
                    ))}
                  </div>
                </div>
                <p className="muted tiny">Concise prepends a short-reply instruction. The chosen role becomes the @mention and the reply speaker.</p>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <ModelSelector models={models} selected={selectedChannel} onSelect={onSelectChannel} />

        <span className="tool-spacer" />

        <button
          type="button"
          className={`composer-pill access-pill ${autoLaunch ? "auto" : ""}`}
          onClick={onToggleAutoLaunch}
          aria-pressed={autoLaunch}
          title={autoLaunch ? "Full Auto: new sprint contracts launch immediately" : "Approve Gates: sprint contracts wait for your 1-tap approval"}
        >
          {autoLaunch ? <Zap size={14} strokeWidth={1.9} /> : <ShieldCheck size={14} strokeWidth={1.9} />}
          <span className="pill-text">{autoLaunch ? "Full Auto" : "Approve Gates"}</span>
        </button>

        <button
          type="button"
          className={`tool-btn mic-btn ${recording ? "recording" : ""}`}
          data-tip={recording ? "Stop recording" : "Voice input"}
          aria-label={recording ? "Stop voice recording" : "Start voice recording"}
          aria-pressed={recording}
          onClick={onToggleMic}
        >
          {recording ? <Square size={13} strokeWidth={2.4} fill="currentColor" /> : <Mic size={16} strokeWidth={1.8} />}
        </button>

        <button
          type="submit"
          className="send-btn"
          aria-label="Send message"
          disabled={!value.trim() || sending}
        >
          {sending ? <LoaderCircle size={17} strokeWidth={2} className="spin" /> : <ArrowUp size={18} strokeWidth={2.2} />}
        </button>
      </div>
    </form>
  );
}
