"""시세 조회 API (1단계 범위).

rate limit: 시세 초당 15회, 캔들 초당 20회
symbol 표기: 국내 6자리 코드("005930"), 미국 티커("AAPL")
"""
from __future__ import annotations

from typing import Any

from .client import TossClient


def get_prices(client: TossClient, symbols: list[str]) -> list[dict[str, Any]]:
    """현재가 조회. 한 번에 최대 200개 종목.

    반환 항목 예: {"symbol": "005930", "timestamp": ..., "lastPrice": ..., "currency": ...}
    """
    if not symbols:
        return []
    if len(symbols) > 200:
        raise ValueError("현재가 조회는 한 번에 최대 200개 종목까지 가능해요.")
    data = client.get("/api/v1/prices", params={"symbols": ",".join(symbols)})
    return data.get("result", []) if isinstance(data, dict) else data


VALID_STOCK_MARKETS = (
    "KOSPI", "KOSDAQ", "NYSE", "NASDAQ", "AMEX", "KR_ETC", "US_ETC",
)


def get_all_stocks(
    client: TossClient,
    market: str,
    security_type: str | None = "STOCK",
    common_share: bool | None = True,
) -> list[dict[str, Any]]:
    """market 에 등록된 전체 종목 목록. 페이지네이션 없음(필터 결과 전체가 한 번에 옴).

    반환 항목 예: {"symbol": "005930", "name": "삼성전자", "securityType": "STOCK",
                   "isCommonShare": true, "isinCode": "..."}
    market 별 최대 수천 건이라 자주 호출하지 말고 로컬에 캐싱해서 쓸 것(토스 권장: 하루 1회).
    common_share=True(기본값)면 우선주를 제외한 보통주만 온다 — 검색·매매는 거의 항상
    보통주 기준이라, "삼성전자우" 같은 우선주가 섞여 혼동되는 걸 기본으로 막는다.
    """
    if market not in VALID_STOCK_MARKETS:
        raise ValueError(f"market 은 {VALID_STOCK_MARKETS} 중 하나여야 해요 (입력: {market}).")
    params: dict[str, Any] = {"market": market}
    if security_type:
        params["securityType"] = security_type
    if common_share is not None:
        params["commonShare"] = str(common_share).lower()
    data = client.get("/api/v1/stocks/all", params=params)
    result = data.get("result") if isinstance(data, dict) else data
    return result or []


def get_candles(
    client: TossClient,
    symbol: str,
    interval: str = "1d",   # "1m" | "1d"
    count: int = 100,        # 최대 200
    before: str | None = None,  # ISO 8601, 페이지네이션용
    adjusted: bool = True,
) -> dict[str, Any]:
    """캔들(봉) 조회.

    반환: {"candles": [{timestamp, openPrice, highPrice, lowPrice, closePrice, volume, currency}, ...],
           "nextBefore": "..." 또는 None}
    nextBefore 를 before 파라미터로 넘기면 다음 페이지를 조회할 수 있다.
    """
    if interval not in ("1m", "1d"):
        raise ValueError("interval 은 '1m' 또는 '1d' 만 지원돼요.")
    if not 1 <= count <= 200:
        raise ValueError("count 는 1~200 사이여야 해요.")
    params: dict[str, Any] = {
        "symbol": symbol,
        "interval": interval,
        "count": count,
        "adjusted": str(adjusted).lower(),
    }
    if before:
        params["before"] = before
    data = client.get("/api/v1/candles", params=params)
    result = data.get("result") if isinstance(data, dict) else None
    # result 가 리스트로 오는 스펙([CandlePageResponse])과 객체로 오는 경우 모두 처리
    if isinstance(result, list):
        return result[0] if result else {"candles": [], "nextBefore": None}
    return result or {"candles": [], "nextBefore": None}


def get_all_candles(
    client: TossClient,
    symbol: str,
    interval: str = "1d",
    limit: int = 1000,
) -> list[dict[str, Any]]:
    """페이지네이션을 따라가며 과거 캔들을 limit 개까지 수집 (백테스팅용)."""
    candles: list[dict[str, Any]] = []
    before: str | None = None
    while len(candles) < limit:
        page = get_candles(client, symbol, interval,
                           count=min(200, limit - len(candles)), before=before)
        batch = page.get("candles", [])
        if not batch:
            break
        candles.extend(batch)
        before = page.get("nextBefore")
        if not before:
            break
    return candles


