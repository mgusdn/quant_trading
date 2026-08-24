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

## Iteration 2 — deterministic multi-regime baseline

### Problem

The existing unit tests covered individual strategy mechanics but did not provide one repeatable baseline across multiple horizons, market regimes, and transaction-cost assumptions. The portfolio runner also cannot yet accept costs.

### Change

- Added `offline_evaluation.py`, using deterministic synthetic causal OHLC bars.
- Added 252- and 756-period uptrend, downtrend, and sideways cases plus a 756-period mixed-regime case.
- Evaluated the five cost-aware strategies twice: no costs and 5 bp fee + 5 bp slippage per side.
- Added fixture checks for chronology, OHLC validity, deterministic case coverage, and evaluation configuration.
- Excluded portfolio from this baseline until its API propagates costs to component strategies.

### Baseline aggregate results

All return figures below are arithmetic means across the seven fixed regression cases. They are test-fixture diagnostics, not expected real-world returns.

| Strategy | Mean return, no cost | Mean return, with cost | Worst MDD, with cost | Closed trades | Total cost drag | Positive cases |
|---|---:|---:|---:|---:|---:|---:|
| MA | -21.871628% | -25.126991% | 53.138272% | 160 | 22.787537%p | 0/7 |
| IBS | +1.001268% | -6.957550% | 31.662908% | 285 | 55.711724%p | 2/7 |
| Combo | -9.277287% | -10.322569% | 26.631721% | 46 | 7.316975%p | 0/7 |
| VBO | -79.738196% | -84.800916% | 97.743806% | 1,684 | 35.439040%p | 0/7 |
| Vote | -21.005187% | -24.467145% | 44.625459% | 164 | 24.233705%p | 0/7 |

### Evaluation

- `python test_mock.py`: all 33 mock tests passed.
- `python offline_evaluation.py`: completed without credentials or network access.
- Initial generated fixture failed adequacy review because IBS and combo never traded. The OHLC fixture was corrected within this iteration to exercise the full IBS range without looking at future bars, then the entire suite and evaluation were rerun.
- Decision: retain as the fixed regression baseline. Poor returns are intentionally not tuned away; they expose cost sensitivity and regime weakness.

### Limitations and leakage review

- Synthetic data cannot establish profitability or external validity.
- Every bar is generated in timestamp order from current/previous state only; no strategy receives a future field.
- VBO's extreme turnover and drawdown are retained as a diagnostic rather than optimized against this fixture.

## Iteration 3 — no automatic retries for order mutations

### Problem

The generic HTTP retry loop also covered order creation, modification, cancellation, and conditional-order mutations. If the broker accepted a request but its response was lost, retrying could duplicate or otherwise repeat an account mutation.

### Change

- Set the retry limit to zero for every non-GET normal-order or conditional-order path.
- Kept the existing retry behavior for read-only market/account requests.
- Added a mock 503 test proving that an explicitly enabled order request is attempted exactly once.

### Evaluation

- `python test_mock.py`: all 34 mock tests passed.
- `python offline_evaluation.py`: JSON-equivalent to the Iteration 2 baseline across all seven cases and five cost-aware strategies.
- Decision: retain. Execution ambiguity is reduced and all strategy metrics remain unchanged.

## Iteration 4 — cancellation confirmation parity

### Problem

The original `cancel` CLI sent an account mutation immediately, without the `--live` and interactive confirmation required by buy/sell. After Iteration 1's low-level gate it was safe but no longer usable through the CLI.

### Change

- Made cancellation a dry-run by default.
- Required both `cancel ... --live` and an exact interactive `y` before forwarding the low-level live-confirmed flag.
- Updated CLI documentation and added tests for dry-run, rejection, and confirmation paths.

### Evaluation

- `python test_mock.py`: all 35 mock tests passed.
- `python offline_evaluation.py`: JSON-equivalent to the fixed baseline.
- Decision: retain. Account-mutation confirmation is now consistent and strategy metrics are unchanged.

## Iteration 5 — portfolio transaction-cost propagation

### Problem

Portfolio backtests silently ignored `fee_bps`, `slippage_bps`, and `position_pct`, even though those options were exposed by the CLI and web API. This overstated portfolio performance and made its result incomparable with component strategies.

### Change

- Added fee, slippage, and position-size parameters to `run_portfolio()` with the existing zero-cost/full-position defaults.
- Propagated those parameters to every component strategy and recorded them on the portfolio result.
- Wired CLI and web backtest parameter builders to pass costs for portfolio runs.
- Added portfolio cost propagation to the fixed evaluator and a 100%-MA equivalence test.

### Evaluation

- `python test_mock.py`: all 36 mock tests passed.
- The five previously measured strategies remained exactly equal to the fixed baseline.
- Newly measurable portfolio aggregate across seven cases:
  - Mean return: `-15.141237%` without costs; `-17.394857%` with costs.
  - Worst cost-aware MDD: `28.175316%`.
  - Closed trades: `210`.
  - Total cost drag: `15.775339%p`.
  - Positive cost-aware cases: `0/7`.
- Decision: retain. It removes optimistic cost omission without tuning strategy parameters.

## Iteration 6 — same-bar transaction-cost accounting

### Problem

MA, IBS, combo, and vote recorded each bar's equity before executing that bar's trade. A last-bar exit could therefore omit its sell cost from final equity. Buy-and-hold always recorded a closing trade but omitted its final sell cost from equity.

### Test-first reproduction

- Added a flat-price buy-and-hold test with an exact expected round-trip-cost value.
- Added an MA test whose final-bar dead cross must make final equity equal the actual cost-adjusted sale proceeds.
- The new buy-and-hold test failed against the previous implementation, confirming the defect before the fix.

