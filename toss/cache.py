"""캔들 캐시 계층 — data/cache/{symbol}_{interval}.json.

토스 Open API는 허용 IP 제한이 있어 클라우드·CI에서는 실데이터 호출이 불가능하다
(CLAUDE.md 「API 함정」 참고). 그래서 백테스트가 같은 캔들을 반복해서 읽을 때
매번 네트워크를 때리지 않도록, 사용자 로컬에서 한 번 수집한 캔들을 파일로 캐시한다.
기본 동작은 완전 오프라인: 캐시가 있으면 그것만 읽고, 없거나 refresh=True일 때만
네트워크로 새로 수집한다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import market
from .client import TossApiError, TossClient

DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[1] / "data" / "cache"
CANDLE_CACHE_SCHEMA_VERSION = 2
CANDLE_CACHE_INTEGRITY_VERSION = 1
CANDLE_CACHE_DEFAULT_DATA_SOURCE = "application_candle_cache"
CANDLE_CACHE_TOSS_DATA_SOURCE = "toss_market_api"
CANDLE_CACHE_DATA_SOURCES = {
    CANDLE_CACHE_DEFAULT_DATA_SOURCE,
    CANDLE_CACHE_TOSS_DATA_SOURCE,
}


def _cache_path(symbol: str, interval: str, cache_dir: Path | str) -> Path:
    return Path(cache_dir) / f"{symbol}_{interval}.json"


def _write_json_atomic(payload: dict[str, Any], path: Path) -> None:
    """독자가 완성된 이전 파일 또는 완성된 새 파일만 보도록 원자 교체한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)
        raise


