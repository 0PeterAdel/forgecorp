import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronDown, Cpu, Search, Sparkles } from "lucide-react";
import type { Channel, ModelsResponse } from "../types";
import { channelLabel } from "../lib/format";

interface Props {
  models: ModelsResponse | null;
  selected: Channel | null;
  onSelect: (channel: Channel) => void;
}

const HARNESS_ORDER = ["opencode", "codex", "agy", "claude", "pi"];

export function ModelSelector({ models, selected, onSelect }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [harness, setHarness] = useState<string>("all");
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 40);
    return () => {
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
      window.clearTimeout(timer);
    };
  }, [open]);

  const channels = models?.channels ?? [];
  const installed = useMemo(() => {
    const map: Record<string, boolean> = {};
    (models?.harnesses ?? []).forEach((item) => { map[item.name] = item.installed; });
    return map;
  }, [models]);

  const harnessTabs = useMemo(() => {
    const present = new Set(channels.map((item) => item.harness));
    const ordered = HARNESS_ORDER.filter((name) => present.has(name) || installed[name] !== undefined);
    present.forEach((name) => { if (!ordered.includes(name)) ordered.push(name); });
    return ["all", ...ordered];
  }, [channels, installed]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return channels.filter((item) => {
      if (harness !== "all" && item.harness !== harness) return false;
      if (!needle) return true;
      return `${item.label} ${item.model} ${item.harness} ${item.provider}`.toLowerCase().includes(needle);
    });
  }, [channels, harness, query]);

  const visible = filtered.slice(0, 90);
  const label = selected ? `${selected.harness} · ${channelLabel(selected.model)}` : "Select model";
  const liveCount = models?.models_count ?? 0;
  const sourceLabel = models?.source === "freellmapi" ? `${liveCount} live FreeLLMAPI models` : "Configured ladder models";

  return (
    <div className="model-select" ref={wrapRef}>
      <button
        type="button"
        className={`composer-pill model-pill ${open ? "open" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <Sparkles size={14} strokeWidth={1.9} />
        <span className="pill-text">{label}</span>
        <ChevronDown size={13} strokeWidth={2} className={`chev ${open ? "flip" : ""}`} />
      </button>
      <AnimatePresence>
        {open && (
          <motion.div
            className="popover model-pop"
            role="dialog"
            aria-label="Model and harness selector"
            initial={{ opacity: 0, scale: 0.97, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.98, y: 4, transition: { duration: 0.12 } }}
            transition={{ type: "spring", stiffness: 460, damping: 34 }}
          >
            <div className="pop-head">
              <div>
                <p className="eyebrow">Model &amp; harness</p>
                <strong>{sourceLabel}</strong>
              </div>
              <span className={`led ${models?.source === "freellmapi" ? "ok" : "warn"}`} aria-hidden="true" />
            </div>
            <div className="search-box">
              <Search size={14} strokeWidth={1.8} />
              <input
                ref={inputRef}
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search models…"
                aria-label="Search models"
              />
            </div>
            <div className="harness-tabs" role="tablist" aria-label="Filter by harness">
              {harnessTabs.map((name) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={harness === name}
                  className={`mini-chip ${harness === name ? "active" : ""}`}
                  onClick={() => setHarness(name)}
                >
                  {name === "all" ? "All" : name}
                  {name !== "all" && installed[name] !== undefined && (
                    <span className={`led tiny-led ${installed[name] ? "ok" : ""}`} aria-hidden="true" />
                  )}
                </button>
              ))}
            </div>
            <div className="model-list" role="listbox" aria-label="Available channels">
              {visible.length === 0 && (
                <p className="empty-note">No model matches “{query}”. {models?.source !== "freellmapi" ? "Add FREELLMAPI_API_KEY to .env for the live catalog." : ""}</p>
              )}
              {visible.map((channel) => {
                const active = selected?.model === channel.model && selected?.harness === channel.harness;
                return (
                  <button
                    key={`${channel.harness}:${channel.model}`}
                    type="button"
                    role="option"
                    aria-selected={active}
                    className={`model-row ${active ? "active" : ""}`}
                    onClick={() => { onSelect(channel); setOpen(false); }}
                  >
                    <span className="model-ico"><Cpu size={14} strokeWidth={1.8} /></span>
                    <span className="model-meta">
                      <span className="model-name">{channel.label}</span>
                      <span className="model-sub">{channel.harness} · {channel.provider}{channel.live ? " · live" : ""}</span>
                    </span>
                    {active && <Check size={15} strokeWidth={2.2} />}
                  </button>
                );
              })}
              {filtered.length > visible.length && (
                <p className="empty-note">Showing {visible.length} of {filtered.length}. Refine the search to see more.</p>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
