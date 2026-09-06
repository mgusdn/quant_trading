"""toss_bot 웹 대시보드 백엔드 (FastAPI).

로컬 전용 도구예요 — 인증 없이 localhost 에서만 띄우는 걸 전제로 만들었어요.
실행: `python app.py` (또는 `uvicorn app:app --reload --port 8000`)

⚠️ 실제 주문(매수/매도) 엔드포인트는 의도적으로 없어요. 이 서버는 조회·백테스트·미리보기만
제공하고, 실주문은 여전히 `python main.py trade ... --live` 로만 가능해요 (안전장치).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

# toss_bot/ 을 sys.path 에 추가해 `from toss import ...` 가 실행 위치와 무관하게 되도록
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import Response  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field, StrictBool  # noqa: E402
from starlette.middleware.trustedhost import TrustedHostMiddleware  # noqa: E402

import account_history_store  # noqa: E402
import brief  # noqa: E402
import portfolio_cash_flow_valuation_store  # noqa: E402
import portfolio_evidence_store  # noqa: E402
import portfolio_observation_store  # noqa: E402
import portfolio_store  # noqa: E402
import watchlist_store  # noqa: E402
from toss import TossClient, account, backtest, cache, market, notify_telegram, order, portfolio, rebalance, tax  # noqa: E402
from toss.client import TossApiError  # noqa: E402

app = FastAPI(title="toss_bot 대시보드 API")

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"],
)

DEV_FRONTEND_PORTS = (5173, 5174)
DEV_FRONTEND_ORIGINS = [
    f"http://{host}:{port}"
    for port in DEV_FRONTEND_PORTS
    for host in ("localhost", "127.0.0.1")
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=DEV_FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# cache.DEFAULT_CACHE_DIR 은 상대경로라 실행 위치에 따라 깨진다 — 항상 절대경로로 넘긴다.
CACHE_DIR = PROJECT_ROOT / "data" / "cache"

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
        "strategy_label": STRATEGY_LABELS_ALL.get(r.strategy, r.strategy),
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


# backtest.STRATEGY_LABELS 는 STRATEGY_RUNNERS(실거래 전략)만 담아야 test_mock.py 레지스트리
# 검증(set(LABELS) == set(RUNNERS))이 통과하니, 벤치마크(buyhold) 라벨은 여기서만 따로 얹는다.
STRATEGY_LABELS_ALL = {**backtest.STRATEGY_LABELS, "buyhold": "바이앤홀드"}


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
    if strategy not in backtest.REGIME_SUPPORTED_STRATEGIES:
        raise ValueError(
            f"'{strategy}' 전략은 regime_index 를 지원하지 않아요 "
            f"(지원: {', '.join(sorted(backtest.REGIME_SUPPORTED_STRATEGIES))})."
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


@app.get("/api/telegram-status")
def api_telegram_status() -> dict[str, bool]:
    """토큰 값 자체는 절대 노출하지 않고 설정 여부만 알려준다."""
    return {"configured": notify_telegram.is_configured()}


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


@app.get("/api/brief")
def api_brief() -> dict[str, Any]:
    """오늘 브리핑 — 보유∪관심 종목을 한 번에 계산해서 돌려준다.

    캔들은 캐시된 것만 읽으므로 이 엔드포인트는 시세 네트워크 호출을 하지 않는다
    (계좌 조회만 예외). 계좌가 실패해도 관심 종목만으로 화면은 떠야 하므로
    에러를 응답에 담아 보내고 200 을 유지한다.
    """
    account_error: str | None = None
    holdings_items: list[dict[str, Any]] = []
    try:
        holdings_items = account.get_holdings(get_client()).get("items", [])
    except Exception as e:  # noqa: BLE001
        account_error = str(e)

    rows, missing = brief.build_rows(holdings_items, watchlist_store.load(), CACHE_DIR)
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "rows": rows,
        "missing_symbols": missing,
        "account_error": account_error,
    }


class BriefFetchRequest(BaseModel):
    symbols: list[str]


@app.post("/api/brief/fetch")
def api_brief_fetch(req: BriefFetchRequest) -> dict[str, Any]:
    """브리핑에서 "지금 받기"를 눌렀을 때만 호출되는 명시적 시세 수집.

    홈을 여는 것만으로 수십 종목을 긁지 않기 위해, 수집은 항상 사용자 행동으로만 시작한다.
    종목 사이 간격·429 재시도·404 스킵은 cache.fetch_symbols 가 이미 처리한다.
    """
    if not req.symbols:
        raise HTTPException(status_code=400, detail="수집할 종목이 없어요.")
    if len(req.symbols) > 100:
        raise HTTPException(status_code=400, detail="한 번에 100종목까지만 수집할 수 있어요.")
    try:
        fetched = cache.fetch_symbols(get_client(), req.symbols, cache_dir=CACHE_DIR, refresh=True)
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e
    return {
        "fetched": fetched,
        "failed": [s for s in req.symbols if s not in fetched],
    }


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
def api_signal(
    symbol: str,
    strategy: str = Query("ma", pattern="^(ma|ibs|combo|vbo|vote|portfolio)$"),
    count: int = 300,
    short: int = 5,
    long: int = 20,
    guard_max_losses: Optional[int] = None,
    guard_max_drawdown: Optional[float] = None,
    ibs_buy: float = 0.2,
    ibs_sell: float = 0.8,
    k: float = 0.5,
    ma_filter: int = 200,
    rsi_period: int = 2,
    rsi_buy: float = 10.0,
    rsi_sell: float = 70.0,
    combo_ibs_buy: float = 0.2,
    min_votes: int = 2,
    vote_ma_short: int = 5,
    vote_ma_long: int = 20,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    donchian_entry: int = 20,
    donchian_exit: int = 10,
    allocations: str = "combo:0.5,vote:0.5",
) -> dict[str, Any]:
    """전략별 "지금 시점" 신호(BUY/SELL/HOLD, portfolio 는 MIXED). 주문은 나가지 않는다."""
    try:
        client = get_client()
        eff_count = max(count, backtest.STRATEGY_MIN_COUNT.get(strategy, 0), long * 3, 100)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)

        kwargs: dict[str, Any] = {}
        if strategy == "ma":
            kwargs = {"short_window": short, "long_window": long,
                      "guard_max_consecutive_losses": guard_max_losses,
                      "guard_max_drawdown_pct": guard_max_drawdown}
        elif strategy == "ibs":
            kwargs = {"buy_threshold": ibs_buy, "sell_threshold": ibs_sell}
        elif strategy == "vbo":
            kwargs = {"k": k}
        elif strategy == "combo":
            kwargs = {"ma_filter": ma_filter, "rsi_period": rsi_period, "rsi_buy": rsi_buy,
                      "rsi_sell": rsi_sell, "ibs_buy": combo_ibs_buy}
        elif strategy == "vote":
            kwargs = {"min_votes": min_votes, "ma_short": vote_ma_short, "ma_long": vote_ma_long,
                      "macd_fast": macd_fast, "macd_slow": macd_slow, "macd_signal": macd_signal,
                      "donchian_entry": donchian_entry, "donchian_exit": donchian_exit}
        elif strategy == "portfolio":
            kwargs = {"allocations": backtest.parse_allocations(allocations)}

        sig = backtest.latest_signal_for(strategy, candles, **kwargs)

        # 차트용: 왜 이 신호가 나왔는지 눈으로 보여주려고 종가(+가능하면 이평선)를 같이 내려준다.
        by_ts: dict[str, float] = {}
        for c in candles:
            by_ts[str(c.get("timestamp", ""))] = float(c["closePrice"])
        dates = sorted(by_ts)
        closes = [by_ts[d] for d in dates]

        chart: dict[str, Any] = {}
        if strategy == "ma":
            chart = {"short_ma": backtest.sma(closes, short), "long_ma": backtest.sma(closes, long),
                     "short_label": f"MA{short}", "long_label": f"MA{long}"}
        elif strategy == "vote":
            chart = {"short_ma": backtest.sma(closes, vote_ma_short),
                     "long_ma": backtest.sma(closes, vote_ma_long),
                     "short_label": f"MA{vote_ma_short}", "long_label": f"MA{vote_ma_long}"}
        elif strategy == "combo":
            chart = {"long_ma": backtest.sma(closes, ma_filter), "long_label": f"SMA{ma_filter}"}

        return {
            "symbol": symbol, "strategy": strategy, "candle_count": len(candles),
            "action": sig["action"], "detail": sig["detail"],
            "indicators": sig.get("indicators"), "note": sig.get("note"),
            "dates": dates, "closes": closes, **chart,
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
    interval: str = Query("1d", pattern="^(1d|1m)$"),
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    no_benchmark: bool = False,
    short: int = 5,
    long: int = 20,
    stop_loss: Optional[float] = None,
    take_profit: Optional[float] = None,
    trailing_stop: Optional[float] = None,
    trailing_take_profit: Optional[float] = None,
    trailing_take_profit_activate: Optional[float] = None,
    scale_out_pct: Optional[float] = None,
    scale_out_fraction: Optional[float] = None,
    guard_max_losses: Optional[int] = None,
    guard_max_drawdown: Optional[float] = None,
    dca_trigger: Optional[float] = None,
    dca_fraction: Optional[float] = None,
    dca_max_adds: Optional[int] = None,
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
        eff_count = max(count, backtest.STRATEGY_MIN_COUNT.get(strategy, 0))
        candles = market.get_all_candles(client, symbol, interval=interval, limit=eff_count)
        runner, regime_filter_map = build_runner(strategy, p, client)
        periods_per_year = backtest.PERIODS_PER_YEAR_BY_INTERVAL[interval]
        result = runner(symbol, candles, periods_per_year=periods_per_year,
                         **backtest.strategy_kwargs(strategy, p))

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
                                               slippage_bps=slippage_bps,
                                               periods_per_year=periods_per_year)
            out["benchmark"] = serialize_result(bench)
        return out
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/optimize-robust")
def api_optimize_robust(
    symbol: str,
    strategy: str = Query("ma", pattern="^(ma|ibs|combo|vbo|vote|portfolio)$"),
    count: int = 1000,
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
        eff_count = max(count, backtest.STRATEGY_MIN_COUNT.get(strategy, 0), window_days)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        if strategy == "portfolio":
            ranked = backtest.optimize_portfolio_allocations_robust(
                symbol, candles, window_days=window_days, step_days=step_days,
                metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
            )
        else:
            ranked = backtest.optimize_strategy_robust(
                symbol, candles, strategy, window_days=window_days, step_days=step_days,
                metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
            )
        return {"symbol": symbol, "strategy": strategy, "candle_count": len(candles),
                "metric": metric, "window_days": window_days, "step_days": step_days,
                "ranked": ranked[:top]}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/optimize-robust-grid")
def api_optimize_robust_grid(
    symbol: str,
    strategy: str = Query("ma", pattern="^(ma|ibs|combo|vbo|vote)$"),
    count: int = 1000,
    window_days: int = 252,
    step_days: int = 126,
    metric: str = Query("win_rate_pct",
                         pattern="^(win_rate_pct|mean_return_pct|worst_return_pct)$"),
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """히트맵용 — optimize-robust(상위 N개)와 달리 잘라내지 않은 전체 격자를 반환한다.

    STRATEGY_PARAM_GRIDS 의 파라미터 축(1개 또는 2개)을 기준으로 전체 조합을 롤링 구간
    검증까지 돌려서 순위 없이(정렬은 그대로 유지) 전부 내려준다 — "특정 조합 하나만 반짝
    좋은 게 아니라 주변 값들도 두루 괜찮은지" 히트맵으로 보여주기 위함이다.
    portfolio 는 배분 비중이라 2차원 격자 개념이 안 맞아 여기서 지원하지 않는다.
    """
    try:
        client = get_client()
        eff_count = max(count, backtest.STRATEGY_MIN_COUNT.get(strategy, 0), window_days)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        grid = backtest.STRATEGY_PARAM_GRIDS[strategy]
        axes = list(grid.keys())
        if strategy == "ma":
            ranked = backtest.optimize_ma_crossover_robust(
                symbol, candles,
                short_windows=grid["short_window"], long_windows=grid["long_window"],
                window_days=window_days, step_days=step_days,
                metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
            )
        else:
            ranked = backtest.optimize_strategy_robust(
                symbol, candles, strategy, window_days=window_days, step_days=step_days,
                metric=metric, fee_bps=fee_bps, slippage_bps=slippage_bps,
            )
        return {"symbol": symbol, "strategy": strategy, "candle_count": len(candles),
                "metric": metric, "axes": axes, "ranked": ranked}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/stresstest")
def api_stresstest(
    symbol: str,
    strategy: Optional[str] = Query(None, pattern="^(ma|ibs|combo|vbo|vote|portfolio)$"),
    count: int = 1000,
    window_days: int = 252,
    step_days: int = 126,
    fee_bps: float = 5.0,
    slippage_bps: float = 5.0,
) -> dict[str, Any]:
    """strategy 를 지정하면 그 전략 하나만, 생략하면 6개 전략 전부를 롤링 구간으로 진단한다."""
    try:
        client = get_client()
        eff_count = max(count, max(backtest.STRATEGY_MIN_COUNT.values()), window_days)
        candles = market.get_all_candles(client, symbol, interval="1d", limit=eff_count)
        strategies = {strategy: backtest.STRATEGY_RUNNERS[strategy]} if strategy else None
        out = backtest.evaluate_strategy_windows(
            symbol, candles, window_days=window_days, step_days=step_days,
            fee_bps=fee_bps, slippage_bps=slippage_bps, strategies=strategies,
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


# ── 계좌 히스토리(손익 추이) ────────────────────────────────────────────

def _to_num(v: Any) -> float | None:
    """토스 API는 금액/비율을 문자열로 내려준다 — None/빈문자열/변환불가는 None."""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@app.post("/api/account-history/snapshot")
def api_account_history_snapshot() -> dict[str, Any]:
    """클라이언트가 보낸 숫자를 믿지 않고, 서버가 직접 계좌를 조회해 스냅샷을 만든다.

    market_value_krw_converted 는 market_value_usd 를 그날의 공식 참고 환율
    (/api/v1/exchange-rate)로 원화 환산한 값이다. 환율 조회는 별도
    try/except 로 감싸서, 조회·계약 검증이 실패해도 스냅샷 자체는 계속 저장한다.
    """
    try:
        client = get_client()
        holdings = account.get_holdings(client)
        market_value_usd = _to_num(holdings.get("marketValue", {}).get("amount", {}).get("usd"))

        market_value_krw_converted: float | None = None
        if market_value_usd:
            try:
                rate = market.get_exchange_rate(client)
                market_value_krw_converted = market_value_usd * rate
            except Exception:  # noqa: BLE001
                market_value_krw_converted = None

        snapshot = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "market_value_krw": _to_num(holdings.get("marketValue", {}).get("amount", {}).get("krw")),
            "market_value_usd": market_value_usd,
            "market_value_krw_converted": market_value_krw_converted,
            "profit_loss_rate": _to_num(holdings.get("profitLoss", {}).get("rate")),
        }
        return {"items": account_history_store.append(snapshot)}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/account-history")
def api_account_history_list() -> dict[str, Any]:
    return {"items": account_history_store.load()}


# ── 절세 참고 ────────────────────────────────────────────────────────────

@app.get("/api/tax-summary")
def api_tax_summary() -> dict[str, Any]:
    """보유 종목별 "미실현" 손익 기준 절세 참고 정보 — 완전한 세금 계산이 아니다.

    ⚠️ 스코프 한정: 이 프로젝트는 체결 내역 전체를 저장하지 않아 "올해 이미 실현한
    손익 합계"를 추적할 방법이 없다. 그래서 여기서는 올해 실현손익을 0으로 두고
    (realized_gains_krw=[]) "지금 이 보유 종목을 팔면 대략 이런 상황"만
    `toss.tax.suggest_sell_for_tax()` 로 계산한다 — 실제로 올해 이미 실현한 손익이
    있다면 공제 한도가 이미 일부 소진됐을 수 있으니 참고용으로만 볼 것(응답의 note 참고).

    종목별 미실현 손익은 `profitLoss.amount` 필드 형태가 문서에 명확하지 않아 대신
    확실히 문서화된 quantity/lastPrice/averagePurchasePrice 로 직접 계산한다
    ((현재가 - 평단가) * 수량). 해외 종목은 원화 환산에 환율 조회가 필요한데, 실패하면
    그 종목은 원화 환산값 없이 native 통화 금액만 내려준다.
    """
    try:
        client = get_client()
        holdings = account.get_holdings(client)
        items = holdings.get("items", [])

        exchange_rate: float | None = None
        exchange_rate_error: str | None = None
        try:
            exchange_rate = market.get_exchange_rate(client)
        except Exception as e:  # noqa: BLE001
            exchange_rate_error = str(e)

        rows: list[dict[str, Any]] = []
        for it in items:
            currency = str(it.get("currency") or "KRW").upper()
            qty = _to_num(it.get("quantity"))
            last = _to_num(it.get("lastPrice"))
            avg = _to_num(it.get("averagePurchasePrice"))
            gain_native = (last - avg) * qty if None not in (qty, last, avg) else None

            if gain_native is None:
                gain_krw = None
            elif currency == "KRW":
                gain_krw = gain_native
            elif exchange_rate is not None:
                gain_krw = gain_native * exchange_rate
            else:
                gain_krw = None

            row: dict[str, Any] = {
                "symbol": it.get("symbol"),
                "name": it.get("name"),
                "currency": currency,
                "unrealized_gain_native": gain_native,
                "unrealized_gain_krw": gain_krw,
                "tax_hint": tax.suggest_sell_for_tax([], gain_krw) if gain_krw is not None else None,
            }
            rows.append(row)

        return {
            "items": rows,
            "exchange_rate_usd_krw": exchange_rate,
            "exchange_rate_error": exchange_rate_error,
            "note": (
                "이 정보는 현재 보유 종목의 '미실현' 손익만 기준으로 계산한 참고용 안내예요. "
                "올해 이미 실현한 손익 합계는 반영하지 못했어요(체결 내역을 전부 저장하지 "
                "않음) — 실제 세금 판단·신고는 세무사 또는 국세청(홈택스) 안내를 따르세요."
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 개인 맞춤 자산배분 ──────────────────────────────────────────────────

RiskLevel = Literal["defensive", "moderate", "aggressive"]
AssetClass = Literal["equity", "bond", "gold", "cash"]


class PortfolioProfileRequest(BaseModel):
    schema_version: Literal[1] = 1
    age: int
    primary_goal: str = Field(min_length=1, max_length=80)
    horizon_years: int
    near_term_funds_separated: bool
    toss_holdings_scope_confirmed: StrictBool = False
    emergency_fund_months: float = Field(ge=0, allow_inf_nan=False)
    income_stability: Literal["unstable", "variable", "stable"]
    debt_status: Literal["none", "manageable", "high_interest"]
    max_loss_tolerance: Literal["up_to_10", "up_to_25", "over_25"]
    loss_reaction: Literal["sell_all", "sell_some", "hold", "buy_more"]
    experience_level: Literal["none", "under_3y", "over_3y"]
    target_amount_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    target_amount_basis: Literal["today", "future_nominal"] = "future_nominal"
    inflation_assumption_pct: float = Field(default=0, ge=0, le=20, allow_inf_nan=False)
    monthly_contribution_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    monthly_contribution_day: int = Field(default=25, ge=1, le=28)
    investable_assets_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    total_financial_assets_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    monthly_essential_expenses_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    monthly_net_income_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    monthly_debt_payments_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    emergency_reserve_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    near_term_spending_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    near_term_protected_funds_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    planned_lump_sum_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    max_loss_budget_krw: float = Field(default=0, ge=0, allow_inf_nan=False)
    additional_annual_cost_pct: float = Field(
        default=1, ge=0, le=20, allow_inf_nan=False,
    )
    rebalance_cost_bps: float = Field(
        default=25, ge=0, le=500, allow_inf_nan=False,
    )
    confirmed_risk_level: RiskLevel | None = None
    classification_overrides: dict[str, AssetClass] = Field(default_factory=dict)


class PortfolioReviewRequest(BaseModel):
    no_impulse_trades: StrictBool
    protected_funds_untouched: StrictBool
    allocation_based_decisions: StrictBool


class PortfolioExternalCashFlowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurred_on: date
    amount_krw: float = Field(allow_inf_nan=False)


class PortfolioAccountObservationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cash_flows_confirmed: Literal[True]
    observation_kind: Literal["scheduled", "loss_checkpoint"] = "scheduled"
    external_cash_flows: list[PortfolioExternalCashFlowRequest] = Field(default_factory=list)
    note: str = Field(default="", max_length=200)


class PortfolioAccountObservationCorrectionRequest(BaseModel):
    recorded_at: str = Field(min_length=10, max_length=50)
    cash_flows_confirmed: Literal[True]
    external_cash_flows: list[PortfolioExternalCashFlowRequest] = Field(default_factory=list)
    reason: str = Field(min_length=1, max_length=200)


class PortfolioCashFlowValuationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_amount_krw: float = Field(allow_inf_nan=False)
    confirmation: Literal[True]


class PortfolioTotalReturnRow(BaseModel):
    month: str = Field(min_length=7, max_length=7)
    equity: float
    bond: float
    gold: float
    cash: float


class PortfolioAssetReturnRow(BaseModel):
    month: str = Field(min_length=7, max_length=7)
    total_return: float


class PortfolioAssetSource(BaseModel):
    series_name: str = Field(min_length=1, max_length=120)
    source_url: str = Field(min_length=1, max_length=500)
    rows: list[PortfolioAssetReturnRow] = Field(default_factory=list)


class PortfolioMarketSignalRow(BaseModel):
    month: str = Field(min_length=7, max_length=7)
    close: float = Field(gt=0)


class PortfolioMarketSignalSource(BaseModel):
    symbol: Literal["VT"] = "VT"
    series_name: str = Field(min_length=1, max_length=120)
    source_url: str = Field(min_length=1, max_length=500)
    rows: list[PortfolioMarketSignalRow] = Field(default_factory=list)


class PortfolioEvidenceRequest(BaseModel):
    source_name: str = Field(min_length=1, max_length=120)
    source_url: str = Field(default="", max_length=500)
    evidence_kind: Literal["observed", "hypothetical"] = "hypothetical"
    asset_sources: dict[AssetClass, PortfolioAssetSource] = Field(default_factory=dict)
    market_signal_source: PortfolioMarketSignalSource | None = None
    return_currency: Literal["KRW", "USD"]
    includes_distributions: Literal[True]
    rows: list[PortfolioTotalReturnRow]


def _model_dict(model: BaseModel) -> dict[str, Any]:
    """Pydantic v1/v2 어느 쪽에서도 같은 dict 를 얻는다."""
    if hasattr(model, "model_dump"):
        return model.model_dump()  # type: ignore[attr-defined,no-any-return]
    return model.dict()


def _load_market_regime() -> dict[str, Any]:
    try:
        candles = cache.load_candles(None, "VT", need=1, cache_dir=CACHE_DIR)
        result = portfolio.analyze_market_regime(candles)
        cache_metadata = cache.candle_cache_metadata(
            "VT", "1d", cache_dir=CACHE_DIR,
        )
        if cache_metadata["data_source"] != cache.CANDLE_CACHE_TOSS_DATA_SOURCE:
            raise ValueError(
                "VT 시장 캐시가 토스 시장 API 수집 기록으로 확인되지 않아요. "
                "시장 데이터 업데이트로 다시 받으세요."
            )
        result["cache_metadata"] = cache_metadata
        return result
    except (ValueError, RuntimeError, KeyError) as e:
        detail = str(e)
        if "VT 캔들 캐시가 없어요" in detail:
            detail = "VT 시장 데이터가 아직 없어요. 시장 데이터 업데이트를 눌러 처음 받아오세요."
        elif "VT 캔들이 부족해요" in detail:
            detail = "VT 시장 데이터가 충분하지 않아요. 시장 데이터 업데이트로 다시 받아오세요."
        return {
            "regime": "unavailable", "data_as_of": None, "evidence": [],
            "reason": f"{detail} 시장 조정을 적용하지 않고 기본비중을 유지했어요.",
            "policy_note": portfolio.MARKET_POLICY_NOTE,
            "is_stale": True,
            "cache_metadata": None,
        }


def _load_security_types(
    client: TossClient | None = None,
    symbols: list[str] | None = None,
    *,
    include_metadata: bool = False,
) -> dict[str, Any]:
    """계좌 보유종목은 현재 공식 응답으로 분류하고, 그 밖에는 캐시만 읽는다.

    보유 심볼을 받았을 때는 모든 종목을 오래된 전체종목 캐시 대신
    ``GET /api/v1/stocks``로 확인한다. 조회 실패는 계좌 검증을 중단하고,
    응답에서 빠진 종목은 이후 분석에서 미분류로 남겨 금액 제안을 차단한다.
    메타데이터가 필요하면 국내 종목의 현재 활성 매수 유의사항도 공식 경로로 확인한다.
    """
    if client is not None and symbols is not None:
        normalized = list(dict.fromkeys(
            str(symbol or "").strip().upper() for symbol in symbols
            if str(symbol or "").strip()
        ))
        rows: list[dict[str, Any]] = []
        for start in range(0, len(normalized), 200):
            rows.extend(market.get_stock_infos(client, normalized[start:start + 200]))
        if include_metadata:
            enriched_rows: list[dict[str, Any]] = []
            for row in rows:
                enriched = dict(row)
                market_name = str(row.get("market") or "").strip().upper()
                if market_name in {"KOSPI", "KOSDAQ", "KR_ETC"}:
                    enriched["activeWarnings"] = market.get_stock_warnings(
                        client, str(row.get("symbol") or ""),
                    )
                    enriched["activeWarningsChecked"] = True
                else:
                    enriched["activeWarnings"] = []
                    enriched["activeWarningsChecked"] = False
                enriched_rows.append(enriched)
            rows = enriched_rows
        return (
            portfolio.build_security_reference_map(rows)
            if include_metadata else portfolio.build_security_type_map(rows)
        )
    try:
        stocks = cache.load_all_stocks(
            None, max_age_hours=24 * 365 * 100, cache_dir=CACHE_DIR,
        )
    except (ValueError, RuntimeError, OSError):
        return {}
    return (
        portfolio.build_security_reference_map(stocks)
        if include_metadata else portfolio.build_security_type_map(stocks)
    )


def _portfolio_evidence_analysis(
    saved_profile: dict[str, Any], target_weights: dict[str, float], selected_risk_level: str,
    *, forward_baseline_recorded_at: str | None = None,
) -> dict[str, Any]:
    raw: dict[str, Any] | None = None
    profile_evidence_revision = saved_profile.get("evidence_revision", 0)
    stored_evidence_revision: int | None = None
    profile_binding_status = "missing"
    profile_binding_error: str | None = None
    record_integrity_status = "missing"
    record_integrity_error: str | None = None
    try:
        if type(profile_evidence_revision) is not int or profile_evidence_revision < 0:
            raise ValueError("프로필의 총수익 증거 개정 번호가 올바르지 않아요.")
        raw = portfolio_evidence_store.load()
        if raw is None:
            result = portfolio.missing_total_return_evidence()
            result.update({
                "profile_binding_status": "missing",
                "profile_evidence_revision": profile_evidence_revision,
                "stored_evidence_revision": None,
            })
            result["forward_observation"]["required_for_large_allocation"] = True
            result["forward_observation"]["baseline_recorded_at"] = (
                forward_baseline_recorded_at
            )
            return result
        record_verification = portfolio.verify_total_return_evidence_record(
            raw, required=True,
        )
        if not record_verification["valid"]:
            record_integrity_status = "mismatch"
            record_integrity_error = str(record_verification["error"])
            raise ValueError(record_integrity_error)
        record_integrity_status = "match"
        profile_binding = raw.get("profile_binding")
        if not isinstance(profile_binding, dict):
            profile_binding_error = (
                "저장된 총수익 증거가 프로필 개정 번호와 연결되지 않았어요. "
                "현재 프로필에서 자료를 다시 확인해 저장하세요."
            )
            raise ValueError(profile_binding_error)
        binding_schema_version = profile_binding.get("schema_version")
        stored_evidence_revision = profile_binding.get("evidence_revision")
        if (
            binding_schema_version != portfolio.EVIDENCE_PROFILE_BINDING_SCHEMA_VERSION
            or type(stored_evidence_revision) is not int
            or stored_evidence_revision < 0
        ):
            profile_binding_status = "invalid"
            profile_binding_error = (
                "저장된 총수익 증거의 프로필 연결 정보가 올바르지 않아요. "
                "현재 프로필에서 자료를 다시 확인해 저장하세요."
            )
            raise ValueError(profile_binding_error)
        if stored_evidence_revision != profile_evidence_revision:
            profile_binding_status = "mismatch"
            profile_binding_error = (
                f"저장된 총수익 증거 개정 번호({stored_evidence_revision})와 현재 프로필 "
                f"개정 번호({profile_evidence_revision})가 달라요. 이 자료는 큰 비중 판단에 "
                "사용하지 않고 다시 저장해야 해요."
            )
            raise ValueError(profile_binding_error)
        profile_binding_status = "match"
        goal_target = portfolio.resolve_goal_target(saved_profile)
        result = portfolio.analyze_total_return_history(
            raw.get("rows", []), target_weights,
            source_name=raw.get("source_name", ""),
            source_url=raw.get("source_url", ""),
            evidence_kind=raw.get("evidence_kind", "unverified"),
            asset_sources=raw.get("asset_sources", {}),
            market_signal_source=raw.get("market_signal_source"),
            stored_dataset_sha256=raw.get("dataset_sha256"),
            stored_provenance_manifest=raw.get("provenance_manifest"),
            require_stored_fingerprint=True,
            require_source_snapshots=True,
            require_market_signal_source=True,
            require_provenance_manifest=True,
            strategic_weights=portfolio.BASE_ALLOCATIONS[selected_risk_level],
            evaluation_basis="final_target",
            includes_distributions=raw.get("includes_distributions") is True,
            return_currency=raw.get("return_currency", ""),
            investable_assets_krw=saved_profile.get("investable_assets_krw", 0),
            max_loss_budget_krw=saved_profile.get("max_loss_budget_krw", 0),
            declared_loss_tolerance=saved_profile.get("max_loss_tolerance"),
            goal_target_krw=goal_target["effective_target_amount_krw"],
            goal_monthly_contribution_krw=saved_profile.get("monthly_contribution_krw", 0),
            goal_horizon_months=int(saved_profile.get("horizon_years") or 0) * 12,
            forward_baseline_recorded_at=forward_baseline_recorded_at,
            require_forward_observation=True,
            additional_annual_cost_pct=saved_profile.get(
                "additional_annual_cost_pct", portfolio.DEFAULT_ADDITIONAL_ANNUAL_COST_PCT,
            ),
            rebalance_cost_bps=saved_profile.get(
                "rebalance_cost_bps", portfolio.DEFAULT_REBALANCE_COST_BPS,
            ),
        )
        result["allocation_comparison"] = portfolio.compare_base_allocation_history(
            raw.get("rows", []),
            selected_risk_level=selected_risk_level,
            source_name=raw.get("source_name", ""),
            includes_distributions=raw.get("includes_distributions") is True,
            return_currency=raw.get("return_currency", ""),
            investable_assets_krw=saved_profile.get("investable_assets_krw", 0),
            max_loss_budget_krw=saved_profile.get("max_loss_budget_krw", 0),
            declared_loss_tolerance=saved_profile.get("max_loss_tolerance"),
        )
        result["comparison_note"] = portfolio.ALLOCATION_COMPARISON_NOTE
        result["saved_at"] = raw.get("saved_at")
        result.update({
            "record_integrity_status": record_integrity_status,
            "record_integrity_error": None,
            "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
            "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
            "record_integrity_boundary": portfolio.EVIDENCE_RECORD_INTEGRITY_BOUNDARY,
            "profile_binding_status": profile_binding_status,
            "profile_evidence_revision": profile_evidence_revision,
            "stored_evidence_revision": stored_evidence_revision,
        })
        return result
    except (ValueError, TypeError, KeyError) as error:
        result = portfolio.missing_total_return_evidence()
        result["forward_observation"]["required_for_large_allocation"] = True
        result["forward_observation"]["baseline_recorded_at"] = (
            forward_baseline_recorded_at
        )
        result.update({
            "status": "invalid",
            "data_quality": "invalid",
            "quality_issues": [f"저장된 총수익 데이터를 검증할 수 없어요: {error}"],
            "record_integrity_status": record_integrity_status,
            "record_integrity_error": record_integrity_error,
            "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
            "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
            "record_integrity_boundary": portfolio.EVIDENCE_RECORD_INTEGRITY_BOUNDARY,
            "profile_binding_status": profile_binding_status,
            "profile_evidence_revision": (
                profile_evidence_revision
                if type(profile_evidence_revision) is int else None
            ),
            "stored_evidence_revision": stored_evidence_revision,
        })
        if record_integrity_status == "mismatch":
            result["evidence_integrity"].update({
                "status": "record_integrity_mismatch",
                "meets_large_allocation_standard": False,
                "message": (
                    "총수익 증거 파일 전체의 스키마·서버 출처 또는 SHA-256이 맞지 않아요. "
                    "원본 CSV 묶음을 다시 확인해 저장하기 전에는 큰 비중 판단에 사용하지 않아요."
                ),
            })
        elif profile_binding_status != "match":
            result["evidence_integrity"].update({
                "status": "profile_revision_mismatch",
                "meets_large_allocation_standard": False,
                "message": profile_binding_error or str(error),
            })
        result["historical_guard"] = {
            "status": "unavailable",
            "observed_loss_amount_krw": None,
            "message": "잘못된 과거 데이터는 큰 비중 투자 근거로 사용하지 않아요.",
        }
        result["saved_at"] = raw.get("saved_at") if isinstance(raw, dict) else None
        return result


def _portfolio_profile_integrity(
    status: str, error: str | None = None,
) -> dict[str, Any]:
    messages = {
        "missing": "저장된 투자 프로필이 없어요.",
        "match": "프로필 전체 레코드 SHA-256이 저장 당시 내용과 일치해요.",
        "migration_required": (
            "기존 미보호 프로필이에요. 내용을 확인하고 프로필을 다시 저장해야 "
            "포트폴리오 분석을 시작할 수 있어요."
        ),
    }
    return {
        "status": status,
        "verified": status == "match",
        "record_schema_version": portfolio.PROFILE_RECORD_SCHEMA_VERSION,
        "record_integrity_version": portfolio.PROFILE_RECORD_INTEGRITY_VERSION,
        "data_source": portfolio.PROFILE_RECORD_DATA_SOURCE,
        "error": error,
        "message": messages.get(status, error or "프로필 무결성을 확인할 수 없어요."),
        "boundary": portfolio.PROFILE_RECORD_INTEGRITY_BOUNDARY,
    }


@app.get("/api/portfolio-profile")
def api_portfolio_profile() -> dict[str, Any]:
    try:
        saved = portfolio_store.load_for_replacement()
        if saved is not None and portfolio.profile_record_integrity_required(saved):
            verification = portfolio.verify_profile_record(saved, required=True)
            if not verification["valid"]:
                raise ValueError(str(verification["error"]))
            integrity_status = "match"
            integrity_error: str | None = None
        else:
            integrity_status = "migration_required"
            integrity_error = "프로필 전체 레코드 보호 필드가 없어요."
        if saved is None:
            integrity_status = "missing"
            integrity_error = None
        return {
            "profile": saved,
            "assessment": portfolio.assess_profile(saved) if saved else None,
            "profile_freshness": portfolio.assess_profile_freshness(
                saved.get("updated_at") if saved else None,
            ),
            "profile_integrity": _portfolio_profile_integrity(
                integrity_status, integrity_error,
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.put("/api/portfolio-profile")
def api_portfolio_profile_save(req: PortfolioProfileRequest) -> dict[str, Any]:
    try:
        payload = _model_dict(req)
        normalized_overrides: dict[str, str] = {}
        for symbol, asset in payload["classification_overrides"].items():
            normalized_symbol = str(symbol).strip().upper()
            if not normalized_symbol:
                raise ValueError("자산군 분류 수정의 종목 코드는 비어 있을 수 없어요.")
            normalized_overrides[normalized_symbol] = asset
        payload["classification_overrides"] = normalized_overrides
        assessment = portfolio.assess_profile(payload)
        # "추천 결과 그대로"로 저장해도 실제로 확인한 등급을 프로필에 명시적으로 남긴다.
        payload["confirmed_risk_level"] = assessment["confirmed_risk_level"]
        payload["updated_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        payload = portfolio_store.replace_preserving_operational_state(payload)
        return {
            "profile": payload,
            "assessment": assessment,
            "profile_freshness": portfolio.assess_profile_freshness(payload["updated_at"]),
            "profile_integrity": _portfolio_profile_integrity("match"),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/portfolio-evidence")
def api_portfolio_evidence() -> dict[str, Any]:
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        risk_level = assessment["confirmed_risk_level"]
        policy_fingerprint = portfolio.operating_policy_fingerprint(saved, risk_level)
        adherence = portfolio.summarize_adherence(
            saved.get("review_history"), policy_fingerprint,
        )
        weights = portfolio.target_allocation(
            risk_level, _load_market_regime()["regime"],
        )["final"]
        return {"evidence": _portfolio_evidence_analysis(
            saved, weights, risk_level,
            forward_baseline_recorded_at=adherence["baseline_recorded_at"],
        )}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.put("/api/portfolio-evidence")
def api_portfolio_evidence_save(req: PortfolioEvidenceRequest) -> dict[str, Any]:
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        policy_fingerprint = portfolio.operating_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        pre_update_policy_fingerprint = policy_fingerprint
        pre_update_evidence_revision = int(saved.get("evidence_revision", 0))
        adherence = portfolio.summarize_adherence(
            saved.get("review_history"), policy_fingerprint,
        )
        payload = _model_dict(req)
        evidence_update = {
            "mode": "pre_baseline",
            "requires_policy_reset": False,
            "reason": "현재 정책의 시작 기준점 전이라 검증 자료를 자유롭게 확인할 수 있어요.",
        }
        profile_to_save: dict[str, Any] | None = None
        if adherence["policy_records"] > 0:
            try:
                previous_evidence = portfolio_evidence_store.load()
                if previous_evidence is not None:
                    previous_verification = (
                        portfolio.verify_total_return_evidence_record(
                            previous_evidence, required=True,
                        )
                    )
                    if not previous_verification["valid"]:
                        raise ValueError(str(previous_verification["error"]))
            except (ValueError, TypeError, OSError):
                previous_evidence = {}
            evidence_update = portfolio.assess_total_return_evidence_update(
                previous_evidence, payload,
            )
            if evidence_update["requires_policy_reset"]:
                profile_to_save = {
                    **saved,
                    "evidence_revision": int(saved.get("evidence_revision", 0)) + 1,
                }
                saved = profile_to_save
                policy_fingerprint = portfolio.operating_policy_fingerprint(
                    saved, assessment["confirmed_risk_level"],
                )
                adherence = portfolio.summarize_adherence(
                    saved.get("review_history"), policy_fingerprint,
                )
        weights = portfolio.target_allocation(
            assessment["confirmed_risk_level"], _load_market_regime()["regime"],
        )["final"]
        goal_target = portfolio.resolve_goal_target(saved)
        analysis = portfolio.analyze_total_return_history(
            payload["rows"], weights,
            source_name=payload["source_name"],
            source_url=payload.get("source_url", ""),
            evidence_kind=payload["evidence_kind"],
            asset_sources=payload.get("asset_sources", {}),
            market_signal_source=payload.get("market_signal_source"),
            require_source_snapshots=payload["evidence_kind"] == "observed",
            require_market_signal_source=payload["evidence_kind"] == "observed",
            strategic_weights=portfolio.BASE_ALLOCATIONS[assessment["confirmed_risk_level"]],
            evaluation_basis="final_target",
            includes_distributions=payload["includes_distributions"],
            return_currency=payload["return_currency"],
            investable_assets_krw=saved.get("investable_assets_krw", 0),
            max_loss_budget_krw=saved.get("max_loss_budget_krw", 0),
            declared_loss_tolerance=saved.get("max_loss_tolerance"),
            goal_target_krw=goal_target["effective_target_amount_krw"],
            goal_monthly_contribution_krw=saved.get("monthly_contribution_krw", 0),
            goal_horizon_months=int(saved.get("horizon_years") or 0) * 12,
            forward_baseline_recorded_at=adherence["baseline_recorded_at"],
            require_forward_observation=True,
            additional_annual_cost_pct=saved.get(
                "additional_annual_cost_pct", portfolio.DEFAULT_ADDITIONAL_ANNUAL_COST_PCT,
            ),
            rebalance_cost_bps=saved.get(
                "rebalance_cost_bps", portfolio.DEFAULT_REBALANCE_COST_BPS,
            ),
        )
        if (
            payload["evidence_kind"] == "observed"
            and not analysis["evidence_integrity"]["asset_sources_complete"]
        ):
            issues = analysis["evidence_integrity"]["asset_source_issues"]
            raise ValueError(
                str(issues[0] if issues else "관측 자료의 자산군별 출처를 확인하세요.")
            )
        if payload["evidence_kind"] == "observed" and not (
            analysis["evidence_integrity"]["source_snapshots_complete"]
            and analysis["evidence_integrity"]["source_values_match"]
        ):
            issues = analysis["evidence_integrity"]["source_snapshot_issues"]
            raise ValueError(
                str(issues[0] if issues else "자산군별 원본 스냅샷을 확인하세요.")
            )
        if (
            payload["evidence_kind"] == "observed"
            and not analysis["evidence_integrity"]["market_signal_complete"]
        ):
            issues = analysis["evidence_integrity"]["market_signal_issues"]
            raise ValueError(
                str(issues[0] if issues else "VT 월말 가격 신호 CSV를 확인하세요.")
            )
        payload["dataset_sha256"] = analysis["dataset_sha256"]
        payload["profile_binding"] = {
            "schema_version": portfolio.EVIDENCE_PROFILE_BINDING_SCHEMA_VERSION,
            "evidence_revision": int(saved.get("evidence_revision", 0)),
        }
        payload["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(payload)
        analysis["stored_dataset_sha256"] = analysis["dataset_sha256"]
        analysis["provenance_manifest"] = payload["provenance_manifest"]
        analysis["evidence_integrity"]["stored_dataset_sha256"] = analysis["dataset_sha256"]
        analysis["evidence_integrity"]["fingerprint_status"] = "match"
        analysis["evidence_integrity"]["provenance_manifest_status"] = "match"
        analysis["evidence_integrity"]["provenance_manifest"] = payload["provenance_manifest"]
        analysis["evidence_integrity"]["provenance_manifest_sha256"] = (
            payload["provenance_manifest"]["manifest_sha256"]
        )
        analysis["evidence_integrity"]["stored_provenance_manifest_sha256"] = (
            payload["provenance_manifest"]["manifest_sha256"]
        )
        analysis.update({
            "profile_binding_status": "match",
            "profile_evidence_revision": int(saved.get("evidence_revision", 0)),
            "stored_evidence_revision": int(saved.get("evidence_revision", 0)),
        })
        analysis["allocation_comparison"] = portfolio.compare_base_allocation_history(
            payload["rows"],
            selected_risk_level=assessment["confirmed_risk_level"],
            source_name=payload["source_name"],
            includes_distributions=payload["includes_distributions"],
            return_currency=payload["return_currency"],
            investable_assets_krw=saved.get("investable_assets_krw", 0),
            max_loss_budget_krw=saved.get("max_loss_budget_krw", 0),
            declared_loss_tolerance=saved.get("max_loss_tolerance"),
        )
        analysis["comparison_note"] = portfolio.ALLOCATION_COMPARISON_NOTE
        analysis["evidence_update"] = {
            **evidence_update,
            "evidence_revision": int(saved.get("evidence_revision", 0)),
        }
        payload["saved_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        payload.update({
            "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
            "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
            "data_source": "portfolio_evidence_endpoint",
        })
        payload["record_sha256"] = portfolio.total_return_evidence_record_sha256(
            payload,
        )
        if profile_to_save is not None:
            def reset_evidence_policy(current: dict[str, Any]) -> dict[str, Any]:
                current_assessment = portfolio.assess_profile(current)
                current_fingerprint = portfolio.operating_policy_fingerprint(
                    current, current_assessment["confirmed_risk_level"],
                )
                if (
                    current_fingerprint != pre_update_policy_fingerprint
                    or int(current.get("evidence_revision", 0))
                    != pre_update_evidence_revision
                ):
                    raise ValueError(
                        "검증 자료를 확인하는 동안 투자 프로필 또는 자료 개정 상태가 "
                        "바뀌었어요. 최신 화면에서 다시 저장하세요."
                    )
                return {
                    **current,
                    "evidence_revision": pre_update_evidence_revision + 1,
                }

            portfolio_store.update_profile(reset_evidence_policy)
        portfolio_evidence_store.save(payload)
        analysis["saved_at"] = payload["saved_at"]
        analysis.update({
            "record_integrity_status": "match",
            "record_integrity_error": None,
            "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
            "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
            "record_integrity_boundary": portfolio.EVIDENCE_RECORD_INTEGRITY_BOUNDARY,
        })
        return {"evidence": analysis}
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/portfolio-evidence/export")
def api_portfolio_evidence_export() -> Response:
    """저장 당시 값과 출처 지문을 포함한 로컬 재현 묶음을 JSON으로 내보낸다."""
    try:
        raw = portfolio_evidence_store.load()
        if raw is None:
            raise ValueError("내보낼 총수익 검증 데이터가 없어요.")
        verification = portfolio.verify_total_return_evidence_record(
            raw, required=True,
        )
        if not verification["valid"]:
            raise ValueError(
                "총수익 증거 파일 전체의 무결성이 맞지 않아 내보내지 않아요. "
                + str(verification["error"])
            )
        portfolio.build_total_return_provenance_manifest(raw)
        body = json.dumps(raw, ensure_ascii=False, indent=2).encode("utf-8")
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    'attachment; filename="portfolio_evidence_bundle.json"'
                ),
            },
        )
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.delete("/api/portfolio-evidence")
def api_portfolio_evidence_clear() -> dict[str, Any]:
    try:
        saved = portfolio_store.load()
        reset_policy = False
        if saved is not None:
            assessment = portfolio.assess_profile(saved)
            policy_fingerprint = portfolio.operating_policy_fingerprint(
                saved, assessment["confirmed_risk_level"],
            )
            adherence = portfolio.summarize_adherence(
                saved.get("review_history"), policy_fingerprint,
            )
            reset_policy = adherence["policy_records"] > 0
        removed = portfolio_evidence_store.clear()
        if removed and reset_policy and saved is not None:
            saved = portfolio_store.update_profile(lambda current: {
                **current,
                "evidence_revision": int(current.get("evidence_revision", 0)) + 1,
            })
        return {
            "evidence": portfolio.missing_total_return_evidence(),
            "policy_reset": bool(removed and reset_policy),
            "evidence_revision": (
                int(saved.get("evidence_revision", 0)) if saved is not None else None
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


def _account_pilot_loss_ceiling(profile: dict[str, Any]) -> float | None:
    """설문의 수치화 가능한 손실 상한만 실계좌 낙폭 대조에 쓴다."""
    return {
        "up_to_10": 10.0,
        "up_to_25": 25.0,
        "over_25": None,
    }.get(str(profile.get("max_loss_tolerance") or ""))


def _account_pilot_budget_ceiling(profile: dict[str, Any]) -> float | None:
    """원화 손실예산을 현재 투자 범위 대비 비율로 바꿔 관찰 낙폭과 맞춘다."""
    principal = float(profile.get("investable_assets_krw") or 0)
    loss_budget = float(profile.get("max_loss_budget_krw") or 0)
    if principal <= 0 or loss_budget <= 0:
        return None
    # 최대낙폭은 100%를 넘을 수 없으므로 그보다 큰 예산은 비율 기준으로는
    # 제한이 없는 것과 같다. 저장 스냅샷의 유효 범위를 0–100%로 고정한다.
    return min(loss_budget / principal * 100, 100.0)


def _account_pilot_loss_ceiling_snapshot(profile: dict[str, Any]) -> dict[str, float | None]:
    """클라이언트 입력 없이 현재 프로필의 실계좌 손실 기준을 고정한다."""
    declared = _account_pilot_loss_ceiling(profile)
    budget = _account_pilot_budget_ceiling(profile)
    candidates = [value for value in (declared, budget) if value is not None]
    return {
        "declared_loss_ceiling_pct": declared,
        "loss_budget_ceiling_pct": budget,
        "effective_loss_ceiling_pct": min(candidates) if candidates else None,
    }


def _used_cash_flow_valuation_ids(
    observations: list[dict[str, Any]], *, exclude_recorded_at: str | None = None,
) -> set[str]:
    used: set[str] = set()
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        if (
            exclude_recorded_at is not None
            and str(observation.get("recorded_at") or "") == exclude_recorded_at
        ):
            continue
        flows = observation.get("external_cash_flows") or []
        if not isinstance(flows, list):
            continue
        for flow in flows:
            if not isinstance(flow, dict):
                continue
            valuation_id = str(flow.get("valuation_id") or "").strip()
            if valuation_id:
                used.add(valuation_id)
    return used


def _cash_flow_valuation_summary(
    policy_fingerprint: str,
    observations: list[dict[str, Any]],
    valuations: list[dict[str, Any]],
) -> dict[str, Any]:
    used_ids = _used_cash_flow_valuation_ids(observations)
    integrity_checks = {
        id(item): portfolio.verify_account_cash_flow_valuation_record(
            item, required=True,
        )
        for item in valuations
        if isinstance(item, dict)
        and portfolio.account_cash_flow_valuation_integrity_required(item)
    }
    integrity_errors = [
        str(check["error"])
        for check in integrity_checks.values()
        if check["error"]
    ]
    integrity_error_ids = {
        str(item.get("valuation_id") or "").strip()
        for item in valuations
        if isinstance(item, dict)
        and id(item) in integrity_checks
        and not integrity_checks[id(item)]["valid"]
        and str(item.get("valuation_id") or "").strip()
    }
    current_all = [
        item for item in valuations
        if isinstance(item, dict)
        and str(item.get("policy_fingerprint") or "") == policy_fingerprint
    ]
    current = [
        item for item in current_all
        if id(item) not in integrity_checks or integrity_checks[id(item)]["valid"]
    ]
    integrity_required = str(policy_fingerprint).startswith(
        f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
    )
    current_ids = [
        str(item.get("valuation_id") or "").strip()
        for item in current
        if str(item.get("valuation_id") or "").strip()
    ]
    seen_ids: set[str] = set()
    duplicate_ids: set[str] = set()
    for valuation_id in current_ids:
        if valuation_id in seen_ids:
            duplicate_ids.add(valuation_id)
        seen_ids.add(valuation_id)
    current_by_id = {
        str(item.get("valuation_id") or "").strip(): item
        for item in current
        if str(item.get("valuation_id") or "").strip()
    }
    linked_hashes: dict[str, set[str]] = {}
    if integrity_required:
        for observation in observations:
            if (
                not isinstance(observation, dict)
                or str(observation.get("policy_fingerprint") or "")
                != policy_fingerprint
            ):
                continue
            flows = observation.get("external_cash_flows") or []
            if not isinstance(flows, list):
                continue
            for flow in flows:
                if not isinstance(flow, dict):
                    continue
                valuation_id = str(flow.get("valuation_id") or "").strip()
                if valuation_id:
                    linked_hashes.setdefault(valuation_id, set()).add(str(
                        flow.get("valuation_record_sha256") or ""
                    ).strip().lower())
    missing_linked_ids = sorted(
        valuation_id for valuation_id in linked_hashes
        if valuation_id not in current_by_id
    )
    mismatched_linked_ids = sorted(
        valuation_id for valuation_id, hashes in linked_hashes.items()
        if valuation_id in current_by_id
        and hashes != {
            str(current_by_id[valuation_id].get("record_sha256") or "").strip().lower()
        }
    )
    additional_linked_error_ids = (
        set(missing_linked_ids) | set(mismatched_linked_ids)
    ) - integrity_error_ids
    latest_by_flow: dict[tuple[str, float], dict[str, Any]] = {}
    for item in current:
        key = (
            str(item.get("expected_occurrence_on") or ""),
            float(item.get("expected_amount_krw") or 0),
        )
        previous = latest_by_flow.get(key)
        if (
            previous is None
            or str(item.get("recorded_at") or "")
            > str(previous.get("recorded_at") or "")
        ):
            latest_by_flow[key] = item
    active = list(latest_by_flow.values())
    pending = [
        {
            "valuation_id": str(item.get("valuation_id") or ""),
            "recorded_at": str(item.get("recorded_at") or ""),
            "expected_occurrence_on": str(item.get("expected_occurrence_on") or ""),
            "expected_amount_krw": float(item.get("expected_amount_krw") or 0),
            "total_value_krw": int(round(float(item.get("total_value_krw") or 0))),
        }
        for item in active
        if str(item.get("valuation_id") or "") not in used_ids
    ]
    pending.sort(key=lambda item: item["recorded_at"], reverse=True)
    return {
        "stored_cash_flow_valuations": len(valuations),
        "cash_flow_valuation_records": len(current_all),
        "superseded_cash_flow_valuation_records": len(current) - len(active),
        "excluded_cash_flow_valuation_records": sum(
            1 for item in valuations
            if isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "") != policy_fingerprint
        ),
        "cash_flow_valuation_integrity_required": integrity_required,
        "cash_flow_valuation_integrity_version": (
            portfolio.ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION
        ),
        "cash_flow_valuation_schema_version": (
            portfolio.ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION
        ),
        "cash_flow_valuation_integrity_checked_records": len(integrity_checks),
        "cash_flow_valuation_integrity_verified_records": sum(
            1 for check in integrity_checks.values() if check["valid"]
        ),
        "cash_flow_valuation_integrity_error_records": (
            len(integrity_errors)
            + len(additional_linked_error_ids)
            + len(duplicate_ids - integrity_error_ids)
        ),
        "cash_flow_valuation_duplicate_records": len(duplicate_ids),
        "cash_flow_valuation_missing_linked_records": len(missing_linked_ids),
        "cash_flow_valuation_mismatched_linked_records": len(
            mismatched_linked_ids
        ),
        "cash_flow_valuation_integrity_boundary": (
            "입·출금 직전 서버 평가의 SHA-256도 우발적 손상과 정상 API 밖 변경을 "
            "탐지하고 연결된 원본의 누락도 확인하지만 비밀키 전자서명이나 토스 거래 "
            "증명은 아니에요."
        ),
        "pending_cash_flow_valuations": pending,
    }


def _account_pilot_analysis(
    profile: dict[str, Any], policy_fingerprint: str,
) -> dict[str, Any]:
    observations, store_integrity = (
        portfolio_observation_store.load_with_metadata()
    )
    valuations, cash_flow_store_integrity = (
        portfolio_cash_flow_valuation_store.load_with_metadata()
    )
    return _account_pilot_analysis_from_records(
        profile, policy_fingerprint, observations, valuations,
        store_integrity=store_integrity,
        cash_flow_store_integrity=cash_flow_store_integrity,
    )


def _account_pilot_analysis_from_records(
    profile: dict[str, Any],
    policy_fingerprint: str,
    observations: list[dict[str, Any]],
    valuations: list[dict[str, Any]],
    *,
    store_integrity: dict[str, Any] | None = None,
    cash_flow_store_integrity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """현재 정책 성과와 이전 정책 손실 경험을 섞지 않고 한 응답에 묶는다."""
    analysis = portfolio.analyze_account_pilot(
        observations, policy_fingerprint,
        declared_loss_ceiling_pct=_account_pilot_loss_ceiling(profile),
        loss_budget_ceiling_pct=_account_pilot_budget_ceiling(profile),
    )
    result = {
        **analysis,
        **portfolio.summarize_prior_account_loss_experience(
            observations, policy_fingerprint,
        ),
        **portfolio.summarize_account_loss_amendment_audit(
            observations,
            policy_fingerprint,
            declared_loss_ceiling_pct=_account_pilot_loss_ceiling(profile),
            loss_budget_ceiling_pct=_account_pilot_budget_ceiling(profile),
        ),
        **_cash_flow_valuation_summary(
            policy_fingerprint, observations, valuations,
        ),
    }
    if store_integrity is not None:
        result["observation_store_integrity"] = store_integrity
    if cash_flow_store_integrity is not None:
        result["cash_flow_valuation_store_integrity"] = (
            cash_flow_store_integrity
        )
    return result


def _holdings_reported_market_values(
    holdings: dict[str, Any],
) -> dict[str, Any] | None:
    market_value = holdings.get("marketValue")
    if not isinstance(market_value, dict):
        return None
    amount = market_value.get("amount")
    return amount if isinstance(amount, dict) else None


def _holdings_reported_profit_loss_values(
    holdings: dict[str, Any],
) -> dict[str, Any] | None:
    profit_loss = holdings.get("profitLoss")
    if not isinstance(profit_loss, dict):
        return None
    amount_after_cost = profit_loss.get("amountAfterCost")
    return amount_after_cost if isinstance(amount_after_cost, dict) else None


def _holdings_api_scope_confirmed(saved: dict[str, Any]) -> bool:
    """API 미포함 상품 미보유 확인은 재무상태 재확인 주기가 지나면 함께 만료된다."""
    if saved.get("toss_holdings_scope_confirmed") is not True:
        return False
    freshness = portfolio.assess_profile_freshness(saved.get("updated_at"))
    return bool(freshness["is_current"])


def _read_complete_portfolio_account(
    saved: dict[str, Any], target_weights: dict[str, float], *, blocked_reason: str,
) -> dict[str, Any]:
    """주문 없이 토스 보유자산·현금·환율을 같은 시점의 원화 평가액으로 집계한다."""
    if not _holdings_api_scope_confirmed(saved):
        raise ValueError(portfolio.TOSS_HOLDINGS_API_SCOPE_NOTE)
    instrument_registry_guard = portfolio.assess_instrument_registry()
    if not instrument_registry_guard["is_current"]:
        raise ValueError(instrument_registry_guard["message"])
    client = get_client()
    holdings = account.get_holdings(client)
    buying_krw = order.get_buying_power(client, "KRW")
    buying_usd = order.get_buying_power(client, "USD")
    try:
        exchange_rate = market.get_exchange_rate(client)
    except Exception:  # noqa: BLE001
        exchange_rate = None
    holdings_items = holdings.get("items", [])
    security_types = _load_security_types(
        client,
        [str(item.get("symbol") or "") for item in holdings_items],
        include_metadata=True,
    )
    account_analysis = portfolio.analyze_account(
        holdings_items, buying_krw, buying_usd, exchange_rate,
        target_weights, security_types=security_types,
        classification_overrides=saved.get("classification_overrides", {}),
        threshold_pct=portfolio.PORTFOLIO_REBALANCE_THRESHOLD_PCT,
        can_rebalance=False,
        blocked_reason=blocked_reason,
        reported_market_values=_holdings_reported_market_values(holdings),
        require_reported_market_values=True,
        require_security_metadata=True,
    )
    if (
        not account_analysis.get("account_complete")
        or account_analysis.get("unclassified")
        or account_analysis.get("excluded_symbols")
    ):
        raise ValueError(
            "모든 보유자산·현금·환율을 한 기준으로 집계한 뒤에만 평가액을 기록해요. "
            "미분류 자산과 환율 누락을 먼저 해결하세요."
        )
    if float(account_analysis.get("total_value_krw") or 0) <= 0:
        raise ValueError("계좌 평가액이 0원이라 기록할 수 없어요.")
    return account_analysis


def _attach_cash_flow_valuations(
    flows: list[dict[str, Any]],
    policy_fingerprint: str,
    observations: list[dict[str, Any]],
    *, exclude_recorded_at: str | None = None,
    valuation_recorded_after: str | None = None,
    valuation_recorded_no_later_than: str | None = None,
) -> list[dict[str, Any]]:
    """정책·날짜·금액이 정확히 맞는 미사용 서버 평가액만 현금흐름에 연결한다."""
    valuations = portfolio_cash_flow_valuation_store.load()
    usable_valuations: list[dict[str, Any]] = []
    for item in valuations:
        if not isinstance(item, dict):
            continue
        integrity = portfolio.verify_account_cash_flow_valuation_record(
            item,
            required=portfolio.account_cash_flow_valuation_integrity_required(
                item,
            ),
        )
        if not integrity["valid"]:
            if str(item.get("policy_fingerprint") or "") == policy_fingerprint:
                raise ValueError(
                    "현재 정책의 현금흐름 시점 평가 기록이 손상되어 연결할 수 없어요: "
                    + str(integrity["error"])
                )
            continue
        usable_valuations.append(item)
    used_ids = _used_cash_flow_valuation_ids(
        observations, exclude_recorded_at=exclude_recorded_at,
    )
    attached: list[dict[str, Any]] = []
    for flow in flows:
        candidates = [
            item for item in usable_valuations
            if str(item.get("policy_fingerprint") or "") == policy_fingerprint
            and str(item.get("expected_occurrence_on") or "") == flow["occurred_on"]
            and abs(
                float(item.get("expected_amount_krw") or 0)
                - float(flow["amount_krw"])
            ) <= 1e-9
            and (
                valuation_recorded_after is None
                or str(item.get("recorded_at") or "") > valuation_recorded_after
            )
            and (
                valuation_recorded_no_later_than is None
                or str(item.get("recorded_at") or "")
                <= valuation_recorded_no_later_than
            )
        ]
        candidates.sort(
            key=lambda item: str(item.get("recorded_at") or ""), reverse=True,
        )
        if (
            not candidates
            or str(candidates[0].get("valuation_id") or "") in used_ids
        ):
            attached.append(dict(flow))
            continue
        valuation = candidates[0]
        valuation_id = str(valuation["valuation_id"])
        used_ids.add(valuation_id)
        attached.append({
            **flow,
            "valuation_id": valuation_id,
            "valuation_recorded_at": str(valuation["recorded_at"]),
            "valuation_before_krw": float(valuation["total_value_krw"]),
            "valuation_expected_amount_krw": float(valuation["expected_amount_krw"]),
            "valuation_policy_fingerprint": policy_fingerprint,
            "valuation_source": "toss_account_query",
            "valuation_record_sha256": str(
                valuation.get("record_sha256") or ""
            ),
        })
    return attached


def _normalize_portfolio_external_cash_flows(
    raw_items: list[PortfolioExternalCashFlowRequest] | list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized = []
    seen: set[tuple[str, float]] = set()
    for item in raw_items:
        flow = _model_dict(item) if isinstance(item, BaseModel) else item
        amount = float(flow["amount_krw"])
        if amount == 0:
            raise ValueError("외부 입·출금은 0이 아닌 금액으로 입력하세요.")
        occurred_on = flow["occurred_on"]
        normalized_flow = {
            "occurred_on": (
                occurred_on.isoformat()
                if isinstance(occurred_on, date) else str(occurred_on)
            ),
            "amount_krw": amount,
        }
        key = (normalized_flow["occurred_on"], amount)
        if key in seen:
            raise ValueError(
                "같은 날 같은 금액의 입·출금은 시점을 구분할 수 없어요. 합계로 입력하거나 "
                "서로 다른 금액으로 확인하세요."
            )
        seen.add(key)
        normalized.append(normalized_flow)
    return normalized


@app.get("/api/portfolio-account-observations")
def api_portfolio_account_observations() -> dict[str, Any]:
    """현재 정책의 실계좌 파일럿과 로컬 관찰 원본을 보여준다."""
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        policy_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        items, store_integrity = portfolio_observation_store.load_with_metadata()
        cash_flow_valuations, cash_flow_store_integrity = (
            portfolio_cash_flow_valuation_store.load_with_metadata()
        )
        return {
            "items": items,
            "store_integrity": store_integrity,
            "cash_flow_store_integrity": cash_flow_store_integrity,
            "account_pilot": _account_pilot_analysis_from_records(
                saved, policy_fingerprint, items, cash_flow_valuations,
                store_integrity=store_integrity,
                cash_flow_store_integrity=cash_flow_store_integrity,
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/portfolio-account-observations/export")
def api_portfolio_account_observations_export() -> Response:
    """관찰·정정 감사이력·방법 지문을 읽기 전용 재현 JSON으로 내보낸다."""
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        items, store_integrity = portfolio_observation_store.load_with_metadata()
        if not items:
            raise ValueError("내보낼 실계좌 관찰 기록이 없어요.")
        cash_flow_valuations, cash_flow_store_integrity = (
            portfolio_cash_flow_valuation_store.load_with_metadata()
        )
        assessment = portfolio.assess_profile(saved)
        policy_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        account_pilot = _account_pilot_analysis_from_records(
            saved, policy_fingerprint, items, cash_flow_valuations,
            store_integrity=store_integrity,
            cash_flow_store_integrity=cash_flow_store_integrity,
        )
        bundle = {
            "schema_version": 4,
            "exported_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "current_policy_fingerprint": policy_fingerprint,
            "methodology_fingerprint": portfolio.account_pilot_methodology_fingerprint(),
            "methodology": portfolio.account_pilot_methodology(),
            "observations_sha256": portfolio.account_observations_fingerprint(items),
            "observation_store_integrity": store_integrity,
            "cash_flow_valuation_store_integrity": cash_flow_store_integrity,
            "cash_flow_valuations_sha256": (
                portfolio.account_cash_flow_valuations_fingerprint(
                    cash_flow_valuations,
                )
            ),
            "items": items,
            "cash_flow_valuations": cash_flow_valuations,
            "account_pilot": account_pilot,
            "import_supported": False,
            "boundary": (
                "이 파일은 개인 관찰의 백업·재현·감사용이며 서비스로 다시 가져오거나 "
                "수익·원금·성과 정확성을 인증하는 문서가 아니에요."
            ),
        }
        body = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    'attachment; filename="portfolio_account_observations_bundle.json"'
                ),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.post("/api/portfolio-account-cash-flow-valuation")
def api_portfolio_account_cash_flow_valuation(
    request: PortfolioCashFlowValuationRequest,
) -> dict[str, Any]:
    """외부 입·출금 실행 직전의 실계좌 평가액을 주문 없이 서버에서 기록한다."""
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        if assessment["status"] != "ready":
            raise ValueError("투자 준비 항목을 해결한 뒤 현금흐름 시점 평가액을 남기세요.")
        payload = _model_dict(request)
        expected_amount = float(payload["expected_amount_krw"])
        if expected_amount == 0:
            raise ValueError("예정 입·출금액은 0이 아니어야 해요.")
        market_regime = _load_market_regime()
        allocation = portfolio.target_allocation(
            assessment["confirmed_risk_level"], market_regime["regime"],
        )
        policy_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        observations = portfolio_observation_store.load()
        if not any(
            isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "") == policy_fingerprint
            for item in observations
        ):
            raise ValueError(
                "현재 실계좌 파일럿의 첫 기준점을 기록한 뒤 입·출금 직전 평가를 남기세요."
            )
        current_pilot = portfolio.analyze_account_pilot(
            observations, policy_fingerprint,
            declared_loss_ceiling_pct=_account_pilot_loss_ceiling(saved),
            loss_budget_ceiling_pct=_account_pilot_budget_ceiling(saved),
        )
        if current_pilot["status"] == "stale":
            raise ValueError(
                "마지막 월 관찰이 45일을 넘겼어요. 큰 입·출금 전에 오늘 월 관찰을 "
                "새 기준점으로 먼저 기록하세요."
            )
        if current_pilot["status"] == "invalid":
            raise ValueError("실계좌 관찰 오류를 먼저 확인한 뒤 입·출금 직전 평가를 남기세요.")
        account_analysis = _read_complete_portfolio_account(
            saved, allocation["final"],
            blocked_reason="입·출금 직전 평가는 기록만 하며 주문을 만들지 않아요.",
        )
        total_value = float(account_analysis["total_value_krw"])
        if expected_amount < 0 and total_value + expected_amount <= 0:
            raise ValueError("예정 출금 뒤 계좌 평가액이 0 이하가 될 수 없어요.")
        recorded_at = datetime.now(timezone.utc).astimezone().isoformat()
        expected_on = recorded_at[:10]
        valuation_id = hashlib.sha256(
            (
                f"{policy_fingerprint}|{recorded_at}|"
                f"{expected_on}|{expected_amount:.10f}|{total_value:.4f}"
            ).encode("utf-8")
        ).hexdigest()
        current_weights = account_analysis.get("current_weights") or {}
        valuation = {
            "schema_version": portfolio.ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION,
            "record_integrity_version": (
                portfolio.ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION
            ),
            "valuation_id": valuation_id,
            "recorded_at": recorded_at,
            "expected_occurrence_on": expected_on,
            "expected_amount_krw": expected_amount,
            "policy_fingerprint": policy_fingerprint,
            "total_value_krw": int(round(total_value)),
            "values_krw": {
                asset: int(round(float(
                    (account_analysis.get("values_krw") or {}).get(asset) or 0,
                )))
                for asset in portfolio.ASSET_CLASSES
            },
            "weights_pct": {
                asset: round(float(current_weights.get(asset) or 0), 6)
                for asset in portfolio.ASSET_CLASSES
            },
            "target_weights_pct": {
                asset: float(allocation["final"][asset])
                for asset in portfolio.ASSET_CLASSES
            },
            "data_source": "toss_account_query",
            "purpose": "before_external_cash_flow",
            "user_confirmation": True,
        }
        valuation["record_sha256"] = (
            portfolio.account_cash_flow_valuation_record_sha256(valuation)
        )
        items = portfolio_cash_flow_valuation_store.append(valuation)
        cash_flow_store_integrity = (
            portfolio_cash_flow_valuation_store.sealed_metadata(items)
        )
        return {
            "valuation": valuation,
            "store_integrity": cash_flow_store_integrity,
            **_cash_flow_valuation_summary(
                policy_fingerprint, observations, items,
            ),
            "boundary": (
                "평가 직후 같은 날 예정금액의 외부 입·출금을 실행해야 연결돼요. "
                "이 기록은 주문이나 이체를 실행하지 않아요."
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.post("/api/portfolio-account-observation")
def api_portfolio_account_observation(
    request: PortfolioAccountObservationRequest,
) -> dict[str, Any]:
    """서버가 실제 계좌를 조회해 표준 월 관찰 또는 조기 손실 체크포인트를 기록한다.

    클라이언트가 계좌 평가액을 보낼 수 없게 하고, 사용자는 이전 관찰 후
    외부에서 넣거나 뺀 현금의 날짜·금액만 확인한다. 주문 API는 호출하지 않는다.
    """
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        if assessment["status"] != "ready":
            raise ValueError("투자 준비 항목을 해결한 뒤 실계좌 파일럿 기준점을 남기세요.")
        market_regime = _load_market_regime()
        allocation = portfolio.target_allocation(
            assessment["confirmed_risk_level"], market_regime["regime"],
        )
        policy_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        stored = portfolio_observation_store.load()
        current_policy_items = [
            item for item in stored
            if isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "") == policy_fingerprint
        ]
        payload = _model_dict(request)
        observation_kind = str(payload["observation_kind"])
        if not current_policy_items and observation_kind == "loss_checkpoint":
            raise ValueError("첫 기록은 손실 체크포인트가 아니라 계좌 기준점으로 남기세요.")
        external_cash_flows = _normalize_portfolio_external_cash_flows(
            payload["external_cash_flows"],
        )
        if not current_policy_items and external_cash_flows:
            raise ValueError("첫 기준점에는 이전 구간이 없으므로 외부 입·출금을 넣지 않아요.")
        external_cash_flows = _attach_cash_flow_valuations(
            external_cash_flows, policy_fingerprint, stored,
            valuation_recorded_after=(
                max(
                    str(item.get("recorded_at") or "")
                    for item in current_policy_items
                )
                if current_policy_items else None
            ),
        )

        account_analysis = _read_complete_portfolio_account(
            saved, allocation["final"],
            blocked_reason="계좌 관찰은 기록만 하며 리밸런싱 주문을 만들지 않아요.",
        )
        total_value = float(account_analysis.get("total_value_krw") or 0)
        current_weights = account_analysis.get("current_weights") or {}
        max_deviation = max(
            abs(float(current_weights.get(asset) or 0) - float(allocation["final"][asset]))
            for asset in portfolio.ASSET_CLASSES
        )
        loss_ceiling_snapshot = _account_pilot_loss_ceiling_snapshot(saved)
        instrument_guard = account_analysis.get("instrument_eligibility_guard") or {}
        restricted_instruments = instrument_guard.get("restricted_holdings") or []
        observation = {
            "schema_version": portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION,
            "record_integrity_version": (
                portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION
            ),
            "recorded_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "policy_fingerprint": policy_fingerprint,
            "total_value_krw": int(round(total_value)),
            "values_krw": {
                asset: int(round(float((account_analysis.get("values_krw") or {}).get(asset) or 0)))
                for asset in portfolio.ASSET_CLASSES
            },
            "weights_pct": {
                asset: round(float(current_weights.get(asset) or 0), 6)
                for asset in portfolio.ASSET_CLASSES
            },
            "target_weights_pct": {
                asset: float(allocation["final"][asset]) for asset in portfolio.ASSET_CLASSES
            },
            "max_deviation_pct": round(max_deviation, 6),
            "instrument_eligibility_within_limit": (
                instrument_guard.get("within_limit") is True
            ),
            "restricted_instruments": restricted_instruments,
            **loss_ceiling_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": external_cash_flows,
            "note": str(payload.get("note") or "").strip(),
            "data_source": "toss_account_query",
            "observation_role": (
                "initial_baseline" if not current_policy_items else
                "loss_checkpoint" if observation_kind == "loss_checkpoint" else
                "monthly_observation"
            ),
        }
        observation["record_sha256"] = portfolio.account_observation_record_sha256(
            observation,
        )
        candidate_analysis = portfolio.analyze_account_pilot(
            [*stored, observation], policy_fingerprint,
            declared_loss_ceiling_pct=_account_pilot_loss_ceiling(saved),
            loss_budget_ceiling_pct=_account_pilot_budget_ceiling(saved),
        )
        if (
            current_policy_items
            and candidate_analysis["latest_interval_status"] not in {
                "valid", "gap_restart", "loss_checkpoint",
            }
        ):
            raise ValueError(candidate_analysis["message"])
        if candidate_analysis["latest_interval_status"] == "gap_restart":
            observation["observation_role"] = "restart_baseline"
            observation["record_sha256"] = (
                portfolio.account_observation_record_sha256(observation)
            )
        items = portfolio_observation_store.append(observation)
        store_integrity = portfolio_observation_store.sealed_metadata(items)
        cash_flow_valuations, cash_flow_store_integrity = (
            portfolio_cash_flow_valuation_store.load_with_metadata()
        )
        account_pilot = _account_pilot_analysis_from_records(
            saved,
            policy_fingerprint,
            items,
            cash_flow_valuations,
            store_integrity=store_integrity,
            cash_flow_store_integrity=cash_flow_store_integrity,
        )
        return {
            "observation": observation,
            "items": items,
            "store_integrity": store_integrity,
            "account_pilot": account_pilot,
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.post("/api/portfolio-account-observation-correction")
def api_portfolio_account_observation_correction(
    request: PortfolioAccountObservationCorrectionRequest,
) -> dict[str, Any]:
    """현재·이전 정책의 서버 평가액은 고정하고 입·출금만 감사이력과 함께 정정한다."""
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        policy_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        payload = _model_dict(request)
        target_recorded_at = str(payload["recorded_at"])
        external_cash_flows = _normalize_portfolio_external_cash_flows(
            payload["external_cash_flows"],
        )
        stored = portfolio_observation_store.load()
        targets = [
            item for item in stored
            if isinstance(item, dict)
            and str(item.get("recorded_at") or "") == target_recorded_at
        ]
        if len(targets) != 1:
            raise ValueError("전체 관찰 기록에서 정정 대상을 하나로 찾을 수 없어요.")
        target_policy_fingerprint = str(
            targets[0].get("policy_fingerprint") or ""
        ).strip()
        if not target_policy_fingerprint:
            raise ValueError("정정 대상의 정책 지문이 없어요.")
        matching = [
            item for item in stored
            if isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "")
            == target_policy_fingerprint
        ]
        ordered = sorted(matching, key=lambda item: str(item.get("recorded_at") or ""))
        target_index = ordered.index(targets[0])
        previous_recorded_at = (
            str(ordered[target_index - 1].get("recorded_at") or "")
            if target_index > 0 else None
        )
        external_cash_flows = _attach_cash_flow_valuations(
            external_cash_flows, target_policy_fingerprint, stored,
            exclude_recorded_at=target_recorded_at,
            valuation_recorded_after=previous_recorded_at,
            valuation_recorded_no_later_than=target_recorded_at,
        )
        if ordered and ordered[0] is targets[0] and external_cash_flows:
            raise ValueError("첫 기준점에는 이전 성과 구간이 없어 외부 입·출금을 넣을 수 없어요.")

        target_integrity_required = (
            target_policy_fingerprint.startswith(
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
            )
            or targets[0].get("schema_version")
            == portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION
            or targets[0].get("record_integrity_version")
            == portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION
        )
        target_integrity = portfolio.verify_account_observation_record(
            targets[0], required=target_integrity_required,
        )
        if not target_integrity["valid"]:
            raise ValueError(
                "손상된 관찰은 입·출금 정정으로 새 체크섬을 덮어쓸 수 없어요: "
                + str(target_integrity["error"])
            )
        amended_at = datetime.now(timezone.utc).astimezone().isoformat()
        amendment_entry = {
            "amended_at": amended_at,
            "reason": str(payload["reason"]).strip(),
            "previous_external_cash_flows": targets[0].get(
                "external_cash_flows"
            ) or [],
            "replacement_external_cash_flows": external_cash_flows,
        }
        candidate_target = {
            **targets[0],
            "cash_flows_confirmed": True,
            "external_cash_flows": external_cash_flows,
            "amendment_history": [
                *(targets[0].get("amendment_history") or []),
                amendment_entry,
            ],
        }
        if target_integrity["required"]:
            candidate_target["record_sha256"] = (
                portfolio.account_observation_record_sha256(candidate_target)
            )
        candidate_items = [
            candidate_target if item is targets[0] else item
            for item in stored
        ]
        candidate_analysis = portfolio.analyze_account_pilot(
            candidate_items, target_policy_fingerprint,
            declared_loss_ceiling_pct=(
                _account_pilot_loss_ceiling(saved)
                if target_policy_fingerprint == policy_fingerprint else None
            ),
            loss_budget_ceiling_pct=(
                _account_pilot_budget_ceiling(saved)
                if target_policy_fingerprint == policy_fingerprint else None
            ),
        )
        if targets[0] is not ordered[0]:
            target_date = target_recorded_at[:10]
            target_interval = next(
                (
                    row for row in candidate_analysis["intervals"]
                    if row["period_to"] == target_date
                ),
                None,
            )
            if (
                not target_interval
                or target_interval["status"] not in {
                    "valid", "gap_restart", "loss_checkpoint",
                }
            ):
                raise ValueError(
                    str((target_interval or {}).get("error") or "정정한 입·출금 구간이 올바르지 않아요.")
                )

        items, observation = portfolio_observation_store.amend_external_cash_flows(
            target_recorded_at,
            target_policy_fingerprint,
            external_cash_flows,
            str(payload["reason"]).strip(),
            amended_at,
        )
        store_integrity = portfolio_observation_store.sealed_metadata(items)
        cash_flow_valuations, cash_flow_store_integrity = (
            portfolio_cash_flow_valuation_store.load_with_metadata()
        )
        account_pilot = _account_pilot_analysis_from_records(
            saved,
            policy_fingerprint,
            items,
            cash_flow_valuations,
            store_integrity=store_integrity,
            cash_flow_store_integrity=cash_flow_store_integrity,
        )
        return {
            "observation": observation,
            "items": items,
            "store_integrity": store_integrity,
            "account_pilot": account_pilot,
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.get("/api/portfolio-plan")
def api_portfolio_plan(include_account: bool = True) -> dict[str, Any]:
    """저장된 설문과 캐시된 시장 데이터로 목표비중을 만들고, 계좌 연결 시 차이를 계산한다."""
    try:
        saved = portfolio_store.load()
        if saved is None:
            raise ValueError("먼저 투자 프로필 설문을 저장하세요.")
        assessment = portfolio.assess_profile(saved)
        profile_freshness = portfolio.assess_profile_freshness(saved.get("updated_at"))
        instrument_registry_guard = portfolio.assess_instrument_registry()
        market_regime = _load_market_regime()
        allocation = portfolio.target_allocation(
            assessment["confirmed_risk_level"], market_regime["regime"],
        )
        policy_fingerprint = portfolio.operating_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        account_pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(
            saved, assessment["confirmed_risk_level"],
        )
        account_pilot = _account_pilot_analysis(saved, account_pilot_fingerprint)
        adherence = portfolio.summarize_adherence(
            saved.get("review_history"), policy_fingerprint,
        )
        review = portfolio.next_quarterly_review(adherence["latest_reviewed_at"])
        stress_test = portfolio.build_stress_test(
            saved.get("investable_assets_krw", 0), allocation["final"],
            max_loss_budget_krw=saved.get("max_loss_budget_krw", 0),
            declared_loss_tolerance=saved.get("max_loss_tolerance"),
            can_invest=assessment["status"] == "ready",
        )
        historical_evidence = _portfolio_evidence_analysis(
            saved, allocation["final"], assessment["confirmed_risk_level"],
            forward_baseline_recorded_at=adherence["baseline_recorded_at"],
        )
        protected_capital_guard = portfolio.build_protected_capital_guard(saved)
        large_allocation_readiness = portfolio.build_large_allocation_readiness(
            assessment, stress_test, historical_evidence, adherence, review,
            market_regime=market_regime, profile_freshness=profile_freshness,
            protected_capital_guard=protected_capital_guard,
            instrument_registry_guard=instrument_registry_guard,
        )
        fixed_shock_ready = stress_test["capital_guard"]["status"] == "within_limits"
        historical_conflict = (
            historical_evidence["historical_guard"]["status"] == "over_observed_limits"
        )
        capital_ready = (
            assessment["status"] == "ready"
            and protected_capital_guard["meets_large_allocation_standard"]
            and fixed_shock_ready
            and not historical_conflict
            and profile_freshness["is_current"]
            and instrument_registry_guard["is_current"]
        )
        if assessment["status"] != "ready":
            capital_pause_reason = "투자 준비 항목을 해결하기 전에는 신규 투입과 리밸런싱 금액 제안을 만들지 않아요."
        elif not protected_capital_guard["meets_large_allocation_standard"]:
            capital_pause_reason = protected_capital_guard["message"]
        elif not profile_freshness["is_current"]:
            capital_pause_reason = profile_freshness["message"]
        elif not instrument_registry_guard["is_current"]:
            capital_pause_reason = instrument_registry_guard["message"]
        elif not fixed_shock_ready:
            capital_pause_reason = stress_test["capital_guard"]["message"]
        elif historical_conflict:
            capital_pause_reason = historical_evidence["historical_guard"]["message"]
        else:
            capital_pause_reason = None
        warnings: list[str] = []
        if market_regime["regime"] == "unavailable":
            warnings.append(market_regime["reason"])
        if account_pilot.get("prior_policy_loss_breach"):
            warnings.append(str(
                account_pilot.get("prior_policy_loss_experience_note")
                or "이전 정책의 실계좌 손실 기준 초과 기록을 다시 확인하세요."
            ))
        account_pilot_loss_guard = portfolio.build_account_pilot_loss_guard(
            account_pilot,
        )
        if account_pilot_loss_guard["blocks_amounts"]:
            warnings.append(account_pilot_loss_guard["message"])

        account_analysis: dict[str, Any] | None = None
        account_safety_ready: bool | None = None
        account_safety_reason: str | None = None
        holdings_api_scope_confirmed = _holdings_api_scope_confirmed(saved)
        if include_account:
            try:
                client = get_client()
                holdings = account.get_holdings(client)
                buying_krw = order.get_buying_power(client, "KRW")
                buying_usd = order.get_buying_power(client, "USD")
                try:
                    exchange_rate = market.get_exchange_rate(client)
                except Exception:  # noqa: BLE001
                    exchange_rate = None
                holdings_items = holdings.get("items", [])
                current_loss_guard = portfolio.build_current_unrealized_loss_guard(
                    holdings_items, exchange_rate,
                    saved.get("max_loss_budget_krw", 0),
                    reported_profit_loss_values=(
                        _holdings_reported_profit_loss_values(holdings)
                    ),
                    require_reported_profit_loss=True,
                )
                security_types = _load_security_types(
                    client,
                    [str(item.get("symbol") or "") for item in holdings_items],
                    include_metadata=True,
                )
                preliminary_account = portfolio.analyze_account(
                    holdings_items, buying_krw, buying_usd, exchange_rate,
                    allocation["final"], security_types=security_types,
                    classification_overrides=saved.get("classification_overrides", {}),
                    threshold_pct=portfolio.PORTFOLIO_REBALANCE_THRESHOLD_PCT,
                    can_rebalance=False,
                    blocked_reason="연결 계좌의 분석 범위와 손실예산을 확인하고 있어요.",
                    reported_market_values=_holdings_reported_market_values(holdings),
                    require_reported_market_values=True,
                    require_security_metadata=True,
                )
                scope_guard = portfolio.build_account_scope_guard(
                    saved.get("investable_assets_krw", 0),
                    preliminary_account["total_value_krw"],
                    account_complete=preliminary_account["account_complete"],
                )
                account_stress = portfolio.build_stress_test(
                    preliminary_account["total_value_krw"], allocation["final"],
                    max_loss_budget_krw=saved.get("max_loss_budget_krw", 0),
                    declared_loss_tolerance=saved.get("max_loss_tolerance"),
                    can_invest=assessment["status"] == "ready",
                )
                account_loss_guard = account_stress["capital_guard"]
                account_reference_loss_guard = portfolio.build_account_reference_loss_guard(
                    preliminary_account["total_value_krw"],
                    saved.get("max_loss_budget_krw", 0),
                    stress_test,
                    historical_evidence,
                )
                cash_continuity_guard = portfolio.build_account_cash_continuity_guard(
                    account_pilot,
                    (preliminary_account.get("values_krw") or {}).get("cash"),
                )
                scale_continuity_guard = portfolio.build_account_scale_continuity_guard(
                    account_pilot, preliminary_account.get("total_value_krw"),
                )
                interim_loss_guard = portfolio.build_account_interim_loss_guard(
                    account_pilot,
                    preliminary_account.get("total_value_krw"),
                    saved.get("max_loss_budget_krw", 0),
                )
                account_safety_ready = bool(
                    capital_ready
                    and not account_pilot_loss_guard["blocks_amounts"]
                    and holdings_api_scope_confirmed
                    and scope_guard["can_use_account_amounts"]
                    and not cash_continuity_guard["blocks_amounts"]
                    and not scale_continuity_guard["blocks_amounts"]
                    and not interim_loss_guard["blocks_amounts"]
                    and preliminary_account["instrument_eligibility_guard"]["within_limit"]
                    and account_loss_guard["status"] == "within_limits"
                    and current_loss_guard["status"] == "within_limits"
                    and account_reference_loss_guard["status"] != "over_limits"
                )
                if not holdings_api_scope_confirmed:
                    account_safety_reason = portfolio.TOSS_HOLDINGS_API_SCOPE_NOTE
                elif not capital_ready:
                    account_safety_reason = capital_pause_reason
                elif account_pilot_loss_guard["blocks_amounts"]:
                    account_safety_reason = account_pilot_loss_guard["message"]
                elif not scope_guard["can_use_account_amounts"]:
                    account_safety_reason = scope_guard["message"]
                elif cash_continuity_guard["blocks_amounts"]:
                    account_safety_reason = cash_continuity_guard["message"]
                elif scale_continuity_guard["blocks_amounts"]:
                    account_safety_reason = scale_continuity_guard["message"]
                elif interim_loss_guard["blocks_amounts"]:
                    account_safety_reason = interim_loss_guard["message"]
                elif not preliminary_account["instrument_eligibility_guard"]["within_limit"]:
                    account_safety_reason = preliminary_account[
                        "instrument_eligibility_guard"
                    ]["message"]
                elif account_loss_guard["status"] != "within_limits":
                    account_safety_reason = (
                        "연결 계좌 실제 총액 기준으로 다시 계산한 결과, "
                        + account_loss_guard["message"]
                    )
                elif account_reference_loss_guard["status"] == "over_limits":
                    account_safety_reason = account_reference_loss_guard["message"]
                elif current_loss_guard["status"] != "within_limits":
                    account_safety_reason = current_loss_guard["message"]
                else:
                    account_safety_reason = None
                rebalance_blocked_reason = (
                    account_safety_reason
                    or f"다음 분기 점검일({review['next_review_date']}) 전에는 금액 제안을 만들지 않아요."
                )
                final_account = portfolio.analyze_account(
                    holdings_items, buying_krw, buying_usd, exchange_rate,
                    allocation["final"], security_types=security_types,
                    classification_overrides=saved.get("classification_overrides", {}),
                    threshold_pct=portfolio.PORTFOLIO_REBALANCE_THRESHOLD_PCT,
                    can_rebalance=account_safety_ready and review["is_due"],
                    blocked_reason=rebalance_blocked_reason,
                    reported_market_values=_holdings_reported_market_values(holdings),
                    require_reported_market_values=True,
                    require_security_metadata=True,
                )
                account_analysis = {
                    "connected": True,
                    **final_account,
                    "holdings_api_scope_confirmed": holdings_api_scope_confirmed,
                    "holdings_api_scope_note": portfolio.TOSS_HOLDINGS_API_SCOPE_NOTE,
                    "scope_guard": scope_guard,
                    "account_pilot_loss_guard": account_pilot_loss_guard,
                    "cash_continuity_guard": cash_continuity_guard,
                    "scale_continuity_guard": scale_continuity_guard,
                    "interim_loss_guard": interim_loss_guard,
                    "loss_guard": account_loss_guard,
                    "reference_loss_guard": account_reference_loss_guard,
                    "current_loss_guard": current_loss_guard,
                }
            except Exception as e:  # noqa: BLE001
                account_analysis = {
                    "connected": False,
                    "error": str(e),
                    "actionable": False,
                }

        if account_analysis and account_analysis.get("connected"):
            large_allocation_readiness = (
                portfolio.add_account_checks_to_large_allocation_readiness(
                    large_allocation_readiness,
                    account_analysis["scope_guard"],
                    account_analysis["loss_guard"],
                    account_analysis["current_loss_guard"],
                    account_analysis,
                    account_pilot,
                    account_reference_loss_guard=account_analysis["reference_loss_guard"],
                    holdings_api_scope_confirmed=holdings_api_scope_confirmed,
                )
            )
        else:
            account_check_reason = (
                "토스 계좌를 현재 검증하지 못했어요. 연결 설정을 확인하고 계좌를 포함해 "
                "다시 조회하세요."
                if include_account else
                "이번 조회에서는 토스 계좌 검증을 생략했어요. 목표비중은 볼 수 있지만 "
                "큰 비중 검토에는 현재 계좌 조회가 필요해요."
            )
            large_allocation_readiness = (
                portfolio.add_unavailable_account_checks_to_large_allocation_readiness(
                    large_allocation_readiness,
                    account_pilot,
                    reason=account_check_reason,
                )
            )
        account_cash_krw: float | None = None
        account_buying_power_krw: float | None = None
        required_cash_reserve_krw: float | None = None
        if (
            account_analysis
            and account_analysis.get("connected")
            and account_analysis.get("account_complete")
            and isinstance(account_analysis.get("values_krw"), dict)
        ):
            account_cash_krw = float(account_analysis["values_krw"].get("cash") or 0)
            account_buying_power_krw = float(
                account_analysis.get("buying_power_cash_krw") or 0
            )
            required_cash_reserve_krw = (
                float(account_analysis.get("total_value_krw") or 0)
                * float(allocation["final"]["cash"])
                / 100
            )
        entry_plan_comparison = portfolio.build_entry_plan_comparison(
            large_allocation_readiness,
            stress_test,
            historical_evidence,
            saved.get("investable_assets_krw", 0),
            planned_lump_sum_krw=saved.get("planned_lump_sum_krw", 0),
            account_cash_krw=account_cash_krw,
            account_buying_power_krw=account_buying_power_krw,
            required_cash_reserve_krw=required_cash_reserve_krw,
            account_reference_loss_guard=(
                account_analysis.get("reference_loss_guard")
                if account_analysis and account_analysis.get("connected") else None
            ),
            account_pilot_latest_value_krw=account_pilot.get(
                "latest_total_value_krw"
            ),
        )
        account_values = None
        if (account_analysis and account_analysis.get("connected")
                and not account_analysis.get("unclassified")
                and not account_analysis.get("excluded_symbols")):
            account_values = account_analysis.get("values_krw")
        contribution_can_invest = bool(
            capital_ready and not account_pilot_loss_guard["blocks_amounts"]
        )
        contribution_blocked_reason = (
            account_pilot_loss_guard["message"]
            if account_pilot_loss_guard["blocks_amounts"] else capital_pause_reason
        )
        if account_analysis and account_analysis.get("connected"):
            contribution_can_invest = bool(account_safety_ready)
            contribution_blocked_reason = account_safety_reason
        contribution_plan = portfolio.build_contribution_plan(
            saved.get("monthly_contribution_krw", 0),
            saved.get("monthly_contribution_day", 25),
            allocation["final"],
            current_values_krw=account_values,
            can_invest=contribution_can_invest,
            blocked_reason=contribution_blocked_reason,
        )
        if stress_test["capital_guard"]["status"] == "over_limits":
            warnings.append(stress_test["capital_guard"]["message"])
        if historical_conflict:
            warnings.append(historical_evidence["historical_guard"]["message"])
        if not protected_capital_guard["meets_large_allocation_standard"]:
            warnings.append(protected_capital_guard["message"])
        if not profile_freshness["is_current"]:
            warnings.append(profile_freshness["message"])
        if not instrument_registry_guard["is_current"]:
            warnings.append(instrument_registry_guard["message"])
        return {
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "assessment": assessment,
            "profile_freshness": profile_freshness,
            "profile_integrity": _portfolio_profile_integrity("match"),
            "instrument_registry_guard": instrument_registry_guard,
            "protected_capital_guard": protected_capital_guard,
            "allocation": allocation,
            "market_regime": market_regime,
            "review": review,
            "adherence": adherence,
            "account_pilot": account_pilot,
            "account_pilot_loss_guard": account_pilot_loss_guard,
            "large_allocation_readiness": large_allocation_readiness,
            "entry_plan_comparison": entry_plan_comparison,
            "operating_policy": portfolio.build_operating_policy(
                saved, assessment["confirmed_risk_level"],
            ),
            "goal_funding": portfolio.build_goal_funding_plan(saved),
            "contribution_plan": contribution_plan,
            "stress_test": stress_test,
            "historical_evidence": historical_evidence,
            "instruments": portfolio.instrument_examples() if assessment["status"] == "ready" else [],
            "account": account_analysis,
            "warnings": warnings,
            "disclaimer": (
                "개인 연구용 자산배분 참고 정보이며 금융회사의 공식 적합성 평가나 투자자문이 "
                "아니에요. 수익을 보장하지 않고 실제 주문은 생성하지 않아요."
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.post("/api/portfolio-market/refresh")
def api_portfolio_market_refresh() -> dict[str, Any]:
    """사용자가 명시적으로 요청했을 때만 VT 일봉을 갱신한다."""
    try:
        previous_market_regime = _load_market_regime()
        candles = market.get_all_candles(get_client(), "VT", interval="1d", limit=400)
        if not candles:
            raise RuntimeError("VT 일봉을 받지 못했어요.")
        market_regime = portfolio.analyze_market_regime(candles)
        previous_data_as_of = previous_market_regime.get("data_as_of")
        current_data_as_of = market_regime.get("data_as_of")
        if (
            previous_data_as_of
            and current_data_as_of
            and date.fromisoformat(str(current_data_as_of))
            < date.fromisoformat(str(previous_data_as_of))
        ):
            raise ValueError(
                "새 VT 데이터의 최신 완료월이 기존 캐시보다 과거예요 "
                f"({current_data_as_of} < {previous_data_as_of}). 기존 캐시를 유지했어요."
            )
        if market_regime["regime"] == "unavailable":
            raise ValueError(
                f"새 VT 일봉으로 유효한 완료월 신호를 만들 수 없어 기존 캐시를 유지했어요. "
                f"{market_regime['reason']}"
            )
        cache.save_candles(
            "VT", "1d", candles, cache_dir=CACHE_DIR,
            data_source=cache.CANDLE_CACHE_TOSS_DATA_SOURCE,
        )
        market_regime["cache_metadata"] = cache.candle_cache_metadata(
            "VT", "1d", cache_dir=CACHE_DIR,
        )
        cache_update_mode = (
            "initial"
            if not previous_data_as_of else
            "advanced"
            if str(current_data_as_of) > str(previous_data_as_of) else
            "same_completed_month"
        )
        diagnostics: dict[str, Any] | None
        try:
            diagnostics = {
                risk: portfolio.evaluate_market_overlay(candles, risk)
                for risk in portfolio.RISK_LEVELS
            }
        except ValueError:
            diagnostics = None
        return {
            "symbol": "VT", "candle_count": len(candles),
            "market_regime": market_regime,
            "cache_update": {
                "mode": cache_update_mode,
                "previous_data_as_of": previous_data_as_of,
                "current_data_as_of": current_data_as_of,
                "completed_month_rollback_blocked": True,
            },
            "policy_diagnostics": diagnostics,
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


@app.post("/api/portfolio-review-completed")
def api_portfolio_review_completed(req: PortfolioReviewRequest) -> dict[str, Any]:
    try:
        reviewed_at = datetime.now(timezone.utc).astimezone().date().isoformat()
        checks = _model_dict(req)
        review_context: dict[str, Any] = {}

        def append_review(current: dict[str, Any]) -> dict[str, Any]:
            assessment = portfolio.assess_profile(current)
            policy_fingerprint = portfolio.operating_policy_fingerprint(
                current, assessment["confirmed_risk_level"],
            )
            current_adherence = portfolio.summarize_adherence(
                current.get("review_history"), policy_fingerprint,
            )
            current_schedule = portfolio.next_quarterly_review(
                current_adherence["latest_reviewed_at"],
            )
            if current_adherence["policy_records"] > 0 and not current_schedule["is_due"]:
                raise ValueError(
                    f"다음 정책 점검일은 {current_schedule['next_review_date']}이에요. "
                    "예정일 전 기록은 분기 준수 증거로 저장하지 않아요."
                )
            baseline_only = current_adherence["policy_records"] == 0
            review_context["policy_fingerprint"] = policy_fingerprint
            return portfolio_store.apply_review(
                current,
                reviewed_at,
                adherence=checks,
                policy_fingerprint=policy_fingerprint,
                baseline_only=baseline_only,
            )

        saved = portfolio_store.update_profile(append_review)
        policy_fingerprint = str(review_context["policy_fingerprint"])
        return {
            "profile": saved,
            "review": portfolio.next_quarterly_review(reviewed_at),
            "adherence": portfolio.summarize_adherence(
                saved.get("review_history"), policy_fingerprint,
            ),
        }
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


# ── 기존 종목별 리밸런싱 제안(호환용) ────────────────────────────────────

def _holdings_value_by_symbol(
    items: list[dict[str, Any]], exchange_rate: float | None,
) -> tuple[dict[str, float], list[str]]:
    """보유 종목 리스트를 종목별 평가금액(원화 환산) dict 로 변환한다.

    평가금액은 quantity × lastPrice 로 직접 계산한다 — /api/tax-summary 와 같은 이유로
    항목별 marketValue 필드의 통화별 구조가 문서에 불명확해서다. 해외 종목은 환율로 원화
    환산하고, 환율을 모르면(조회 실패) 원화 단일 통화 가정이 깨지므로 계산에서 제외한다
    (제외된 심볼 목록도 함께 반환 — 안 그러면 "환율 조회 실패로 전량 매도 대상처럼
    보이는" 상황을 사용자가 이유 없이 마주치게 된다).
    """
    result: dict[str, float] = {}
    excluded: list[str] = []
    for it in items:
        symbol = it.get("symbol")
        qty = _to_num(it.get("quantity"))
        last = _to_num(it.get("lastPrice"))
        if not symbol or qty is None or last is None:
            continue
        value_native = qty * last
        currency = str(it.get("currency") or "KRW").upper()
        if currency == "KRW":
            value_krw = value_native
        elif exchange_rate is not None:
            value_krw = value_native * exchange_rate
        else:
            excluded.append(symbol)
            continue
        result[symbol] = result.get(symbol, 0.0) + value_krw
    return result, excluded


class RebalancePlanRequest(BaseModel):
    target_weights: dict[str, float]
    threshold_pct: float = 5.0


@app.post("/api/rebalance-plan")
def api_rebalance_plan(req: RebalancePlanRequest) -> dict[str, Any]:
    """실제 계좌 보유 비중이 목표 비중에서 얼마나 벗어났는지 계산한다 — 제안만 하고 주문은 없다.

    Hummingbot의 Inventory Skew 아이디어를 참고했지만, 여기서는 마켓메이킹 스프레드가 아니라
    "실제 계좌"의 보유 종목 시가총액 비중을 목표 비중과 비교해 안내만 한다
    (`toss.rebalance.compute_rebalance_plan` 참고 — 실주문 코드는 호출하지 않는다).
    """
    try:
        client = get_client()
        holdings = account.get_holdings(client)
        items = holdings.get("items", [])

        exchange_rate: float | None = None
        try:
            exchange_rate = market.get_exchange_rate(client)
        except Exception:  # noqa: BLE001
            exchange_rate = None

        values, excluded = _holdings_value_by_symbol(items, exchange_rate)
        plan = rebalance.compute_rebalance_plan(
            values, req.target_weights, threshold_pct=req.threshold_pct,
        )
        if excluded:
            plan["excluded_symbols"] = excluded
            plan["note"] = (
                f"환율 조회 실패로 {', '.join(excluded)} 은(는) 계산에서 제외됐어요 — "
                "위 비중·제안은 이 종목들을 뺀 나머지 기준이에요."
            )
        return plan
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
