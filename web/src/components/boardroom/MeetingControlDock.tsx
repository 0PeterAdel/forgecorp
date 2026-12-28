import {
  Captions,
  Hand,
  LayoutGrid,
  Link2,
  Maximize2,
  MessageSquare,
  Mic,
  MicOff,
  PhoneOff,
  RotateCcw,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";

export type MeetingSideTab = "chat" | "transcript" | "actions";

interface Props {
  recording: boolean;
  sttLang: string;
  onToggleSttLang: () => void;
  onToggleRecord: () => void;
  ttsMuted: boolean;
  onToggleTts: () => void;
  speaking: boolean;
  onInterrupt: () => void;
  captionsOn: boolean;
  onToggleCaptions: () => void;
  layout: "gallery" | "spotlight";
  onToggleLayout: () => void;
  decisionsCount: number;
  sideTab: MeetingSideTab;
  sidebarOpen: boolean;
  onToggleDecisions: () => void;
  onToggleSidebar: () => void;
  onOpenBridge: () => void;
  bridgeActive: boolean;
  onEndMeeting: () => void;
  ending: boolean;
  onReset: () => void;
}

export function MeetingControlDock({
  recording,
  sttLang,
  onToggleSttLang,
  onToggleRecord,
  ttsMuted,
  onToggleTts,
  speaking,
  onInterrupt,
  captionsOn,
  onToggleCaptions,
  layout,
  onToggleLayout,
  decisionsCount,
  sideTab,
  sidebarOpen,
  onToggleDecisions,
  onToggleSidebar,
  onOpenBridge,
  bridgeActive,
  onEndMeeting,
  ending,
  onReset,
}: Props) {
  const isArabic = sttLang.startsWith("ar");
  return (
    <div className="stage-controls meet-dock glass-strong" role="toolbar" aria-label="Meeting controls" data-testid="meeting-control-dock">
      <div className="dock-group">
        <button
          type="button"
          className={`dock-btn ptt-btn ${recording ? "live" : ""}`}
          aria-pressed={recording}
          onClick={onToggleRecord}
          data-testid="ptt-button"
          title={recording ? "Stop microphone" : "Start live voice input"}
        >
          {recording ? <MicOff size={15} strokeWidth={2.1} /> : <Mic size={15} strokeWidth={2} />}
          <span className="dock-label">{recording ? "Listening" : "Mic"}</span>
        </button>
        <button
          type="button"
          className="dock-btn lang-btn mono"
          onClick={onToggleSttLang}
          title="Switch voice recognition language (English / Arabic)"
          data-testid="stt-lang-toggle"
        >
          {isArabic ? "AR" : "EN"}
        </button>
      </div>

      <div className="dock-divider" aria-hidden="true" />

      <div className="dock-group">
        <button
          type="button"
          className={`dock-btn ${ttsMuted ? "muted" : ""}`}
          aria-pressed={!ttsMuted}
          onClick={onToggleTts}
          data-testid="tts-toggle"
          title={ttsMuted ? "Unmute agent voices" : "Mute agent voices"}
        >
          {ttsMuted ? <VolumeX size={15} strokeWidth={2} /> : <Volume2 size={15} strokeWidth={2} />}
        </button>
        <button
          type="button"
          className={`dock-btn interrupt-btn ${speaking ? "active-warn" : ""}`}
          onClick={onInterrupt}
          title="Stop speaking / interrupt"
        >
          <Hand size={15} strokeWidth={2} />
          <span className="dock-label">Stop</span>
        </button>
        <button
          type="button"
          className={`dock-btn ${captionsOn ? "is-on" : ""}`}
          aria-pressed={captionsOn}
          onClick={onToggleCaptions}
          data-testid="cc-toggle"
          title="Toggle live bilingual captions"
        >
          <Captions size={15} strokeWidth={2} />
          <span className="dock-label">CC</span>
        </button>
        <button
          type="button"
          className={`dock-btn ${layout === "spotlight" ? "is-on" : ""}`}
          onClick={onToggleLayout}
          data-testid="layout-toggle"
          title={`Switch to ${layout === "gallery" ? "Spotlight" : "Gallery"} view`}
        >
          {layout === "gallery" ? <Maximize2 size={14} strokeWidth={2} /> : <LayoutGrid size={14} strokeWidth={2} />}
          <span className="dock-label">{layout === "gallery" ? "Spotlight" : "Gallery"}</span>
        </button>
      </div>

      <div className="dock-divider" aria-hidden="true" />

      <div className="dock-group">
        <button
          type="button"
          className={`dock-btn ${sidebarOpen && sideTab === "actions" ? "is-on" : ""}`}
          onClick={onToggleDecisions}
          data-testid="decisions-toggle"
          title="Actions, decisions & Sprint compiler"
        >
          <Sparkles size={14} strokeWidth={2} />
          <span className="dock-label">Decisions</span>
          <span className="dock-badge tabular-nums">{decisionsCount}</span>
        </button>
        <button
          type="button"
          className={`dock-btn ${bridgeActive ? "is-on" : ""}`}
          onClick={onOpenBridge}
          data-testid="bridge-toggle"
          title="Connect Google Meet or Zoom companion bridge"
        >
          <Link2 size={14} strokeWidth={2} />
          <span className="dock-label">Meet / Zoom</span>
        </button>
        <button
          type="button"
          className={`dock-btn ${sidebarOpen && sideTab === "chat" ? "is-on" : ""}`}
          onClick={onToggleSidebar}
          data-testid="sidebar-toggle"
          title="Toggle meeting chat sidebar"
        >
          <MessageSquare size={14} strokeWidth={2} />
          <span className="dock-label">Chat</span>
        </button>
      </div>

      <div className="dock-divider" aria-hidden="true" />

      <div className="dock-group">
        <button
          type="button"
          className="dock-btn reset-btn"
          onClick={onReset}
          title="Start a fresh boardroom meeting"
        >
          <RotateCcw size={13} strokeWidth={2} />
        </button>
        <button
          type="button"
          className="btn primary end-meeting dock-end"
          onClick={onEndMeeting}
          disabled={ending}
          data-testid="end-meeting"
        >
          <PhoneOff size={14} strokeWidth={2} />
          <span>{ending ? "Compiling…" : "End & Compile"}</span>
        </button>
      </div>
    </div>
  );
}
