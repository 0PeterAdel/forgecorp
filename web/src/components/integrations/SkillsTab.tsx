import { useRef, useState } from "react";
import { motion } from "framer-motion";
import { CloudUpload, FileText, Plus, RefreshCw, Sparkles, Trash2, Upload } from "lucide-react";
import { deleteSkill, installSkill, updateSkill, uploadSkill } from "../../api";
import type { SkillInfo } from "../../types";

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error ?? new Error("Could not read file"));
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

function sourceLabel(source: string): string {
  if (!source) return "local";
  if (source.startsWith("upload:")) return "upload";
  if (source.startsWith("http") || source.startsWith("git@") || source.includes("/")) return "github";
  return "local";
}

function canUpdateSkill(skill: SkillInfo): boolean {
  const source = skill.source || "";
  if (!skill.locked) return false;
  if (!source || source === "local" || source.startsWith("upload:")) return false;
  return source.startsWith("http") || source.startsWith("git@") || source.includes("/");
}

export function SkillsTab({
  skills,
  busy,
  onMutate,
  onReload,
  onFlash,
}: {
  skills: SkillInfo[];
  busy: Record<string, boolean>;
  onMutate: (key: string, fn: () => Promise<void>, okText?: string) => Promise<void>;
  onReload: (showSpinner?: boolean) => Promise<void>;
  onFlash: (tone: "ok" | "warn" | "bad" | "info", text: string) => void;
}) {
  const [skillSource, setSkillSource] = useState("");
  const [dragging, setDragging] = useState(false);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  async function handleSkillFile(file: File | null | undefined) {
    if (!file || uploading) return;
    setUploading(true);
    try {
      const base64 = await fileToBase64(file);
      const result = await uploadSkill(file.name, base64);
      await onReload(false);
      onFlash("ok", `Uploaded skill ${result.skill.name} (SHA-256 ${result.skill.sha256.slice(0, 12)}…).`);
    } catch (err) {
      onFlash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setUploading(false);
      setDragging(false);
      setFileInputKey((prev) => prev + 1);
    }
  }

  async function handleInstallSkill() {
    const source = skillSource.trim();
    if (!source) {
      onFlash("warn", "Enter a GitHub repo, owner/repo, or raw SKILL.md URL.");
      return;
    }
    await onMutate("install-skill", async () => {
      const result = await installSkill(source);
      setSkillSource("");
      await onReload(false);
      onFlash("ok", `Installed skill ${result.skill.name} from ${sourceLabel(result.origin)}.`);
    });
  }

  async function handleUpdateSkill(skill: SkillInfo) {
    await onMutate(`skill-update-${skill.slug}`, async () => {
      const result = await updateSkill(skill.slug);
      await onReload(false);
      onFlash("ok", `Updated skill ${result.skill.name}.`);
    });
  }

  async function handleRemoveSkill(skill: SkillInfo) {
    await onMutate(
      `skill-remove-${skill.slug}`,
      async () => {
        await deleteSkill(skill.slug);
        await onReload(false);
      },
      `Removed skill ${skill.name}.`,
    );
  }

  return (
    <motion.section
      key="skills"
      role="tabpanel"
      aria-label="Skills"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel"
    >
      <div className="skills-top">
        <div
          className={`glass panel-card skill-dropzone ${dragging ? "dragging" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            void handleSkillFile(event.dataTransfer.files?.[0]);
          }}
        >
          <input
            key={fileInputKey}
            ref={fileInputRef}
            id="skill-upload-input"
            type="file"
            className="sr-only skill-file-input"
            aria-label="Upload SKILL.md or zipped skill"
            accept=".md,.zip,text/markdown,application/zip"
            onChange={(event) => void handleSkillFile(event.target.files?.[0])}
          />
          <label htmlFor="skill-upload-input" className="skill-drop-inner">
            <span className="skill-drop-ico"><CloudUpload size={20} strokeWidth={1.8} /></span>
            <div>
              <strong>{uploading ? "Uploading skill…" : "Upload Skill"}</strong>
              <p className="muted small">
                Drop a <span className="mono">SKILL.md</span> or zipped skill folder here, or click to browse.
              </p>
            </div>
            <span className="btn sm ghost skill-browse"><Upload size={13} strokeWidth={1.9} /> Browse</span>
          </label>
        </div>

        <div className="glass panel-card skill-install-card">
          <div className="section-head tight">
            <h2><FileText size={15} strokeWidth={1.9} /> Install from GitHub</h2>
          </div>
          <div className="skill-install-row">
            <input
              className="input mono"
              aria-label="GitHub repo or raw SKILL.md URL"
              placeholder="owner/repo, https://github.com/owner/repo, or raw SKILL.md URL"
              value={skillSource}
              onChange={(event) => setSkillSource(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  void handleInstallSkill();
                }
              }}
            />
            <button
              type="button"
              className="btn primary install-skill-btn"
              onClick={() => void handleInstallSkill()}
              disabled={Boolean(busy["install-skill"]) || !skillSource.trim()}
            >
              {busy["install-skill"] ? (
                <RefreshCw size={13} strokeWidth={1.9} className="spin" />
              ) : (
                <Plus size={14} strokeWidth={2.1} />
              )}
              {busy["install-skill"] ? "Installing…" : "Install Skill"}
            </button>
          </div>
          <p className="muted tiny">
            Validated safely with a timeout, path sanitization, and a SHA-256 entry in{" "}
            <span className="mono">skills-lock.json</span>.
          </p>
        </div>
      </div>

      <div className="section-head">
        <h2><Sparkles size={15} strokeWidth={1.9} /> Discovered skills</h2>
        <span className="count-chip tabular">{skills.length}</span>
      </div>
      {skills.length === 0 && (
        <div className="glass panel-card empty-card">
          No skills in <span className="mono">.agents/skills</span> yet. Upload a SKILL.md or install from GitHub.
        </div>
      )}
      <div className="skill-list">
        {skills.map((skill) => (
          <article key={skill.slug} className="glass panel-card skill-row" data-skill={skill.slug}>
            <div className="skill-row-main">
              <div className="skill-row-head">
                <strong>{skill.name}</strong>
                <span className="meta-chip mono">{skill.slug}</span>
                <span className={`meta-chip ${skill.locked ? "ok" : ""}`}>{sourceLabel(skill.source)}</span>
                {skill.locked && skill.locked_sha256 === skill.sha256 && (
                  <span className="meta-chip ok">lock verified</span>
                )}
                {skill.error && <span className="meta-chip bad">invalid</span>}
              </div>
              <p className="muted small">{skill.description || skill.error || "No description."}</p>
              <div className="skill-row-meta">
                {skill.sha256 && (
                  <span className="mono tiny" title={skill.sha256}>
                    sha256 {skill.sha256.slice(0, 16)}…
                  </span>
                )}
                {(skill.installed_agents ?? []).map((agent) => (
                  <span key={agent} className="meta-chip mono">{agent}</span>
                ))}
                <span className="mono tiny muted">{skill.path}</span>
              </div>
            </div>
            <div className="skill-row-actions">
              <button
                type="button"
                className="btn sm"
                onClick={() => void handleUpdateSkill(skill)}
                disabled={!canUpdateSkill(skill) || Boolean(busy[`skill-update-${skill.slug}`])}
                title={canUpdateSkill(skill) ? "Re-fetch from recorded source" : "No remote source recorded"}
              >
                <RefreshCw
                  size={12}
                  strokeWidth={1.9}
                  className={busy[`skill-update-${skill.slug}`] ? "spin" : ""}
                />{" "}
                Update
              </button>
              <button
                type="button"
                className="btn sm danger"
                aria-label={`Remove skill ${skill.name}`}
                onClick={() => void handleRemoveSkill(skill)}
                disabled={Boolean(busy[`skill-remove-${skill.slug}`])}
              >
                <Trash2 size={12} strokeWidth={1.9} /> Remove
              </button>
            </div>
          </article>
        ))}
      </div>
    </motion.section>
  );
}
