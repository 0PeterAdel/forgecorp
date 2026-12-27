import { useEffect, useRef, type ReactNode } from "react";
import { motion } from "framer-motion";
import {
  AudioLines,
  Bug,
  Hand,
  MessageSquareText,
  Mic,
  PhoneOff,
  Rocket,
  RotateCcw,
  ShieldCheck,
  Square,
} from "lucide-react";
import type { PersonaInfo, ThreadMessage } from "../types";
import { roleInitials } from "../lib/format";

interface Props {
  personas: PersonaInfo[];
  messages: ThreadMessage[];
  speaking: string | null;
  busy: boolean;
  activeRole: string;
  mode: string;
  ttsEngine: string;
  recording: boolean;
  connected: boolean;
  ending: boolean;
  note: string | null;
  children: ReactNode;
  onToggleRecord: () => void;
  onInterrupt: () => void;
  onEndMeeting: () => void;
  onReset: () => void;
  onMentionRole: (name: string) => void;
  onStarter: (prompt: string) => void;
}

const AGENDA_STARTERS = [
  {
    key: "architecture",
    label: "Architecture Review",
    hint: "Boundaries, risks, dependencies",
    icon: ShieldCheck,
    prompt: "@CTO run an architecture review of the current workspace: evaluate module boundaries, call out risks and dependencies, and list concrete next steps.",
  },
  {
    key: "kickoff",
    label: "Sprint Kickoff",
    hint: "Priorities, owners, acceptance",
    icon: Rocket,
    prompt: "@CTO kick off the active sprint: confirm priorities, split the work across @Backend, @Frontend and @QA, and define acceptance criteria.",
  },
  {
    key: "triage",
    label: "Bug Triage",
    hint: "Severity, owners, next fixes",
    icon: Bug,
    prompt: "@QA triage the top open bugs, rank their severity, and route each fix to @Backend or @Frontend.",
  },
  {
    key: "release",
    label: "Release Readiness",
    hint: "Tests, open tasks, go / no-go",
    icon: ShieldCheck,
    prompt: "@CTO assess release readiness: verify test coverage, review open tasks, and confirm the go/no-go decision with @QA and @Analyst.",
  },
] as const;

