# ForgeCorp v1.0 — Progress Tracker

Branch: `feat/forgecorp-v1` (no remote configured; PR not possible locally)

## Milestone M0 — Core Skeleton & CLI (~50 MB RAM)

- [x] Inspect environment (Python, uv, Git, local CLIs, RAM, OS)
- [x] `pyproject.toml` with `uv`, Python 3.12+, console script `forgecorp`
- [x] `forgecorp/core/db.py` — SQLite WAL schema: `tasks`, `dependencies`, `file_leases`, `agent_mail`, `runs`, `provider_cooldowns`, `audit_log`
- [x] Atomic task checkout + dependency graph + ready queue
- [x] Advisory TTL file leases with overlap checks
- [x] Agent Mail inbox + FTS5 search
- [x] Provider cooldown table with authoritative `Retry-After` preservation
- [x] Hash-chained audit log
- [x] `config/roles.yaml` — personas, directed comms, preferred harness & ladder
- [x] `forgecorp/cli.py` — `doctor` with RAM/OS/tool detection and profile recommendation
- [x] Exit Gate: `uv run forgecorp doctor` prints live report; `uv run pytest tests/test_db.py` passes (15 passed with doctor tests)
- [x] Commit `feat(m0): add sqlite wal core, roles config, and doctor cli` (fd58d8f)

## Milestone M1 — Capability Router & Fixed Task Contract (~120 MB RAM)

- [x] `routing/ladder.py` — tiered ladder, sticky channel affinity, cooldown failover
- [x] `routing/secret_proxy.py` — dummy `fc-local-*` tokens, real key injection, redaction
- [x] `routing/schema_norm.py` — flatten unions, 64-char tool names, 20 KiB output trim
- [x] `core/contract.py` — Layer 1 ≤ 3k chars, Layer 2 ≤ 12k chars, Layer 3 paged logs, Layer 4 handoff
- [x] Exit Gate: 429 failover test + contract size/secret test (26 passed)
- [x] Commit `feat(m1): add capability router, secret isolation, and fixed task contract` (40f83c9)

## Milestone M2 — ACP Fleet & Long-Running Autonomy Loop (~350 MB RAM)

- [x] `harnesses/acp_client.py` — unified stdio JSON-RPC client + fake harness fixture
- [x] `harnesses/pi_sandbox.py` — bwrap / Docker sandbox runner
- [x] `core/orchestrator.py` — fresh session per subtask, verification gate, retries/switches, handoff
- [x] Exit Gate: exhaustive failover handoff test until `pytest` exits 0 (18 passed)
- [x] Commit `feat(m2): add acp fleet client, pi sandbox, and autonomous orchestrator` (91f3f64)

## Milestone M3 — Team Collaboration, MCP Hub & ACE Memory (~700 MB RAM)

- [x] `core/worktree.py` — integration branch, per-agent worktrees, leases, merge steward, CI loop
- [x] `core/policy.py` — directed comms + Policy-as-Code gates
- [x] `mcp_hub/internal_mcp.py` — agent_mail, file_lease, session_read, memory tools
- [x] `mcp_hub/metamcp_sync.py` — namespace config, Composio upstream, skills sync
- [x] `memory/ace_playbook.py` — helpful/harmful tagging + 40-rule auto-prune
- [x] `skills/` — unified SKILL.md library
- [x] Exit Gate: 4-role worktree/mail integration test + ACE rule creation (19 passed)
- [x] Commit `feat(m3): add worktree steward, policy gates, mcp hub, and ace playbooks` (3ff679a)

## Milestone M4 — Live Voice Meet & Mobile Control (~1.1 GB RAM)

- [x] `interfaces/api.py` + `web/` mobile-first PWA (Live Board, Approvals, Diffs, Meet)
- [x] `interfaces/voice_room.py` — single floor-control, serialized TTS, barge-in, Gemini Live + $0 fallback
- [x] `interfaces/meeting_compiler.py` — bilingual transcript → dependency-linked contracts
- [x] `interfaces/telegram_bot.py` + ntfy alerts (dry-run offline harness)
- [x] Exit Gate: bilingual meeting-to-tasks + approval card + execution start (16 + bilingual API test passed)
- [x] Commit `feat(m4): add bilingual meeting compiler, voice room, telegram bot, and pwa api` (2bab2e7)

