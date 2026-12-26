# ForgeCorp

Open-source, self-hosted autonomous AI engineering company. ForgeCorp runs named
role personas (`@CTO`, `@Backend`, `@Frontend`, `@Analyst`, `@QA`) over multiple
coding-agent harnesses and keeps working through rate limits, quota exhaustion,
and long multi-step tasks.

- Single lightweight core: Python 3.12+, FastAPI, SQLite (WAL). No PostgreSQL,
  Redis, Matrix, or mandatory Docker for the `minimal-vps` profile.
- Smart failover: same-tier next-best model on HTTP 429, sticky channel affinity,
  authoritative `Retry-After` cooldowns.
- Zero-LLM-summarization handoff: Fixed Task Contract + 4-layer progressive
  context recovery across ACP harnesses.
- Team collaboration: dependency graph, git worktrees, advisory TTL file leases,
  Agent Mail, Policy-as-Code gates, ACE role playbooks.
- Mobile control: PWA Live Board, single-orchestrator Floor-Control voice room,
  bilingual meeting-to-tasks compiler, Telegram bot and ntfy alerts.

Full quickstart and deployment profiles are documented in the sections below;
they are completed in Milestone M5.

## Status

Under construction (v1.0). See `PROGRESS.md`.

## License

MIT — see `LICENSE`.
