# ForgeCorp

Open-source, self-hosted autonomous AI engineering company. ForgeCorp runs named
role personas (`@CTO`, `@Backend`, `@Frontend`, `@Analyst`, `@QA`) over multiple
coding-agent harnesses and keeps working through rate limits, quota exhaustion,
and long multi-step tasks. MIT licensed.

## What v1.0 includes

- **Lightweight core:** Python 3.12+, FastAPI, SQLite (WAL). No PostgreSQL, no
  Redis, no Matrix, no mandatory Docker in the `minimal-vps` profile. Profile A
  stays under the 1.8 GB RAM budget.
- **Multi-harness ACP fleet:** unified JSON-RPC stdio client for `opencode acp`,
  `codex-acp`, `agy acp` (explicit `permissions.allow` + stderr checks), and
  optional `claude-agent-acp`. Sandbox-less `Pi / Instinct` runs in `bwrap` or
  Docker.
- **Smart failover:** same-tier next-best model on HTTP 429, sticky channel
  affinity for prompt-cache hits, authoritative `Retry-After` cooldowns in SQLite.
- **Zero-LLM-summarization handoff:** Fixed Task Contract plus 4-layer
  progressive context recovery across harnesses on the same Git branch.
- **Deterministic verification:** an LLM claim of "done" never closes a task;
  acceptance commands must exit `0`. Fresh ACP session per subtask,
  `max_retries: 5`, `max_switches: 8`, `NEEDS_HUMAN` escalation.
- **Team collaboration:** dependency graph, `git worktree` isolation per agent,
  advisory TTL file leases with pre-commit guard, Merge Steward, Agent Mail,
  directed comms, Policy-as-Code gates, 80%/100% budget caps.
- **MCP hub and skills:** internal MCP server (`agent_mail`, `file_lease`,
  `session_read`, `memory`), MetaMCP namespaces per role, Composio as one
  upstream, validated `skills/` library.
- **ACE role playbooks:** deterministic `Generator → Reflector → Curator` loop
  with `helpful`/`harmful` tagging and auto-pruning to 40 active rules per role.
- **Mobile control:** slate/snow mobile-first PWA with Board & Approvals,
  Boardroom, and Fleet & Memory views, single-orchestrator Floor-Control voice
  room (Gemini Live primary, `$0` Groq Whisper + Piper/Kokoro fallback),
  bilingual (Arabic + English) meeting-to-tasks compiler backed by a validated
  LLM planner with deterministic fallback, 1-tap approvals, real Telegram Bot
  API long polling, and ntfy alerts with action headers.
- **Deployment profiles:** `minimal-vps` (native/systemd), `full-local`
  (Docker Compose), `hybrid-worker` (A2A bridge + `tailscale serve` HTTPS).

## Quickstart

```bash
# 1. Install dependencies (uv, Python 3.12+)
uv sync

# 2. Inspect this machine and get a profile recommendation
uv run forgecorp doctor

# 3. Create a workspace (interactive; or pass --profile and --non-interactive)
uv run forgecorp init --profile minimal-vps

# 4. Edit .env to add provider keys (never commit .env)

# 5. Start the core (use --detach for background)
uv run forgecorp up --detach

# 6. Open the PWA and check status
uv run forgecorp status
# http://127.0.0.1:8787/
```

Stop a detached core with `uv run forgecorp down`. On mobile, expose the PWA
over HTTPS with `tailscale serve --bg http://127.0.0.1:8787` (the
`hybrid-worker` profile writes `.forgecorp/tailscale-serve.sh`).

## Deployment profiles

| Profile | RAM budget | Deploy | Notes |
| --- | --- | --- | --- |
| `minimal-vps` | 1800 MB | native + systemd unit | Default for 4 GB VPS. Writes `.forgecorp/systemd/forgecorp.service`. |
| `full-local` | 4096 MB | Docker Compose | Core + LiveKit SFU (single UDP mux `7882`) + MetaMCP. Writes `docker-compose.yml`. |
| `hybrid-worker` | 1800 MB | native + Tailscale | Local core + `/a2a` remote worker bridge + `tailscale serve` HTTPS. |

Profile definitions live in `config/profiles/`. Measure Profile A memory:

```bash
uv run python scripts/memory_bench.py --profile minimal-vps --limit-mb 1800
```

## CLI

```text
forgecorp doctor            # RAM, OS, tool detection, recommended profile
forgecorp init              # create workspace, DB, .env, profile artifacts
forgecorp up [--detach]     # start core service for the selected profile
forgecorp status [--json]   # board status + running server RSS
forgecorp down              # stop detached core service
forgecorp meet [--json]     # show Live Voice Meet URL and voice stack
```

`init` is interactive when a terminal is attached and asks for a profile with
the doctor recommendation as default. `--non-interactive` uses `minimal-vps`
unless `--profile` is given. Existing `.env` files are never overwritten.

## Configuration

Copy `.env.example` to `.env` and set only what you need. Real keys are read
only by the core process (router layer); agent subprocesses receive dummy
`fc-local-*` tokens and every log passes through secret redaction.

