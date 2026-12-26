import { useEffect, useRef, useState } from "react";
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
  Sparkles,
  Square,
  X,
  Zap,
} from "lucide-react";
import type { Channel, Mode, ModelsResponse, RoleInfo } from "../types";
import { ModelSelector } from "./ModelSelector";

interface Props {
  workspaceLabel: string;
  workspacePath: string;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
  targetRole: string;
  onTargetRoleChange: (role: string) => void;
  roles: RoleInfo[];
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
  prefill?: { text: string; seq: number } | null;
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
  const localRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const tuningRef = useRef<HTMLDivElement | null>(null);
  const workspaceRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = inputRef ?? localRef;

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(190, Math.max(46, el.scrollHeight))}px`;
  }, [value, textareaRef]);

  useEffect(() => {
    if (!prefill) return;
    setValue(prefill.text);
    const el = textareaRef.current;
    if (el) {
      el.focus();
      window.setTimeout(() => {
        el.setSelectionRange(prefill.text.length, prefill.text.length);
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

        <label className="composer-select-wrap">
          <span className="sr-only">Conversation mode</span>
          <select
            className="composer-select"
            value={mode}
            onChange={(event) => onModeChange(event.target.value as Mode)}
          >
            <option value="direct">Mode: Direct Chat</option>
            <option value="boardroom">Mode: Boardroom Meet</option>
            <option value="sprint">Mode: Autonomous Sprint</option>
          </select>
          <ChevronDown size={12} strokeWidth={2} className="select-chev" aria-hidden="true" />
        </label>

        <label className="composer-select-wrap">
          <span className="sr-only">Target role</span>
          <select
            className="composer-select"
            value={targetRole}
            onChange={(event) => onTargetRoleChange(event.target.value)}
          >
            <option value="all">Target: All Team</option>
            {roles.map((role) => (
              <option key={role.name} value={role.name}>Target: {role.display_name}</option>
            ))}
          </select>
          <ChevronDown size={12} strokeWidth={2} className="select-chev" aria-hidden="true" />
        </label>
      </div>

      <textarea
        ref={textareaRef}
        className="composer-input"
        rows={1}
        dir="auto"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            submit();
          }
        }}
        placeholder="Message ForgeCorp, assign a sprint, or @mention a role..."
        aria-label="Message ForgeCorp"
      />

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
      <div className="composer-footnote">
        {mode === "sprint" ? (
          <><Sparkles size={11} strokeWidth={1.8} /> Autonomous Sprint compiles your text into a dependency-linked contract card.</>
        ) : mode === "boardroom" ? (
          <><Sparkles size={11} strokeWidth={1.8} /> Boardroom routes one turn through the live floor-control coordinator.</>
        ) : (
          <><Sparkles size={11} strokeWidth={1.8} /> Direct Chat calls the selected model through the FreeLLMAPI router.</>
        )}
      </div>
    </form>
  );
}
