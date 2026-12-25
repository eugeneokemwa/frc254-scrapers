# Local-AI runner task assignment — 24 Dec 2026

Read the site handoff branch `ai-lichess-standings-2026-12-12` first. This runner channel is for readiness evidence only.

## Assigned task

1. Verify `main` and the candidate history:
   - `main` remains the reviewed manual-only, read-only runner.
   - Event 65 source retirement is present only on candidate branch `ai-lichess-retire-event65-2026-12-23` at `3f2f5e8dfc2c43968970472f92f9f4b755bfea8`.
   - The revised inventory has 5 events and 8 sources.
   - Event 156 Beginner `VNCF1qiu` remains pending.
2. Run offline/fixture tests only, if available, and record exact results.
3. Do not dispatch a live workflow, alter the inventory, guess source IDs, process partial artifacts, merge the candidate, or update the site.
4. Publish a concise report with commit IDs, test output, blockers, and `DONE`, `BLOCKED`, or `OWNER-DECISION` status through this branch and reference it in the site handoff ledger.

The approved workspace quarantine is a separate Termux task and must not be performed in this repository.

## Final continuation — 25 Dec 2026
Start from the scheduled remote handoff and complete this task now; do not ask the owner for another confirmation.

- Verify `main` and candidate commit `3f2f5e8dfc2c43968970472f92f9f4b755bfea8`.
- Confirm the revised inventory is exactly 5 events and 8 sources, Event 65 is retired, and Event 156 Beginner `VNCF1qiu` remains pending.
- Run offline/fixture tests only and record exact commands and results.
- Publish a readiness report with commit IDs, timestamps, evidence paths, blockers, and explicit `DONE`, `BLOCKED`, or `OWNER-DECISION` status.
- Reference the report in the site handoff ledger.

Do not dispatch live Lichess, change inventory, guess IDs, process partial artifacts, merge, deploy, or update site data.
