import { useState } from "react";
import { Check, Copy, Link2, Plus, RefreshCw, ShieldCheck, Wrench } from "lucide-react";
import type { GatewayInfo } from "../../types";
import { copyText } from "../providers/shared";

const nf = new Intl.NumberFormat("en-US");

export function McpGateBar({
  gateway,
  catalogTotal,
  syncing,
  onConnectAgents,
  onSyncCatalog,
  onAddCustomMcp,
  onFlash,
}: {
  gateway: GatewayInfo | null;
  catalogTotal: number;
  syncing: boolean;
  onConnectAgents: () => void;
  onSyncCatalog: () => void;
  onAddCustomMcp: () => void;
  onFlash: (tone: "ok" | "warn" | "bad" | "info", text: string) => void;
}) {
  const [copiedUrl, setCopiedUrl] = useState(false);
  const mcpUrl = gateway?.mcp_url || (typeof window !== "undefined" ? `${window.location.origin}/mcp` : "/mcp");
  const maskedKey = gateway?.masked_key || "orx_••••";
  const connectedApps = gateway?.connected_apps ?? 0;
  const connectedTools = gateway?.connected_tools ?? 0;

  async function handleCopyUrl() {
    const ok = await copyText(mcpUrl);
    setCopiedUrl(ok);
    onFlash(ok ? "ok" : "warn", ok ? "Copied ORX MCP Gateway URL." : "Could not copy URL.");
    window.setTimeout(() => setCopiedUrl(false), 1600);
  }

  return (
    <section className="glass panel-card mcp-gate-bar" data-mcp-gate-bar aria-label="ORX Unified MCP Gate">
      <div className="mcp-gate-top">
        <div className="mcp-gate-title">
          <div className="mcp-gate-eyebrow-row">
            <span className="led ok" aria-hidden="true" />
            <span className="eyebrow">ORX Unified MCP Gate</span>
          </div>
          <div className="mcp-gate-chips">
            <span className="meta-chip ok tabular">
              <ShieldCheck size={11} strokeWidth={1.9} /> {nf.format(connectedApps)} connected
            </span>
            <span className="meta-chip mono tabular">
              <Wrench size={11} strokeWidth={1.9} /> {nf.format(connectedTools)} tools
            </span>
            <span className="meta-chip accent tabular">
              {nf.format(catalogTotal)} catalog apps
            </span>
          </div>
        </div>

        <div className="mcp-gate-actions">
          <button
            type="button"
            className="btn sm primary connect-agents-btn"
            onClick={onConnectAgents}
          >
            <Link2 size={13} strokeWidth={2} /> Connect Agents
          </button>
          <button
            type="button"
            className="btn sm ghost sync-catalog-btn"
            onClick={onSyncCatalog}
            disabled={syncing}
            title="Refresh and deduplicate catalog from open-source registries"
          >
            <RefreshCw size={13} strokeWidth={1.9} className={syncing ? "spin" : ""} />
            {syncing ? "Syncing…" : "Sync Catalog"}
            {catalogTotal > 0 && <span className="gate-btn-badge tabular">{nf.format(catalogTotal)}</span>}
          </button>
          <button
            type="button"
            className="btn sm ghost add-mcp-btn"
            onClick={onAddCustomMcp}
          >
            <Plus size={14} strokeWidth={2.2} /> Custom MCP
          </button>
        </div>
      </div>

      <div className="mcp-gate-endpoint-row">
        <div className="mcp-gate-endpoint">
          <span className="eyebrow">MCP Endpoint</span>
          <code className="mono mcp-gate-url" title={mcpUrl}>{mcpUrl}</code>
          <button
            type="button"
            className="btn sm ghost mcp-copy-url-btn"
            onClick={() => void handleCopyUrl()}
            aria-label="Copy MCP endpoint URL"
          >
            {copiedUrl ? <Check size={12} strokeWidth={2.2} /> : <Copy size={12} strokeWidth={1.9} />}
            {copiedUrl ? "Copied" : "Copy URL"}
          </button>
        </div>
        <div className="mcp-gate-key">
          <span className="eyebrow">Unified Key</span>
          <code className="mono mcp-gate-key-val" aria-label="Masked ORX Unified API key">{maskedKey}</code>
        </div>
      </div>
    </section>
  );
}
