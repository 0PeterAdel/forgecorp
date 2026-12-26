import { motion } from "framer-motion";
import { AudioLines, Mic, PhoneOff, Square } from "lucide-react";
import type { PersonaInfo } from "../types";
import { roleInitials } from "../lib/format";

interface Props {
  personas: PersonaInfo[];
  speaking: string | null;
  mode: string;
  ttsEngine: string;
  recording: boolean;
  connected: boolean;
  ending: boolean;
  note: string | null;
  onToggleRecord: () => void;
  onInterrupt: () => void;
  onEndMeeting: () => void;
}

export function BoardroomStage({
  personas,
  speaking,
  mode,
  ttsEngine,
  recording,
  connected,
  ending,
  note,
  onToggleRecord,
  onInterrupt,
  onEndMeeting,
}: Props) {
  const modeLabel = mode === "gemini-live" ? "Gemini Live" : mode ? `${mode.replace(/-/g, " ")} · ${ttsEngine}` : "connecting";
  return (
    <section className="boardroom-stage" aria-label="Boardroom live meeting">
      <div className="stage-head">
        <div>
          <p className="eyebrow">Live meet</p>
          <h2><AudioLines size={17} strokeWidth={1.9} /> Boardroom floor</h2>
        </div>
        <span className="meta-chip mono">
          <span className={`led tiny-led ${connected ? "ok" : "warn"}`} aria-hidden="true" />
          {connected ? modeLabel : "connecting…"}
        </span>
      </div>

      <div className="floor" aria-label="Speaker floor">
        {personas.map((persona) => {
          const isSpeaking = speaking === persona.name;
          return (
            <motion.div
              key={persona.name}
              className={`glass persona ${isSpeaking ? "speaking" : ""}`}
              layout
              animate={isSpeaking ? { y: -2 } : { y: 0 }}
              transition={{ type: "spring", stiffness: 380, damping: 26 }}
              title={persona.persona}
            >
              <div className="persona-avatar">
                {roleInitials(persona.name)}
                {isSpeaking && (
                  <span className="eq" aria-hidden="true"><i /><i /><i /></span>
                )}
              </div>
              <span className="persona-name">{persona.display_name}</span>
              <span className="persona-role">{persona.name}</span>
            </motion.div>
          );
        })}
        {personas.length === 0 && <div className="glass persona skeleton" />}
      </div>

      <div className="stage-controls">
        <button
          type="button"
          className="btn ptt-btn"
          aria-pressed={recording}
          onClick={onToggleRecord}
          data-testid="ptt-button"
        >
          {recording ? <Square size={15} strokeWidth={2.3} fill="currentColor" /> : <Mic size={16} strokeWidth={1.9} />}
          {recording ? "Listening… tap to send" : "Push to talk"}
        </button>
        <button type="button" className="btn ghost" onClick={onInterrupt}>
          Interrupt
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
      <p className="muted tiny stage-hint" aria-live="polite">
        {note ?? "Speak Arabic or English, or type below. One floor-control coordinator routes each turn to the mentioned roles."}
      </p>
    </section>
  );
}
