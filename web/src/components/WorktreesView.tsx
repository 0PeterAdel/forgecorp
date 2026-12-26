import { useCallback, useEffect, useState } from "react";
import { GitBranch, GitCommitHorizontal, RefreshCw } from "lucide-react";
import { getDiffs, getWorktrees } from "../api";
import type { DiffsResponse, WorktreesResponse } from "../types";

function DiffView({ diff }: { diff: string }) {
  if (!diff.trim()) {
    return <div className="glass panel-card empty-card">Working tree clean. No unstaged diff to preview.</div>;
  }
  return (
    <pre className="diff glass" dir="ltr">
      {diff.split("\n").map((line, index) => {
        let tone = "ctx";
        if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ")) tone = "meta";
        else if (line.startsWith("@@")) tone = "hunk";
        else if (line.startsWith("+")) tone = "add";
        else if (line.startsWith("-")) tone = "del";
        return <span key={index} className={`diff-line ${tone}`}>{line || " "}</span>;
      })}
    </pre>
  );
}

export function WorktreesView() {
  const [trees, setTrees] = useState<WorktreesResponse | null>(null);
  const [diffs, setDiffs] = useState<DiffsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [nextTrees, nextDiffs] = await Promise.all([getWorktrees(), getDiffs()]);
      setTrees(nextTrees);
      setDiffs(nextDiffs);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Repository state</p>
          <h1>Worktrees &amp; Diffs</h1>
          <p className="muted small">Isolated branches for each task, plus the live working tree diff.</p>
        </div>
        <button type="button" className="btn ghost" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={14} strokeWidth={1.8} /> {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && <div className="glass panel-card form-error" role="alert">{error}</div>}

      <section>
        <div className="section-head">
          <h2><GitBranch size={15} strokeWidth={1.9} /> Git worktrees</h2>
          <span className="meta-chip mono">{trees?.worktrees?.length ?? 0}</span>
        </div>
        {trees?.worktrees?.length ? (
          <div className="worktree-grid">
            {trees.worktrees.map((tree) => (
              <article key={tree.path ?? tree.branch} className="glass panel-card worktree-card">
                <div className="worktree-head">
                  <strong className="mono">{tree.branch || "(detached)"}</strong>
                  <span className="led ok" aria-hidden="true" />
                </div>
                <p className="mono tiny muted path-line" dir="ltr">{tree.path}</p>
                <div className="card-meta">
                  <span className="meta-chip mono"><GitCommitHorizontal size={11} strokeWidth={1.9} /> {(tree.head || "").slice(0, 10) || "no head"}</span>
                  {(tree.task_ids ?? []).map((id) => <span key={id} className="meta-chip accent mono">{id}</span>)}
                </div>
              </article>
            ))}
          </div>
        ) : (
          <div className="glass panel-card empty-card">
            {trees?.repo ? "No worktrees yet. Approved tasks create isolated branches on first run." : "This server is not bound to a Git repository. Start it with a repo workspace to inspect worktrees."}
          </div>
        )}
      </section>

      <section>
        <div className="section-head">
          <h2>Working tree diff</h2>
          <span className="meta-chip mono">{diffs?.repo ?? "no repo"}</span>
        </div>
        {diffs?.status && <pre className="diff-status mono" dir="ltr">{diffs.status}</pre>}
        <DiffView diff={diffs?.diff ?? ""} />
      </section>
    </div>
  );
}