| Variable | Purpose |
| --- | --- |
| `FORGECORP_PROFILE` | `minimal-vps`, `full-local`, or `hybrid-worker` |
| `FORGECORP_API_HOST` / `FORGECORP_API_PORT` | Bind address (default `127.0.0.1:8787`) |
| `FORGECORP_DB_PATH` | SQLite database path (default `.forgecorp/forgecorp.db`) |
| `FREELLMAPI_BASE_URL` / `FREELLMAPI_API_KEY` | FreeLLMAPI router endpoint and key |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY` | Provider keys, injected router-side only |
| `GEMINI_LIVE_API_KEY` | Enables Gemini Live primary voice mode; absent uses `$0` fallback |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_IDS` | Telegram control and 1-tap approvals |
| `NTFY_TOPIC`, `NTFY_SERVER` | Push alerts (dry-run when topic is empty) |
| `METAMCP_URL`, `COMPOSIO_API_KEY`, `COMPOSIO_MCP_URL` | MetaMCP/Composio integration |
| `FORGECORP_A2A_TOKEN` | Bearer token for the remote A2A bridge |

Harness commands are overridable with `FORGECORP_<HARNESS>_ACP_CMD` (for example
`FORGECORP_OPENCODE_ACP_CMD="opencode acp"`). Live integrations (Telegram,
Gemini Live, ntfy, Composio, A2A worker) are optional; all tests and exit gates
run offline with dry-run transports.

## Architecture

```text
forgecorp/
├── cli.py                 # doctor | init | up | status | down | meet
├── deploy.py              # workspace init, profile artifacts, process launcher
├── core/
│   ├── db.py              # SQLite WAL schema, atomic checkout, leases, mail, cooldowns, audit chain
│   ├── contract.py        # Fixed Task Contract + 4-layer progressive recovery
│   ├── orchestrator.py    # heartbeat loop, verification gate, retries, harness handoff
│   ├── worktree.py        # integration branch, agent worktrees, lease guard, merge steward
│   └── policy.py          # directed comms, Policy-as-Code gates, budget caps
├── routing/
│   ├── ladder.py          # capability-tier ladder, sticky affinity, cooldowns
│   ├── secret_proxy.py    # dummy tokens, router-side key injection, redaction
│   └── schema_norm.py     # schema union flattening, 64-char tool names, 20 KiB trim
├── harnesses/
│   ├── acp_client.py      # unified ACP stdio client
│   ├── pi_sandbox.py      # bwrap / Docker runner for Pi/Instinct
│   └── a2a_worker.py      # authenticated remote worker bridge
├── memory/ace_playbook.py # helpful/harmful Reflector + 40-rule Curator
├── mcp_hub/
│   ├── internal_mcp.py    # agent_mail, file_lease, session_read, memory
│   └── metamcp_sync.py    # namespaces, Composio upstream, skills sync
├── interfaces/
│   ├── api.py             # FastAPI REST + WebSocket + PWA hosting
│   ├── voice_room.py      # single floor-control room, serialized TTS, barge-in
│   ├── meeting_compiler.py# bilingual transcript -> dependency-linked contracts
│   └── telegram_bot.py    # commands, approvals, ntfy alerts
web/                       # mobile-first PWA (vanilla JS, service worker)
skills/                    # SKILL.md library synced to MetaMCP namespaces
config/                    # roles.yaml, policies.yaml, profiles/
tests/                     # offline exit-gate test suites
```

### Fixed Task Contract and recovery layers

1. **Layer 1** — deterministic `task_contract.json`, at most 3,000 characters.
2. **Layer 2** — recovery package on resume (git status/diff + tool events),
   redacted and at most 12,000 characters.
3. **Layer 3** — `session_read` MCP tool, 8,000-character pages of raw events.
4. **Layer 4** — ~450-character handoff prompt telling the next harness to
   verify real repository state and continue.

#### Live integrations and real transports (Phase 2)

- **`.env` loading:** CLI and API load `.env` automatically (without
  overriding non-empty environment values). `forgecorp doctor` probes
  `FREELLMAPI_BASE_URL/v1/models` and prints a clear hint when the service is
  offline or the key is missing.
- **Real harnesses:** `opencode acp` is the primary ACP harness. When
  `codex-acp` is absent, Codex falls back to the real `codex exec --json` and
  `codex exec resume <thread> --json` interface (prompt on stdin, thread id
  captured from `thread.started`). `agy` resolves to `~/.local/bin/agy` before
  the mise shim and speaks ACP; `/opt/Antigravity/antigravity` is detected as a
  desktop app, not a CLI harness.
- **FreeLLMAPI router:** discovers live models from `/v1/models`, maps retired
  ids to live aliases (`auto:coding-tested`, `claude-sonnet-4-5`,
  `auto:coding-fast`), normalizes tool schemas (64-char names, flattened
  `anyOf`/`oneOf`), trims 20 KiB tool messages, keeps sticky channel affinity,
  and honors mixed-case `Retry-After` headers.
