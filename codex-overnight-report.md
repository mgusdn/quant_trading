# Codex Overnight Improvement Report

## Scope and hard safety constraints

- Work branch: `codex-overnight`
- Worktree: isolated from the running development servers
- Real credentials: absent from this worktree
- External broker/account calls: prohibited
- Live buy/sell, deployment, server restart, and branch merge: prohibited
- Evaluation rule: retain only changes supported by deterministic offline tests and multi-regime evaluation; never select only for headline return

## Repository baseline

- The supplied directory was not a Git repository. Its non-secret project files were captured as commit `8ccf126` on `main` before this branch was created.
- `.env` and `.env.example` were excluded from the baseline and this worktree.
- The original working directory and its already-running FastAPI/Vite processes were not modified or restarted.

## Iteration 1 — default-deny order mutation gate

### Problem

The CLI required `--live` plus `y`, but `order.create_market_order()`, `order.cancel_order()`, and `TossClient.post()` could bypass that UI confirmation. Non-GET order requests also shared the general retry path.

### Change

- Added a transport-level default-deny gate for normal and conditional order mutation paths.
- Both an explicit call-site confirmation and a dedicated process environment confirmation are required before an order mutation can reach token issuance or the network.
- Wired the confirmed CLI buy/sell path through the new call-site flag.
- Added coverage for order creation, cancellation, and direct HTTP-client bypass attempts.

### Evaluation

- Command: `python test_mock.py`, with all Toss credential and live-trading variables removed from the process environment.
- Result: all 32 mock tests passed.
- Network safety: all broker interactions in the test are mocked; the new default-deny tests fail before token issuance or any request.
- Representative existing backtest checks remained unchanged:
  - MA round trip: return `+25.74%`, 1 closed trade, MDD `2.31%`.
  - MA with fees and slippage: `+24.99%` versus `+25.74%` without costs.
  - Portfolio synthetic test: return `+26.81%`.
- Decision: retain. The change reduces execution risk without changing strategy or backtest calculations.

### Remaining risk

- Once explicitly enabled, order POST requests still inherit generic retry behavior; this must be separated before live trading can be considered robust.
- CLI cancellation has no interactive confirmation yet, although the new environment gate blocks it by default.

