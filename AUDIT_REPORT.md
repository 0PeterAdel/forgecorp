# ForgeCorp v1.0 — Phase 2 Staff Engineer Audit

Date: 2026-12-26. Scope: every file under `forgecorp/` and `web/` versus the real
local binaries and services on this machine.

## Machine probes (facts, not assumptions)

| Probe | Result |
| --- | --- |
| `opencode v2.6.7 acp` | Real ACP JSON-RPC server. `initialize` → protocolVersion 1; `session/new` → sessionId; `session/prompt` streams `session/update` and returns `PONG` through the local FreeLLMAPI provider. |
| `codex-cli 0.180.0` | No `codex-acp` binary installed. Real fallback is `codex exec --json` (thread.started / item.completed / turn.completed), logged in via ChatGPT. `codex exec resume` exists. Requires stdin closed (`-`) or it waits for stdin. |
| `agy` | PATH shim is a mise installer that hangs/downloads. Real binary is `~/.local/bin/agy` v1.6.4 (ELF) and has an `acp` subcommand (`agy --help` lists `acp`). `/opt/Antigravity/antigravity` is the Electron desktop app (`version` file only, not a CLI harness). |
| `claude` | Claude Code CLI 2.1.358 present; no `claude-agent-acp` adapter installed. |
| FreeLLMAPI `127.0.0.1:3001` | Docker container; `/v1/models` returns 378 models when authenticated. API key is stored inside the user's `~/.config/opencode/opencode.json` provider config, not in the container env. Real chat completions work with `auto:coding-tested` and `claude-sonnet-4-5`; `auto`/`gemini-3.8-flash` returned 502/empty (upstream-dependent). |
| Web assets | `web/` is served and asserted over HTTP, but never rendered in a browser. No real boardroom WebSocket. |
| Playwright | CLI 1.66.1 and cached Chromium browsers exist under `~/.cache/ms-playwright`; not wired into the repo. |

## Gaps found (ordered by severity)

### P0 — broken or fake production paths

1. **`forgecorp/routing/ladder.py` sent virtual model names** (`freellmapi/strong-coder`, `expert-reasoner`, `standard-*`) that do not exist in FreeLLMAPI's 378-model catalog. No `/v1/models` discovery, no dynamic model/tier resolution, and tool schemas were sent un-normalized (64-char cap, `anyOf`/`oneOf` flattening, 20 KiB tool-output cap were only used by MCP, not by the router).
2. **`Retry-After` header lookup was case-sensitive** (`response.headers.get("retry-after") or ...`), so mixed-case dicts from other transports could miss authoritative cooldowns.
3. **`forgecorp/harnesses/acp_client.py` assumed `codex acp`**, which does not exist on this machine. Codex needs a real `codex exec --json` / `codex exec resume --json` session implementation. `agy` resolved through the hanging mise shim instead of the real binary. Stdout EOF errors omitted stderr diagnostics, and there was no `session/cancel`.
4. **`forgecorp/interfaces/api.py` always created `TelegramBot(dry_run=True)` and `NtfyNotifier(dry_run=True)`**, even in production. `dry_run` was the default rather than a test-only flag.
5. **`forgecorp/interfaces/telegram_bot.py` had no long polling, no `answerCallbackQuery`, no voice-note download hook, and no ntfy `Actions` header.** `NtfyNotifier.send` was a single POST without actions/token support.
6. **`forgecorp/interfaces/voice_room.py` had no real audio transport.** No WebSocket session, no Gemini Live `BidiGenerateContent` client, no Groq Whisper multipart ASR, no Piper/Kokoro TTS, and `DryRunTTS` was the default for any `VoiceRoom()`.
7. **`forgecorp/interfaces/meeting_compiler.py` had no LLM planner implementation.** Only a sync hook existed; the API always used the deterministic regex parser.
8. **`forgecorp/mcp_hub/internal_mcp.py` was stdio-only.** No Streamable HTTP / SSE transport, no bearer auth, no protocol-version negotiation, so remote HTTP MCP clients cannot connect.
9. **`forgecorp/cli.py doctor`** did not detect `/opt/Antigravity/antigravity` or `~/.local/bin/agy`, did not probe FreeLLMAPI, and had no `.env` loader.
10. **`forgecorp/` never loaded `.env`**, so `FORGECORP_*`/provider keys put in `.env` were ignored by CLI, API, and router.

### P1 — weak or incomplete surfaces

11. **`web/`** was a 4-tab static list with no Boardroom, no live event feed, no Fleet & Memory view, no PWA `manifest.json`, and no real boardroom WebSocket. Styling used indigo gradients rather than the required slate/snow/ice-cyan/emerald palette.
12. **`forgecorp/interfaces/api.py` lacked** fleet/health, cooldown, worktree, playbook, audit, and voice-stack endpoints needed by the upgraded PWA.
13. **No live integration test suite.** All 103 tests were offline or used fake harnesses.

### P2 — verified as acceptable

- SQLite WAL, atomic checkout, lease TTLs, audit hash chain (`core/db.py`).
- Worktree merge steward, pre-commit lease guard, policy gates (`core/worktree.py`, `core/policy.py`).
- Orchestrator verification gate, retry/switch caps, contract handoff (`core/orchestrator.py`).
- Secret isolation (`routing/secret_proxy.py`) and schema normalizer unit logic (`routing/schema_norm.py`).

## Fix plan (executed in commit order)

1. `fix(harness)`: `.env` loader, real `doctor` detection (agy path, `/opt/Antigravity`, FreeLLMAPI probe), real `opencode acp` hardening, `codex exec --json`/`resume --json` session, real FreeLLMAPI model discovery + normalization + retry-after case fix, MCP Streamable HTTP/SSE.
2. `feat(interfaces)`: real Telegram long-polling/buttons/answerCallback/voice hook + ntfy Actions, real Gemini Live + Groq Whisper + Piper/Kokoro + LLM floor coordinator + boardroom WebSocket, LLM-backed meeting planner with Pydantic validation and deterministic fallback.
3. `feat(web)`: slate/snow mobile-first PWA with Board & Approvals, Boardroom, Fleet & Memory, real `manifest.json`, SVG icon, service worker, Playwright viewport verification.
4. `test(live)`: `tests/test_live_integration.py` (FreeLLMAPI completion through router, real `opencode`/`codex` verification gate, live API + WebSocket + PWA asset flow), memory benchmark, README/scorecard.
