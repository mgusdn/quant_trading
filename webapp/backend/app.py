"""toss_bot 웹 대시보드 백엔드 (FastAPI).

로컬 전용 도구예요 — 인증 없이 localhost 에서만 띄우는 걸 전제로 만들었어요.
실행: `python app.py` (또는 `uvicorn app:app --reload --port 8000`)

⚠️ 실제 주문(매수/매도) 엔드포인트는 의도적으로 없어요. 이 서버는 조회·백테스트·미리보기만
제공하고, 실주문은 여전히 `python main.py trade ... --live` 로만 가능해요 (안전장치).
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

# toss_bot/ 을 sys.path 에 추가해 `from toss import ...` 가 실행 위치와 무관하게 되도록
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import watchlist_store  # noqa: E402
from toss import TossClient, account, backtest, cache, market, order  # noqa: E402
from toss.client import TossApiError  # noqa: E402

app = FastAPI(title="toss_bot 대시보드 API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_client: TossClient | None = None


def get_client() -> TossClient:
    """TossClient 는 토큰을 캐시하므로, 요청마다 새로 만들지 않고 하나를 재사용한다."""
    global _client
    if _client is None:
        _client = TossClient()
    return _client


def api_error(e: Exception) -> HTTPException:
    if isinstance(e, TossApiError):
        return HTTPException(status_code=502, detail=str(e))
    if isinstance(e, (ValueError, RuntimeError)):
        return HTTPException(status_code=400, detail=str(e))
    return HTTPException(status_code=500, detail=str(e))


# ── 직렬화 헬퍼 ──────────────────────────────────────────────────────────

def serialize_trade(t: backtest.Trade) -> dict[str, Any]:
    return {
        "entry_time": t.entry_time,
        "entry_price": t.entry_price,
        "exit_time": t.exit_time,
        "exit_price": t.exit_price,
        "exit_reason": t.exit_reason,
        "return_pct": t.return_pct,
    }


def serialize_result(r: backtest.BacktestResult) -> dict[str, Any]:
    return {
        "symbol": r.symbol,
        "strategy": r.strategy,
        "strategy_label": backtest.STRATEGY_LABELS.get(r.strategy, r.strategy),
        "short_window": r.short_window,
        "long_window": r.long_window,
        "start_capital": r.start_capital,
        "equity_curve": r.equity_curve,
        "trades": [serialize_trade(t) for t in r.trades],
        "correlations": r.correlations,
        "metrics": {
            "total_return_pct": r.total_return_pct,
            "cagr_pct": r.cagr_pct,
            "max_drawdown_pct": r.max_drawdown_pct,
            "sharpe_ratio": r.sharpe_ratio,
            "win_rate_pct": r.win_rate_pct,
            "profit_factor": r.profit_factor,
            "avg_win_pct": r.avg_win_pct,
            "avg_loss_pct": r.avg_loss_pct,
            "trade_count": len(r.closed_trades),
            "open_trade_count": len(r.trades) - len(r.closed_trades),
        },
    }


STRATEGY_MIN_COUNT = {"combo": 400, "vote": 400, "portfolio": 400}
REGIME_SUPPORTED_STRATEGIES = {"ma", "ibs", "combo", "vbo", "vote"}


def parse_allocations(raw: str) -> dict[str, float]:
    allocations: dict[str, float] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"'전략:비중' 형식이어야 해요 (예: combo:0.5): '{part}'")
        key, _, weight = part.partition(":")
        allocations[key.strip()] = float(weight)
    return allocations


def build_strategy_kwargs(strategy: str, p: dict[str, Any]) -> dict[str, Any]:
    common = dict(fee_bps=p["fee_bps"], slippage_bps=p["slippage_bps"],
                  position_pct=p["position_pct"])
    if strategy == "portfolio":
        return {**common, "allocations": parse_allocations(p["allocations"])}
    if strategy == "ma":
        return {**common, "short_window": p["short"], "long_window": p["long"],
                "stop_loss_pct": p["stop_loss"], "take_profit_pct": p["take_profit"]}
    if strategy == "ibs":
        return {**common, "buy_threshold": p["ibs_buy"], "sell_threshold": p["ibs_sell"]}
    if strategy == "combo":
        return {**common, "ma_filter": p["ma_filter"], "rsi_period": p["rsi_period"],
                "rsi_buy": p["rsi_buy"], "rsi_sell": p["rsi_sell"],
                "ibs_buy": p["combo_ibs_buy"], "max_hold_days": p["max_hold_days"],
                "stop_loss_pct": p["combo_stop_loss"]}
    if strategy == "vbo":
        return {**common, "k": p["k"]}
    if strategy == "vote":
        return {**common, "min_votes": p["min_votes"],
                "ma_short": p["vote_ma_short"], "ma_long": p["vote_ma_long"],
                "macd_fast": p["macd_fast"], "macd_slow": p["macd_slow"],
                "macd_signal": p["macd_signal"],
                "donchian_entry": p["donchian_entry"], "donchian_exit": p["donchian_exit"]}
    raise ValueError(f"알 수 없는 전략: {strategy}")


def build_runner(
    strategy: str, p: dict[str, Any], client: TossClient,
) -> tuple[Callable[..., backtest.BacktestResult], dict[str, bool] | None]:
    """레짐 필터를 적용한 러너와, 적용했다면 그 필터 맵(날짜→매수허용여부)을 함께 반환한다.

    필터 맵은 커버리지 계산용 — 지수 데이터가 빈약해서 필터가 사실상 대부분의 날에
    "통과(매수 허용)"로만 작동했는데도 화면에는 아무 표시가 없는 걸 막기 위함이다.
    """
    runner = backtest.STRATEGY_RUNNERS[strategy]
    if not p.get("regime_index"):
        return runner, None
    if strategy not in REGIME_SUPPORTED_STRATEGIES:
        raise ValueError(
            f"'{strategy}' 전략은 regime_index 를 지원하지 않아요 "
            f"(지원: {', '.join(sorted(REGIME_SUPPORTED_STRATEGIES))})."
        )
    index_candles = market.get_all_index_candles(
        client, p["regime_index"], interval="1d",
        limit=max(p["count"], p["regime_ma_period"] + 50),
    )
    filter_map = backtest.build_regime_filter(index_candles, ma_period=p["regime_ma_period"])
    runner = backtest.apply_index_regime_filter(
        runner, index_candles, ma_period=p["regime_ma_period"],
    )
    return runner, filter_map


# ── 시세/캔들 ────────────────────────────────────────────────────────────

@app.get("/api/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/candles")
def api_candles(symbol: str, interval: str = "1d", count: int = 300) -> dict[str, Any]:
    try:
        client = get_client()
        candles = market.get_all_candles(client, symbol, interval=interval, limit=count)
        return {"symbol": symbol, "candles": candles}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 계좌 ────────────────────────────────────────────────────────────────

@app.get("/api/accounts")
def api_accounts() -> dict[str, Any]:
    try:
        return {"accounts": account.get_accounts(get_client())}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/holdings")
def api_holdings(symbol: Optional[str] = None) -> dict[str, Any]:
    try:
        return account.get_holdings(get_client(), symbol=symbol)
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/buying-power")
def api_buying_power() -> dict[str, Any]:
    try:
        client = get_client()
        return {
            "KRW": order.get_buying_power(client, "KRW"),
            "USD": order.get_buying_power(client, "USD"),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 신호 + 미리보기(실주문 없음) ───────────────────────────────────────────

@app.get("/api/signal")
def api_signal(symbol: str, short: int = 5, long: int = 20) -> dict[str, Any]:
    try:
        client = get_client()
        candles = market.get_all_candles(client, symbol, interval="1d",
                                          limit=max(long * 3, 100))
        sig = backtest.latest_signal(candles, short, long)

        # 차트용: 왜 이 신호가 나왔는지 눈으로 보여주려고 종가+두 이평선을 같이 내려준다.
        by_ts: dict[str, float] = {}
        for c in candles:
            by_ts[str(c.get("timestamp", ""))] = float(c["closePrice"])
        dates = sorted(by_ts)
        closes = [by_ts[d] for d in dates]
        short_ma = backtest.sma(closes, short)
        long_ma = backtest.sma(closes, long)

        return {
            "symbol": symbol, "signal": sig, "short": short, "long": long,
            "dates": dates, "closes": closes, "short_ma": short_ma, "long_ma": long_ma,
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/preview-order")
def api_preview_order(symbol: str, side: str) -> dict[str, Any]:
    """실제 주문은 절대 내지 않는다 — 미리보기 계산만. side: BUY 또는 SELL."""
    side_upper = side.upper()
    if side_upper not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="side 는 BUY 또는 SELL 이어야 해요.")
    try:
        return order.preview_market_order(get_client(), symbol, side_upper)  # type: ignore[arg-type]
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 백테스트 ────────────────────────────────────────────────────────────

@app.get("/api/backtest")
def api_backtest(
    symbol: str,
    strategy: str = Query("ma", pattern="^(ma|ibs|combo|vbo|vote|portfolio)$"),
    count: int = 300,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    no_benchmark: bool = False,
    short: int = 5,
    long: int = 20,
    stop_loss: Optional[float] = None,
    take_profit: Optional[float] = None,
    ibs_buy: float = 0.2,
    ibs_sell: float = 0.8,
    ma_filter: int = 200,
    rsi_period: int = 2,
    rsi_buy: float = 10.0,
    rsi_sell: float = 70.0,
    combo_ibs_buy: float = 0.2,
    max_hold_days: int = 5,
    combo_stop_loss: float = -4.0,
    k: float = 0.5,
    min_votes: int = 2,
    vote_ma_short: int = 5,
    vote_ma_long: int = 20,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    donchian_entry: int = 20,
    donchian_exit: int = 10,
    allocations: str = "combo:0.5,vote:0.5",
    regime_index: Optional[str] = None,
    regime_ma_period: int = 200,
) -> dict[str, Any]:
    p = dict(locals())
    try:
        client = get_client()
        eff_count = max(count, STRATEGY_MIN_COUNT.get(strategy, 0))
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        runner, regime_filter_map = build_runner(strategy, p, client)
        result = runner(symbol, candles, **build_strategy_kwargs(strategy, p))

        out: dict[str, Any] = {
            "result": serialize_result(result),
            "candle_count": len(candles),
            "requested_count": eff_count,
        }
        if regime_filter_map is not None:
            dates = {str(c.get("timestamp", ""))[:10] for c in candles}
            covered = sum(1 for d in dates if d in regime_filter_map)
            total = len(dates)
            out["regime_coverage"] = {
                "index": regime_index,
                "total_days": total,
                "covered_days": covered,
                "coverage_pct": round(covered / total * 100, 1) if total else 0.0,
            }
        if not no_benchmark:
            bench = backtest.run_buy_and_hold(symbol, candles, fee_bps=fee_bps,
                                               slippage_bps=slippage_bps)
            out["benchmark"] = serialize_result(bench)
        return out
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/compare")
def api_compare(symbol: str, count: int = 400) -> dict[str, Any]:
    try:
        client = get_client()
        eff_count = max(count, max(STRATEGY_MIN_COUNT.values()))
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)

        results = []
        bench = backtest.run_buy_and_hold(symbol, candles)
        results.append(serialize_result(bench))
        for key, runner in backtest.STRATEGY_RUNNERS.items():
            try:
                results.append(serialize_result(runner(symbol, candles)))
            except ValueError as e:
                results.append({"strategy": key,
                                 "strategy_label": backtest.STRATEGY_LABELS[key],
                                 "error": str(e)})
        return {"symbol": symbol, "candle_count": len(candles), "results": results}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/optimize")
def api_optimize(
    symbol: str,
    count: int = 300,
    short_min: int = 3,
    short_max: int = 13,
    long_min: int = 15,
    long_max: int = 60,
    step: int = 2,
    metric: str = Query("total_return_pct",
                         pattern="^(total_return_pct|sharpe_ratio|cagr_pct)$"),
    top: int = 10,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    try:
        client = get_client()
        candles = market.get_all_candles(client, symbol, interval="1d", limit=count)
        ranked = backtest.optimize_ma_crossover(
            symbol, candles,
            short_windows=list(range(short_min, short_max + 1, step)),
            long_windows=list(range(long_min, long_max + 1, step)),
            metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        top_ranked = [
            {"short_window": s, "long_window": l, "result": serialize_result(r)}
            for s, l, r in ranked[:top]
        ]
        return {"symbol": symbol, "candle_count": len(candles), "metric": metric,
                "ranked": top_ranked}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/optimize-robust")
def api_optimize_robust(
    symbol: str,
    count: int = 1000,
    short_min: int = 3,
    short_max: int = 13,
    long_min: int = 15,
    long_max: int = 60,
    step: int = 2,
    window_days: int = 252,
    step_days: int = 126,
    metric: str = Query("win_rate_pct",
                         pattern="^(win_rate_pct|mean_return_pct|worst_return_pct)$"),
    top: int = 10,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """optimize 와 달리 전체 기간 단일 수익률이 아니라 롤링 구간 승률/평균으로 순위를 매긴다."""
    try:
        client = get_client()
        eff_count = max(count, window_days)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        ranked = backtest.optimize_ma_crossover_robust(
            symbol, candles,
            short_windows=list(range(short_min, short_max + 1, step)),
            long_windows=list(range(long_min, long_max + 1, step)),
            window_days=window_days, step_days=step_days,
            metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        return {"symbol": symbol, "candle_count": len(candles), "metric": metric,
                "window_days": window_days, "step_days": step_days,
                "ranked": ranked[:top]}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/validate")
def api_validate(
    symbol: str,
    count: int = 300,
    train_ratio: float = 0.7,
    short_min: int = 3,
    short_max: int = 13,
    long_min: int = 15,
    long_max: int = 60,
    step: int = 2,
    metric: str = Query("total_return_pct",
                         pattern="^(total_return_pct|sharpe_ratio|cagr_pct)$"),
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    try:
        client = get_client()
        candles = market.get_all_candles(client, symbol, interval="1d", limit=count)
        out = backtest.walk_forward_validate(
            symbol, candles, train_ratio=train_ratio,
            short_windows=list(range(short_min, short_max + 1, step)),
            long_windows=list(range(long_min, long_max + 1, step)),
            metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        return {
            "symbol": symbol,
            "short_window": out["short_window"],
            "long_window": out["long_window"],
            "train_result": serialize_result(out["train_result"]),
            "test_result": serialize_result(out["test_result"]) if out["test_result"] else None,
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/stresstest")
def api_stresstest(
    symbol: str,
    count: int = 1000,
    window_days: int = 252,
    step_days: int = 126,
    fee_bps: float = 5.0,
    slippage_bps: float = 5.0,
) -> dict[str, Any]:
    try:
        client = get_client()
        eff_count = max(count, max(STRATEGY_MIN_COUNT.values()), window_days)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        out = backtest.evaluate_strategy_windows(
            symbol, candles, window_days=window_days, step_days=step_days,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        out["candle_count"] = len(candles)
        out["results"] = {
            key: {**res, "strategy_label": backtest.STRATEGY_LABELS.get(key, key)}
            for key, res in out["results"].items()
        }
        return out
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 종목 검색 + 관심종목 ───────────────────────────────────────────────

@app.get("/api/stocks/search")
def api_stocks_search(q: str = "", limit: int = 30) -> dict[str, Any]:
    query = q.strip()
    if not query:
        return {"query": query, "results": []}
    try:
        client = get_client()
        results = cache.search_stocks(
            client, query, limit=limit, cache_dir=PROJECT_ROOT / "data" / "cache")
        return {"query": query, "results": results}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


class WatchlistItem(BaseModel):
    symbol: str
    name: str
    market: str


@app.get("/api/watchlist")
def api_watchlist_list() -> dict[str, Any]:
    return {"items": watchlist_store.load()}


@app.post("/api/watchlist")
def api_watchlist_add(item: WatchlistItem) -> dict[str, Any]:
    row = item.model_dump()
    row["added_at"] = datetime.now(timezone.utc).isoformat()
    return {"items": watchlist_store.add(row)}


@app.delete("/api/watchlist/{symbol}")
def api_watchlist_remove(symbol: str) -> dict[str, Any]:
    return {"items": watchlist_store.remove(symbol)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
