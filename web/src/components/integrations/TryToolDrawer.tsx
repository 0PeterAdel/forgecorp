import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { Play, X } from "lucide-react";
import { callCatalogConnectionTool } from "../../api";
import type { McpToolInfo } from "../../types";
import { GlassSelect } from "../GlassSelect";

export interface ToolDrawerState {
  title: string;
  subtitle: string;
  tools: McpToolInfo[];
  appSlug?: string;
}

function schemaFields(schema: Record<string, unknown> | undefined): string[] {
  if (!schema) return [];
  const properties = schema.properties;
  if (properties && typeof properties === "object") return Object.keys(properties as Record<string, unknown>);
  return [];
}

function argsTemplate(schema: Record<string, unknown> | undefined): string {
  const properties = schema?.properties;
  if (!properties || typeof properties !== "object") return "{}";
  const sample: Record<string, unknown> = {};
  for (const [key, def] of Object.entries(properties as Record<string, Record<string, unknown>>)) {
    const type = String(def?.type ?? "string");
    if (type === "integer" || type === "number") sample[key] = 0;
    else if (type === "boolean") sample[key] = false;
    else if (type === "array") sample[key] = [];
    else if (type === "object") sample[key] = {};
    else sample[key] = "";
  }
  return JSON.stringify(sample, null, 2);
}

export function TryToolDrawer({
  state,
  roles,
  onClose,
}: {
  state: ToolDrawerState | null;
  roles: Array<{ name: string; display_name: string }>;
  onClose: () => void;
}) {
  const [selectedTool, setSelectedTool] = useState<string>("");
  const [role, setRole] = useState<string>("cto");
  const [argsText, setArgsText] = useState<string>("{}");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<{
    ok: boolean;
    status_code: number | null;
    duration_ms: number;
    data: unknown;
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!state) return;
    const first = state.tools[0];
    setSelectedTool(first?.name ?? "");
    setArgsText(argsTemplate(first?.inputSchema));
    setRole(roles[0]?.name ?? "cto");
    setResult(null);
  }, [state, roles]);

  useEffect(() => {
    if (!state) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state, onClose]);

  const activeTool = state?.tools.find((tool) => tool.name === selectedTool) ?? null;

  function pickTool(tool: McpToolInfo) {
    setSelectedTool(tool.name);
    setArgsText(argsTemplate(tool.inputSchema));
    setResult(null);
  }

  async function handleRun() {
    if (!state?.appSlug || !selectedTool || running) return;
    let parsed: Record<string, unknown> = {};
    try {
      const value = JSON.parse(argsText || "{}");
      if (value && typeof value === "object" && !Array.isArray(value)) {
        parsed = value as Record<string, unknown>;
      } else {
        setResult({ ok: false, status_code: null, duration_ms: 0, data: null, error: "Arguments must be a JSON object." });
        return;
      }
    } catch (err) {
      setResult({
        ok: false, status_code: null, duration_ms: 0, data: null,
        error: `Invalid JSON: ${err instanceof Error ? err.message : String(err)}`,
      });
      return;
    }
    setRunning(true);
    try {
      const response = await callCatalogConnectionTool(state.appSlug, {
        tool_name: selectedTool,
        arguments: parsed,
        role,
      });
      setResult({
        ok: response.ok,
        status_code: response.status_code,
        duration_ms: response.duration_ms,
        data: response.data,
        error: response.error,
      });
    } catch (err) {
      setResult({
        ok: false, status_code: null, duration_ms: 0, data: null,
        error: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setRunning(false);
    }
  }

  if (typeof document === "undefined") return null;
  const offscreen = document.documentElement.dir === "rtl" ? "-106%" : "106%";

  return createPortal(
    <AnimatePresence>
      {state && (
        <>
          <motion.button
            type="button"
            className="int-drawer-backdrop"
            aria-label="Close tools drawer"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={onClose}
          />
          <motion.aside
            className="glass-strong int-tools-drawer"
            aria-label={`Tools for ${state.title}`}
            initial={{ x: offscreen }}
            animate={{ x: 0 }}
            exit={{ x: offscreen, transition: { duration: 0.18 } }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            <div className="int-tools-head">
              <div>
                <p className="eyebrow">{state.appSlug ? "Try tool" : "Inspect tools"}</p>
                <h2>{state.title}</h2>
                <p className="muted tiny">{state.subtitle}</p>
              </div>
              <button type="button" className="icon-btn" aria-label="Close tools drawer" onClick={onClose}>
                <X size={17} strokeWidth={2} />
              </button>
            </div>

            {state.appSlug && activeTool && (
              <div className="try-tool-panel">
                <div className="try-tool-head">
                  <strong className="mono">{activeTool.name}</strong>
                  <div className="try-tool-role">
                    <GlassSelect
                      value={role}
                      onChange={setRole}
                      ariaLabel="Execution role"
                      options={
                        roles.length > 0
                          ? roles.map((item) => ({ value: item.name, label: item.display_name }))
                          : [{ value: "cto", label: "CTO" }]
                      }
                    />
                  </div>
                </div>
                <textarea
                  className="input textarea mono try-tool-args"
                  aria-label="Tool arguments JSON"
                  value={argsText}
                  onChange={(event) => setArgsText(event.target.value)}
                  spellCheck={false}
                />
                <div className="try-tool-actions">
                  <button
                    type="button"
                    className="btn sm primary"
                    onClick={() => void handleRun()}
                    disabled={running}
                  >
                    <Play size={12} strokeWidth={2} /> {running ? "Running…" : "Run Tool"}
                  </button>
                </div>
                {result && (
                  <div className={`try-tool-result ${result.ok ? "ok" : "bad"}`} role="status">
                    <div className="try-tool-result-head">
                      <span className={`meta-chip ${result.ok ? "ok" : "bad"}`}>
                        {result.ok ? "ok" : "error"}
                      </span>
                      {result.status_code !== null && (
                        <span className="meta-chip mono tabular">HTTP {result.status_code}</span>
                      )}
                      <span className="meta-chip mono tabular">{result.duration_ms} ms</span>
                    </div>
                    <pre className="prov-code mono try-tool-output">
                      {result.error
                        ? result.error
                        : JSON.stringify(result.data, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )}

            <div className="int-tools-list">
              {state.tools.length === 0 && (
                <div className="empty-note">No tools discovered yet. Run Test to initialize the server and list tools.</div>
              )}
              {state.tools.map((tool) => {
                const interactive = Boolean(state.appSlug);
                const selected = interactive && tool.name === selectedTool;
                return (
                  <div
                    key={tool.name}
                    className={`int-tool-item ${interactive ? "clickable" : ""} ${selected ? "selected" : ""}`}
                    onClick={interactive ? () => pickTool(tool) : undefined}
                    role={interactive ? "button" : undefined}
                    tabIndex={interactive ? 0 : undefined}
                    onKeyDown={
                      interactive
                        ? (event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              pickTool(tool);
                            }
                          }
                        : undefined
                    }
                  >
                    <div className="int-tool-head">
                      <strong className="mono">{tool.name}</strong>
                      <span className="field-chips">
                        {schemaFields(tool.inputSchema).map((field) => (
                          <span key={field} className="meta-chip mono">{field}</span>
                        ))}
                      </span>
                    </div>
                    <p className="muted small">{tool.description || "No description."}</p>
                  </div>
                );
              })}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>,
    document.body,
  );
}
