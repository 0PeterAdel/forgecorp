import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import {
  Bot,
  Check,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  MessagesSquare,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { AgentsResponse, UnifiedKeyInfo } from "../../types";
import { GlassModal } from "../GlassModal";
import { AnthropicTab } from "./AnthropicTab";
import { BrandLogo } from "./BrandLogo";
import { CodeBlock, FlashNotice, CopyButton, copyText, type Notice } from "./shared";

export function AgentsTab({
  agents,
  loading,
  reveal,
  onToggleReveal,
  onReload,
  flash,
  unifiedKey,
  revealedKey,
  onRevealKey,
  onHideKey,
  onRotateKey,
  onUpdatedInfo,
  anthropicModels,
}: {
  agents: AgentsResponse | null;
  loading: boolean;
  reveal: boolean;
  onToggleReveal: (next: boolean) => Promise<void>;
  onReload: (revealKey?: boolean) => Promise<void>;
  flash: (tone: Notice["tone"], text: string) => void;
  unifiedKey: UnifiedKeyInfo | null;
  revealedKey: string | null;
  onRevealKey: () => Promise<string>;
  onHideKey: () => void;
  onRotateKey: () => Promise<string>;
  onUpdatedInfo: (info: UnifiedKeyInfo) => void;
  anthropicModels: string[];
}) {
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState(false);
  const [mappingOpen, setMappingOpen] = useState(false);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const list = agents?.agents ?? [];
  const seenCount = list.filter((agent) => agent.seen_recently).length;
  const rawAgentKey = agents?.agents[0]?.api_key ?? "";
  const baseUrl = unifiedKey?.base_url ?? agents?.base_url ?? "";
  const openaiUrl = unifiedKey?.openai_base_url ?? agents?.openai_base_url ?? `${baseUrl}/v1`;
  const anthropicUrl = unifiedKey?.anthropic_base_url ?? agents?.anthropic_base_url ?? `${baseUrl}/anthropic`;
  const maskedKey = unifiedKey?.masked ?? (rawAgentKey && rawAgentKey.includes("...") ? rawAgentKey : "orx_••••");
  const showRaw = reveal || Boolean(revealedKey);
  const displayKey = revealedKey ?? (showRaw && rawAgentKey && !rawAgentKey.includes("...") ? rawAgentKey : maskedKey);
  const quickStart = baseUrl
    ? `export OPENAI_BASE_URL=${openaiUrl} ANTHROPIC_BASE_URL=${anthropicUrl} OPENAI_API_KEY=${displayKey} ANTHROPIC_API_KEY=${displayKey}`
    : "";

  async function handleShowToggle() {
    if (busy.reveal) return;
    setBusy((prev) => ({ ...prev, reveal: true }));
    try {
      const next = !showRaw;
      if (next) {
        if (revealedKey) onHideKey();
        await onToggleReveal(true);
        setNotice({ tone: "ok", text: "ORX Unified API key revealed on agent cards." });
      } else {
        onHideKey();
        await onToggleReveal(false);
        setNotice({ tone: "ok", text: "ORX Unified API key hidden." });
      }
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, reveal: false }));
    }
  }

  async function handleCopyKey() {
    if (busy.copy) return;
    setBusy((prev) => ({ ...prev, copy: true }));
    try {
      let key = revealedKey ?? (showRaw && rawAgentKey && !rawAgentKey.includes("...") ? rawAgentKey : "");
      if (!key) key = await onRevealKey();
      const ok = await copyText(key);
      setCopiedKey(ok);
      window.setTimeout(() => setCopiedKey(false), 1500);
      const text = ok ? "ORX Unified API key copied." : "Could not copy the key. Select it manually.";
      setNotice({ tone: ok ? "ok" : "warn", text });
      flash(ok ? "ok" : "warn", text);
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, copy: false }));
    }
  }

  async function handleRegenerate() {
    const confirmed = window.confirm("Regenerate the ORX Unified API key? Existing agent configs must be updated with the new key.");
    if (!confirmed) return;
    setBusy((prev) => ({ ...prev, regenerate: true }));
    try {
      await onRotateKey();
      setNotice({ tone: "ok", text: "Unified API key regenerated. Update your agent configs." });
      flash("ok", "Unified API key regenerated. Update your agent configs.");
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, regenerate: false }));
    }
  }

  return (
    <motion.section
      key="agents-tab"
      role="tabpanel"
      aria-label="Coding agents"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel agents-panel"
    >
      <FlashNotice notice={notice} onClose={() => setNotice(null)} />

      <div className="glass panel-card agent-unified-bar" data-agent-unified-bar>
        <div className="agent-unified-head">
          <div className="prov-section-head">
            <div>
              <h2><KeyRound size={15} strokeWidth={1.9} /> ORX Unified API key &amp; endpoint</h2>
              <p className="prov-section-sub">One OpenAI and Anthropic compatible endpoint for every provider, account, and coding agent.</p>
            </div>
          </div>
          <span className="meta-chip accent"><Sparkles size={11} strokeWidth={1.9} /> {seenCount} / {list.length || 23} seen recently</span>
        </div>

        <div className="agent-unified-grid">
          <div className="unified-endpoint agent-unified-endpoint">
            <span className="eyebrow"><ShieldCheck size={11} strokeWidth={1.9} /> BASE_URL</span>
            <code className="mono agent-base-url">{baseUrl || "loading…"}</code>
          </div>
          <div className="unified-endpoint agent-unified-key">
            <span className="eyebrow">API KEY</span>
            <div className="agent-key-display">
              <code className="mono agent-key-value" aria-label="ORX Unified API key">{displayKey}</code>
              <div className="agent-key-actions">
                <button
                  type="button"
                  className="btn sm agent-key-show-btn"
                  aria-pressed={showRaw}
                  onClick={() => void handleShowToggle()}
                  disabled={Boolean(busy.reveal)}
                >
                  {showRaw ? <EyeOff size={13} strokeWidth={1.9} /> : <Eye size={13} strokeWidth={1.9} />}
                  {showRaw ? "Hide" : "Show"}
                </button>
                <button
                  type="button"
                  className="btn sm agent-key-copy-btn"
                  onClick={() => void handleCopyKey()}
                  disabled={Boolean(busy.copy)}
                >
                  {copiedKey ? <Check size={13} strokeWidth={2.1} /> : <CopyButtonGlyph />}
                  {copiedKey ? "Copied" : "Copy"}
                </button>
                <button
                  type="button"
                  className="btn sm ghost agent-key-regenerate-btn"
                  onClick={() => void handleRegenerate()}
                  disabled={Boolean(busy.regenerate)}
                  title="Regenerate the ORX Unified API key"
                >
                  <RefreshCw size={13} strokeWidth={1.9} className={busy.regenerate ? "spin" : ""} />
                  {busy.regenerate ? "Regenerating…" : "Regenerate"}
                </button>
              </div>
            </div>
          </div>
        </div>

        {quickStart && (
          <div className="prov-code-box compact agent-quickstart-box">
            <div className="prov-code-head">
              <span className="eyebrow"><Sparkles size={11} strokeWidth={1.9} /> Quick start one-liner</span>
              <CopyButton text={quickStart} label="Quick start one-liner" />
            </div>
            <pre className="prov-code mono agent-quickstart-line" aria-label="Quick start one-liner">{quickStart}</pre>
          </div>
        )}

        <div className="prov-agents-toolbar">
          <div className="prov-agents-toolbar-copy">
            <p className="eyebrow"><Bot size={12} strokeWidth={1.9} /> Coding agents hub</p>
            <p className="muted tiny">Connect any agent to ORX with one base URL and the ORX Unified API key.</p>
          </div>
          <div className="prov-agents-toolbar-actions">
            <button type="button" className="btn sm ghost agent-refresh-btn" onClick={() => void onReload(showRaw)} disabled={loading}>
              <RefreshCw size={13} strokeWidth={1.9} className={loading ? "spin" : ""} /> Refresh
            </button>
          </div>
        </div>
      </div>

      {loading && !agents && <div className="glass panel-card empty-card">Loading coding agents…</div>}

      <div className="agent-grid" data-agent-count={list.length}>
        {list.map((agent) => (
          <article key={agent.slug} className="glass panel-card agent-card" data-agent-slug={agent.slug}>
            <header className="agent-head">
              <div className="agent-identity">
                <span className="agent-logo" aria-hidden="true">
                  <BrandLogo kind="agent" slug={agent.slug} name={agent.name} size={22} decorative />
                </span>
                <div className="agent-title">
                  <strong>{agent.name}</strong>
                  <div className="agent-badges">
                    {agent.seen_recently && (
                      <span className="meta-chip ok agent-seen">
                        <span className="led tiny-led ok" aria-hidden="true" /> Seen recently
                      </span>
                    )}
                    {agent.web_search_supported && (
                      <span className="meta-chip accent"><Search size={10} strokeWidth={1.9} /> Web search</span>
                    )}
                    {agent.request_count > 0 && (
                      <span className="meta-chip mono">{agent.request_count} req</span>
                    )}
                  </div>
                </div>
              </div>
              <a
                className="btn sm ghost agent-docs"
                href={agent.docs_url}
                target="_blank"
                rel="noreferrer noopener"
                aria-label={`${agent.name} documentation`}
              >
                Docs <ExternalLink size={11} strokeWidth={1.9} />
              </a>
            </header>
            {agent.slug === "claude-code" && (
              <div className="agent-card-actions">
                <button
                  type="button"
                  className="btn sm ghost claude-mapping-btn"
                  onClick={() => setMappingOpen(true)}
                >
                  <MessagesSquare size={13} strokeWidth={1.9} /> Model Mapping (Anthropic Bridge)
                </button>
              </div>
            )}
            {agent.last_model && (
              <p className="muted tiny mono agent-last-model">last model · {agent.last_model}</p>
            )}
            <CodeBlock text={agent.setup_command} label="Automatic setup" compact className="agent-setup-box" />
            <div className="prov-code-box compact agent-manual">
              <div className="prov-code-head">
                <span className="eyebrow">Manual connection</span>
                <CopyButton text={agent.manual_config} label={`${agent.name} manual config`} />
              </div>
              <div className="agent-manual-fields">
                <div className="agent-manual-row">
                  <span className="mono agent-manual-key">BASE_URL</span>
                  <span className="mono agent-manual-val" title={agent.manual_fields.BASE_URL}>{agent.manual_fields.BASE_URL}</span>
                </div>
                <div className="agent-manual-row">
                  <span className="mono agent-manual-key">API_KEY</span>
                  <span className="mono agent-manual-val" title={agent.manual_fields.API_KEY}>{agent.manual_fields.API_KEY}</span>
                </div>
              </div>
            </div>
          </article>
        ))}
      </div>

      <GlassModal
        open={mappingOpen}
        onClose={() => setMappingOpen(false)}
        eyebrow="Claude Code"
        title="Model Mapping (Anthropic Bridge)"
        wide
        dialogClass="anthropic-modal"
      >
        <AnthropicTab
          info={unifiedKey}
          revealedKey={revealedKey}
          onRevealKey={onRevealKey}
          onHideKey={onHideKey}
          models={anthropicModels}
          onUpdatedInfo={onUpdatedInfo}
          flash={flash}
        />
      </GlassModal>
    </motion.section>
  );
}

function CopyButtonGlyph() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V6a2 2 0 0 1 2-2h9" />
    </svg>
  );
}
