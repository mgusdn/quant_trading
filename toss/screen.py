"""ISA/해외계좌용 종목 스크리닝.

backtest.py 에 이미 구현된 6개 전략(ma/ibs/combo/vbo/vote/portfolio)을 기본
파라미터로 돌려 종목별 최적 전략을 고르고, 그 전략에 대해 walk-forward 검증
(과최적화 점검)과 롤링 구간 스트레스테스트(일관성 점검)까지 한 번에 묶어서 반환한다.
새 지표·전략 로직은 여기서 추가하지 않는다 — backtest.py 함수만 그대로 가져다 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import backtest

# ISA 계좌는 국내 상장 종목·ETF만 매수 가능하다(해외주식 직접 매수 불가).
ISA_CANDIDATES: list[dict[str, str]] = [
    {"symbol": "069500", "name": "KODEX 200"},
    {"symbol": "091160", "name": "KODEX 반도체"},
    {"symbol": "305720", "name": "KODEX 2차전지산업"},
    {"symbol": "360750", "name": "TIGER 미국S&P500"},
    {"symbol": "133690", "name": "TIGER 미국나스닥100"},
]

# 해외계좌(ISA 아님)에서 직접 매수할 미국 상장 ETF 후보.
OVERSEAS_CANDIDATES: list[dict[str, str]] = [
    {"symbol": "SPY", "name": "SPDR S&P 500"},
    {"symbol": "QQQ", "name": "Invesco QQQ (나스닥100)"},
    {"symbol": "SOXX", "name": "iShares 반도체"},
    {"symbol": "XLK", "name": "Technology Select Sector SPDR"},
    {"symbol": "VIG", "name": "Vanguard 배당성장"},
]

ACCOUNT_CANDIDATES: dict[str, list[dict[str, str]]] = {
    "isa": ISA_CANDIDATES,
    "overseas": OVERSEAS_CANDIDATES,
}

DEFAULT_WATCHLIST_PATH = Path(__file__).resolve().parents[1] / "data" / "watchlist.json"


def load_watchlist_candidates(path: Path | str = DEFAULT_WATCHLIST_PATH) -> list[dict[str, str]]:
    """data/watchlist.json 을 ACCOUNT_CANDIDATES 와 같은 [{"symbol","name"}] 형태로 읽는다.

    파일이 없으면 빈 리스트(스크리닝 대상 없음으로 처리 — 사용자에게 관심종목을 먼저
    담아두라고 안내하는 건 호출부(main.py)의 몫).
    """
    path = Path(path)
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    return [{"symbol": i["symbol"], "name": i.get("name", i["symbol"])} for i in items]


def _best_strategy(
    symbol: str,
    candles: list[dict[str, Any]],
    metric: str,
    fee_bps: float,
    slippage_bps: float,
) -> tuple[str, backtest.BacktestResult] | None:
    """6개 전략을 기본 파라미터로 실행해 metric 기준 최고 전략을 고른다.

    캔들 부족 등으로 실행 자체가 안 되는 전략은 건너뛴다. 전부 실행 불가면 None.
    """
    scored: list[tuple[str, backtest.BacktestResult, float]] = []
    for key, runner in backtest.STRATEGY_RUNNERS.items():
        try:
            result = runner(symbol, candles, fee_bps=fee_bps, slippage_bps=slippage_bps)
        except ValueError:
            continue
        value = getattr(result, metric)
        scored.append((key, result, value if value is not None else float("-inf")))

    if not scored:
        return None
    scored.sort(key=lambda item: item[2], reverse=True)
    best_key, best_result, _ = scored[0]
    return best_key, best_result


def _validate_note(
    train: backtest.BacktestResult,
    test: backtest.BacktestResult | None,
) -> tuple[str, bool | None]:
    """walk-forward 학습/검증 결과를 사람이 읽을 문구 + 신뢰 가능 여부로 요약한다."""
    if test is None:
        return "검증 불가(데이터 부족)", None
    if train.total_return_pct <= 0:
        return "학습 구간 자체 부진(비교 무의미)", None
    if test.total_return_pct < train.total_return_pct * 0.5:
        return "⚠️과최적화 의심(갭 큼)", False
    return "양호(갭 작음)", True


def screen_symbol(
    symbol: str,
    candles: list[dict[str, Any]],
    *,
    name: str | None = None,
    metric: str = "sharpe_ratio",
    train_ratio: float = 0.7,
    window_days: int = 252,
    step_days: int = 126,
    fee_bps: float = 5.0,
    slippage_bps: float = 5.0,
) -> dict[str, Any]:
    """한 종목에 대해 최적 전략을 고르고 walk-forward 검증 + 롤링 구간 일관성까지 묶어서 반환.

    반환 필드: symbol, name, best_strategy, best_strategy_label, total_return_pct,
    cagr_pct, max_drawdown_pct, sharpe_ratio, validate_note, validate_ok,
    stress_win_rate_pct. 모든 전략이 캔들 부족으로 실행 불가하면 "error" 키만 채운 dict.
    """
    best = _best_strategy(symbol, candles, metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps)
    if best is None:
        return {
            "symbol": symbol, "name": name, "best_strategy": None,
            "error": "모든 전략이 캔들 부족으로 실행 불가",
        }
    strategy, result = best

    if strategy == "portfolio":
        validated = backtest.walk_forward_validate_portfolio(
            symbol, candles, train_ratio=train_ratio,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
    else:
        validated = backtest.walk_forward_validate_strategy(
            symbol, candles, strategy, train_ratio=train_ratio,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
    validate_note, validate_ok = _validate_note(validated["train_result"], validated["test_result"])

    try:
        stress = backtest.evaluate_strategy_windows(
            symbol, candles, window_days=window_days, step_days=step_days,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
            strategies={strategy: backtest.STRATEGY_RUNNERS[strategy]},
        )
        stress_row = stress["results"].get(strategy, {})
        stress_win_rate = stress_row.get("win_rate_pct")
    except ValueError:
        stress_win_rate = None

    return {
        "symbol": symbol,
        "name": name,
        "best_strategy": strategy,
        "best_strategy_label": backtest.STRATEGY_LABELS.get(strategy, strategy),
        "total_return_pct": result.total_return_pct,
        "cagr_pct": result.cagr_pct,
        "max_drawdown_pct": result.max_drawdown_pct,
        "sharpe_ratio": result.sharpe_ratio,
        "validate_note": validate_note,
        "validate_ok": validate_ok,
        "stress_win_rate_pct": stress_win_rate,
    }


def screen_universe(
    candles_by_symbol: dict[str, list[dict[str, Any]]],
    names: dict[str, str] | None = None,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """여러 종목을 screen_symbol 로 각각 평가하고, 샤프비율 기준 내림차순 정렬한다.

    샤프비율이 없는(=캔들 부족 등으로 계산 불가한) 종목은 뒤로 밀린다.
    """
    names = names or {}
    rows = [
        screen_symbol(symbol, candles, name=names.get(symbol), **kwargs)
        for symbol, candles in candles_by_symbol.items()
    ]

    def sort_key(row: dict[str, Any]) -> float:
        value = row.get("sharpe_ratio")
        return value if value is not None else float("-inf")

    rows.sort(key=sort_key, reverse=True)
    return rows
