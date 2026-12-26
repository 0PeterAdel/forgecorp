import type { ThreadMessage } from "../types";

export const ARABIC_RE = /[\u0600-\u06FF]/;

export function uid(prefix = "m"): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function nowStamp(): string {
  return new Date().toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function isArabic(text: string | undefined | null): boolean {
  return ARABIC_RE.test(String(text ?? ""));
}

export function directionFor(text: string | undefined | null, preference: "auto" | "ltr" | "rtl"): "rtl" | "ltr" {
  if (preference === "ltr") return "ltr";
  if (preference === "rtl") return "rtl";
  return isArabic(text) ? "rtl" : "ltr";
}

export function formatUptime(seconds: number | undefined | null): string {
  const total = Math.max(0, Math.floor(seconds ?? 0));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

export function formatMb(value: number | undefined | null): string {
  const mb = Number(value ?? 0);
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)} GB`;
  return `${mb.toFixed(mb >= 100 ? 0 : 1)} MB`;
}

export function titleFromText(text: string): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return "New thread";
  return clean.length > 34 ? `${clean.slice(0, 34)}…` : clean;
}

export function contextEstimate(messages: ThreadMessage[]): number {
  const chars = messages.reduce((sum, item) => sum + (item.text?.length ?? 0), 0);
  return Math.round(chars / 4);
}

export function channelLabel(model: string | undefined | null): string {
  if (!model) return "Select model";
  const parts = String(model).split("/");
  return parts[parts.length - 1] || model;
}

export function roleBadge(role: string): string {
  const map: Record<string, string> = {
    cto: "@CTO",
    backend: "@Backend",
    frontend: "@Frontend",
    analyst: "@Analyst",
    qa: "@QA",
  };
  return map[role] ?? `@${role.replace(/^@/, "")}`;
}

export function roleInitials(role: string): string {
  const name = roleBadge(role).replace(/^@/, "");
  return name.slice(0, 2).toUpperCase();
}

export function taskStatusLabel(status: string): string {
  return status.replace(/_/g, " ").toUpperCase();
}
