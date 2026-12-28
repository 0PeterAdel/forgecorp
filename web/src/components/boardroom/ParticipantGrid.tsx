import { AtSign, MicOff, Pin, PinOff, Volume2, VolumeX } from "lucide-react";
import type { BoardroomParticipant } from "../../types";
import { roleInitials } from "../../lib/format";
import { BrandLogo } from "../providers/BrandLogo";

interface Props {
  participants: BoardroomParticipant[];
  speaking: string | null;
  busy: boolean;
  activeRole: string;
  layout: "gallery" | "spotlight";
  pinnedId: string | null;
  micActive?: boolean;
  onPinToggle: (id: string) => void;
  onMentionRole: (name: string) => void;
  onToggleMuteParticipant: (name: string, muted: boolean) => void;
}

function statusMeta(
  participant: BoardroomParticipant,
  speaking: string | null,
  busy: boolean,
  activeRole: string,
  micActive: boolean,
): { key: string; label: string } {
  if (participant.is_human) {
    if (micActive) return { key: "speaking", label: "Speaking" };
    return { key: "ready", label: "Host" };
  }
  if (participant.muted || participant.status === "muted") {
    return { key: "muted", label: "Muted" };
  }
  if (speaking === participant.name || participant.status === "speaking") {
    return { key: "speaking", label: "Speaking" };
  }
  if (
    participant.status === "thinking" ||
    (busy && (activeRole === participant.name || (activeRole === "all" && participant.name === "cto")))
  ) {
    return { key: "thinking", label: "Thinking" };
  }
  if (participant.routed_via === "direct_mention") {
    return { key: "direct", label: "Direct @" };
  }
  return { key: "listening", label: "Ready" };
}

function renderTile(
  participant: BoardroomParticipant,
  props: {
    speaking: string | null;
    busy: boolean;
    activeRole: string;
    pinnedId: string | null;
    micActive: boolean;
    isSpotlight?: boolean;
    onPinToggle: (id: string) => void;
    onMentionRole: (name: string) => void;
    onToggleMuteParticipant: (name: string, muted: boolean) => void;
  },
) {
  const { speaking, busy, activeRole, pinnedId, micActive, isSpotlight, onPinToggle, onMentionRole, onToggleMuteParticipant } = props;
  const st = statusMeta(participant, speaking, busy, activeRole, micActive);
  const isSpeaking = st.key === "speaking";
  const isThinking = st.key === "thinking";
  const isMuted = st.key === "muted";
  const isPinned = pinnedId === participant.id;
  const isTargeted = !participant.is_human && activeRole === participant.name;
  const providerSlug = participant.provider_slug || "freellmapi";
  const providerName = participant.provider_name || "ORX Gateway";
  const modelTooltip = `${providerName}${participant.model_id ? ` · ${participant.model_id}` : ""}${
    participant.latency_ms > 0 ? ` · ${participant.latency_ms}ms` : ""
  }`;
  const initials = participant.is_human ? "YOU" : roleInitials(participant.name);

  return (
    <div
      key={participant.id}
      role="button"
      tabIndex={0}
      className={`glass meet-tile persona ${isSpeaking ? "speaking" : ""} ${isThinking ? "thinking" : ""} ${isMuted ? "is-muted" : ""} ${isTargeted ? "targeted" : ""} ${isPinned ? "pinned" : ""} ${isSpotlight ? "is-spotlight" : ""}`}
      data-role={participant.is_human ? "founder" : participant.name}
      data-participant-id={participant.id}
      aria-label={`${participant.display_name} (${participant.handle}): ${st.label}. Click to ${isPinned ? "unpin" : "pin in spotlight"}.`}
      onClick={() => onPinToggle(participant.id)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onPinToggle(participant.id);
        }
      }}
    >
      {/* Top-right status pill + subtle quick actions */}
      <div className="tile-top-bar">
        {!participant.is_human && (
          <div className="tile-top-actions">
            <button
              type="button"
              className="tile-quick-mention"
              title={`Mention ${participant.handle}`}
              aria-label={`Mention ${participant.handle} in composer`}
              onClick={(event) => {
                event.stopPropagation();
                onMentionRole(participant.name);
              }}
            >
              <AtSign size={11} strokeWidth={2.2} />
            </button>
            <button
              type="button"
              className={`tile-quick-mention ${isMuted ? "is-muted-btn" : ""}`}
              data-testid={`tile-mute-${participant.name}`}
              title={isMuted ? `Unmute ${participant.display_name}` : `Mute ${participant.display_name}`}
              aria-label={isMuted ? `Unmute ${participant.display_name}` : `Mute ${participant.display_name}`}
              aria-pressed={isMuted}
              onClick={(event) => {
                event.stopPropagation();
                onToggleMuteParticipant(participant.name, !isMuted);
              }}
            >
              {isMuted ? <VolumeX size={11} strokeWidth={2.1} /> : <Volume2 size={11} strokeWidth={2.1} />}
            </button>
          </div>
        )}
        <span className={`persona-status tile-status ${st.key}`}>
          {isSpeaking && (
            <span className="status-wave" aria-hidden="true"><i /><i /><i /></span>
          )}
          {isMuted && <MicOff size={10} strokeWidth={2} aria-hidden="true" />}
          {st.label}
        </span>
        {isPinned && (
          <span className="tile-pin-mark" aria-hidden="true" title="Pinned in spotlight">
            <Pin size={10} strokeWidth={2.1} />
          </span>
        )}
      </div>

      {/* Center avatar with live audio-reactive ring */}
      <div className="tile-center">
        <div className={`persona-avatar tile-avatar ${isSpeaking ? "ring-speaking" : ""} ${isThinking ? "ring-thinking" : ""}`}>
          <span>{initials}</span>
          {isSpeaking && (
            <span className="eq" aria-hidden="true"><i /><i /><i /><i /></span>
          )}
        </div>
        {isSpotlight && (
          <p className="tile-spotlight-hint muted tiny">
            {participant.is_human ? "Founder · Live Floor Host" : participant.role}
          </p>
        )}
      </div>

      {/* Bottom bar: name + @handle on left, OFFICIAL LOGO-ONLY provider pill on right */}
      <div className="tile-bottom-bar">
        <div className="tile-identity">
          <span className="persona-name" dir={participant.display_name.startsWith("@") ? "ltr" : "auto"}>{participant.display_name}</span>
          <span className="tile-handle mono" dir="ltr">{participant.handle}</span>
        </div>

        {!participant.is_human && (
          <span
            className="tile-provider-pill"
            title={modelTooltip}
            aria-label={modelTooltip}
            data-provider-slug={providerSlug}
          >
            <BrandLogo
              kind="provider"
              slug={providerSlug}
              name={providerName}
              size={20}
              decorative
            />
          </span>
        )}
        {participant.is_human && isSpotlight && (
          <span className="tile-unpin-chip">
            <PinOff size={11} strokeWidth={2} /> Click to unpin
          </span>
        )}
      </div>
    </div>
  );
}