- **MCP transports:** internal MCP server works over JSON-RPC stdio and
  Streamable HTTP (`POST/GET /mcp` on the main API, or
  `python -m forgecorp.mcp_hub.internal_mcp --http`) plus legacy HTTP+SSE
  (`/sse`, `/messages`). Optional bearer auth via `FORGECORP_MCP_TOKEN`.
- **Async interfaces:** Telegram Bot API long polling, inline approve/reject
  buttons, `answerCallbackQuery`, voice-note `getFile` download; ntfy real
  POST with priority/tags/click/actions headers; Gemini Live
  `BidiGenerateContent` WebSocket client (16 kHz in / 24 kHz out, resumption
  handle) with the `$0` Groq Whisper + router floor moderator + Piper/Kokoro
  fallback; `/ws/boardroom` WebSocket for the PWA. `dry_run=True` is a
  test-only flag and the transport defaults are real.

### HTTP API

- `GET /api/health`, `GET /api/status`, `GET /api/roles`
- `GET /api/tasks`, `POST /api/tasks`, `GET /api/tasks/{id}`
- `GET /api/diffs`, `GET /api/worktrees`
- `GET /api/fleet`, `GET /api/cooldowns`, `GET /api/playbooks`, `GET /api/audit`
- `GET /api/voice/stack`, `POST /api/voice/transcribe` (raw audio body → text)
- `POST /api/meeting/compile` (LLM planner with deterministic fallback)
- `GET /api/approvals`, `GET /api/approvals/{id}`
- `POST /api/approvals/{id}/approve`, `POST /api/approvals/{id}/reject`
- `WS /ws/events` (hello + live audit events), `WS /ws/boardroom` (voice/text)
- `POST /mcp` Streamable HTTP MCP endpoint (also `GET /mcp`, `/sse`, `/messages`)
- `GET /` serves the PWA shell (`web/`)

### PWA views (`web/`)

1. **Board & Approvals** — Kanban columns (`READY`, `RUNNING`, `VERIFYING`,
   `NEEDS HUMAN`, `DONE`), role/model/harness pills, 1-tap Approve/Reject
   sprint cards, and a live WebSocket event stream.
2. **Boardroom** — speaker floor for `@CTO`, `@Backend`, `@Frontend`,
   `@Analyst`, `@QA`, push-to-talk microphone (MediaRecorder → `/api/voice/transcribe`
   → boardroom socket), bilingual transcript with RTL support, text command
   fallback, interrupt/barge-in, and “End meeting & compile sprint”.
3. **Fleet & Memory** — FreeLLMAPI and harness health, active `Retry-After`
   cooldowns, Git worktrees + diff, and per-role ACE playbook rules with
   helpful/harmful scores.

PWA assets: `manifest.json` (plus legacy `manifest.webmanifest`), `icon.svg`,
and `sw.js` app-shell service worker.

## Development and tests

```bash
uv run pytest                 # full suite (offline + live; live tests skip if a local service is offline)
uv run pytest -m "not live"   # offline/dry-run suite only
uv run pytest -m live -v      # real local FreeLLMAPI, opencode/codex/agy, live server
uv run python scripts/memory_bench.py --profile minimal-vps --limit-mb 1800

# Browser verification of the PWA (headless Chromium, 390x844 + desktop check)
uv run python -m uvicorn forgecorp.interfaces.api:create_app --factory --port 8787 &
node scripts/verify_pwa.mjs http://127.0.0.1:8787
```

Exit-gate coverage includes real SQLite concurrency, real Git worktrees and
hooks, real ACP stdio subprocesses, real pytest verification, the bilingual
meeting-to-tasks pipeline, an `init` + `up` smoke test that checks Profile A
RSS against the 1.8 GB budget, and live integration tests against the local
FreeLLMAPI router, `opencode acp`, `codex exec`/`resume`, `agy acp`, and a real
uvicorn server with WebSockets, PWA assets, and MCP HTTP. See
`VERIFICATION_SCORECARD.md` and `AUDIT_REPORT.md` for the honest status of each
subsystem.

## Security

- Never commit `.env`, keys, or credentials. The repository ships `.env.example`
  only.
- Official harness binaries and user-authorized sessions/API keys only; no OAuth
  token scraping or consumer-session proxying.
- `agy` soft-denials are detected from stderr even when the process exits `0`.
- `Pi / Instinct` must run inside `bwrap` or Docker (`harnesses/pi_sandbox.py`).
- Audit entries are hash-chained; policy approvals and decisions are replayable.

## Deferred to v1.1

- Nightly `GEPA` automated prompt evolution (v1.0 uses ACE playbooks).
- Full temporal knowledge graph (`Graphiti / Relate`); v1.0 uses SQLite FTS5 + ACE.
- A Go proxy layer (`Bifrost`); v1.0 uses FreeLLMAPI + the Python `routing/ladder.py`.

## License

MIT — see `LICENSE`.
