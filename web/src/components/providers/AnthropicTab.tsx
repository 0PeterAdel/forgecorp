import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { Eye, EyeOff, MessagesSquare, Save, Sparkles } from "lucide-react";
import { patchAnthropicConfig } from "../../api";
import type { UnifiedKeyInfo } from "../../types";
import { GlassSelect } from "../GlassSelect";
import { CodeBlock, FlashNotice, type Notice } from "./shared";

const ALIAS_ROWS = [
  { key: "claude-opus", label: "Claude Opus", hint: "claude-opus-* requests" },
  { key: "claude-sonnet", label: "Claude Sonnet", hint: "claude-sonnet-* requests" },
  { key: "claude-haiku", label: "Claude Haiku", hint: "claude-haiku-* requests" },
];

export function AnthropicTab({
  info,
  revealedKey,
  onRevealKey,
  onHideKey,
  models,
  onUpdatedInfo,
  flash,
}: {
  info: UnifiedKeyInfo | null;
  revealedKey: string | null;
  onRevealKey: () => Promise<string>;
  onHideKey: () => void;
  models: string[];
  onUpdatedInfo: (info: UnifiedKeyInfo) => void;
  flash: (tone: Notice["tone"], text: string) => void;
}) {
  const [aliases, setAliases] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState<Notice | null>(null);

  useEffect(() => {
    setAliases(info?.anthropic_aliases ?? {});
  }, [info]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const displayKey = revealedKey ?? info?.masked ?? "orx_••••";
  const anthropicUrl = info?.anthropic_base_url ?? `${info?.base_url ?? ""}/anthropic`;

  const aliasOptions = useMemo(() => {
    const known = new Set(models);
    for (const value of Object.values(aliases)) {
      if (value) known.add(value);
    }
    return [
      { value: "", label: "Direct / provider default", hint: "Use a direct BYOK Anthropic key or default routing" },
      ...Array.from(known).map((modelId) => ({
        value: modelId,
        label: modelId,
        hint: "Route Claude alias to this ORX model",
      })),
    ];
  }, [models, aliases]);

  async function handleAliasChange(aliasKey: string, target: string) {
    const nextAliases = { ...aliases, [aliasKey]: target };
    setAliases(nextAliases);
    setBusy((prev) => ({ ...prev, [aliasKey]: true }));
    try {
      const updated = await patchAnthropicConfig({ aliases: nextAliases });
      onUpdatedInfo(updated);
      const label = ALIAS_ROWS.find((row) => row.key === aliasKey)?.label ?? aliasKey;
      const text = target ? `${label} → ${target}` : `${label} reset to direct routing.`;
      setNotice({ tone: "ok", text });
      flash("ok", text);
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, [aliasKey]: false }));
    }
  }

  async function handleShowToggle() {
    if (revealedKey) {
      onHideKey();
      return;
    }
    setBusy((prev) => ({ ...prev, reveal: true }));
    try {
      await onRevealKey();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, reveal: false }));
    }
  }

  const setupSnippet = [
    `export ANTHROPIC_BASE_URL=${anthropicUrl}`,
    `export ANTHROPIC_API_KEY=${displayKey}`,
    "claude",
  ].join("\n");

  const envSnippet = [
    `ANTHROPIC_BASE_URL=${anthropicUrl}`,
    `ANTHROPIC_API_KEY=${displayKey}`,
  ].join("\n");

  return (
    <motion.section
      key="anthropic-tab"
      role="tabpanel"
      aria-label="Anthropic"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel anthropic-panel"
    >
      <FlashNotice notice={notice} onClose={() => setNotice(null)} />

      <div className="glass panel-card anthropic-card">
        <div className="prov-section-head">
          <div>
            <h2><MessagesSquare size={15} strokeWidth={1.9} /> Anthropic Messages bridge</h2>
            <p className="prov-section-sub">Claude Code and Anthropic SDK clients can use any ORX provider through /v1/messages</p>
          </div>
          <span className="meta-chip ok"><Sparkles size={11} strokeWidth={1.9} /> /anthropic/v1/messages</span>
        </div>

        <div className="anthropic-env-row">
          <div className="unified-endpoint">
            <span className="eyebrow">ANTHROPIC_BASE_URL</span>
            <code className="mono anthropic-base-url">{anthropicUrl}</code>
          </div>
          <div className="unified-endpoint anthropic-key-field">
            <span className="eyebrow">ANTHROPIC_API_KEY</span>
            <div className="anthropic-key-display">
              <code className="mono">{displayKey}</code>
              <button
                type="button"
                className="btn sm ghost anthropic-show-btn"
                aria-pressed={Boolean(revealedKey)}
                onClick={() => void handleShowToggle()}
                disabled={Boolean(busy.reveal)}
              >
                {revealedKey ? <EyeOff size={13} strokeWidth={1.9} /> : <Eye size={13} strokeWidth={1.9} />}
                {revealedKey ? "Hide" : "Show"}
              </button>
            </div>
          </div>
        </div>

        <div className="anthropic-alias-section">
          <div className="section-head tight">
            <h2><Save size={14} strokeWidth={1.9} /> Model alias mapper</h2>
            <span className="muted tiny">Map Claude model names to any active ORX model or a direct BYOK Anthropic key</span>
          </div>
          <div className="anthropic-alias-grid">
            {ALIAS_ROWS.map((row) => (
              <div key={row.key} className="anthropic-alias-row" data-alias={row.key}>
                <div className="anthropic-alias-copy">
                  <strong>{row.label}</strong>
                  <span className="muted tiny mono">{row.hint}</span>
                </div>
                <GlassSelect
                  value={aliases[row.key] ?? ""}
                  onChange={(value) => void handleAliasChange(row.key, value)}
                  options={aliasOptions}
                  ariaLabel={`${row.label} alias target`}
                  minWidth={240}
                  disabled={Boolean(busy[row.key])}
                />
              </div>
            ))}
          </div>
        </div>

        <div className="anthropic-snippets">
          <CodeBlock text={setupSnippet} label="Claude Code setup" />
          <CodeBlock text={envSnippet} label="Environment variables" />
        </div>
      </div>
    </motion.section>
  );
}
