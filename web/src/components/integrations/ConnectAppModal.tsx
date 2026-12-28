import { useEffect, useState } from "react";
import { CheckCircle2, ExternalLink, Eye, EyeOff, KeyRound, ShieldCheck, Wrench } from "lucide-react";
import type { CatalogAppItem, IntegrationConnection } from "../../types";
import { GlassModal } from "../GlassModal";
import { AppLogo } from "../providers/BrandLogo";

function kindLabel(kind: string): string {
  if (kind === "mcp_http") return "MCP HTTP";
  if (kind === "mcp_stdio") return "MCP stdio";
  if (kind === "rest_spec") return "REST API";
  return kind;
}

function parseEnvLines(text: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    const key = trimmed.slice(0, eq).trim();
    const val = trimmed.slice(eq + 1).trim();
    if (key && val) result[key] = val;
  }
  return result;
}

export function ConnectAppModal({
  app,
  existing,
  onClose,
  onSubmit,
  submitting,
}: {
  app: CatalogAppItem | null;
  existing?: IntegrationConnection | null;
  onClose: () => void;
  onSubmit: (app: CatalogAppItem, payload: { credentials: Record<string, string>; env: Record<string, string> }) => Promise<void>;
  submitting: boolean;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [visible, setVisible] = useState<Record<string, boolean>>({});
  const [customEnv, setCustomEnv] = useState("");
  const [showCustomEnv, setShowCustomEnv] = useState(false);

  useEffect(() => {
    if (!app) return;
    const init: Record<string, string> = {};
    for (const field of app.auth_fields ?? []) init[field.key] = "";
    setValues(init);
    setVisible({});
    setCustomEnv("");
    setShowCustomEnv(false);
  }, [app]);

  const fields = app?.auth_fields ?? [];
  const tools = app?.tools_preview ?? [];
  const existingConfig = existing?.config ?? {};
  const isConnected = Boolean(app?.installed || existing);

  async function handleSubmit() {
    if (!app || submitting) return;
    const credentials: Record<string, string> = {};
    for (const [key, val] of Object.entries(values)) {
      if (val.trim()) credentials[key] = val.trim();
    }
    const env = parseEnvLines(customEnv);
    await onSubmit(app, { credentials, env });
  }

  return (
    <GlassModal
      open={Boolean(app)}
      onClose={onClose}
      eyebrow={app ? `${app.category} · ${kindLabel(app.kind)}` : "App"}
      title={app ? (isConnected ? `Configure ${app.name}` : `Connect ${app.name}`) : "Connect"}
      footer={
        <>
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button
            type="button"
            className="btn primary connect-app-submit"
            onClick={() => void handleSubmit()}
            disabled={submitting}
          >
            <KeyRound size={13} strokeWidth={1.9} />
            {submitting ? "Connecting…" : isConnected ? "Save & Enable on /mcp" : "Connect & Enable on /mcp"}
          </button>
        </>
      }
    >
      {app && (
        <>
          <div className="connect-app-hero">
            <AppLogo slug={app.slug} logoSlug={app.logo_slug} name={app.name} category={app.category} size={28} />
            <div className="connect-app-hero-copy">
              <div className="connect-app-badges">
                <span className="meta-chip mono">{kindLabel(app.kind)}</span>
                <span className="meta-chip">{app.auth_type === "none" ? "No key" : app.auth_type}</span>
                {isConnected && (
                  <span className="meta-chip ok"><CheckCircle2 size={11} strokeWidth={2} /> Connected</span>
                )}
              </div>
              <p className="muted small">{app.description}</p>
            </div>
            {app.docs_url && (
              <a
                className="btn sm ghost agent-docs"
                href={app.docs_url}
                target="_blank"
                rel="noreferrer noopener"
                aria-label={`${app.name} documentation`}
              >
                Docs <ExternalLink size={11} strokeWidth={1.9} />
              </a>
            )}
          </div>

          {fields.length === 0 ? (
            <div className="connect-nokey-note">
              <CheckCircle2 size={14} strokeWidth={2} />
              <span>No credentials required. ORX enables this app lazily on <code className="mono">/mcp</code> with zero idle RAM.</span>
            </div>
          ) : (
            <div className="modal-form-grid">
              {fields.map((field) => {
                const isSecret = field.secret !== false;
                const isShown = Boolean(visible[field.key]);
                const maskedExisting = existingConfig[field.key];
                return (
                  <label key={field.key} className="field span-2">
                    <div className="prov-field-head">
                      <span className="field-label">
                        {field.label || field.key}
                        {field.required !== false && <span className="req-dot" aria-label="required"> *</span>}
                      </span>
                      <div className="connect-field-meta">
                        {maskedExisting && (
                          <span className="meta-chip mono ok" title="Saved encrypted">saved {maskedExisting}</span>
                        )}
                        {field.help_url && (
                          <a
                            href={field.help_url}
                            target="_blank"
                            rel="noreferrer noopener"
                            className="connect-help-link"
                          >
                            Get key <ExternalLink size={10} strokeWidth={2} />
                          </a>
                        )}
                      </div>
                    </div>
                    <div className="prov-secret-field">
                      <input
                        className="input mono"
                        type={isSecret && !isShown ? "password" : "text"}
                        autoComplete="off"
                        aria-label={field.key}
                        placeholder={maskedExisting ? "Leave blank to keep saved value" : (field.placeholder || `Paste ${field.key}`)}
                        value={values[field.key] ?? ""}
                        onChange={(event) => setValues((prev) => ({ ...prev, [field.key]: event.target.value }))}
                      />
                      {isSecret && (
                        <button
                          type="button"
                          className="icon-btn prov-secret-toggle"
                          aria-label={isShown ? `Hide ${field.key}` : `Show ${field.key}`}
                          onClick={() => setVisible((prev) => ({ ...prev, [field.key]: !prev[field.key] }))}
                        >
                          {isShown ? <EyeOff size={13} strokeWidth={1.9} /> : <Eye size={13} strokeWidth={1.9} />}
                        </button>
                      )}
                    </div>
                  </label>
                );
              })}
            </div>
          )}

          <div className="connect-custom-env">
            <button
              type="button"
              className="btn sm ghost"
              onClick={() => setShowCustomEnv((prev) => !prev)}
            >
              {showCustomEnv ? "Hide custom env vars" : "+ Custom environment variables"}
            </button>
            {showCustomEnv && (
              <label className="field">
                <span className="field-label muted tiny">KEY=value per line (stored encrypted)</span>
                <textarea
                  className="input textarea mono"
                  aria-label="Custom environment variables"
                  placeholder="API_BASE_URL=https://..."
                  value={customEnv}
                  onChange={(event) => setCustomEnv(event.target.value)}
                />
              </label>
            )}
          </div>

          {tools.length > 0 && (
            <div className="connect-tools-preview">
              <span className="eyebrow"><Wrench size={11} strokeWidth={1.9} /> Tools preview ({tools.length})</span>
              <div className="field-chips">
                {tools.slice(0, 8).map((tool) => (
                  <span key={tool.name} className="meta-chip mono">{tool.name}</span>
                ))}
                {tools.length > 8 && (
                  <span className="meta-chip tabular">+{tools.length - 8} more</span>
                )}
              </div>
            </div>
          )}

          <p className="muted tiny modal-hint">
            <ShieldCheck size={12} strokeWidth={1.9} />
            Credentials are encrypted locally with your ORX keyfile. Only masked previews ever return to the UI.
          </p>
        </>
      )}
    </GlassModal>
  );
}
