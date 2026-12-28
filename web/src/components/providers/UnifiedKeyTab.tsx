import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Eye, EyeOff, KeyRound, RefreshCw, ShieldCheck, Terminal, Copy, Check } from "lucide-react";
import { patchUnifiedKey } from "../../api";
import type { UnifiedKeyInfo } from "../../types";
import { CodeBlock, FlashNotice, copyText, type Notice } from "./shared";

export function UnifiedKeyTab({
  info,
  revealedKey,
  onRevealKey,
  onHideKey,
  onRotateKey,
  onUpdatedInfo,
  flash,
}: {
  info: UnifiedKeyInfo | null;
  revealedKey: string | null;
  onRevealKey: () => Promise<string>;
  onHideKey: () => void;
  onRotateKey: () => Promise<string>;
  onUpdatedInfo: (info: UnifiedKeyInfo) => void;
  flash: (tone: Notice["tone"], text: string) => void;
}) {
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState(false);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const displayKey = revealedKey ?? info?.masked ?? "orx_••••";
  const baseUrl = info?.base_url ?? "";
  const openaiUrl = info?.openai_base_url ?? `${baseUrl}/v1`;
  const anthropicUrl = info?.anthropic_base_url ?? `${baseUrl}/anthropic`;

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

  async function handleCopyKey() {
    setBusy((prev) => ({ ...prev, copy: true }));
    try {
      const key = revealedKey ?? (await onRevealKey());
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
      const text = "Unified API key regenerated. Update your agent configs.";
      setNotice({ tone: "ok", text });
      flash("ok", text);
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, regenerate: false }));
    }
  }

  async function handleLocalhostToggle() {
    if (!info) return;
    setBusy((prev) => ({ ...prev, localhost: true }));
    try {
      const next = await patchUnifiedKey({ require_auth_localhost: !info.require_auth_localhost });
      onUpdatedInfo(next);
      const text = next.require_auth_localhost
        ? "Localhost requests must now send the ORX Unified API key."
        : "Localhost requests may connect without a key.";
      setNotice({ tone: "ok", text });
      flash("ok", text);
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setNotice({ tone: "bad", text });
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, localhost: false }));
    }
  }

  const curlSnippet = [
    `curl ${openaiUrl}/chat/completions \\`,
    `  -H "Authorization: Bearer ${displayKey}" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '{"model":"auto","messages":[{"role":"user","content":"Hello from ORX"}]}'`,
  ].join("\n");

  const pythonSnippet = [
    "from openai import OpenAI",
    "",
    `client = OpenAI(base_url="${openaiUrl}", api_key="${displayKey}")`,
    'resp = client.chat.completions.create(',
    '    model="auto",',
    '    messages=[{"role": "user", "content": "Hello from ORX"}],',
    ")",
    "print(resp.choices[0].message.content)",
  ].join("\n");

  const tsSnippet = [
    'import OpenAI from "openai";',
    "",
    `const client = new OpenAI({ baseURL: "${openaiUrl}", apiKey: "${displayKey}" });`,
    "const res = await client.chat.completions.create({",
    '  model: "auto",',
    '  messages: [{ role: "user", content: "Hello from ORX" }],',
    "});",
    "console.log(res.choices[0]?.message?.content);",
  ].join("\n");

  return (
    <motion.section
      key="unified-tab"
      role="tabpanel"
      aria-label="Unified API key"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel unified-panel"
    >
      <FlashNotice notice={notice} onClose={() => setNotice(null)} />

      <div className="glass panel-card unified-card">
        <div className="prov-section-head">
          <div>
            <h2><KeyRound size={15} strokeWidth={1.9} /> ORX Unified API key</h2>
            <p className="prov-section-sub">One OpenAI and Anthropic compatible endpoint for every provider and account in ORX</p>
          </div>
          <span className="meta-chip mono"><ShieldCheck size={11} strokeWidth={1.9} /> {info?.base_url ?? "loading"}</span>
        </div>

        <div className="unified-key-row">
          <div className="unified-key-display">
            <span className="eyebrow">API key</span>
            <code className="mono unified-key-value" aria-label="ORX Unified API key">{displayKey}</code>
          </div>
          <div className="unified-key-actions">
            <button
              type="button"
              className="btn sm unified-show-btn"
              aria-pressed={Boolean(revealedKey)}
              onClick={() => void handleShowToggle()}
              disabled={Boolean(busy.reveal)}
            >
              {revealedKey ? <EyeOff size={13} strokeWidth={1.9} /> : <Eye size={13} strokeWidth={1.9} />}
              {revealedKey ? "Hide" : "Show"}
            </button>
            <button type="button" className="btn sm unified-copy-btn" onClick={() => void handleCopyKey()} disabled={Boolean(busy.copy)}>
              {copiedKey ? <Check size={13} strokeWidth={2.1} /> : <Copy size={13} strokeWidth={1.9} />}
              {copiedKey ? "Copied" : "Copy"}
            </button>
            <button
              type="button"
              className="btn sm ghost unified-regenerate-btn"
              onClick={() => void handleRegenerate()}
              disabled={Boolean(busy.regenerate)}
            >
              <RefreshCw size={13} strokeWidth={1.9} className={busy.regenerate ? "spin" : ""} />
              {busy.regenerate ? "Regenerating…" : "Regenerate"}
            </button>
          </div>
        </div>

        <div className="unified-endpoint-grid">
          <div className="unified-endpoint">
            <span className="eyebrow">OpenAI base URL</span>
            <code className="mono">{openaiUrl}</code>
          </div>
          <div className="unified-endpoint">
            <span className="eyebrow">Models</span>
            <code className="mono">{info?.models_url ?? `${baseUrl}/v1/models`}</code>
          </div>
          <div className="unified-endpoint">
            <span className="eyebrow">Anthropic base URL</span>
            <code className="mono">{anthropicUrl}</code>
          </div>
        </div>

        <div className="unified-localhost-row">
          <div className="prov-quota-control-copy">
            <strong>Require key on localhost</strong>
            <p className="muted tiny">When off, local tools on 127.0.0.1 can call /v1 without a key. Remote hosts always require the key.</p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={Boolean(info?.require_auth_localhost)}
            aria-label="Require key on localhost"
            className={`switch ${info?.require_auth_localhost ? "on" : ""}`}
            disabled={Boolean(busy.localhost) || !info}
            onClick={() => void handleLocalhostToggle()}
          >
            <span className="switch-knob" />
          </button>
        </div>
      </div>

      <div className="unified-snippets">
        <CodeBlock text={curlSnippet} label="curl" />
        <CodeBlock text={pythonSnippet} label="Python" />
        <CodeBlock text={tsSnippet} label="TypeScript" />
      </div>

      <div className="glass-soft panel-card unified-hint">
        <Terminal size={14} strokeWidth={1.9} />
        <span className="muted tiny">
          OpenAI clients use <span className="mono">Authorization: Bearer &lt;key&gt;</span> on <span className="mono">{openaiUrl}</span>.
          Anthropic clients use <span className="mono">x-api-key: &lt;key&gt;</span> on <span className="mono">{anthropicUrl}</span>.
        </span>
      </div>
    </motion.section>
  );
}
