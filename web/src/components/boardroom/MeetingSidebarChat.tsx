import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowUp, LoaderCircle, Mic, MicOff } from "lucide-react";
import type { BoardroomParticipant, RoleInfo } from "../../types";
import { BrandLogo } from "../providers/BrandLogo";

interface Props {
  roles: RoleInfo[];
  participants: BoardroomParticipant[];
  busy: boolean;
  recording: boolean;
  prefill?: { text: string; seq: number; append?: boolean } | null;
  onSend: (text: string) => void;
  onToggleMic: () => void;
}

const ARABIC_ROLE_HINTS: Record<string, string> = {
  cto: "معماري المدير التقني",
  backend: "باك اند سيرفر",
  frontend: "فرونت اند واجهة",
  analyst: "محلل منتج بي ام",
  qa: "جودة اختبار",
};

export function MeetingSidebarChat({
  roles,
  participants,
  busy,
  recording,
  prefill,
  onSend,
  onToggleMic,
}: Props) {
  const [value, setValue] = useState("");
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const aiParticipants = participants.filter((p) => !p.is_human);
  const seen = new Set<string>();
  const mentionBase = [
    ...aiParticipants.map((part) => {
      seen.add(part.name);
      return {
        handle: `@${part.name}`,
        label: part.display_name,
        hint: part.provider_name || "agent",
        keywords: `${part.name} ${part.display_name} ${part.role} ${ARABIC_ROLE_HINTS[part.name] ?? ""}`.toLowerCase(),
        providerSlug: part.provider_slug || "freellmapi",
      };
    }),
    ...roles
      .filter((r) => !seen.has(r.name))
      .map((role) => ({
        handle: `@${role.name}`,
        label: role.display_name,
        hint: role.preferred_tier || "agent",
        keywords: `${role.name} ${role.display_name} ${ARABIC_ROLE_HINTS[role.name] ?? ""}`.toLowerCase(),
        providerSlug: "freellmapi",
      })),
    {
      handle: "@all",
      label: "All Team",
      hint: "Broadcast to everyone",
      keywords: "all team everyone الكل الفريق",
      providerSlug: "freellmapi",
    },
  ];

  const mentionCandidates = mentionBase.filter((item) => {
    if (mentionQuery === null) return false;
    const q = mentionQuery.toLowerCase();
    return !q || item.keywords.includes(q) || item.handle.toLowerCase().includes(q);
  });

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
      }, 20);
    }
  }, [prefill]);

  const updateMentionFromCursor = (text: string, cursorPos: number | null) => {
    const pos = cursorPos ?? text.length;
    const before = text.slice(0, pos);
    const match = before.match(/(?:^|\s)@([\w\u0600-\u06FF_-]*)$/);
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
    const replaced = before.replace(/@([\w\u0600-\u06FF_-]*)$/, `${handle} `);
    setValue(`${replaced}${after}`);
    setMentionQuery(null);
    if (el) {
      window.setTimeout(() => {
        el.focus();
        el.setSelectionRange(replaced.length, replaced.length);
      }, 10);
    }
  };

  const submit = () => {
    const trimmed = value.trim();
    if (!trimmed || busy) return;
    setValue("");
    setMentionQuery(null);
    onSend(trimmed);
  };

  return (
    <form
      className="meet-chat-composer"
      data-testid="boardroom-chat-form"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="composer-input-wrap">
        <AnimatePresence>
          {mentionCandidates.length > 0 && (
            <motion.div
              className="mention-pop glass-strong"
              data-testid="mention-popover"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 4 }}
              transition={{ duration: 0.14 }}
              role="listbox"
              aria-label="Mention an AI employee"
            >
              {mentionCandidates.map((item, idx) => (
                <button
                  key={item.handle}
                  type="button"
                  role="option"
                  aria-selected={idx === mentionIndex}
                  className={`mention-row ${idx === mentionIndex ? "active" : ""}`}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    insertMention(item.handle);
                  }}
                >
                  <span className="mention-logo-wrap">
                    <BrandLogo kind="provider" slug={item.providerSlug} size={14} name={item.hint} />
                  </span>
                  <span className="mention-handle mono">{item.handle}</span>
                  <span className="mention-label">{item.label}</span>
                </button>
              ))}
            </motion.div>
          )}
        </AnimatePresence>

        <textarea
          ref={textareaRef}
          className="meet-chat-input"
          data-testid="boardroom-chat-input"
          dir="auto"
          rows={1}
          value={value}
          placeholder="Message or @mention (@cto, @qa)…"
          aria-label="In-meeting chat message"
          onChange={(e) => {
            const next = e.target.value;
            setValue(next);
            updateMentionFromCursor(next, e.target.selectionStart);
          }}
          onKeyUp={(e) => {
            if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
              updateMentionFromCursor(value, e.currentTarget.selectionStart);
            }
          }}
          onKeyDown={(e) => {
            if (mentionCandidates.length > 0) {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setMentionIndex((i) => (i + 1) % mentionCandidates.length);
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setMentionIndex((i) => (i - 1 + mentionCandidates.length) % mentionCandidates.length);
                return;
              }
              if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
                e.preventDefault();
                insertMention(mentionCandidates[mentionIndex].handle);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                setMentionQuery(null);
                return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
        />
      </div>

      <div className="meet-chat-actions">
        <button
          type="button"
          className={`icon-btn meet-chat-mic ${recording ? "on" : ""}`}
          onClick={onToggleMic}
          title={recording ? "Stop voice input" : "Speak message"}
          aria-label={recording ? "Stop voice input" : "Speak message"}
        >
          {recording ? <MicOff size={14} strokeWidth={2} /> : <Mic size={14} strokeWidth={1.9} />}
        </button>
        <button
          type="submit"
          className="send-btn meet-chat-send"
          data-testid="boardroom-chat-send"
          disabled={busy || !value.trim()}
          aria-label="Send in-meeting message"
        >
          {busy ? <LoaderCircle size={14} className="spin" /> : <ArrowUp size={15} strokeWidth={2.2} />}
        </button>
      </div>
    </form>
  );
}
