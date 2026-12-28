import { useEffect, useRef, useState, type ReactNode } from "react";
import { motion } from "framer-motion";
import {
  AudioLines,
  Bug,
  Captions,
  Check,
  Copy,
  Download,
  FileText,
  MessageSquare,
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
  RoleInfo,
  ThreadMessage,
} from "../types";
import { ParticipantGrid } from "./boardroom/ParticipantGrid";
import { MeetingControlDock, type MeetingSideTab } from "./boardroom/MeetingControlDock";
import { MeetZoomBridgeModal } from "./boardroom/MeetZoomBridgeModal";
import { DecisionsPanel } from "./boardroom/DecisionsPanel";
import { MeetingSidebarChat } from "./boardroom/MeetingSidebarChat";
import { BrandLogo } from "./providers/BrandLogo";

interface Props {
  personas: PersonaInfo[];
  roles: RoleInfo[];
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
  prefill?: { text: string; seq: number; append?: boolean } | null;
  children: ReactNode;
  onSend: (text: string) => void;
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

function detectLangTag(text: string): "AR" | "EN" | "AR/EN" {
  const hasAr = /[\u0600-\u06FF]/.test(text);
  const hasEn = /[A-Za-z]{2,}/.test(text);
  if (hasAr && hasEn) return "AR/EN";
  if (hasAr) return "AR";
  return "EN";
}

function buildTranscriptMarkdown(messages: ThreadMessage[], decisions: BoardroomDecision[]): string {
  const lines = ["# ORX Boardroom Transcript", ""];
  for (const m of messages) {
    if (m.card || m.role === "system") continue;
    const speaker = m.role === "human" ? "You (@founder)" : `@${m.persona || "agent"}`;
    const lang = detectLangTag(m.text);
    lines.push(`- **[${m.ts}] ${speaker} (${lang}):** ${m.text}`);
  }
  if (decisions.length) {
    lines.push("", "## Decisions", "");
    for (const d of decisions) {
      lines.push(`- [x] **${d.title}** (@${d.owner.replace(/^@/, "")}) — ${d.rationale}`);
    }
  }
  return lines.join("\n");
}

export function BoardroomStage({
  personas,
  roles,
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
  prefill,
  children,
  onSend,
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
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const transcriptScrollRef = useRef<HTMLDivElement | null>(null);
  const [layout, setLayout] = useState<"gallery" | "spotlight">("gallery");
  const [pinnedId, setPinnedId] = useState<string | null>(null);
  const [captionsOn, setCaptionsOn] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sideTab, setSideTab] = useState<MeetingSideTab>("chat");
  const [bridgeOpen, setBridgeOpen] = useState(false);
  const [bridge, setBridge] = useState<ExternalBridgeState | null>(null);
  const [copiedTranscript, setCopiedTranscript] = useState(false);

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

  const spokenMessages = messages.filter((m) => !m.card && m.role !== "system" && !m.pending);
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
    if (!prefill) return;
    setSidebarOpen(true);
    setSideTab("chat");
  }, [prefill?.seq]);

  useEffect(() => {
    const el = sideTab === "chat" ? chatScrollRef.current : sideTab === "transcript" ? transcriptScrollRef.current : null;
    if (!el || !sidebarOpen) return;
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

  const handleCopyTranscript = async () => {
    const md = buildTranscriptMarkdown(spokenMessages, decisions);
    try {
      await navigator.clipboard.writeText(md);
      setCopiedTranscript(true);
      window.setTimeout(() => setCopiedTranscript(false), 1800);
    } catch {
      /* ignore clipboard refusal */
    }
  };

  const handleExportTranscript = () => {
    const md = buildTranscriptMarkdown(spokenMessages, decisions);
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `orx-boardroom-transcript-${new Date().toISOString().slice(0, 10)}.md`;
    a.click();
    URL.revokeObjectURL(url);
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
            onMentionRole={(roleName) => {
              setSidebarOpen(true);
              setSideTab("chat");
              onMentionRole(roleName);
            }}
            onToggleMuteParticipant={onToggleMuteParticipant}
          />

          {/* Floating Bilingual Live Captions (CC) */}
          {captionsOn && (
            <motion.div
              className="meet-captions glass-strong"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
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
        </div>

        {sidebarOpen && (
          <aside className="transcript-panel meet-sidebar glass-soft" aria-label="Meeting sidebar" data-testid="meeting-sidebar">
            <div className="meet-sidebar-tabs" role="tablist" aria-label="Meeting sidebar views">
              <button
                type="button"
                role="tab"
                aria-selected={sideTab === "chat"}
                data-tab="chat"
                className={`sidebar-tab ${sideTab === "chat" ? "active" : ""}`}
                onClick={() => setSideTab("chat")}
              >
                <MessageSquare size={12} strokeWidth={1.9} />
                <span>Chat</span>
                <span className="count-chip mono tabular-nums">{messages.length}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sideTab === "transcript"}
                data-tab="transcript"
                className={`sidebar-tab ${sideTab === "transcript" ? "active" : ""}`}
                onClick={() => setSideTab("transcript")}
              >
                <FileText size={12} strokeWidth={1.9} />
                <span>Transcript</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sideTab === "actions"}
                data-tab="actions"
                className={`sidebar-tab ${sideTab === "actions" ? "active" : ""}`}
                onClick={() => setSideTab("actions")}
              >
                <Sparkles size={12} strokeWidth={1.9} />
                <span>Actions</span>
                <span className="count-chip mono tabular-nums">{decisions.length}</span>
              </button>
            </div>

            {sideTab === "actions" && (
              <DecisionsPanel
                decisions={decisions}
                coordinator={coordinator}
                settings={boardroomSettings}
                compiling={compilingSprint || ending}
                onCompileSprint={onCompileSprint}
                onUpdateCoordinator={onUpdateCoordinator}
              />
            )}

            {sideTab === "transcript" && (
              <div className="meet-transcript-tab" data-testid="boardroom-transcript-log">
                <div className="meet-transcript-toolbar">
                  <span className="muted tiny tabular-nums">{spokenMessages.length} spoken turn{spokenMessages.length === 1 ? "" : "s"}</span>
                  <div className="meet-transcript-actions">
                    <button
                      type="button"
                      className="btn ghost sm"
                      onClick={() => void handleCopyTranscript()}
                      data-testid="copy-transcript-btn"
                      disabled={spokenMessages.length === 0}
                    >
                      {copiedTranscript ? <Check size={12} /> : <Copy size={12} />}
                      {copiedTranscript ? "Copied" : "Copy"}
                    </button>
                    <button
                      type="button"
                      className="btn ghost sm"
                      onClick={handleExportTranscript}
                      data-testid="export-transcript-btn"
                      disabled={spokenMessages.length === 0}
                    >
                      <Download size={12} />
                      .md
                    </button>
                  </div>
                </div>
                {spokenMessages.length === 0 ? (
                  <p className="muted tiny meet-transcript-empty">
                    Chronological meeting transcript with timestamps and AR/EN language tags appears here as you speak or chat.
                  </p>
                ) : (
                  <ol className="meet-transcript-list" ref={transcriptScrollRef as unknown as React.RefObject<HTMLOListElement>}>
                    {spokenMessages.map((msg) => {
                      const isHuman = msg.role === "human";
                      const part = effectiveParticipants.find((p) => p.name === msg.persona);
                      const langTag = detectLangTag(msg.text);
                      return (
                        <li key={msg.id} className="transcript-entry">
                          <div className="transcript-entry-head">
                            <span className="transcript-time mono tabular-nums">{msg.ts}</span>
                            {!isHuman && (
                              <span className="transcript-logo" title={part?.provider_name || "ORX Gateway"}>
                                <BrandLogo kind="provider" slug={part?.provider_slug || msg.provider_slug || "freellmapi"} size={13} name={part?.provider_name || "ORX"} />
                              </span>
                            )}
                            <strong className="transcript-speaker">
                              {isHuman ? "You (@founder)" : (part?.display_name ?? `@${msg.persona || "agent"}`)}
                            </strong>
                            <span className={`meta-chip mono lang-chip ${langTag === "AR" ? "accent" : ""}`}>{langTag}</span>
                          </div>
                          <p className="transcript-entry-text" dir="auto">{msg.text}</p>
                        </li>
                      );
                    })}
                  </ol>
                )}
              </div>
            )}

            {sideTab === "chat" && (
              <div className="meet-chat-pane">
                <div className="transcript-scroll meet-chat-scroll" ref={chatScrollRef}>
                  {messages.length === 0 ? (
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
                    children
                  )}
                </div>

                <MeetingSidebarChat
                  roles={roles}
                  participants={effectiveParticipants}
                  busy={busy}
                  recording={recording}
                  prefill={prefill}
                  onSend={onSend}
                  onToggleMic={onToggleRecord}
                />
              </div>
            )}
          </aside>
        )}
      </div>

      <div className="meet-dock-slot">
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
            if (sidebarOpen && sideTab === "actions") setSidebarOpen(false);
            else {
              setSideTab("actions");
              setSidebarOpen(true);
            }
          }}
          onToggleSidebar={() => {
            if (sidebarOpen && sideTab === "chat") setSidebarOpen(false);
            else {
              setSideTab("chat");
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
      </div>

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
