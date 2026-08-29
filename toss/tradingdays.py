"""published_at(영상 업로드 시각) → 다음 거래일 진입 캔들 매핑.

유튜브 요약본 백테스트에서 가장 중요한 미래참조 방지 유틸이다
(docs/youtube-backtest-spec.md §3 규칙 1).

원칙: 영상이 나온 시점(published_at) *이후* 첫 거래일의 시가로만 진입한다.
당일 종가로 사면 이미 지난 가격을 알고 산 것이 되어 수익률이 통째로 부풀려진다.
휴장일(주말·공휴일)을 위한 별도 캘린더는 두지 않는다 — 그 날짜의 캔들이 데이터에
아예 없으므로, "timestamp가 published_at보다 큰 첫 캔들을 고른다"는 규칙만으로
자연히 휴장일이 건너뛰어진다. 미국 종목도 캔들 timestamp가 이미 KST로 내려오므로
(토스 API 응답 기준) 국내/해외 구분 없이 같은 문자열 비교로 처리한다.
"""
from __future__ import annotations

from typing import Any


def _sorted_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(candles, key=lambda c: str(c.get("timestamp", "")))


def _entry_index(ordered: list[dict[str, Any]], published_at: str) -> int | None:
    for i, c in enumerate(ordered):
        if str(c.get("timestamp", "")) > published_at:
            return i
    return None


def find_entry_index(candles: list[dict[str, Any]], published_at: str) -> int | None:
    """정렬된 기준(내부에서 정렬) timestamp > published_at 인 첫 캔들의 인덱스.

    published_at과 같거나 그 이전인 캔들은 전부 제외한다 (미래참조 방지).
    이후 거래일 캔들이 하나도 없으면 None (아직 데이터가 없다는 뜻 — 호출자가
    MISSING/데이터부족으로 처리해야 함).
    """
    return _entry_index(_sorted_candles(candles), published_at)


def entry_candle(candles: list[dict[str, Any]], published_at: str) -> dict[str, Any] | None:
    """published_at 이후 첫 거래일 캔들 자체를 반환한다 (그 캔들의 시가가 진입가). 없으면 None."""
    ordered = _sorted_candles(candles)
    idx = _entry_index(ordered, published_at)
    return ordered[idx] if idx is not None else None
