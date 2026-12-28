import { useState } from "react";
import { Check, Copy } from "lucide-react";

export type NoticeTone = "ok" | "warn" | "bad" | "info";

export interface Notice {
  tone: NoticeTone;
  text: string;
}

export function monogram(name: string): string {
  const words = name.trim().split(/[\s()/.-]+/).filter(Boolean);
  if (words.length === 0) return "OR";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

export function statusLed(status: string): "ok" | "warn" | "bad" | "" {
  if (status === "healthy" || status === "ok") return "ok";
  if (status === "cooling" || status === "rate_limited" || status === "untested") return "warn";
  if (status === "error") return "bad";
  return "";
}

export function statusLabel(status: string): string {
  switch (status) {
    case "healthy":
      return "healthy";
    case "cooling":
      return "cooling";
    case "error":
      return "error";
    case "disabled":
      return "disabled";
    case "untested":
      return "untested";
    case "unconfigured":
      return "not configured";
    default:
      return status || "untested";
  }
}

export function statusClass(status: string): "ok" | "warn" | "bad" | "" {
  if (status === "healthy") return "ok";
  if (status === "cooling" || status === "untested") return "warn";
  if (status === "error") return "bad";
  return "";
}

export function cooldownLabel(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  if (seconds >= 3600) return `cooldown ${Math.ceil(seconds / 3600)}h`;
  if (seconds >= 60) return `cooldown ${Math.ceil(seconds / 60)}m`;
  return `cooldown ${Math.ceil(seconds)}s`;
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "never";
  const ms = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "just now";
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall back below */
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "true");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export function CopyButton({
  text,
  label = "Copy",
  className = "",
  disabled = false,
  onCopied,
}: {
  text: string;
  label?: string;
  className?: string;
  disabled?: boolean;
  onCopied?: (ok: boolean) => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={`icon-btn copy-btn ${className}`}
      aria-label={`Copy ${label}`}
      data-tip={copied ? "Copied" : "Copy"}
      disabled={disabled || !text}
      onClick={async (event) => {
        event.stopPropagation();
        const ok = await copyText(text);
        setCopied(ok);
        onCopied?.(ok);
        window.setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <Check size={13} strokeWidth={2.2} /> : <Copy size={13} strokeWidth={1.9} />}
    </button>
  );
}

export function CodeBlock({
  text,
  label,
  compact = false,
  className = "",
}: {
  text: string;
  label: string;
  compact?: boolean;
  className?: string;
}) {
  return (
    <div className={`prov-code-box ${compact ? "compact" : ""} ${className}`}>
      <div className="prov-code-head">
        <span className="eyebrow">{label}</span>
        <CopyButton text={text} label={label} />
      </div>
      <pre className="prov-code mono" aria-label={`${label} snippet`}>{text}</pre>
    </div>
  );
}

export function FlashNotice({
  notice,
  onClose,
}: {
  notice: Notice | null;
  onClose?: () => void;
}) {
  if (!notice) return null;
  return (
    <div className={`glass-strong int-notice ${notice.tone} prov-notice`} role="status">
      <span>{notice.text}</span>
      {onClose && (
        <button type="button" className="icon-btn prov-notice-close" aria-label="Dismiss notice" onClick={onClose}>
          ×
        </button>
      )}
    </div>
  );
}