## Milestone M5 — Deployment Profiles & v1.0 Packaging

- [x] `forgecorp init` / `forgecorp up` for `minimal-vps`, `full-local`, `hybrid-worker`
- [x] `config/profiles/*` + memory benchmark script
- [x] `README.md` quickstart + license + env docs
- [x] Exit Gate: full pytest suite 103 passed; init + up smoke test RSS 56.4 MB idle / 58.6 MB active < 1.8 GB; no hardcoded secrets/user paths
- [x] Commit `feat(m5): add deployment profiles, workspace cli, a2a bridge, and packaging`

## Phase 2 — Staff Engineer Audit & Live Hardening

- [x] `AUDIT_REPORT.md` with every stub, fake default, and unverified flag assumption
- [x] `.env` loader + `doctor` detects `/opt/Antigravity/antigravity`, direct `~/.local/bin/agy`, and live FreeLLMAPI `/v1/models`
- [x] Real `opencode acp` hardening (`session/cancel`, stderr diagnostics) + real `codex exec --json` / `codex exec resume --json` session
- [x] FreeLLMAPI dynamic model discovery (378 models), legacy alias mapping, real roles models, tool normalization wired, mixed-case `Retry-After`
- [x] MCP Streamable HTTP (`/mcp`) + legacy SSE (`/sse`, `/messages`), bearer auth, protocol negotiation
- [x] Real Telegram Bot API polling/buttons/answerCallback/voice download + ntfy Actions headers (`dry_run` test-only)
- [x] Real voice stack: Gemini Live `BidiGenerateContent` client, Groq Whisper multipart ASR, Piper/Kokoro TTS, LLM floor coordinator, `/ws/boardroom`
- [x] LLM-backed meeting planner with strict Pydantic validation + deterministic fallback
- [x] Mobile-first slate/snow PWA: Board & Approvals, Boardroom, Fleet & Memory, `manifest.json`, `sw.js`, real WebSockets
- [x] `tests/test_live_integration.py` (`live` marker): FreeLLMAPI router, real opencode ACP + pytest gate, codex exec/resume, agy ACP handshake, live uvicorn/WS/PWA/MCP flow
- [x] Playwright headless Chromium verification at 390×844 + desktop (0 console/HTTP errors, 0 overflow, screenshots reviewed)
- [x] Profile A memory benchmark: idle 58.5 MB / active 60.6 MB (< 1800 MB)
- [x] `VERIFICATION_SCORECARD.md` and README live-integration docs

## Phase 3 — Liquid Glass UI Overhaul (ODS + ChainOpera)

- [x] Read all 9 UI/motion/QA skills under `.agents/skills/`; `.agents/`, `.local/` ignored, `web/dist` committable
- [x] React 19 + TypeScript + Vite 7 + Tailwind v4 + Framer Motion + lucide-react frontend in `web/`
- [x] Layered `backdrop-filter` glass tokens, accent palettes, ambient backdrop, density, RTL/LTR, reduced transparency
- [x] 3-pane workspace: icon rail, thread tabs, Home hero + floating composer, Boardroom floor, Sprint board, Worktrees & Diffs, MCP Hub, right Overview / Tokens & Fleet / Customize drawer
- [x] Mobile 390×844: bottom nav, hamburger sheet, slide-over drawer
- [x] Backend endpoints: `/api/threads`, `/api/settings`, `/api/roles/config`, `/api/system/telemetry`, `/api/models`, `/api/mcp`, `/api/chat`, task pause/retry/cancel, ACE prune, compile `auto_launch`, boardroom `reset`
- [x] DB schema v2 with automatic task-status migration; thread + settings persistence
- [x] `tests/test_ui_api.py` (11 tests) + updated static/smoke tests for Vite assets
- [x] Playwright `scripts/verify_pwa.mjs` rewritten: desktop 1440×900 Home/Boardroom+Approval+Customize, mobile 390×844 Home/Drawer; screenshots reviewed and polish fixes applied
