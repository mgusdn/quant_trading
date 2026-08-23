#!/usr/bin/env python3
"""Deterministic, network-free multi-regime backtest evaluation.

The generated bars are synthetic and causal: each open is the previous close, and
the current OHLC values are derived only from the current step's configured return.
This is a regression benchmark, not evidence of expected real-market performance.
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from typing import Callable

from toss import backtest


FEE_BPS = 5.0
SLIPPAGE_BPS = 5.0

CostAwareRunner = Callable[..., backtest.BacktestResult]

COST_AWARE_RUNNERS: dict[str, CostAwareRunner] = {
    "ma": backtest.run_ma_crossover,
    "ibs": backtest.run_ibs,
    "combo": backtest.run_trend_meanrev_combo,
    "vbo": backtest.run_volatility_breakout,
    "vote": backtest.run_voting_ensemble,
}


def _returns(regime: str, days: int) -> list[float]:
    values: list[float] = []
    for i in range(days):
        cycle = math.sin(2 * math.pi * i / 21)
        slow_cycle = math.sin(2 * math.pi * i / 89)
        if regime == "up":
            daily = 0.0007 + 0.006 * cycle + 0.002 * slow_cycle
        elif regime == "down":
            daily = -0.0007 + 0.006 * cycle + 0.002 * slow_cycle
        elif regime == "sideways":
            daily = 0.007 * cycle + 0.003 * slow_cycle
        else:
            raise ValueError(f"unknown regime: {regime}")
        values.append(daily)
    return values


def _bars_from_returns(returns: list[float]) -> list[dict[str, object]]:
    bars: list[dict[str, object]] = []
    current = 100.0
    start = date(2020, 1, 1)
    for i, daily_return in enumerate(returns):
        open_price = current
        close_price = max(1.0, open_price * (1 + daily_return))
        # Exercise the full IBS range without using a future bar. The span is
        # widened as needed so the already-known current open remains inside it.
        ibs_target = 0.5 + 0.45 * math.sin(2 * math.pi * i / 13)
        upward_gap = max(0.0, close_price - open_price)
        downward_gap = max(0.0, open_price - close_price)
        span = max(
            close_price * 0.015,
            upward_gap / ibs_target if ibs_target else 0.0,
            downward_gap / (1 - ibs_target) if ibs_target < 1 else 0.0,
        ) * 1.01
        high_price = close_price + (1 - ibs_target) * span
        low_price = close_price - ibs_target * span
        bars.append({
            "timestamp": (start + timedelta(days=i)).isoformat(),
            "openPrice": open_price,
            "highPrice": high_price,
            "lowPrice": low_price,
            "closePrice": close_price,
            "volume": 100_000 + i,
        })
        current = close_price
    return bars


def build_cases() -> dict[str, list[dict[str, object]]]:
    cases = {
        f"{regime}_{days}": _bars_from_returns(_returns(regime, days))
        for regime in ("up", "down", "sideways")
        for days in (252, 756)
    }
    mixed_returns = (
        _returns("up", 252)
        + _returns("down", 252)
        + _returns("sideways", 252)
    )
    cases["mixed_756"] = _bars_from_returns(mixed_returns)
    return cases


def _metrics(result: backtest.BacktestResult) -> dict[str, float | int]:
    return {
        "return_pct": round(result.total_return_pct, 6),
        "max_drawdown_pct": round(result.max_drawdown_pct, 6),
        "trades": len(result.closed_trades),
    }


def evaluate() -> dict[str, object]:
    cases = build_cases()
    case_results: dict[str, dict[str, dict[str, object]]] = {}
    aggregates: dict[str, dict[str, float | int]] = {}

    for strategy, runner in COST_AWARE_RUNNERS.items():
        strategy_cases: dict[str, dict[str, object]] = {}
        no_cost_returns: list[float] = []
        cost_returns: list[float] = []
        cost_mdds: list[float] = []
        total_trades = 0
        positive_cost_cases = 0

        for case_name, candles in cases.items():
            no_cost = runner("SYNTH", candles, fee_bps=0, slippage_bps=0)
            with_cost = runner(
                "SYNTH", candles, fee_bps=FEE_BPS,
                slippage_bps=SLIPPAGE_BPS,
            )
            no_cost_metrics = _metrics(no_cost)
            cost_metrics = _metrics(with_cost)
            strategy_cases[case_name] = {
                "no_cost": no_cost_metrics,
                "with_cost": cost_metrics,
                "cost_drag_pct_points": round(
                    float(no_cost_metrics["return_pct"])
                    - float(cost_metrics["return_pct"]),
                    6,
                ),
            }
            no_cost_returns.append(float(no_cost_metrics["return_pct"]))
            cost_returns.append(float(cost_metrics["return_pct"]))
            cost_mdds.append(float(cost_metrics["max_drawdown_pct"]))
            total_trades += int(cost_metrics["trades"])
            positive_cost_cases += int(float(cost_metrics["return_pct"]) > 0)

        case_results[strategy] = strategy_cases
        aggregates[strategy] = {
            "mean_return_no_cost_pct": round(sum(no_cost_returns) / len(cases), 6),
            "mean_return_with_cost_pct": round(sum(cost_returns) / len(cases), 6),
            "total_cost_drag_pct_points": round(
                sum(a - b for a, b in zip(no_cost_returns, cost_returns)), 6,
            ),
            "worst_mdd_with_cost_pct": round(max(cost_mdds), 6),
            "total_trades_with_cost": total_trades,
            "positive_cases_with_cost": positive_cost_cases,
            "case_count": len(cases),
        }

    return {
        "schema_version": 1,
        "data": "deterministic synthetic causal OHLC",
        "costs": {"fee_bps_per_side": FEE_BPS, "slippage_bps_per_side": SLIPPAGE_BPS},
        "cases": {name: len(candles) for name, candles in cases.items()},
        "aggregates": aggregates,
        "case_results": case_results,
        "limitations": [
            "Synthetic data is a regression fixture, not expected-return evidence.",
            "Portfolio is excluded because its current API does not accept fees or slippage.",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, sort_keys=True))