export function BoardroomStage({
  personas,
  messages,
  speaking,
  busy,
  activeRole,
  mode,
  ttsEngine,
  recording,
  connected,
  ending,
  note,
  children,
  onToggleRecord,
  onInterrupt,
  onEndMeeting,
  onReset,
  onMentionRole,
  onStarter,
}: Props) {
  const transcriptRef = useRef<HTMLDivElement | null>(null);
  const modeLabel = mode === "gemini-live" ? "Gemini Live" : mode ? `${mode.replace(/-/g, " ")} · ${ttsEngine}` : "connecting";
  const displayFor = (name: string | null) => {
    if (!name) return null;
    if (name === "all") return "All roles";
    const persona = personas.find((item) => item.name === name);
    return persona?.display_name ?? `@${name}`;
  };
  const floorLabel = displayFor(speaking ?? activeRole) ?? "All roles";
  const turnCount = messages.filter((item) => item.role === "human").length;
  const lastMessage = messages[messages.length - 1];

  useEffect(() => {
    const el = transcriptRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, lastMessage?.text, lastMessage?.pending]);

  return (
    <section className="boardroom-stage" aria-label="Boardroom live meeting">
      <div className="stage-head">
        <div className="stage-title">
          <p className="eyebrow">Live meet</p>
          <h2><AudioLines size={17} strokeWidth={1.9} /> Boardroom floor</h2>
        </div>
        <div className="stage-status">
          <span className={`stage-live ${connected ? "live" : "standby"}`}>
            <span className={`led tiny-led ${connected ? "ok" : "warn"}`} aria-hidden="true" />
            {connected ? "Live" : "Standby"}
          </span>
          <span className="meta-chip mono floor-chip">Floor: {floorLabel}</span>
          <span className="meta-chip mono">Turn {turnCount}</span>
          <span className="meta-chip mono mode-chip">{connected ? modeLabel : "connecting…"}</span>
          <button type="button" className="btn ghost reset-btn" onClick={onReset} title="Start a fresh boardroom meeting">
            <RotateCcw size={12} strokeWidth={2} /> Reset
          </button>
        </div>
      </div>

      <div className="floor" aria-label="Speaker floor">
        {personas.map((persona) => {
          const isSpeaking = speaking === persona.name;
          const isThinking = busy && (activeRole === persona.name || (activeRole === "all" && persona.name === "cto"));
          const status = isSpeaking ? "speaking" : isThinking ? "thinking" : "listening";
          const statusLabel = isSpeaking ? "Speaking" : isThinking ? "Thinking" : "Listening";
          return (
            <motion.button
              key={persona.name}
              type="button"
              className={`glass persona ${isSpeaking ? "speaking" : ""} ${isThinking ? "thinking" : ""} ${activeRole === persona.name ? "targeted" : ""}`}
              data-role={persona.name}
              layout
              animate={isSpeaking ? { y: -3 } : { y: 0 }}
              whileTap={{ scale: 0.98 }}
              transition={{ type: "spring", stiffness: 380, damping: 26 }}
              title={`${persona.persona ?? persona.display_name} · Click to mention`}
              aria-label={`${persona.display_name}: ${statusLabel}. Click to mention in composer.`}
              onClick={() => onMentionRole(persona.name)}
            >
              <span className="persona-avatar">
                {roleInitials(persona.name)}
                {isSpeaking && (
                  <span className="eq" aria-hidden="true"><i /><i /><i /><i /></span>
                )}
              </span>
              <span className="persona-name">{persona.display_name}</span>
              <span className={`persona-status ${status}`}>
                {isSpeaking && (
                  <span className="status-wave" aria-hidden="true"><i /><i /><i /></span>
                )}
                {statusLabel}
              </span>
            </motion.button>
          );
        })}
        {personas.length === 0 && <div className="glass persona skeleton" />}
      </div>

      <section className="transcript-panel glass-soft" aria-label="Live transcript">
        <div className="transcript-head">
          <span className="eyebrow"><MessageSquareText size={12} strokeWidth={1.8} /> Live transcript</span>
          <span className="count-chip mono">
            {messages.length} {messages.length === 1 ? "entry" : "entries"}
          </span>
        </div>
        {messages.length === 0 ? (
          <div className="agenda-start">
            <div className="agenda-intro">
              <strong>Open the floor with a quick agenda</strong>
              <span className="muted tiny">Pick a starter to send it to the live boardroom, or type below in English or Arabic.</span>
            </div>
            <div className="agenda-grid">
              {AGENDA_STARTERS.map((item) => {
                const Icon = item.icon;
                return (
                  <motion.button
                    key={item.key}
                    type="button"
                    className="agenda-card"
                    onClick={() => onStarter(item.prompt)}
                    disabled={!connected || ending}
                    whileHover={{ y: -2 }}
                    whileTap={{ scale: 0.98 }}
                  >
                    <span className="agenda-ico" aria-hidden="true"><Icon size={15} strokeWidth={1.8} /></span>
                    <span className="agenda-copy">
                      <strong>{item.label}</strong>
                      <span>{item.hint}</span>
                    </span>
                  </motion.button>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="transcript-scroll" ref={transcriptRef}>
            {children}
          </div>
        )}
      </section>

      <div className="stage-controls" role="toolbar" aria-label="Meeting controls">
        <button
          type="button"
          className={`btn ptt-btn ${recording ? "live" : ""}`}
          aria-pressed={recording}
          onClick={onToggleRecord}
          data-testid="ptt-button"
        >
          {recording ? <Square size={15} strokeWidth={2.3} fill="currentColor" /> : <Mic size={16} strokeWidth={1.9} />}
          {recording ? "Listening… tap to send" : "Push to talk"}
        </button>
        <button type="button" className="btn ghost interrupt-btn" onClick={onInterrupt}>
          <Hand size={15} strokeWidth={1.9} /> Interrupt
        </button>
        <button
          type="button"
          className="btn primary end-meeting"
          onClick={onEndMeeting}
          disabled={ending}
          data-testid="end-meeting"
        >
          <PhoneOff size={15} strokeWidth={1.9} /> {ending ? "Compiling…" : "End meeting & compile sprint"}
        </button>
      </div>
      {note && <p className="stage-note" aria-live="polite">{note}</p>}
    </section>
  );
}
