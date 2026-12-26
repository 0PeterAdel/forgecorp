---
name: testing-verification
description: "Deterministic verification gates: a task closes only when acceptance commands exit 0."
---

# Testing & Verification

- An LLM claim of "done" never closes a task. Run every acceptance command.
- Treat exit code `0` as the only pass signal. Capture output tails for failures.
- Use real dependencies in acceptance tests; do not mock away core invariants.
- Keep tests deterministic: fixed inputs, no network, no ambient credentials.
- Route verification failures back to the owning worker with the error tail.
