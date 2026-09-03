"""오늘 브리핑 — 보유 종목과 관심 종목을 한 표로 합쳐 "오늘 무엇부터 볼지"를 계산한다.

캔들은 **캐시된 것만** 읽는다(네트워크 호출 없음). 캐시가 없는 종목은 error 를 담은 행으로
내려보내고, 실제 수집은 사용자가 명시적으로 /api/brief/fetch 를 눌렀을 때만 한다 —
홈 화면을 여는 것만으로 수십 종목을 수집하면 rate limit 에 걸리고 첫 로딩이 멈춘다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from toss import backtest, cache

# 표 정렬 우선순위 — 낮을수록 위. "오늘 볼 것"부터 올라오게 한다.
VERDICT_ORDER = {"buy": 0, "sell": 1, "risk": 2, "watch": 3, "unknown": 4}

# MA20 신호와 낙폭 계산에 필요한 최소 캔들 수.
MIN_CANDLES = 60

# 키: (symbol, 캔들 캐시 파일의 mtime). 파일이 안 바뀌면 재계산하지 않는다 —
# "시간이 지났다"와 "데이터가 바뀌었다"는 다르고, 재계산의 근거는 후자뿐이다.
_memo: dict[tuple[str, float], dict[str, Any]] = {}


def _risk_label(max_drawdown_pct: float) -> str:
    if max_drawdown_pct >= 35:
        return "낙폭 큼"
    if max_drawdown_pct >= 20:
        return "주의"
    return "완만"


def _unknown(error: str) -> dict[str, Any]:
    return {
        "action": None,
        "verdict": "unknown",
        "risk_label": None,
        "max_drawdown_pct": None,
        "error": error,
    }


def analyze_symbol(symbol: str, cache_dir: Path | str) -> dict[str, Any]:
    """캐시된 캔들만으로 오늘 판단과 위험 라벨을 계산한다.

    네트워크를 절대 타지 않는다(load_candles 에 client=None 을 넘긴다).
    """
    path = Path(cache_dir) / f"{symbol}_1d.json"
    if not path.exists():
        return _unknown("캔들 캐시가 없어요 — 시세를 먼저 받아주세요.")

    key = (symbol, path.stat().st_mtime)
    cached = _memo.get(key)
    if cached is not None:
        return cached

    try:
        candles = cache.load_candles(None, symbol, need=MIN_CANDLES, cache_dir=cache_dir)
        signal = backtest.latest_signal_for("ma", candles, short_window=5, long_window=20)
        benchmark = backtest.run_buy_and_hold(symbol, candles)
        max_drawdown_pct = benchmark.max_drawdown_pct
        risk_label = _risk_label(max_drawdown_pct)
        action = signal["action"]
        # 낙폭이 크면 신호가 무엇이든 위험을 먼저 보여준다 — 수익률만 보고 따라 사는 걸 막는다.
        if risk_label == "낙폭 큼":
            verdict = "risk"
        else:
            verdict = {"BUY": "buy", "SELL": "sell"}.get(action, "watch")
        result = {
            "action": action,
            "verdict": verdict,
            "risk_label": risk_label,
            "max_drawdown_pct": round(max_drawdown_pct, 2),
            "error": None,
        }
    except (ValueError, RuntimeError, KeyError) as e:
        result = _unknown(str(e))

    _memo[key] = result
    return result


def _to_float(value: Any) -> float | None:
    """토스 API 는 숫자를 문자열로 내려준다 — 빈 값/None/파싱 실패는 전부 None."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _row(symbol: str, name: str | None, held: bool,
         holding: dict[str, Any] | None, cache_dir: Path | str) -> dict[str, Any]:
    analysis = analyze_symbol(symbol, cache_dir)
    return {
        "symbol": symbol,
        "name": name,
        "held": held,
        "quantity": (holding or {}).get("quantity"),
        "profit_loss_rate": _to_float(((holding or {}).get("profitLoss") or {}).get("rate")),
        **analysis,
    }


def build_rows(
    holdings_items: list[dict[str, Any]],
    watchlist_items: list[dict[str, Any]],
    cache_dir: Path | str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """보유 ∪ 관심 종목 행을 만들고, 캐시가 없어 계산하지 못한 심볼 목록을 함께 돌려준다.

    같은 종목이 양쪽에 있으면 보유 쪽 정보를 쓴다(손익을 보여줄 수 있으므로).
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in holdings_items:
        symbol = item.get("symbol")
        if not symbol or symbol in seen:
            continue
        rows.append(_row(symbol, item.get("name"), True, item, cache_dir))
        seen.add(symbol)

    for item in watchlist_items:
        symbol = item.get("symbol")
        if not symbol or symbol in seen:
            continue
        rows.append(_row(symbol, item.get("name"), False, None, cache_dir))
        seen.add(symbol)

    rows.sort(key=lambda r: (VERDICT_ORDER[r["verdict"]], not r["held"], r["symbol"]))
    missing = [r["symbol"] for r in rows if r["verdict"] == "unknown"]
    return rows, missing
