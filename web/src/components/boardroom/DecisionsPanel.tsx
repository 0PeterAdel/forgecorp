import { Rocket, Sparkles, Zap } from "lucide-react";
import type { BoardroomCoordinatorInfo, BoardroomDecision, BoardroomSettings } from "../../types";
import { GlassSelect } from "../GlassSelect";

interface Props {
  decisions: BoardroomDecision[];
  coordinator: BoardroomCoordinatorInfo | null;
  settings: BoardroomSettings | null;
  compiling: boolean;
  onCompileSprint: () => void;
  onUpdateCoordinator: (provider: string) => void;
}

const COORDINATOR_OPTIONS = [
  { value: "", label: "Auto Fast-Lane (Lowest Latency)" },
  { value: "groq", label: "Groq · Llama 3.3 70B" },
  { value: "cerebras", label: "Cerebras · Llama 3.1 8B" },
  { value: "google-ai-studio", label: "Google AI Studio · Gemini 2.0 Flash" },
  { value: "fireworks", label: "Fireworks · Llama 3.3 70B" },
  { value: "openrouter", label: "OpenRouter · Free Fast" },
  { value: "openai", label: "OpenAI · GPT-4o mini" },
  { value: "deepseek", label: "DeepSeek Chat" },
];

export function DecisionsPanel({
  decisions,
  coordinator,
  settings,
  compiling,
  onCompileSprint,
  onUpdateCoordinator,
}: Props) {
  return (
    <div className="decisions-panel">
      <div className="coordinator-box">
        <div className="coordinator-head">
          <span className="eyebrow"><Zap size={11} strokeWidth={2} /> Floor Coordinator</span>
          {coordinator && coordinator.latency_ms > 0 && (
            <span className="meta-chip mono tabular-nums">{coordinator.latency_ms}ms</span>
          )}
        </div>
        <GlassSelect
          ariaLabel="Floor coordinator provider"
          value={settings?.floor_coordinator_provider ?? ""}
          onChange={onUpdateCoordinator}
          options={COORDINATOR_OPTIONS}
          minWidth={220}
        />
        <p className="muted tiny">
          JSON-strict fast lane ({settings?.floor_timeout_seconds ?? 8}s timeout) with instant <code>@agent</code> bypass &amp; local fallback.
        </p>
      </div>

      <div className="decisions-list-head">
        <span className="eyebrow"><Sparkles size={11} strokeWidth={2} /> Decision Highlights</span>
        <span className="count-chip mono tabular-nums">{decisions.length}</span>
      </div>

      {decisions.length === 0 ? (
        <div className="decisions-empty muted tiny">
          Decisions made in the Boardroom (in English or Arabic) appear here automatically. You can still compile any transcript into a Sprint Contract below.
        </div>
      ) : (
        <ul className="decisions-list">
          {decisions.map((dec) => (
            <li key={dec.id} className="decision-card">
              <div className="decision-card-head">
                <strong dir="auto">{dec.title}</strong>
                <span className="decision-owner mono">@{dec.owner.replace(/^@/, "")}</span>
              </div>
              {dec.rationale && dec.rationale !== dec.title && (
                <p className="muted tiny" dir="auto">{dec.rationale}</p>
              )}
              <div className="decision-meta">
                <span className="msg-tag decision">{dec.status}</span>
                {dec.ts && <span className="tiny muted mono tabular-nums">{dec.ts}</span>}
              </div>
            </li>
          ))}
        </ul>
      )}

      <button
        type="button"
        className="btn primary compile-sprint-btn"
        disabled={compiling}
        onClick={onCompileSprint}
        data-testid="compile-sprint-btn"
      >
        <Rocket size={14} strokeWidth={2} />
        {compiling ? "Compiling Sprint…" : "Compile to Sprint"}
      </button>
    </div>
  );
}
