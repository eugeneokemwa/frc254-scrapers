# Lichess runner readiness report — 26 Dec 2026

Status of this audit: **DONE**
Status of a live run: **OWNER-DECISION** (not authorized, not dispatched)

Assignment read: runner `87427e9d99a18dce29cfe7ac0143f20577cbc347`, site handoff `fd73b74a6ffb2ce4faa3e2892321e430e7130229`.

## Refs

| Ref | Commit | State |
|---|---|---|
| `main` | `7bfe607bb74f0a1fdeac3e1893b4374e6c6774c8` | Manual-only (`workflow_dispatch`), `contents: read`. Still the old inventory: 6 events, 9 sources, Event 65 included |
| `ai-lichess-retire-event65-2026-12-23` | `3f2f5e8dfc2c43968970472f92f9f4b755bfea8a` | 1 commit ahead of `main`, 0 behind, not merged |

The assignment quotes the candidate as `3f2f5e8dfc2c43968970472f92f9f4b755bfea8`, which is 39 characters. The full ID is in the table.

## Inventory on the candidate

- PASS: 5 events (156, 175, 179, 187, 188) and 8 sources.
- PASS: Event 65 (`BPx1rzaB`) is absent from the manifest and from the pinned lists in the script.
- PENDING: Event 156 Beginner `VNCF1qiu` is still listed and unresolved. No replacement was guessed.

## Offline fixture tests

Command, run in exported copies of each commit with Python 3.13.5 (the workflow uses 3.12):

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_online_standings.py' -v

| Commit | Time (UTC) | Result |
|---|---|---|
| `7bfe607` (main) | 2026-12-26T05:05:38Z | PASS, 15 tests, exit 0 |
| `3f2f5e8` (candidate) | 2026-12-26T05:05:39Z | PASS, 15 tests, exit 0 |

The tests use stubs. They do not show that any Lichess source is live.

Evidence on the device: `/root/kiwi-evidence/runner-main-tests.log`, `/root/kiwi-evidence/runner-candidate-tests.log`.

## Blockers for a complete live run

1. `main` still has the 9-source inventory. The workflow run from `main` would include retired Event 65.
2. `VNCF1qiu` is unresolved and is still one of the 8 required sources. If it still fails, the candidate will also finish incomplete.
3. Both listed runs of this workflow, `50126131842` (17 Dec) and `50743737457` (21 Dec), ran on `7bfe607` and ended `7/9 sources complete; status=FAIL`. Their artifacts are partial and were not downloaded or used.

## Decisions for the owner

- Merge the Event 65 retirement candidate into `main`: PENDING APPROVAL.
- Event 156 Beginner: supply a verified source, or approve retiring it: OWNER-DECISION.
- Live dispatch, after both of the above: NOT STARTED.

No dispatch, inventory change, merge, deployment, site-data update or artifact intake was performed.
