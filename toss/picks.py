"""픽 단위 이벤트 스터디 엔진 (docs/youtube-backtest-spec.md §5).

요약본의 각 (영상, 종목) 매수/회피 픽(BULLISH/BEARISH — MENTION_ONLY/NEUTRAL 제외)마다
`tradingdays.find_entry_index()`로 찾은 진입가 대비 +5/+20/+60/+120 거래일 보유기간
수익률과, 보유 중 최대 상승폭(MFE)/최대 하락폭(MAE)을 계산한다.

지수 대비 초과수익(alpha, M5)과 수수료/세금/슬리피지(cost, M6)는 여기서 다루지 않는다 —
이 모듈은 원시(raw) 보유기간 수익률만 계산하는 기반 계층이다.

캔들이 아예 없거나(상폐·데이터 결손) published_at 이후 진입할 캔들이 없는 종목은
조용히 빼지 않고 MissingPick으로 분류한다 (§3 규칙 5, 생존편향 방지).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .summaries import Mention, Summary, actionable_mentions
from .tradingdays import find_entry_index

DEFAULT_HORIZONS: tuple[int, ...] = (5, 20, 60, 120)


@dataclass
class PickResult:
    video_id: str
    published_at: str
    symbol: str
    market: str
    stance: str
    conviction: str
    entry_index: int
    entry_price: float
    entry_timestamp: str
    # 지평선(거래일) -> 값. 그 시점 캔들이 아직 없으면 None(데이터 부족, 시간이 더 지나야 계산 가능).
    horizon_returns_pct: dict[int, float | None] = field(default_factory=dict)
    mfe_pct: dict[int, float | None] = field(default_factory=dict)
    mae_pct: dict[int, float | None] = field(default_factory=dict)


@dataclass
class MissingPick:
    video_id: str
    symbol: str
    market: str
    reason: str  # "candles_not_found" | "no_entry_after_published"


def evaluate_pick(
    summary: Summary,
    mention: Mention,
    candles: list[dict[str, Any]] | None,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> PickResult | MissingPick:
    """단일 (영상, 종목) 픽 하나를 평가한다."""
    if not candles:
        return MissingPick(video_id=summary.video_id, symbol=mention.symbol,
                            market=mention.market, reason="candles_not_found")

    ordered = sorted(candles, key=lambda c: str(c.get("timestamp", "")))
    idx = find_entry_index(ordered, summary.published_at)
    if idx is None:
        return MissingPick(video_id=summary.video_id, symbol=mention.symbol,
                            market=mention.market, reason="no_entry_after_published")

    entry_bar = ordered[idx]
    entry_price = float(entry_bar["openPrice"])

    horizon_returns: dict[int, float | None] = {}
    mfe: dict[int, float | None] = {}
    mae: dict[int, float | None] = {}
    for h in horizons:
        exit_index = idx + h
        if exit_index >= len(ordered):
            horizon_returns[h] = None
            mfe[h] = None
            mae[h] = None
            continue
        window = ordered[idx: exit_index + 1]
        exit_close = float(window[-1]["closePrice"])
        horizon_returns[h] = (exit_close / entry_price - 1) * 100
        highs = [float(c["highPrice"]) for c in window]
        lows = [float(c["lowPrice"]) for c in window]
        mfe[h] = (max(highs) / entry_price - 1) * 100
        mae[h] = (min(lows) / entry_price - 1) * 100

    return PickResult(
        video_id=summary.video_id, published_at=summary.published_at,
        symbol=mention.symbol, market=mention.market,
        stance=mention.stance, conviction=mention.conviction,
        entry_index=idx, entry_price=entry_price, entry_timestamp=str(entry_bar["timestamp"]),
        horizon_returns_pct=horizon_returns, mfe_pct=mfe, mae_pct=mae,
    )


def evaluate_picks(
    summaries_list: list[Summary],
    candles_by_symbol: dict[str, list[dict[str, Any]]],
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> tuple[list[PickResult], list[MissingPick]]:
    """모든 요약본의 actionable(BULLISH/BEARISH) 픽을 평가한다.

    MENTION_ONLY/NEUTRAL은 픽이 아니므로(§2 파서 규칙) 이 함수는 애초에 건드리지 않는다
    — 그런 mention들의 건수 집계는 리포트 단계(M7)의 몫이다.
    """
    results: list[PickResult] = []
    missing: list[MissingPick] = []
    for summary in summaries_list:
        for mention in actionable_mentions(summary.mentions):
            outcome = evaluate_pick(summary, mention, candles_by_symbol.get(mention.symbol),
                                     horizons=horizons)
            if isinstance(outcome, MissingPick):
                missing.append(outcome)
            else:
                results.append(outcome)
    return results, missing