def candles_sha256(candles: list[dict[str, Any]]) -> str:
    """순서와 값을 포함한 캔들 목록의 결정적 내용 지문을 만든다."""
    encoded = json.dumps(
        candles,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def candle_cache_record_sha256(payload: dict[str, Any]) -> str:
    """수집 시각·출처·캔들까지 포함한 캐시 파일 전체 체크섬을 만든다."""
    if not isinstance(payload, dict):
        raise ValueError("캔들 캐시 레코드는 JSON 객체여야 해요.")
    canonical = {
        key: value for key, value in payload.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("캔들 캐시를 무결성 지문으로 직렬화할 수 없어요.") from exc
    return hashlib.sha256(encoded).hexdigest()


def save_candles(
    symbol: str,
    interval: str,
    candles: list[dict[str, Any]],
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
    data_source: str = CANDLE_CACHE_DEFAULT_DATA_SOURCE,
) -> Path:
    """캔들과 형식 버전·정체성·개수·내용 지문을 원자적으로 저장한다."""
    if data_source not in CANDLE_CACHE_DATA_SOURCES:
        raise ValueError("캔들 캐시 데이터 출처가 허용된 값이 아니에요.")
    path = _cache_path(symbol, interval, cache_dir)
    payload = {
        "schema_version": CANDLE_CACHE_SCHEMA_VERSION,
        "record_integrity_version": CANDLE_CACHE_INTEGRITY_VERSION,
        "data_source": data_source,
        "symbol": symbol,
        "interval": interval,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "candle_count": len(candles),
        "candles_sha256": candles_sha256(candles),
        "candles": candles,
    }
    payload["record_sha256"] = candle_cache_record_sha256(payload)
    _write_json_atomic(payload, path)
    return path


def _read_cache_payload(
    path: Path, expected_symbol: str, expected_interval: str,
) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"캔들 캐시가 JSON 객체가 아니에요: {path}")
    if payload.get("schema_version") != CANDLE_CACHE_SCHEMA_VERSION:
        raise ValueError(f"캔들 캐시 버전이 없거나 올바르지 않아요. 다시 갱신하세요: {path}")
    if payload.get("record_integrity_version") != CANDLE_CACHE_INTEGRITY_VERSION:
        raise ValueError(f"캔들 캐시 레코드 무결성 버전이 올바르지 않아요: {path}")
    if payload.get("data_source") not in CANDLE_CACHE_DATA_SOURCES:
        raise ValueError(f"캔들 캐시 데이터 출처를 확인할 수 없어요: {path}")
    if payload.get("symbol") != expected_symbol or payload.get("interval") != expected_interval:
        raise ValueError(
            f"캔들 캐시 정체성이 요청과 달라요 "
            f"({payload.get('symbol')}·{payload.get('interval')} != "
            f"{expected_symbol}·{expected_interval}): {path}"
        )
    try:
        fetched_at = datetime.fromisoformat(str(payload.get("fetched_at") or ""))
    except ValueError as exc:
        raise ValueError(f"캔들 캐시 수집 시각이 올바르지 않아요: {path}") from exc
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError(f"캔들 캐시 수집 시각에 시간대가 없어요: {path}")
    if fetched_at.astimezone(timezone.utc) > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise ValueError(f"캔들 캐시 수집 시각이 현재보다 미래예요: {path}")
    candles = payload.get("candles")
    if not isinstance(candles, list) or any(not isinstance(row, dict) for row in candles):
        raise ValueError(f"캔들 캐시 데이터 형식이 올바르지 않아요: {path}")
    if type(payload.get("candle_count")) is not int or payload["candle_count"] != len(candles):
        raise ValueError(f"캔들 캐시 개수 기록이 실제 데이터와 달라요: {path}")
    stored_sha256 = str(payload.get("candles_sha256") or "")
    if len(stored_sha256) != 64 or stored_sha256 != candles_sha256(candles):
        raise ValueError(f"캔들 캐시 내용 지문이 일치하지 않아요. 다시 갱신하세요: {path}")
    record_sha256 = str(payload.get("record_sha256") or "").strip().lower()
    if len(record_sha256) != 64 or any(
        char not in "0123456789abcdef" for char in record_sha256
    ):
        raise ValueError(f"캔들 캐시 전체 레코드 SHA-256이 올바르지 않아요: {path}")
    expected_record_sha256 = candle_cache_record_sha256(payload)
    if not hmac.compare_digest(record_sha256, expected_record_sha256):
        raise ValueError(
            f"캔들 캐시 전체 레코드 SHA-256이 현재 내용과 일치하지 않아요: {path}"
        )
    return payload


def _read_cache_file(
    path: Path, expected_symbol: str, expected_interval: str,
) -> list[dict[str, Any]]:
    return _read_cache_payload(path, expected_symbol, expected_interval)["candles"]


def candle_cache_metadata(
    symbol: str, interval: str = "1d", cache_dir: Path | str = DEFAULT_CACHE_DIR,
) -> dict[str, Any]:
    """검증을 통과한 캔들 캐시의 정체성·수집시각·내용 지문만 반환한다."""
    path = _cache_path(symbol, interval, cache_dir)
    if not path.exists():
        raise ValueError(f"{symbol} 캔들 캐시가 없어요: {path}")
    payload = _read_cache_payload(path, symbol, interval)
    return {
        "schema_version": payload["schema_version"],
        "record_integrity_version": payload["record_integrity_version"],
        "data_source": payload["data_source"],
        "symbol": payload["symbol"],
        "interval": payload["interval"],
        "fetched_at": payload["fetched_at"],
        "candle_count": payload["candle_count"],
        "candles_sha256": payload["candles_sha256"],
        "record_sha256": payload["record_sha256"],
    }


def load_candles(
    client: TossClient | None,
    symbol: str,
    interval: str = "1d",
    need: int = 800,
    refresh: bool = False,
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
) -> list[dict[str, Any]]:
    """`data/cache/{symbol}_{interval}.json` 에서 캔들을 읽는다.

    파일이 없거나 refresh=True일 때만 `client`로 새로 수집해서 저장한다
    (그 경우 client가 None이면 ValueError).
    최종 결과가 need보다 짧으면 부족한 개수와 함께 ValueError.
    """
    path = _cache_path(symbol, interval, cache_dir)

    if refresh or not path.exists():
        if client is None:
            raise ValueError(
                f"{symbol} 캔들 캐시가 없어요 ({path}). "
                f"client 없이는 새로 수집할 수 없어요 — 로컬에서 --refresh 로 먼저 수집하세요."
            )
        candles = market.get_all_candles(client, symbol, interval=interval, limit=need)
        save_candles(
            symbol, interval, candles, cache_dir=cache_dir,
            data_source=CANDLE_CACHE_TOSS_DATA_SOURCE,
        )
    else:
        candles = _read_cache_file(path, symbol, interval)

    if len(candles) < need:
        raise ValueError(
            f"{symbol} 캔들이 부족해요 (필요 {need}개, 현재 {len(candles)}개). "
            f"--refresh 로 다시 수집하거나 need 를 낮추세요."
        )
    return candles


def fetch_symbols(
    client: TossClient,
    symbols: list[str],
    interval: str = "1d",
    need: int = 800,
    refresh: bool = False,
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
    sleep_seconds: float = 0.06,
) -> dict[str, int]:
    """여러 종목의 캔들을 캐시에 채운다.

    refresh=False면 이미 캐시 파일이 있는 종목은 네트워크 없이 건너뛴다.
    실제로 네트워크를 호출하는 종목들 사이에는 rate limit(캔들 20회/초) 여유를 두고
    `sleep_seconds`(기본 60ms) 만큼 대기한다.
    한 종목이 API에서 404(상장폐지·합병 등으로 더 이상 존재하지 않는 종목)를 반환해도
    나머지 종목 수집은 계속한다 — 종목 하나 때문에 전체 배치를 죽일 이유가 없다.
    실패한 종목은 반환값에 없다.
    반환값: {symbol: 캐시된 캔들 개수}.
    """
    result: dict[str, int] = {}
    fetched_any = False
    for symbol in symbols:
        path = _cache_path(symbol, interval, cache_dir)
        if not refresh and path.exists():
            result[symbol] = len(_read_cache_file(path, symbol, interval))
            continue
        if fetched_any:
            time.sleep(sleep_seconds)
        try:
            candles = market.get_all_candles(client, symbol, interval=interval, limit=need)
        except TossApiError as e:
            print(f"WARN: {symbol} 수집 실패({e}) — 상장폐지·티커 변경 가능성, 건너뜀", file=sys.stderr)
            fetched_any = True
            continue
        save_candles(
            symbol, interval, candles, cache_dir=cache_dir,
            data_source=CANDLE_CACHE_TOSS_DATA_SOURCE,
        )
        result[symbol] = len(candles)
        fetched_any = True
    return result


# ── 종목 전체 목록 캐시 (종목명 검색용) ──────────────────────────────────

STOCKS_ALL_MARKETS = ("KOSPI", "KOSDAQ", "NYSE", "NASDAQ", "AMEX")
_STOCKS_ALL_FILENAME = "stocks_all.json"


def _stocks_all_path(cache_dir: Path | str) -> Path:
    return Path(cache_dir) / _STOCKS_ALL_FILENAME


def save_all_stocks(
    stocks: list[dict[str, Any]],
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
) -> Path:
    path = _stocks_all_path(cache_dir)
    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "stocks": stocks,
    }
    _write_json_atomic(payload, path)
    return path