### Change

- Revalued the same bar immediately after any MA, IBS, combo, or vote entry/exit.
- Replaced buy-and-hold's final mark with the actual cost-adjusted liquidation proceeds.
- VBO was unchanged because it already records equity after its open/close actions.

### Evaluation

- `python test_mock.py`: all 38 mock tests passed after the fix.
- Fixed evaluator trade counts were unchanged in every strategy.
- Cost-aware mean return became slightly more conservative where the omitted last-bar cost occurred:

| Strategy | Before | After | Worst MDD before | Worst MDD after | Total cost drag before | Total cost drag after |
|---|---:|---:|---:|---:|---:|---:|
| MA | -25.126991% | -25.148409% | 53.138272% | 53.138272% | 22.787537%p | 22.937464%p |
| IBS | -6.957550% | -6.957550% | 31.662908% | 31.662840% | 55.711724%p | 55.711724%p |
| Combo | -10.322569% | -10.343950% | 26.631721% | 26.705089% | 7.316975%p | 7.466642%p |
| VBO | -84.800916% | -84.800916% | 97.743806% | 97.743806% | 35.439040%p | 35.439040%p |
| Vote | -24.467145% | -24.467145% | 44.625459% | 44.625459% | 24.233705%p | 24.233705%p |
| Portfolio | -17.394857% | -17.405548% | 28.175316% | 28.209592% | 15.775339%p | 15.850173%p |

- Decision: retain. Lower reported performance here is a correctness improvement, not a strategy regression.

## Iteration 7 — deduplicated walk-forward boundary

### Problem

Strategy runners deduplicated timestamps, but `split_train_test()` did not. Duplicate pagination-boundary candles could straddle the split and place the same timestamp in both training and validation data.

### Test-first reproduction and change

- Added a six-row fixture with one duplicate exactly at the 50% boundary.
- The test failed because timestamp `3` appeared in both partitions.
- Reused the canonical sorted deduplication helper before calculating the split index.

### Evaluation

- `python test_mock.py`: all 39 mock tests passed after the fix.
- `python offline_evaluation.py`: JSON-equivalent to Iteration 6 because the fixed benchmark has unique timestamps.
- Decision: retain. It closes a direct validation-leakage path without changing clean-data results.

## Iteration 8 — rejected VBO gap candidate

- A proposed regression test assumed that the current VBO target could be below the current open after a gap.
- Review showed that this implementation defines the target as current open plus a fraction of the previous range, so the target is necessarily at or above the current open.
- The candidate test was removed and no production change was made. This avoided changing valid behavior to satisfy an invalid fixture.

## Iteration 9 — MA signals execute at the next open

### Problem

MA crosses and close-based risk triggers were calculated from a bar's final close and filled at that exact close. In real use the close is not fully known until the bar is complete, so the assumption can introduce same-bar execution bias.

### Test-first reproduction and change

- Added a fixture where the post-signal next open differs sharply from the signal close; the old implementation failed by filling on the signal bar.
- Shifted cross, stop-loss, and take-profit decisions to use only the previous completed bar.
- Entries and exits now fill at the following bar's open, including gap risk.
- Regime permission is evaluated on the completed signal date, not the future execution date.

### Evaluation

- `python test_mock.py`: all 40 mock tests passed.
- Five non-MA aggregate results, including the default combo/vote portfolio, were unchanged.
- MA fixed-case comparison with costs:

| Case | Return before | Return after | MDD before | MDD after | Trades before | Trades after |
|---|---:|---:|---:|---:|---:|---:|
| Up 252 | -6.968215% | -6.968215% | 11.882030% | 11.793912% | 10 | 10 |
| Up 756 | -18.327765% | -18.246011% | 25.171231% | 25.096402% | 32 | 31 |
| Down 252 | -20.074587% | -20.074587% | 21.334323% | 21.334323% | 9 | 9 |
| Down 756 | -52.387838% | -52.387838% | 53.138272% | 53.138272% | 31 | 31 |
| Sideways 252 | -10.423249% | -10.423249% | 15.163746% | 15.163746% | 11 | 11 |
| Sideways 756 | -31.895082% | -31.826909% | 36.712076% | 36.712076% | 35 | 34 |
| Mixed 756 | -35.962125% | -35.962125% | 38.963470% | 38.963470% | 32 | 32 |

- Aggregate MA mean cost-aware return changed from `-25.148409%` to `-25.126991%`; trades fell from `160` to `158` because signals on the final bar can no longer receive an impossible future fill.
- Decision: retain for execution realism, not for the small return change.

## Iteration 10 — IBS signals execute at the next open

### Problem and test-first change

IBS used a completed bar's high, low, and close to generate a signal and filled at that same close. Existing trade-fixture assertions were extended to require entry and exit on the following timestamps; they failed before the implementation change.

- Shifted IBS decisions to the previous completed bar.
- Filled entry and exit at the current bar's open and evaluated regime permission on the signal date.
- Preserved mark-to-market at the current close after the open execution.

### Evaluation

- `python test_mock.py`: all 40 mock tests passed.
- Fixed-case returns and trade counts were unchanged because the synthetic fixture sets each open equal to the previous close.
- Cost-aware worst MDD moved from `31.662840%` to `31.662908%`; per-case MDD changes were below `0.001%p` except the 252-period cases (about `0.09%p`) due to more accurate timing of entry cost.
- All non-IBS aggregate outputs were unchanged.
- Decision: retain for removal of same-bar signal execution bias.