export function ParticipantGrid({
  participants,
  speaking,
  busy,
  activeRole,
  layout,
  pinnedId,
  micActive = false,
  onPinToggle,
  onMentionRole,
  onToggleMuteParticipant,
}: Props) {
  if (participants.length === 0) {
    return (
      <div className="floor meet-gallery" aria-label="Speaker floor">
        <div className="glass meet-tile persona skeleton" />
        <div className="glass meet-tile persona skeleton" />
        <div className="glass meet-tile persona skeleton" />
      </div>
    );
  }

  const effectiveSpotlight = layout === "spotlight" || Boolean(pinnedId);
  if (effectiveSpotlight) {
    const primary =
      participants.find((p) => p.id === pinnedId) ??
      participants.find((p) => p.name === speaking) ??
      participants.find((p) => p.name === "cto") ??
      participants[0];
    const strip = participants.filter((p) => p.id !== primary.id);
    return (
      <div className="floor meet-spotlight-wrap" data-layout="spotlight" aria-label="Meeting spotlight">
        <div className="meet-spotlight-main">
          {renderTile(primary, {
            speaking,
            busy,
            activeRole,
            pinnedId,
            micActive,
            isSpotlight: true,
            onPinToggle,
            onMentionRole,
            onToggleMuteParticipant,
          })}
        </div>
        <div className="meet-filmstrip">
          {strip.map((p) =>
            renderTile(p, {
              speaking,
              busy,
              activeRole,
              pinnedId,
              micActive,
              onPinToggle,
              onMentionRole,
              onToggleMuteParticipant,
            }),
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="floor meet-gallery" data-layout="gallery" aria-label="Meeting gallery">
      {participants.map((p) =>
        renderTile(p, {
          speaking,
          busy,
          activeRole,
          pinnedId,
          micActive,
          onPinToggle,
          onMentionRole,
          onToggleMuteParticipant,
        }),
      )}
    </div>
  );
}
