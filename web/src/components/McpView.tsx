import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Plug, RefreshCw, ShieldCheck, Sparkles, Wrench } from "lucide-react";
import { getMcpInfo } from "../api";
import type { McpInfo } from "../types";

export function McpView() {
  const [info, setInfo] = useState<McpInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setInfo(await getMcpInfo());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const copy = async (key: string, value: string) => {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${value}`);
      setCopied(key);
      window.setTimeout(() => setCopied(null), 1600);
    } catch {
      setError("Clipboard is not available in this browser.");
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Integration surface</p>
          <h1>MCP Hub &amp; Skills</h1>
          <p className="muted small">Spec-compliant MCP JSON-RPC tools that any harness session can call, plus built-in ForgeCorp skills.</p>
        </div>
        <button type="button" className="btn ghost" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={14} strokeWidth={1.8} /> {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && <div className="glass panel-card form-error" role="alert">{error}</div>}

      <section className="glass panel-card mcp-hero">
        <div className="mcp-hero-head">
          <span className="approval-ico"><Plug size={17} strokeWidth={1.9} /></span>
          <div>
            <p className="eyebrow">Internal MCP server</p>
            <h2>{info?.server.name ?? "forgecorp-internal"} <span className="mono muted tiny">v{info?.server.version ?? "…"}</span></h2>
          </div>
          <span className={`meta-chip mono ${info?.auth_required ? "accent" : ""}`}>
            <ShieldCheck size={12} strokeWidth={1.9} /> {info?.auth_required ? "bearer token required" : "local open"}
          </span>
        </div>
        <div className="mcp-endpoints">
          {info &&
            Object.entries(info.endpoints).map(([key, value]) => (
              <button key={key} type="button" className="endpoint-chip" onClick={() => void copy(key, value)} title="Copy full URL">
                <span className="mono endpoint-key">{key}</span>
                <span className="mono endpoint-val">{value}</span>
                {copied === key ? <Check size={13} strokeWidth={2.2} /> : <Copy size={13} strokeWidth={1.8} />}
              </button>
            ))}
        </div>
        <p className="muted tiny">Protocol versions: {info?.protocol_versions.join(" · ") ?? "…"}</p>
      </section>

      <section>
        <div className="section-head">
          <h2><Wrench size={15} strokeWidth={1.9} /> MCP tools</h2>
          <span className="count-chip">{info?.tools.length ?? 0}</span>
        </div>
        <div className="tool-grid">
          {(info?.tools ?? []).map((tool) => (
            <article key={tool.name} className="glass panel-card tool-card">
              <div className="tool-card-head">
                <strong className="mono">{tool.name}</strong>
                <span className="led ok" aria-hidden="true" />
              </div>
              <p className="muted small">{tool.description}</p>
              <div className="field-chips">
                {tool.fields.map((field) => (
                  <span key={field} className="meta-chip mono">{field}</span>
                ))}
              </div>
            </article>
          ))}
        </div>
      </section>

      <section>
        <div className="section-head">
          <h2><Sparkles size={15} strokeWidth={1.9} /> Skills &amp; capabilities</h2>
          <span className="count-chip">{info?.skills.length ?? 0}</span>
        </div>
        <div className="skill-grid">
          {(info?.skills ?? []).map((skill) => (
            <article key={skill.name} className="glass panel-card skill-card">
              <div className="tool-card-head">
                <strong>{skill.name}</strong>
                <span className="meta-chip mono">{skill.kind}</span>
              </div>
              <p className="muted small">{skill.detail}</p>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
