import { useState } from "react";
import { Check, Copy, ExternalLink, Eye, EyeOff, ShieldCheck, Sparkles } from "lucide-react";
import type { GatewayInfo } from "../../types";
import { GlassModal } from "../GlassModal";
import { BrandLogo } from "../providers/BrandLogo";
import { CodeBlock, copyText } from "../providers/shared";

export function ConnectAgentsModal({
  open,
  onClose,
  gateway,
  onToggleReveal,
  revealing,
  onFlash,
}: {
  open: boolean;
  onClose: () => void;
  gateway: GatewayInfo | null;
  onToggleReveal: (reveal: boolean) => Promise<void>;
  revealing: boolean;
  onFlash: (tone: "ok" | "warn" | "bad" | "info", text: string) => void;
}) {
  const [copiedUrl, setCopiedUrl] = useState(false);
  const revealed = Boolean(gateway?.key_revealed);
  const mcpUrl = gateway?.mcp_url || (typeof window !== "undefined" ? `${window.location.origin}/mcp` : "/mcp");
  const metaTools = gateway?.meta_tools ?? ["orx_search_tools", "orx_describe_tool", "orx_call_tool"];
  const snippets = gateway?.snippets ?? [];

  async function handleCopyUrl() {
    const ok = await copyText(mcpUrl);
    setCopiedUrl(ok);
    onFlash(ok ? "ok" : "warn", ok ? "Copied /mcp endpoint URL." : "Could not copy URL.");
    window.setTimeout(() => setCopiedUrl(false), 1500);
  }

  return (
    <GlassModal
      open={open}
      onClose={onClose}
      eyebrow="ORX Unified MCP Gateway"
      title="Connect Agents"
      wide
      dialogClass="connect-agents-modal"
      footer={
        <button type="button" className="btn ghost" onClick={onClose}>Close</button>
      }
    >
      <div className="mcp-connect-summary">
        <div className="mcp-connect-url-box">
          <span className="eyebrow">Streamable HTTP Endpoint</span>
          <div className="mcp-connect-url-row">
            <code className="mono">{mcpUrl}</code>
            <button
              type="button"
              className="btn sm ghost"
              onClick={() => void handleCopyUrl()}
              aria-label="Copy gateway URL"
            >
              {copiedUrl ? <Check size={12} strokeWidth={2.2} /> : <Copy size={12} strokeWidth={1.9} />}
              {copiedUrl ? "Copied" : "Copy"}
            </button>
          </div>
        </div>
        <div className="mcp-connect-key-box">
          <span className="eyebrow">Auth Key ({revealed ? "Revealed" : "Masked"})</span>
          <div className="mcp-connect-key-row">
            <code className="mono">{gateway?.masked_key || "orx_••••"}</code>
            <button
              type="button"
              className="btn sm ghost mcp-reveal-key-btn"
              aria-pressed={revealed}
              disabled={revealing}
              onClick={() => void onToggleReveal(!revealed)}
            >
              {revealed ? <EyeOff size={12} strokeWidth={1.9} /> : <Eye size={12} strokeWidth={1.9} />}
              {revealing ? "Loading…" : revealed ? "Hide key" : "Show key"}
            </button>
          </div>
        </div>
      </div>

      <div className="mcp-meta-banner">
        <div className="mcp-meta-banner-head">
          <Sparkles size={13} strokeWidth={1.9} />
          <strong>Progressive Tool Discovery</strong>
          <span className="muted tiny">keeps agent context tiny across 100+ connected apps</span>
        </div>
        <div className="mcp-meta-chips">
          {metaTools.map((tool) => (
            <span key={tool} className="meta-chip mono accent">{tool}</span>
          ))}
        </div>
        <p className="muted tiny">
          Need direct schemas for specific apps? Append <code className="mono">?mode=direct&amp;apps=github,linear</code> to the endpoint URL.
        </p>
      </div>

      <div className="connect-agents-grid" data-connect-agents-grid>
        {snippets.map((snippet) => (
          <article key={snippet.slug} className="connect-agent-card" data-connect-agent={snippet.slug}>
            <header className="connect-agent-head">
              <span className="agent-logo" aria-hidden="true">
                <BrandLogo kind="agent" slug={snippet.slug} name={snippet.name} size={20} decorative />
              </span>
              <div className="connect-agent-title">
                <strong>{snippet.name}</strong>
                <span className="meta-chip mono">{snippet.ui}</span>
              </div>
              {snippet.docs_url && (
                <a
                  className="btn sm ghost agent-docs"
                  href={snippet.docs_url}
                  target="_blank"
                  rel="noreferrer noopener"
                  aria-label={`${snippet.name} MCP docs`}
                >
                  Docs <ExternalLink size={11} strokeWidth={1.9} />
                </a>
              )}
            </header>
            <CodeBlock text={snippet.config} label={`${snippet.name} MCP config`} compact />
          </article>
        ))}
      </div>

      <p className="muted tiny modal-hint">
        <ShieldCheck size={12} strokeWidth={1.9} />
        Agents authenticate once with your ORX Unified API key and never see raw upstream app secrets.
      </p>
    </GlassModal>
  );
}
