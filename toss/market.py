"""시세 조회 API (1단계 범위).

rate limit: 시세 초당 15회, 캔들 초당 20회
symbol 표기: 국내 6자리 코드("005930"), 미국 티커("AAPL")
"""
from __future__ import annotations

import math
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
    """공식 `baseCurrency`/`quoteCurrency` 계약으로 환율을 조회한다.

    반환값은 1 base currency의 quote currency 가격이다. 응답의 두 통화가
    요청과 정확히 같고 `rate`가 양의 유한한 숫자일 때만 사용한다.
    """
    normalized_pair = str(currency_pair).strip().upper()
    parts = normalized_pair.split("/")
    if (
        len(parts) != 2
        or any(part not in {"KRW", "USD"} for part in parts)
        or parts[0] == parts[1]
    ):
        raise ValueError("currency_pair 는 USD/KRW 또는 KRW/USD 여야 해요.")
    base_currency, quote_currency = parts
    data = client.get(
        "/api/v1/exchange-rate",
        params={
            "baseCurrency": base_currency,
            "quoteCurrency": quote_currency,
        },
    )
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        raise RuntimeError(f"환율 응답 형식을 확인할 수 없어요: {str(data)[:300]}")

    response_base = str(result.get("baseCurrency") or "").upper()
    response_quote = str(result.get("quoteCurrency") or "").upper()
    if response_base != base_currency or response_quote != quote_currency:
        raise RuntimeError(
            f"환율 응답 통화쌍이 요청과 달라요: 요청 {normalized_pair}, "
            f"응답 {response_base or '누락'}/{response_quote or '누락'}"
        )
    raw_rate = result.get("rate")
    if isinstance(raw_rate, bool) or raw_rate is None:
        raise RuntimeError("환율 응답에 rate가 없어요.")
    try:
        rate = float(raw_rate)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("환율 응답의 rate가 숫자가 아니에요.") from exc
    if not math.isfinite(rate) or rate <= 0:
        raise RuntimeError("환율 응답의 rate는 유한한 0보다 큰 값이어야 해요.")
    return rate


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
