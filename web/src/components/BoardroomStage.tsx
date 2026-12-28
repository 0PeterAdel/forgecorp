import { useEffect, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AudioLines,
  Bug,
  Captions,
  MessageSquareText,
  Rocket,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type {
  BoardroomCoordinatorInfo,
  BoardroomDecision,
  BoardroomParticipant,
  BoardroomSettings,
  ExternalBridgeState,
  PersonaInfo,
  ThreadMessage,
} from "../types";
import { ParticipantGrid } from "./boardroom/ParticipantGrid";
import { MeetingControlDock } from "./boardroom/MeetingControlDock";
import { MeetZoomBridgeModal } from "./boardroom/MeetZoomBridgeModal";
import { DecisionsPanel } from "./boardroom/DecisionsPanel";

interface Props {
  personas: PersonaInfo[];
  participants: BoardroomParticipant[];
  coordinator: BoardroomCoordinatorInfo | null;
  decisions: BoardroomDecision[];
  boardroomSettings: BoardroomSettings | null;
  messages: ThreadMessage[];
  speaking: string | null;
  captionText: string;
  busy: boolean;
  activeRole: string;
  mode: string;
  ttsEngine: string;
  ttsMuted: boolean;
  sttLang: string;
  recording: boolean;
  connected: boolean;
  ending: boolean;
  compilingSprint: boolean;
  note: string | null;
  children: ReactNode;
  onToggleRecord: () => void;
  onToggleSttLang: () => void;
  onToggleTts: () => void;
  onInterrupt: () => void;
  onEndMeeting: () => void;
  onCompileSprint: () => void;
  onUpdateCoordinator: (provider: string) => void;
  onReset: () => void;
  onMentionRole: (name: string) => void;
  onToggleMuteParticipant: (name: string, muted: boolean) => void;
  onStarter: (prompt: string) => void;
}

const AGENDA_STARTERS = [
  {
    key: "architecture",
    label: "Architecture Review",
    hint: "Boundaries, risks, dependencies",
    icon: ShieldCheck,
    prompt: "@cto run an architecture review of the current workspace: evaluate module boundaries, call out risks and dependencies, and list concrete next steps.",
  },
  {
    key: "kickoff",
    label: "Sprint Kickoff",
    hint: "Priorities, owners, acceptance",
    icon: Rocket,
    prompt: "@cto kick off the active sprint: confirm priorities, split the work across @backend, @frontend and @qa, and define acceptance criteria.",
  },
  {
    key: "triage",
    label: "Bug Triage",
    hint: "Severity, owners, next fixes",
    icon: Bug,
    prompt: "@qa triage the top open bugs, rank their severity, and route each fix to @backend or @frontend.",
  },
  {
    key: "release",
    label: "Release Readiness",
    hint: "Tests, open tasks, go / no-go",
    icon: ShieldCheck,
    prompt: "@cto assess release readiness: verify test coverage, review open tasks, and confirm the go/no-go decision with @qa and @analyst.",
  },
] as const;

export function BoardroomStage({
  personas,
  participants,
  coordinator,
  decisions,
  boardroomSettings,
  messages,
  speaking,
  captionText,
  busy,
  activeRole,
  mode,
  ttsEngine,
  ttsMuted,
  sttLang,
  recording,
  connected,
  ending,
  compilingSprint,
  note,
  children,
  onToggleRecord,
  onToggleSttLang,
  onToggleTts,
  onInterrupt,
  onEndMeeting,
  onCompileSprint,
  onUpdateCoordinator,
  onReset,
  onMentionRole,
  onToggleMuteParticipant,
  onStarter,
}: Props) {
  const transcriptRef = useRef<HTMLDivElement | null>(null);
  const [layout, setLayout] = useState<"gallery" | "spotlight">("gallery");
  const [pinnedId, setPinnedId] = useState<string | null>(null);
  const [captionsOn, setCaptionsOn] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sideTab, setSideTab] = useState<"transcript" | "decisions">("transcript");
  const [bridgeOpen, setBridgeOpen] = useState(false);
  const [bridge, setBridge] = useState<ExternalBridgeState | null>(null);

  const effectiveParticipants: BoardroomParticipant[] =
    participants.length > 0
      ? participants
      : [
          {
            id: "founder",
            name: "You",
            display_name: "You",
            handle: "@founder",
            role: "Founder · Host",
            is_human: true,
            status: "idle",
            provider_slug: "",
            provider_name: "",
            model_id: "",
            latency_ms: 0,
          },
          ...personas.map((persona) => ({
            id: persona.name,
            name: persona.name,
            display_name: persona.display_name,
            handle: `@${persona.name}`,
            role: persona.persona ?? persona.display_name,
            is_human: false,
            status: "idle",
            provider_slug: "freellmapi",
            provider_name: "ORX Gateway",
            model_id: "auto:coding-tested",
            latency_ms: 0,
          })),
        ];

  const modeLabel = mode === "gemini-live" ? "Gemini Live" : mode ? `${mode.replace(/-/g, " ")} · ${ttsEngine}` : "connecting";
  const displayFor = (name: string | null) => {
    if (!name) return null;
    if (name === "all") return "All roles";
    const found = effectiveParticipants.find((item) => item.name === name);
    return found?.display_name ?? `@${name}`;
  };
  const floorLabel = displayFor(speaking ?? activeRole) ?? "All roles";
  const turnCount = messages.filter((item) => item.role === "human").length;
  const lastMessage = messages[messages.length - 1];
  const activeCaption =
    captionText ||
    (speaking && lastMessage && !lastMessage.pending && lastMessage.role === "assistant"
      ? lastMessage.text.slice(0, 180)
      : "");

  useEffect(() => {
    const el = transcriptRef.current;
    if (!el || !sidebarOpen || sideTab !== "transcript") return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, lastMessage?.text, lastMessage?.pending, sidebarOpen, sideTab]);

  const handlePinToggle = (id: string) => {
    if (pinnedId === id) {
      setPinnedId(null);
      setLayout("gallery");
    } else {
      setPinnedId(id);
      setLayout("spotlight");
    }
  };

  const handleToggleLayout = () => {
    if (layout === "spotlight" || pinnedId) {
      setPinnedId(null);
      setLayout("gallery");
    } else {
      setLayout("spotlight");
    }
  };

  const bridgeActive = Boolean(bridge && bridge.status !== "disconnected");

  return (
    <section className="boardroom-stage meet-stage" aria-label="Boardroom live meeting">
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
          <span className="meta-chip mono tabular-nums">Turn {turnCount}</span>
          <span className="meta-chip mono mode-chip">{connected ? modeLabel : "connecting…"}</span>
        </div>
      </div>

      <div className={`meet-workspace ${sidebarOpen ? "with-sidebar" : "full-stage"}`}>
        <div className="meet-main-stage">
          <ParticipantGrid
            participants={effectiveParticipants}
            speaking={speaking}
            busy={busy}
            activeRole={activeRole}
            layout={layout}
            pinnedId={pinnedId}
            micActive={recording}
            onPinToggle={handlePinToggle}
            onMentionRole={onMentionRole}
            onToggleMuteParticipant={onToggleMuteParticipant}
          />

          {/* Floating Bilingual Live Captions (CC) */}
          <AnimatePresence>
            {captionsOn && (
              <motion.div
                className="meet-captions glass-strong"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: 6 }}
                transition={{ duration: 0.16 }}
                data-testid="captions-bar"
                aria-live="polite"
              >
                <span className="cc-pill mono"><Captions size={11} strokeWidth={2} /> CC</span>
                <p className="cc-text" dir="auto">
                  {activeCaption
                    ? `${speaking ? `${displayFor(speaking)}: ` : ""}${activeCaption}`
                    : "Live bilingual captions ready — speak or @mention any agent."}
                </p>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {sidebarOpen && (
          <aside className="transcript-panel meet-sidebar glass-soft" aria-label="Meeting sidebar">
            <div className="meet-sidebar-tabs">
              <button
                type="button"
                className={`sidebar-tab ${sideTab === "transcript" ? "active" : ""}`}
                onClick={() => setSideTab("transcript")}
              >
                <MessageSquareText size={12} strokeWidth={1.9} />
                <span>Transcript</span>
                <span className="count-chip mono tabular-nums">{messages.length}</span>
              </button>
              <button
                type="button"
                className={`sidebar-tab ${sideTab === "decisions" ? "active" : ""}`}
                onClick={() => setSideTab("decisions")}
              >
                <Sparkles size={12} strokeWidth={1.9} />
                <span>Decisions</span>
                <span className="count-chip mono tabular-nums">{decisions.length}</span>
              </button>
            </div>

            {sideTab === "decisions" ? (
              <DecisionsPanel
                decisions={decisions}
                coordinator={coordinator}
                settings={boardroomSettings}
                compiling={compilingSprint || ending}
                onCompileSprint={onCompileSprint}
                onUpdateCoordinator={onUpdateCoordinator}
              />
            ) : messages.length === 0 ? (
              <div className="agenda-start">
                <div className="agenda-intro">
                  <strong>Open the floor with a quick agenda</strong>
                  <span className="muted tiny">Pick a starter or type @cto, @backend, @qa below (EN / AR).</span>
                </div>
                <div className="agenda-grid">
                  {AGENDA_STARTERS.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.key}
                        type="button"
                        className="agenda-card"
                        onClick={() => onStarter(item.prompt)}
                        disabled={!connected || ending}
                      >
                        <span className="agenda-ico" aria-hidden="true"><Icon size={15} strokeWidth={1.8} /></span>
                        <span className="agenda-copy">
                          <strong>{item.label}</strong>
                          <span>{item.hint}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : (
              <div className="transcript-scroll" ref={transcriptRef}>
                {children}
              </div>
            )}
          </aside>
        )}
      </div>

      <MeetingControlDock
        recording={recording}
        sttLang={sttLang}
        onToggleSttLang={onToggleSttLang}
        onToggleRecord={onToggleRecord}
        ttsMuted={ttsMuted}
        onToggleTts={onToggleTts}
        speaking={Boolean(speaking)}
        onInterrupt={onInterrupt}
        captionsOn={captionsOn}
        onToggleCaptions={() => setCaptionsOn((prev) => !prev)}
        layout={layout}
        onToggleLayout={handleToggleLayout}
        decisionsCount={decisions.length}
        sideTab={sideTab}
        sidebarOpen={sidebarOpen}
        onToggleDecisions={() => {
          if (sidebarOpen && sideTab === "decisions") setSidebarOpen(false);
          else {
            setSideTab("decisions");
            setSidebarOpen(true);
          }
        }}
        onToggleSidebar={() => {
          if (sidebarOpen && sideTab === "transcript") setSidebarOpen(false);
          else {
            setSideTab("transcript");
            setSidebarOpen(true);
          }
        }}
        onOpenBridge={() => setBridgeOpen(true)}
        bridgeActive={bridgeActive}
        onEndMeeting={onEndMeeting}
        ending={ending || compilingSprint}
        onReset={onReset}
      />

      {note && <p className="stage-note" aria-live="polite">{note}</p>}

      <MeetZoomBridgeModal
        open={bridgeOpen}
        onClose={() => setBridgeOpen(false)}
        messages={messages}
        decisions={decisions}
        onBridgeChange={setBridge}
      />
    </section>
  );
}
