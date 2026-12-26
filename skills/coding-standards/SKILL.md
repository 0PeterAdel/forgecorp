---
name: coding-standards
description: "Small, typed, test-covered changes that match repository conventions."
---

# Coding Standards

- Keep modules focused. One clear responsibility per file.
- Add type hints to public functions and validate inputs at boundaries.
- Explain *why* for non-obvious logic and invariants, not obvious syntax.
- Never commit secrets, `.env` files, or generated artifacts.
- Prefer explicit errors over silent fallbacks that hide failures.
- Add or update tests for changed behavior. Run the repository's test command.
