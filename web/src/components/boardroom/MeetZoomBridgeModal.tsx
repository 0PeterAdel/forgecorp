import { useEffect, useState } from "react";
import { Check, Copy, ExternalLink, Link2, Radio, Unlink } from "lucide-react";
import { getBridgeAudioSetup, getExternalBridge, saveExternalBridge } from "../../api";
import type {
  AudioSetupResponse,
  BoardroomDecision,
  ExternalBridgeState,
  ThreadMessage,
} from "../../types";
import { GlassModal } from "../GlassModal";
import { AppLogo } from "../providers/BrandLogo";

interface Props {
  open: boolean;
  onClose: () => void;
  messages: ThreadMessage[];
  decisions: BoardroomDecision[];
  onBridgeChange?: (bridge: ExternalBridgeState) => void;
  onCompanionTranscript?: (text: string) => void;
}

export function MeetZoomBridgeModal({
  open,
  onClose,
  messages,
  decisions,
  onBridgeChange,
}: Props) {
  const [bridge, setBridge] = useState<ExternalBridgeState>({
    provider: null,
    url: "",
    status: "disconnected",
    title: "ORX Executive Boardroom",
    updated_at: null,
  });
  const [urlInput, setUrlInput] = useState("");
  const [titleInput, setTitleInput] = useState("ORX Executive Boardroom");
  const [agenda, setAgenda] = useState("");
  const [minutes, setMinutes] = useState("");
  const [audioSetup, setAudioSetup] = useState<AudioSetupResponse | null>(null);
  const [osTab, setOsTab] = useState<"linux" | "macos" | "windows">("linux");
  const [exportTab, setExportTab] = useState<"agenda" | "minutes">("minutes");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [companionActive, setCompanionActive] = useState(false);
  const [companionNote, setCompanionNote] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    void (async () => {
      try {
        const [bridgeRes, audioRes] = await Promise.all([
          getExternalBridge(),
          getBridgeAudioSetup(),
        ]);
        setBridge(bridgeRes.bridge);
        setUrlInput(bridgeRes.bridge.url || "");
        setTitleInput(bridgeRes.bridge.title || "ORX Executive Boardroom");
        setAgenda(bridgeRes.pre_meeting_agenda);
        setMinutes(bridgeRes.post_meeting_minutes);
        setAudioSetup(audioRes);
        if (audioRes.detected_os === "macos" || audioRes.detected_os === "windows" || audioRes.detected_os === "linux") {
          setOsTab(audioRes.detected_os);
        }
        onBridgeChange?.(bridgeRes.bridge);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    })();
  }, [open]);

  async function copy(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
    } catch {
      /* clipboard may be blocked */
    }
  }

  async function handleLink(status: "linked" | "disconnected" = "linked") {
    setBusy(true);
    setError(null);
    try {
      const res = await saveExternalBridge({
        url: status === "disconnected" ? "" : urlInput.trim(),
        status,
        title: titleInput.trim() || "ORX Executive Boardroom",
        messages,
        decisions,
      });
      setBridge(res.bridge);
      setAgenda(res.pre_meeting_agenda);
      setMinutes(res.post_meeting_minutes);
      onBridgeChange?.(res.bridge);
      if (status === "disconnected") setUrlInput("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function startCompanionAudio() {
    setCompanionNote(null);
    if (!navigator.mediaDevices?.getDisplayMedia) {
      setCompanionNote("This browser does not support tab-audio capture (getDisplayMedia).");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ audio: true, video: false });
      const hasAudio = stream.getAudioTracks().length > 0;
      if (!hasAudio) {
        stream.getTracks().forEach((t) => t.stop());
        setCompanionNote("No audio track shared. Re-share the Google Meet / Zoom tab with 'Share tab audio' checked.");
        return;
      }
      setCompanionActive(true);
      setCompanionNote("Companion tab-audio capture active. Click Stop Sharing in browser when the call ends.");
      stream.getAudioTracks()[0].onended = () => {
        setCompanionActive(false);
        setCompanionNote("Companion tab-audio capture ended.");
      };
      void saveExternalBridge({ status: "companion_active", messages, decisions }).then((res) => {
        setBridge(res.bridge);
        onBridgeChange?.(res.bridge);
      });
    } catch {
      setCompanionNote("Tab-audio capture cancelled or denied by browser permissions.");
    }
  }

  const platformInfo = audioSetup?.platforms?.[osTab];

  return (
    <GlassModal
      open={open}
      onClose={onClose}
      title="Meet / Zoom Companion Bridge"
      eyebrow="External Meeting Sync"
      wide
      dialogClass="bridge-modal"
    >
      <div className="bridge-body">
        <div className="bridge-brand-row">
          <div className={`bridge-brand-card ${bridge.provider === "google-meet" ? "is-linked" : ""}`}>
            <AppLogo slug="google-meet" name="Google Meet" category="Communication" size={26} />
            <div>
              <strong>Google Meet</strong>
              <span className="muted tiny">meet.google.com</span>
            </div>
          </div>
          <div className={`bridge-brand-card ${bridge.provider === "zoom" ? "is-linked" : ""}`}>
            <AppLogo slug="zoom" name="Zoom" category="Communication" size={26} />
            <div>
              <strong>Zoom</strong>
              <span className="muted tiny">zoom.us/j/...</span>
            </div>
          </div>
          <div className="bridge-status-wrap">
            <span className={`meta-chip mono ${bridge.status !== "disconnected" ? "floor-chip" : ""}`}>
              {bridge.status === "companion_active" ? "Companion live" : bridge.status === "linked" ? "Linked" : "Not linked"}
            </span>
          </div>
        </div>

        <div className="bridge-form">
          <div className="bridge-field">
            <label className="field-label" htmlFor="bridge-url-input">Google Meet or Zoom URL</label>
            <div className="bridge-url-row">
              <input
                id="bridge-url-input"
                type="url"
                className="input-glass"
                placeholder="https://meet.google.com/abc-defg-hij or https://zoom.us/j/123456789"
                value={urlInput}
                onChange={(event) => setUrlInput(event.target.value)}
              />
              <button type="button" className="btn primary" disabled={busy || !urlInput.trim()} onClick={() => void handleLink("linked")}>
                <Link2 size={14} strokeWidth={2} /> {busy ? "Saving…" : "Attach"}
              </button>
              {bridge.url && (
                <a className="btn ghost" href={bridge.url} target="_blank" rel="noreferrer">
                  <ExternalLink size={14} strokeWidth={2} /> Open
                </a>
              )}
              {bridge.status !== "disconnected" && (
                <button type="button" className="btn ghost" disabled={busy} onClick={() => void handleLink("disconnected")}>
                  <Unlink size={14} strokeWidth={2} /> Unlink
                </button>
              )}
            </div>
          </div>
          <div className="bridge-field">
            <label className="field-label" htmlFor="bridge-title-input">Meeting title</label>
            <input
              id="bridge-title-input"
              type="text"
              className="input-glass"
              value={titleInput}
              onChange={(event) => setTitleInput(event.target.value)}
            />
          </div>
          {error && <p className="msg-note form-error">{error}</p>}
        </div>

        <div className="bridge-section">
          <div className="bridge-section-head">
            <span className="eyebrow">Companion Tab-Audio Capture</span>
            <button type="button" className={`btn ${companionActive ? "primary" : "ghost"}`} onClick={() => void startCompanionAudio()}>
              <Radio size={14} strokeWidth={2} /> {companionActive ? "Capture Active" : "Capture Tab Audio"}
            </button>
          </div>
          <p className="muted tiny">
            Shares live audio from a Google Meet or Zoom browser tab into ORX using <code>getDisplayMedia(&#123; audio: true, video: false &#125;)</code>.
          </p>
          {companionNote && <p className="muted tiny bridge-note">{companionNote}</p>}
        </div>

        <div className="bridge-section">
          <div className="bridge-section-head">
            <span className="eyebrow">Virtual Microphone Routing</span>
            <div className="segmented">
              {(["linux", "macos", "windows"] as const).map((osKey) => (
                <button key={osKey} type="button" className={osTab === osKey ? "active" : ""} onClick={() => setOsTab(osKey)}>
                  {osKey === "linux" ? "Linux" : osKey === "macos" ? "macOS" : "Windows"}
                </button>
              ))}
            </div>
          </div>
          {platformInfo && (
            <div className="bridge-code-card">
              <div className="bridge-code-head">
                <span className="tiny">{platformInfo.label}</span>
                <button type="button" className="mini-action" onClick={() => void copy(`os-${osTab}`, platformInfo.commands.join("\n"))}>
                  {copiedKey === `os-${osTab}` ? <Check size={12} /> : <Copy size={12} />}
                  {copiedKey === `os-${osTab}` ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="mono tiny" dir="ltr">{platformInfo.commands.join("\n")}</pre>
            </div>
          )}
        </div>

        <div className="bridge-section">
          <div className="bridge-section-head">
            <span className="eyebrow">Meeting Export (Agenda &amp; Minutes)</span>
            <div className="segmented">
              <button type="button" className={exportTab === "minutes" ? "active" : ""} onClick={() => setExportTab("minutes")}>Minutes</button>
              <button type="button" className={exportTab === "agenda" ? "active" : ""} onClick={() => setExportTab("agenda")}>Agenda</button>
            </div>
          </div>
          <div className="bridge-code-card">
            <div className="bridge-code-head">
              <span className="tiny">{exportTab === "minutes" ? "Post-Meeting Minutes & Decisions" : "Pre-Meeting Agenda"}</span>
              <button
                type="button"
                className="mini-action"
                onClick={() => void copy(exportTab, exportTab === "minutes" ? minutes : agenda)}
              >
                {copiedKey === exportTab ? <Check size={12} /> : <Copy size={12} />}
                {copiedKey === exportTab ? "Copied" : "Copy Markdown"}
              </button>
            </div>
            <pre className="mono tiny" dir="auto">{exportTab === "minutes" ? minutes : agenda}</pre>
          </div>
        </div>
      </div>
    </GlassModal>
  );
}