def load_all_stocks(
    client: TossClient | None,
    markets: tuple[str, ...] = STOCKS_ALL_MARKETS,
    max_age_hours: float = 24.0,
    refresh: bool = False,
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
    sleep_seconds: float = 0.1,
) -> list[dict[str, Any]]:
    """마켓별 전체 종목 목록(이름 검색용)을 캐시에서 읽는다.

    캐시가 없거나 max_age_hours 보다 오래됐을 때만 market.get_all_stocks() 로
    새로 수집한다(토스 권장: 하루 배치로 갱신되는 저변동 데이터라 자주 부를 필요 없음).
    각 종목 항목에 어느 market 에서 왔는지 "market" 필드를 채워 넣는다.
    """
    path = _stocks_all_path(cache_dir)

    if not refresh and path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        fetched_at = datetime.fromisoformat(payload["fetched_at"])
        age_hours = (datetime.now(timezone.utc) - fetched_at).total_seconds() / 3600
        if age_hours < max_age_hours:
            return payload["stocks"]

    if client is None:
        raise ValueError(
            f"종목 목록 캐시가 없거나 {max_age_hours}시간보다 오래됐는데 "
            "client 없이는 새로 수집할 수 없어요."
        )

    stocks: list[dict[str, Any]] = []
    for i, mkt in enumerate(markets):
        if i > 0:
            time.sleep(sleep_seconds)
        rows = market.get_all_stocks(client, mkt)
        for row in rows:
            row["market"] = mkt
        stocks.extend(rows)

    save_all_stocks(stocks, cache_dir=cache_dir)
    return stocks


def search_stocks(
    client: TossClient | None,
    query: str,
    markets: tuple[str, ...] = STOCKS_ALL_MARKETS,
    max_age_hours: float = 24.0,
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """종목명·심볼 부분일치 검색(대소문자 무시). 심볼 완전일치 → 이름 시작일치 → 부분일치 순."""
    q = query.strip().lower()
    if not q:
        return []
    stocks = load_all_stocks(client, markets=markets, max_age_hours=max_age_hours,
                              cache_dir=cache_dir)

    def rank(s: dict[str, Any]) -> int:
        symbol = str(s.get("symbol", "")).lower()
        name = str(s.get("name", "")).lower()
        if symbol == q:
            return 0
        if name.startswith(q):
            return 1
        return 2

    matches = [
        s for s in stocks
        if q in str(s.get("name", "")).lower() or q in str(s.get("symbol", "")).lower()
    ]
    matches.sort(key=rank)
    return matches[:limit]
