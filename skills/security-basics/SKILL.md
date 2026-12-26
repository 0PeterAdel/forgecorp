---
name: security-basics
description: "Secret isolation, least privilege, and safe untrusted-input handling."
---

# Security Basics

- Agent processes receive dummy `fc-local-*` tokens, never real API keys.
- Resolve real keys only inside the router/proxy layer and redact logs.
- Do not scrape or proxy consumer OAuth sessions; use official CLIs or APIs.
- Run sandbox-less harnesses (Pi/Instinct) inside `bwrap` or Docker, not on the host.
- Validate inputs, parameterize SQL, and apply bounded timeouts to external calls.
- Escalate leaked credentials for revocation and rotation.
