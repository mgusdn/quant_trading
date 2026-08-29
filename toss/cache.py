"""캔들 캐시 계층 — data/cache/{symbol}_{interval}.json.

토스 Open API는 허용 IP 제한이 있어 클라우드·CI에서는 실데이터 호출이 불가능하다
(CLAUDE.md 「API 함정」 참고). 그래서 백테스트가 같은 캔들을 반복해서 읽을 때
매번 네트워크를 때리지 않도록, 사용자 로컬에서 한 번 수집한 캔들을 파일로 캐시한다.
기본 동작은 완전 오프라인: 캐시가 있으면 그것만 읽고, 없거나 refresh=True일 때만
네트워크로 새로 수집한다.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import market
from .client import TossClient

DEFAULT_CACHE_DIR = Path("data/cache")


def _cache_path(symbol: str, interval: str, cache_dir: Path | str) -> Path:
    return Path(cache_dir) / f"{symbol}_{interval}.json"


def save_candles(
    symbol: str,
    interval: str,
    candles: list[dict[str, Any]],
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
) -> Path:
    """캔들을 `{"symbol","interval","fetched_at","candles"}` 형태로 캐시 파일에 저장한다."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(symbol, interval, cache_dir)
    payload = {
        "symbol": symbol,
        "interval": interval,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "candles": candles,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read_cache_file(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("candles", [])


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
        save_candles(symbol, interval, candles, cache_dir=cache_dir)
    else:
        candles = _read_cache_file(path)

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
    반환값: {symbol: 캐시된 캔들 개수}.
    """
    result: dict[str, int] = {}
    fetched_any = False
    for symbol in symbols:
        path = _cache_path(symbol, interval, cache_dir)
        if not refresh and path.exists():
            result[symbol] = len(_read_cache_file(path))
            continue
        if fetched_any:
            time.sleep(sleep_seconds)
        candles = market.get_all_candles(client, symbol, interval=interval, limit=need)
        save_candles(symbol, interval, candles, cache_dir=cache_dir)
        result[symbol] = len(candles)
        fetched_any = True
    return result
