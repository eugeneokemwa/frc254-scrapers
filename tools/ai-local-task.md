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
