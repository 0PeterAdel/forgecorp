# ForgeCorp v1.0 — Live Verification Scorecard (Phase 2)

Evidence collected on this machine on 2026-12-26. Every line names what was
actually run.

| Subsystem | Status | Evidence / remaining action |
| --- | --- | --- |
| FreeLLMAPI router (`routing/ladder.py`) | **LIVE-VERIFIED** | `GET /v1/models` returned 378 models; real chat completion via `CapabilityRouter.complete` returned HTTP 200 on `freellmapi:opencode:freellmapi/auto:coding-tested`; sticky affinity, audit chain, cooldowns and tool normalization covered by tests. |
| `doctor` detection | **LIVE-VERIFIED** | `uv run forgecorp doctor`: opencode v2.6.7, codex-cli 0.180.0, agy 1.6.4 via `~/.local/bin/agy` (shim avoided), Antigravity desktop 44.9.1 at `/opt/Antigravity/antigravity`, claude 2.1.358, docker, bwrap, uv; `FreeLLMAPI: live (378 models)`. |
| OpenCode ACP harness | **LIVE-VERIFIED** | Real `opencode acp` JSON-RPC via `Orchestrator`: created `hello.py` in a temp git repo; verification gate ran real `pytest` → exit 0; task `done`, 0 retries. `tests/test_live_integration.py::test_live_opencode_acp_writes_file_and_passes_verification_gate` passed. |
| Codex CLI | **LIVE-VERIFIED** | `codex-acp` is not installed; real fallback `codex exec --json` returned `PONG` and thread id, and `codex exec resume <thread> --json` returned `AGAIN`. `test_live_codex_exec_fallback_session` passed. |
| agy ACP | **LIVE-VERIFIED (handshake)** | Real binary `~/.local/bin/agy acp` returns ACP `initialize` with `protocolVersion: 1` and `agentCapabilities`. Full authenticated prompt not run. Live handshake test passes. |
| Claude Code | **REAL CODE · AWAITING CREDENTIALS** | `claude` 2.1.358 detected; `claude-agent-acp` adapter is not installed on this host, so the `claude` ladder entries need the user's adapter/login. |
| FreeLLMAPI Rerouting + Retry-After | **LIVE-VERIFIED** | Sticky channel kept; 429 `Retry-After` parsing verified case-insensitively; live router test asserts cooldown/audit. |
| MCP internal server (stdio) | **LIVE-VERIFIED** | Real subprocess JSON-RPC test (`tests/test_internal_mcp.py`) passes. |
| MCP Streamable HTTP / SSE | **LIVE-VERIFIED** | Live uvicorn `/mcp` `initialize` + `tools/list` in `test_live_server_websocket_pwa_and_meeting_dispatch_flow`; batch/202/SSE/auth covered offline. |
| Meeting compiler (deterministic) | **LIVE-VERIFIED** | Bilingual tests + live API compile → approve → tasks flow (2 tasks materialized). |
| Meeting compiler LLM planner | **LIVE-VERIFIED** | Manual live probe with real router: `compiled_by: "llm"`, tasks `[backend/build, qa/test]`, 39.7 s; strict Pydantic validation and deterministic fallback unit-tested. |
| Boardroom WebSocket `/ws/boardroom` | **LIVE-VERIFIED** | Real browser + live server handshake; hello with 5 personas; text turn produced human + persona bubbles; end-meeting compiles sprint card. |
| Boardroom LLM floor coordinator | **REAL CODE · LIVE ROUTER CALLED; JSON PARSE FALLBACK OBSERVED** | Real router call executed; `auto:coding-tested` sometimes uses its token budget on reasoning instead of JSON, so the deterministic fallback replied. Increase `FORGECORP_FLOOR_TIMEOUT` or use a JSON-strict model for production stability. |
| Gemini Live (primary voice) | **REAL CODE · AWAITING CREDENTIALS** | `GEMINI_LIVE_API_KEY` is not set on this host. `BidiGenerateContent` client (16 kHz PCM in / 24 kHz PCM out, resumption handle) unit-tested with a fake socket. |
| Groq Whisper / Piper / Kokoro ($0 voice) | **REAL CODE · AWAITING CREDENTIALS** | `GROQ_API_KEY`, `KOKORO_URL`, and `piper` binary/model are not configured. Multipart ASR and TTS HTTP clients unit-tested with mock transports; Piper subprocess path implemented. |
| Telegram Bot API | **REAL CODE · AWAITING CREDENTIALS** | No `TELEGRAM_BOT_TOKEN` in `.env`. Real long polling, inline keyboard, `answerCallbackQuery`, `getFile` voice download, and sendMessage verified against a mock HTTP transport. |
| ntfy push | **REAL CODE · AWAITING CREDENTIALS** | No `NTFY_TOPIC`. Real POST with `Title`, `Priority`, `Tags`, `Actions`, `Click`, bearer token tested against mock HTTP; unconfigured state returns `ntfy_not_configured`. |
| Mobile PWA (`web/`) | **LIVE-VERIFIED** | Headless Chromium via Playwright at 390×844: zero console errors, zero page errors, zero failed requests/HTTP errors, 0 px horizontal overflow, `/ws/events` + `/ws/boardroom` connected, 3 views rendered, desktop sidebar shown / bottom nav hidden; screenshots reviewed. |
| `forgecorp` FastAPI server | **LIVE-VERIFIED** | Real uvicorn boot in `test_live_server_websocket_pwa_and_meeting_dispatch_flow`; all PWA assets 200; Meeting → Tasks → Approve → Dispatch flow passed. |
| SQLite / worktrees / ACE / policy | **LIVE-VERIFIED** | Existing real-git real-SQLite integration tests remain green (121 total with live). |
| Profile A RAM budget | **LIVE-VERIFIED** | `uv run python scripts/memory_bench.py --profile minimal-vps --limit-mb 1800` → PASS, idle 58.5 MB, active 60.6 MB (budget 1800 MB). |
| Live runtime credentials (Telegram/ntfy/Gemini/Groq/Kokoro/Piper) | **REAL CODE · AWAITING CREDENTIALS** | Add keys to `.env`; no code changes needed. |
| `agy` full prompt, Claude ACP prompts | **BLOCKED / NOT RUN** | Needs authenticated provider sessions for agy and `claude-agent-acp` installation for Claude. Fix: login with the official CLI, install the adapter, then run `uv run pytest -m live -v`. |
| Remote PR / CI / merge | **BLOCKED** | Repository has no remote configured; local commits only. Push/PR/review/CI `NOT VERIFIED`. |

## Commands run

```bash
uv run forgecorp doctor
uv run pytest -m live -v
uv run pytest
uv run python scripts/memory_bench.py --profile minimal-vps --limit-mb 1800
node scripts/verify_pwa.mjs http://127.0.0.1:8791
```
