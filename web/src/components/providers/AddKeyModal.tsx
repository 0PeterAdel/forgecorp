import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  FileUp,
  KeyRound,
  Plus,
  Search,
  Server,
  Upload,
} from "lucide-react";
import {
  addProviderAccounts,
  createCustomProvider,
  importProviderKeys,
} from "../../api";
import type { ImportPreviewResponse, ProvidersOverview } from "../../types";
import { GlassModal } from "../GlassModal";
import { GlassSelect } from "../GlassSelect";
import { BrandLogo } from "./BrandLogo";
import type { Notice } from "./shared";

type AddTab = "key" | "import" | "custom";

const ADD_TABS: Array<{ key: AddTab; label: string; icon: typeof KeyRound }> = [
  { key: "key", label: "Provider key", icon: KeyRound },
  { key: "import", label: "Import file", icon: FileUp },
  { key: "custom", label: "Custom endpoint", icon: Server },
];

const PROTOCOL_OPTIONS = [
  { value: "openai", label: "OpenAI-compatible", hint: "Chat Completions shape" },
  { value: "anthropic", label: "Anthropic-compatible", hint: "Messages API shape" },
];

export function AddKeyModal({
  open,
  onClose,
  initialSlug,
  overview,
  flash,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  initialSlug?: string;
  overview: ProvidersOverview | null;
  flash: (tone: Notice["tone"], text: string) => void;
  onAdded: () => Promise<void> | void;
}) {
  const [tab, setTab] = useState<AddTab>("key");
  const [search, setSearch] = useState("");
  const [hideAdded, setHideAdded] = useState(true);
  const [selectedSlug, setSelectedSlug] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [pasteSeveral, setPasteSeveral] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [bulkText, setBulkText] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);

  const [content, setContent] = useState("");
  const [fileName, setFileName] = useState("");
  const [dragging, setDragging] = useState(false);
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [customForm, setCustomForm] = useState({
    name: "",
    base_url: "",
    protocol: "openai",
    api_key: "",
    models: "",
    label: "",
  });
  const [showCustomKey, setShowCustomKey] = useState(false);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setTab("key");
    setSearch("");
    setHideAdded(true);
    setShowKey(false);
    setPasteSeveral(false);
    setKeyInput("");
    setBulkText("");
    setLabel("");
    setContent("");
    setFileName("");
    setPreview(null);
    setCustomForm({ name: "", base_url: "", protocol: "openai", api_key: "", models: "", label: "" });
    const nextSlug =
      initialSlug ||
      overview?.models.find((entry) => !entry.is_custom)?.slug ||
      "groq";
    setSelectedSlug(nextSlug);
  }, [open, initialSlug]);

  const pickerEntries = useMemo(() => {
    const entries = [...(overview?.models ?? []), ...(overview?.search ?? [])].filter((entry) => !entry.is_custom);
    const q = search.trim().toLowerCase();
    return entries.filter((entry) => {
      if (hideAdded && (entry.configured || entry.key_count > 0)) return false;
      if (!q) return true;
      return `${entry.name} ${entry.slug} ${entry.key_hint} ${entry.badges.join(" ")}`.toLowerCase().includes(q);
    });
  }, [overview, search, hideAdded]);

  const selectedEntry = useMemo(
    () => (overview?.providers ?? []).find((entry) => entry.slug === selectedSlug) ?? null,
    [overview, selectedSlug],
  );

  async function handleAddProviderKey() {
    setError(null);
    if (!selectedSlug) {
      setError("Choose a provider first.");
      return;
    }
    const isNoKey = selectedEntry?.auth_mode === "no_key";
    const payload: { provider_slug: string; secret?: string; keys?: string[]; label?: string } = {
      provider_slug: selectedSlug,
    };
    if (label.trim()) payload.label = label.trim();
    if (pasteSeveral) {
      const keys = bulkText
        .split(/[\r\n,]+/)
        .map((value) => value.trim())
        .filter(Boolean);
      if (!keys.length && !isNoKey) {
        setError("Paste at least one API key, one per line.");
        return;
      }
      if (keys.length) payload.keys = keys;
    } else if (keyInput.trim()) {
      payload.secret = keyInput.trim();
    } else if (!isNoKey) {
      setError("Paste an API key, or turn on Paste several.");
      return;
    }
    setBusy((prev) => ({ ...prev, key: true }));
    try {
      const result = await addProviderAccounts(payload);
      const addedCount = result.enabled_no_key ? 1 : result.added.length;
      const message = result.enabled_no_key
        ? `${selectedEntry?.name ?? selectedSlug} enabled (no key needed).`
        : `Added ${addedCount} ${addedCount === 1 ? "account" : "accounts"} to ${selectedEntry?.name ?? selectedSlug}.`;
      flash("ok", message);
      await onAdded();
      onClose();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setError(text);
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, key: false }));
    }
  }

  async function runPreview(text: string, filename: string) {
    if (!text.trim()) {
      setPreview(null);
      return;
    }
    setPreviewing(true);
    setError(null);
    try {
      const result = await importProviderKeys({ content: text, filename, dry_run: true });
      setPreview(result);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      setPreview(null);
    } finally {
      setPreviewing(false);
    }
  }

  async function handleFile(file: File | null | undefined) {
    if (!file) return;
    setFileName(file.name);
    setError(null);
    try {
      const text = await file.text();
      setContent(text);
      await runPreview(text, file.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleImport() {
    if (!content.trim()) {
      setError("Choose a .env, .json, or .txt key bundle first.");
      return;
    }
    setBusy((prev) => ({ ...prev, import: true }));
    setError(null);
    try {
      const result = await importProviderKeys({
        content,
        filename: fileName || "pasted.env",
        dry_run: false,
      });
      const message = `Imported ${result.imported ?? 0} keys${result.duplicates ? ` · ${result.duplicates} duplicates skipped` : ""}.`;
      flash("ok", message);
      await onAdded();
      onClose();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setError(text);
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, import: false }));
    }
  }

  async function handleAddCustom() {
    setError(null);
    if (!customForm.name.trim()) {
      setError("Enter a name for the endpoint.");
      return;
    }
    if (!/^https?:\/\//.test(customForm.base_url.trim())) {
      setError("Base URL must start with http:// or https://.");
      return;
    }
    setBusy((prev) => ({ ...prev, custom: true }));
    try {
      await createCustomProvider({
        name: customForm.name.trim(),
        base_url: customForm.base_url.trim(),
        protocol: customForm.protocol,
        api_key: customForm.api_key.trim() || undefined,
        models: customForm.models.trim(),
        label: customForm.label.trim() || undefined,
      });
      flash("ok", `Added custom endpoint ${customForm.name.trim()}.`);
      await onAdded();
      onClose();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setError(text);
      flash("bad", text);
    } finally {
      setBusy((prev) => ({ ...prev, custom: false }));
    }
  }

  function submitCurrent() {
    if (tab === "key") void handleAddProviderKey();
    else if (tab === "import") void handleImport();
    else void handleAddCustom();
  }

  const submitLabel =
    tab === "key" ? "Add key" : tab === "import" ? "Import keys" : "Add endpoint";
  const submitting = Boolean(busy[tab]);
  const canSubmit =
    tab === "key"
      ? Boolean(selectedSlug)
      : tab === "import"
        ? Boolean(content.trim()) && (preview?.entries.length ?? 0) > 0
        : Boolean(customForm.name.trim() && customForm.base_url.trim());

  return (
    <GlassModal
      open={open}
      onClose={onClose}
      eyebrow="Provider control plane"
      title="Add key"
      wide
      footer={
        <>
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button
            type="button"
            className="btn primary add-key-submit"
            disabled={submitting || !canSubmit}
            onClick={submitCurrent}
          >
            <Plus size={14} strokeWidth={2.1} /> {submitting ? "Saving…" : submitLabel}
          </button>
        </>
      }
    >
      <div className="prov-modal-tabs" role="tablist" aria-label="Add key sections">
        {ADD_TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`prov-modal-tab ${active ? "active" : ""}`}
              data-add-tab={item.key}
              onClick={() => {
                setTab(item.key);
                setError(null);
              }}
            >
                                {active && (
                    <motion.span
                      className="prov-modal-tab-pill"
                      layoutId="add-key-tab-pill"
                      transition={{ type: "tween", duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                    />
                  )}
              <span className="prov-modal-tab-inner">
                <Icon size={13} strokeWidth={1.9} /> {item.label}
              </span>
            </button>
          );
        })}
      </div>

      {error && <div className="glass-soft int-notice bad form-error" role="alert">{error}</div>}

      <AnimatePresence mode="wait">
        {tab === "key" && (
          <motion.div
            key="key"
            className="prov-add-tab"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4, transition: { duration: 0.1 } }}
            transition={{ duration: 0.18 }}
          >
            <div className="prov-picker-toolbar">
              <label className="prov-search">
                <Search size={14} strokeWidth={1.9} aria-hidden="true" />
                <input
                  className="input"
                  type="search"
                  aria-label="Search providers"
                  placeholder="Search providers"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              <label className="prov-check">
                <input
                  type="checkbox"
                  checked={hideAdded}
                  onChange={(event) => setHideAdded(event.target.checked)}
                  aria-label="Hide added providers"
                />
                <span>Hide added providers</span>
              </label>
            </div>

            <div className="prov-picker" role="listbox" aria-label="Provider picker">
              {pickerEntries.map((entry) => {
                const active = selectedSlug === entry.slug;
                const added = entry.configured || entry.key_count > 0;
                return (
                  <button
                    key={entry.slug}
                    type="button"
                    role="option"
                    aria-selected={active}
                    className={`prov-picker-item ${active ? "active" : ""}`}
                    data-picker-slug={entry.slug}
                    onClick={() => setSelectedSlug(entry.slug)}
                  >
                    <span className="preset-glyph" aria-hidden="true">
                      <BrandLogo kind="provider" slug={entry.slug} name={entry.name} size={18} decorative />
                    </span>
                    <span className="prov-picker-copy">
                      <strong>{entry.name}</strong>
                      <span>{entry.auth_mode === "no_key" ? "No key needed" : entry.key_hint || entry.category}</span>
                    </span>
                    {added && <span className="meta-chip ok prov-added-pill">Added</span>}
                    {entry.category === "search" && <span className="meta-chip mono">search</span>}
                  </button>
                );
              })}
              {pickerEntries.length === 0 && (
                <p className="empty-note">No providers match this filter. Turn off Hide added providers to see everything.</p>
              )}
            </div>

            {selectedEntry && (
              <div className="prov-selected-entry">
                <CheckCircle2 size={13} strokeWidth={1.9} />
                <span>
                  <strong>{selectedEntry.name}</strong>
                  <span className="muted tiny">
                    {selectedEntry.auth_mode === "no_key"
                      ? "No key needed — saving enables this provider."
                      : selectedEntry.key_hint
                        ? `Key hint: ${selectedEntry.key_hint}`
                        : "Paste your API key below."}
                  </span>
                </span>
              </div>
            )}

            <div className="modal-form-grid">
              <div className="field span-2">
                <div className="prov-field-head">
                  <span className="field-label">API key</span>
                  <button
                    type="button"
                    className={`btn sm ghost prov-paste-toggle ${pasteSeveral ? "active" : ""}`}
                    aria-pressed={pasteSeveral}
                    onClick={() => setPasteSeveral((prev) => !prev)}
                  >
                    Paste several
                  </button>
                </div>
                {pasteSeveral ? (
                  <textarea
                    className="input prov-bulk-input mono"
                    rows={4}
                    aria-label="Paste several API keys"
                    placeholder={"sk-key-one\nsk-key-two\nsk-key-three"}
                    value={bulkText}
                    onChange={(event) => setBulkText(event.target.value)}
                  />
                ) : (
                  <div className="prov-secret-field">
                    <input
                      className="input"
                      type={showKey ? "text" : "password"}
                      autoComplete="off"
                      aria-label="API key"
                      placeholder={selectedEntry?.auth_mode === "no_key" ? "No key needed for this provider" : "Paste key — stored encrypted"}
                      value={keyInput}
                      onChange={(event) => setKeyInput(event.target.value)}
                    />
                    <button
                      type="button"
                      className="icon-btn prov-secret-toggle"
                      aria-label={showKey ? "Hide API key" : "Show API key"}
                      data-tip={showKey ? "Hide" : "Show"}
                      onClick={() => setShowKey((prev) => !prev)}
                    >
                      {showKey ? <EyeOff size={14} strokeWidth={1.9} /> : <Eye size={14} strokeWidth={1.9} />}
                    </button>
                  </div>
                )}
              </div>
              <label className="field span-2">
                <span className="field-label">Label <span className="muted tiny">optional</span></span>
                <input
                  className="input"
                  aria-label="Account label"
                  placeholder="Work account, Team key, Primary…"
                  value={label}
                  onChange={(event) => setLabel(event.target.value)}
                />
              </label>
            </div>
          </motion.div>
        )}

        {tab === "import" && (
          <motion.div
            key="import"
            className="prov-add-tab"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4, transition: { duration: 0.1 } }}
            transition={{ duration: 0.18 }}
          >
            <div
              className={`prov-import-drop ${dragging ? "dragging" : ""}`}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                const file = event.dataTransfer.files?.[0];
                void handleFile(file);
              }}
            >
              <span className="skill-drop-ico"><Upload size={18} strokeWidth={1.9} /></span>
              <div>
                <strong>Drop a key bundle here</strong>
                <p className="muted tiny">Supports .env, .json, and .txt — keys are encrypted locally and never shown raw.</p>
                {fileName && <p className="muted tiny mono">Selected: {fileName}</p>}
              </div>
              <input
                ref={fileInputRef}
                type="file"
                className="sr-only"
                aria-label="Choose key bundle file"
                accept=".env,.json,.txt,.text,text/plain,application/json"
                onChange={(event) => void handleFile(event.target.files?.[0])}
              />
              <button type="button" className="btn sm prov-import-browse" onClick={() => fileInputRef.current?.click()}>
                Browse file
              </button>
            </div>

            <label className="field">
              <span className="field-label">Or paste a key bundle</span>
              <textarea
                className="input mono prov-bulk-input"
                rows={3}
                aria-label="Key bundle content"
                placeholder={"GROQ_API_KEY=...\nOPENAI_API_KEY=..."}
                value={content}
                onChange={(event) => {
                  setContent(event.target.value);
                  setPreview(null);
                }}
              />
            </label>
            <div className="prov-import-actions">
              <button
                type="button"
                className="btn sm ghost prov-preview-btn"
                onClick={() => void runPreview(content, fileName || "pasted.env")}
                disabled={previewing || !content.trim()}
              >
                {previewing ? "Scanning…" : "Preview detected keys"}
              </button>
              {preview && (
                <span className="meta-chip accent">{preview.entries.length} keys detected</span>
              )}
              {preview && preview.skipped.length > 0 && (
                <span className="meta-chip warn">{preview.skipped.length} skipped</span>
              )}
            </div>

            {preview && (
              <div className="prov-preview" aria-label="Import preview">
                <div className="prov-preview-head mono">
                  <span>Provider</span>
                  <span>Label</span>
                  <span>Masked key</span>
                </div>
                {preview.entries.map((entry, index) => (
                  <div key={`${entry.provider_slug}-${index}`} className="prov-preview-row">
                    <span className="prov-preview-provider">
                      <span className="preset-glyph" aria-hidden="true">
                        <BrandLogo kind="provider" slug={entry.provider_slug} name={entry.provider_name} size={16} decorative />
                      </span>
                      <strong>{entry.provider_name}</strong>
                    </span>
                    <span className="muted tiny">{entry.label || entry.env_key || "Key"}</span>
                    <span className="mono tiny">{entry.masked}</span>
                  </div>
                ))}
                {preview.entries.length === 0 && (
                  <p className="empty-note">No importable keys detected. Check the file format.</p>
                )}
                {preview.skipped.length > 0 && (
                  <p className="muted tiny prov-preview-skipped">
                    Skipped: {preview.skipped.map((item) => `${item.name} (${item.reason})`).join(", ")}
                  </p>
                )}
              </div>
            )}
          </motion.div>
        )}

        {tab === "custom" && (
          <motion.div
            key="custom"
            className="prov-add-tab"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4, transition: { duration: 0.1 } }}
            transition={{ duration: 0.18 }}
          >
            <div className="modal-form-grid">
              <label className="field">
                <span className="field-label">Name</span>
                <input
                  className="input"
                  aria-label="Endpoint name"
                  placeholder="Local vLLM, Team gateway…"
                  value={customForm.name}
                  onChange={(event) => setCustomForm((prev) => ({ ...prev, name: event.target.value }))}
                />
              </label>
              <div className="field">
                <span className="field-label">Protocol</span>
                <GlassSelect
                  value={customForm.protocol}
                  onChange={(value) => setCustomForm((prev) => ({ ...prev, protocol: value }))}
                  options={PROTOCOL_OPTIONS}
                  ariaLabel="Custom endpoint protocol"
                  minWidth={200}
                />
              </div>
              <label className="field span-2">
                <span className="field-label">Base URL</span>
                <input
                  className="input mono"
                  aria-label="Custom endpoint base URL"
                  placeholder="https://api.example.com/v1"
                  value={customForm.base_url}
                  onChange={(event) => setCustomForm((prev) => ({ ...prev, base_url: event.target.value }))}
                />
              </label>
              <label className="field">
                <span className="field-label">API key <span className="muted tiny">optional for local</span></span>
                <div className="prov-secret-field">
                  <input
                    className="input"
                    type={showCustomKey ? "text" : "password"}
                    autoComplete="off"
                    aria-label="Custom endpoint API key"
                    placeholder="Paste key — stored encrypted"
                    value={customForm.api_key}
                    onChange={(event) => setCustomForm((prev) => ({ ...prev, api_key: event.target.value }))}
                  />
                  <button
                    type="button"
                    className="icon-btn prov-secret-toggle"
                    aria-label={showCustomKey ? "Hide custom API key" : "Show custom API key"}
                    onClick={() => setShowCustomKey((prev) => !prev)}
                  >
                    {showCustomKey ? <EyeOff size={14} strokeWidth={1.9} /> : <Eye size={14} strokeWidth={1.9} />}
                  </button>
                </div>
              </label>
              <label className="field">
                <span className="field-label">Account label <span className="muted tiny">optional</span></span>
                <input
                  className="input"
                  aria-label="Custom endpoint label"
                  placeholder="Primary key"
                  value={customForm.label}
                  onChange={(event) => setCustomForm((prev) => ({ ...prev, label: event.target.value }))}
                />
              </label>
              <label className="field span-2">
                <span className="field-label">Model IDs <span className="muted tiny">comma separated</span></span>
                <input
                  className="input mono"
                  aria-label="Custom endpoint models"
                  placeholder="qwen2.5-coder-32b, llama-3.3-70b"
                  value={customForm.models}
                  onChange={(event) => setCustomForm((prev) => ({ ...prev, models: event.target.value }))}
                />
              </label>
            </div>
            <p className="muted tiny modal-hint">
              Custom endpoints work with any OpenAI-compatible or Anthropic-compatible server, including local Ollama and vLLM.
            </p>
          </motion.div>
        )}
      </AnimatePresence>
    </GlassModal>
  );
}
