import { AnimatePresence, motion } from "framer-motion";
import { ChevronDown, ChevronRight, CircleAlert, Cpu, FileText, Sparkles } from "lucide-react";
import { useState } from "react";
import type { ThreadMessage } from "../types";
import { channelLabel, directionFor, roleBadge, roleInitials } from "../lib/format";
import { useSettings } from "../lib/settings";
import { ApprovalCard } from "./ApprovalCard";

interface Props {
  messages: ThreadMessage[];
  onApprove: (cardId: string) => Promise<void>;
  onReject: (cardId: string) => Promise<void>;
  highlightDecisions?: boolean;
}

const DECISION_PATTERN = /\b(decision|decided|approved|agreed|go\/no-go|ship it|resolved|final verdict)\b/i;

function MessageRow({
  message,
  onApprove,
  onReject,
  highlightDecisions = false,
}: {
  message: ThreadMessage;
  onApprove: (cardId: string) => Promise<void>;
  onReject: (cardId: string) => Promise<void>;
  highlightDecisions?: boolean;
}) {
  const { ui } = useSettings();
  const [openLog, setOpenLog] = useState(false);
  const dir = directionFor(message.text, ui.dir);
  const events = message.events ?? [];

  if (message.card) {
    return (
      <div className="msg-row system">
        <ApprovalCard card={message.card} onApprove={onApprove} onReject={onReject} />
      </div>
    );
  }
  if (message.role === "system") {
    return (
      <div className="msg-row system">
        <p className="system-note">{message.text}</p>
      </div>
    );
  }
  const human = message.role === "human";
  const persona = message.persona ?? (human ? "human" : "cto");
  const isDecision = highlightDecisions && !human && !message.pending && DECISION_PATTERN.test(message.text);

  return (
    <motion.div
      className={`msg-row ${human ? "human" : "assistant"}`}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
    >
      {!human && <div className="msg-avatar" aria-hidden="true">{roleInitials(persona)}</div>}
      <div className={`msg ${human ? "human" : "assistant"} ${isDecision ? "decision" : ""}`}>
        <div className="msg-head">
          <span className="msg-speaker">{human ? "You" : roleBadge(persona)}</span>
          <span className="msg-time">{message.ts}</span>
          {isDecision && <span className="msg-tag decision"><Sparkles size={10} strokeWidth={1.9} /> Decision</span>}
          {!human && message.source === "fallback" && <span className="msg-tag warn">fallback</span>}
          {!human && message.model && (
            <span className="msg-tag mono"><Cpu size={10} strokeWidth={1.8} /> {channelLabel(message.model)}</span>
          )}
          {!human && typeof message.latency_ms === "number" && message.latency_ms > 0 && (
            <span className="msg-tag mono">{(message.latency_ms / 1000).toFixed(1)}s</span>
          )}
        </div>
        <div className="msg-text" dir={dir} lang={directionFor(message.text, ui.dir) === "rtl" ? "ar" : "en"}>
          {message.text}
        </div>
        {message.attachment && (
          <span className="msg-attach"><FileText size={11} strokeWidth={1.8} /> {message.attachment}</span>
        )}
        {message.error && !human && (
          <p className="msg-note"><CircleAlert size={12} strokeWidth={1.9} /> {message.error}</p>
        )}
        {!human && events.length > 0 && (
          <div className="msg-log">
            <button type="button" className="log-toggle" onClick={() => setOpenLog((value) => !value)} aria-expanded={openLog}>
              {openLog ? <ChevronDown size={12} strokeWidth={2} /> : <ChevronRight size={12} strokeWidth={2} />}
              Live tool log · {events.length}
            </button>
            <AnimatePresence initial={false}>
              {openLog && (
                <motion.pre
                  className="tool-log"
                  dir="ltr"
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: "auto" }}
                  exit={{ opacity: 0, height: 0 }}
                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                >
                  {events.join("\n")}
                </motion.pre>
              )}
            </AnimatePresence>
          </div>
        )}
        {message.pending && (
          <div className="thinking" aria-label="ForgeCorp is working">
            <span /><span /><span />
          </div>
        )}
      </div>
    </motion.div>
  );
}

export function Conversation({ messages, onApprove, onReject, highlightDecisions = false }: Props) {
  return (
    <div className="conversation" aria-live="polite">
      <div className="conversation-inner">
        {messages.map((message) => (
          <MessageRow
            key={message.id}
            message={message}
            onApprove={onApprove}
            onReject={onReject}
            highlightDecisions={highlightDecisions}
          />
        ))}
      </div>
    </div>
  );
}