def get_index_candles(
    client: TossClient,
    index_symbol: str,
    interval: str = "1d",
    count: int = 100,
    before: str | None = None,
) -> dict[str, Any]:
    """지수(코스피·나스닥 등) 캔들 조회. get_candles 와 응답 형태가 같다.

    index_symbol: 지수 코드 — 정확한 코드는 개발자센터 문서(market-indicators) 참고.
    backtest.build_regime_filter() 로 레짐(추세) 필터를 만들 때 쓴다.
    """
    if interval not in ("1m", "1d"):
        raise ValueError("interval 은 '1m' 또는 '1d' 만 지원돼요.")
    if not 1 <= count <= 200:
        raise ValueError("count 는 1~200 사이여야 해요.")
    params: dict[str, Any] = {"interval": interval, "count": count}
    if before:
        params["before"] = before
    data = client.get(f"/api/v1/market-indicators/{index_symbol}/candles", params=params)
    result = data.get("result") if isinstance(data, dict) else None
    if isinstance(result, list):
        return result[0] if result else {"candles": [], "nextBefore": None}
    return result or {"candles": [], "nextBefore": None}


def get_exchange_rate(client: TossClient, currency_pair: str = "USD/KRW") -> float:
    """환율 조회. GET /api/v1/exchange-rate.

    ⚠️ tossapiguide.md 에는 이 엔드포인트가 경로만 나와 있고(163번째 줄 근처) 요청
    파라미터·응답 필드 예시가 없다("미국 주식 원화 환산 수익률은 /api/v1/exchange-rate
    와 조합해서 직접 계산" — 394번째 줄 근처). 그래서 이 함수는 방어적으로 짠다:

    - 요청은 다른 엔드포인트 관례(camelCase)를 따라 `currencyPair` 파라미터로 보낸다.
    - 응답의 `result` 가 리스트({"result": [...]})로 오든 객체({"result": {...}})로 오든
      둘 다 처리한다.
    - 통화쌍을 나타내는 필드명 후보(`currencyPair`/`pair`/`symbol`)와 환율 값을 나타내는
      필드명 후보(`rate`/`exchangeRate`/`price`)를 순서대로 시도한다.
    - 후보를 전부 시도해도 값을 못 찾으면 조용히 0/1 같은 잘못된 값을 반환하지 않고
      `RuntimeError` 로 명확히 실패시킨다(원본 응답 일부를 메시지에 포함).

    실제 필드명은 tossapiguide.md 에 없으므로 사용자가 로컬에서 `python main.py`
    (또는 이 함수를 직접) 한 번 호출해 실제 응답을 확인한 뒤, 필요하면 위 후보
    리스트를 조정해야 한다.
    """
    data = client.get("/api/v1/exchange-rate", params={"currencyPair": currency_pair})
    result = data.get("result") if isinstance(data, dict) else data

    candidates: list[dict[str, Any]] = []
    if isinstance(result, list):
        candidates = [r for r in result if isinstance(r, dict)]
    elif isinstance(result, dict):
        candidates = [result]

    pair_keys = ("currencyPair", "pair", "symbol")
    rate_keys = ("rate", "exchangeRate", "price")

    row: dict[str, Any] | None = None
    if len(candidates) == 1:
        row = candidates[0]
    else:
        for c in candidates:
            if any(c.get(pk) == currency_pair for pk in pair_keys):
                row = c
                break

    if row is not None:
        for rk in rate_keys:
            v = row.get(rk)
            if v is not None:
                try:
                    return float(v)
                except (TypeError, ValueError):
                    continue

    raise RuntimeError(
        f"환율 응답에서 {currency_pair} 값을 찾지 못했어요 — 응답 필드명이 예상(예: "
        f"currencyPair/pair/symbol, rate/exchangeRate/price)과 다를 수 있어요. "
        f"원본 응답 일부: {str(data)[:300]}"
    )


def get_all_index_candles(
    client: TossClient,
    index_symbol: str,
    interval: str = "1d",
    limit: int = 1000,
) -> list[dict[str, Any]]:
    """get_all_candles 와 동일한 페이지네이션 방식으로 지수 캔들을 limit 개까지 수집."""
    candles: list[dict[str, Any]] = []
    before: str | None = None
    while len(candles) < limit:
        page = get_index_candles(client, index_symbol, interval,
                                 count=min(200, limit - len(candles)), before=before)
        batch = page.get("candles", [])
        if not batch:
            break
        candles.extend(batch)
        before = page.get("nextBefore")
        if not before:
            break
    return candles
