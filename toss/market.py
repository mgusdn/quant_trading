"""시세 조회 API (1단계 범위).

rate limit: 시세 초당 15회, 캔들 초당 20회
symbol 표기: 국내 6자리 코드("005930"), 미국 티커("AAPL")
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from .client import TossClient


_STOCK_SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9.\-]+$")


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


def get_stock_infos(client: TossClient, symbols: list[str]) -> list[dict[str, Any]]:
    """현재 보유 심볼의 공식 종목 유형을 최대 200개씩 조회한다.

    포트폴리오 계좌 분석은 일반 주식과 ETF를 이름으로 추측하지 않는다. 토스의
    ``GET /api/v1/stocks`` 응답에 있는 ``securityType``을 사용하고, 누락된 심볼은
    호출자가 미분류로 남겨 금액 제안을 막는다.
    """
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_symbol in symbols:
        symbol = str(raw_symbol or "").strip().upper()
        if not symbol or not _STOCK_SYMBOL_PATTERN.fullmatch(symbol):
            raise ValueError(f"종목 심볼 형식이 올바르지 않아요: {raw_symbol}")
        if symbol not in seen:
            normalized.append(symbol)
            seen.add(symbol)
    if not normalized:
        return []
    if len(normalized) > 200:
        raise ValueError("종목 기본 정보 조회는 한 번에 최대 200개 종목까지 가능해요.")
    data = client.get("/api/v1/stocks", params={"symbols": ",".join(normalized)})
    result = data.get("result") if isinstance(data, dict) else data
    if not isinstance(result, list):
        raise ValueError("종목 기본 정보 응답 형식이 올바르지 않아요.")
    requested = set(normalized)
    types_by_symbol: dict[str, str] = {}
    normalized_result: list[dict[str, Any]] = []
    for row in result:
        if not isinstance(row, dict):
            raise ValueError("종목 기본 정보 항목 형식이 올바르지 않아요.")
        response_symbol = str(row.get("symbol") or "").strip().upper()
        if response_symbol not in requested:
            raise ValueError(
                f"요청하지 않은 종목 기본 정보가 포함됐어요: {response_symbol or '알 수 없음'}"
            )
        response_type = str(row.get("securityType") or "").strip().upper()
        previous_type = types_by_symbol.get(response_symbol)
        if previous_type is not None and previous_type != response_type:
            raise ValueError(
                f"같은 종목의 유형이 서로 다르게 반환됐어요: {response_symbol}"
            )
        types_by_symbol[response_symbol] = response_type
        normalized_result.append({
            **row,
            "symbol": response_symbol,
            "securityType": response_type,
        })
    return normalized_result


def get_stock_warnings(client: TossClient, symbol: str) -> list[dict[str, Any]]:
    """한 종목의 현재 활성 매수 유의사항을 공식 응답에서 읽는다.

    서버 문서가 알 수 없는 새 ``warningType``도 허용하라고 명시하므로 비어 있지
    않은 코드는 대문자로 보존한다. 호출자가 큰 비중 정책에서 새 코드를 보수적으로
    처리할 수 있도록 임의로 버리거나 기존 enum에 맞춰 축소하지 않는다.
    """
    normalized = str(symbol or "").strip().upper()
    if not normalized or not _STOCK_SYMBOL_PATTERN.fullmatch(normalized):
        raise ValueError(f"종목 심볼 형식이 올바르지 않아요: {symbol}")
    data = client.get(f"/api/v1/stocks/{normalized}/warnings")
    result = data.get("result") if isinstance(data, dict) else data
    if not isinstance(result, list):
        raise ValueError("종목 매수 유의사항 응답 형식이 올바르지 않아요.")
    normalized_result: list[dict[str, Any]] = []
    for row in result:
        if not isinstance(row, dict):
            raise ValueError("종목 매수 유의사항 항목 형식이 올바르지 않아요.")
        warning_type = str(row.get("warningType") or "").strip().upper()
        if not warning_type:
            raise ValueError("종목 매수 유의사항에 warningType이 없어요.")
        normalized_result.append({**row, "warningType": warning_type})
    return normalized_result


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


def _parse_exchange_rate_time(value: Any, field: str) -> datetime:
    raw = str(value or "").strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise RuntimeError(f"환율 응답의 {field} 형식이 올바르지 않아요.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RuntimeError(f"환율 응답의 {field}에 시간대가 없어요.")
    return parsed.astimezone(timezone.utc)


def get_exchange_rate(
    client: TossClient,
    currency_pair: str = "USD/KRW",
    *,
    now: datetime | None = None,
) -> float:
    """공식 `baseCurrency`/`quoteCurrency` 계약으로 환율을 조회한다.

    반환값은 1 base currency의 quote currency 가격이다. 응답의 두 통화가
    요청과 정확히 같고 `rate`가 양의 유한한 숫자이며 현재 시각이 공식
    `validFrom` 이상 `validUntil` 미만일 때만 사용한다.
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
    valid_from = _parse_exchange_rate_time(result.get("validFrom"), "validFrom")
    valid_until = _parse_exchange_rate_time(result.get("validUntil"), "validUntil")
    if valid_until <= valid_from:
        raise RuntimeError("환율 응답의 validUntil은 validFrom보다 뒤여야 해요.")
    checked_at = now or datetime.now(timezone.utc)
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError("환율 확인 시각에는 시간대가 필요해요.")
    checked_at = checked_at.astimezone(timezone.utc)
    if checked_at < valid_from:
        raise RuntimeError("환율 응답의 유효 시작 시각이 아직 오지 않았어요.")
    if checked_at >= valid_until:
        raise RuntimeError("환율 응답의 유효시간이 지났어요. 새 환율을 다시 조회하세요.")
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
