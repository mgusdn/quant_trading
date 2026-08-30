"""픽 단위 이벤트 스터디 엔진 (docs/youtube-backtest-spec.md §5).

요약본의 각 (영상, 종목) 매수/회피 픽(BULLISH/BEARISH — MENTION_ONLY/NEUTRAL 제외)마다
`tradingdays.find_entry_index()`로 찾은 진입가 대비 +5/+20/+60/+120 거래일 보유기간
수익률과, 보유 중 최대 상승폭(MFE)/최대 하락폭(MAE)을 계산한다.

지수 대비 초과수익(alpha, M5)은 `attach_benchmark()`가, 수수료/세금/슬리피지 반영
수익률(M6)은 `apply_costs()`가 원시(raw) 보유기간 수익률 위에 덧붙인다.

캔들이 아예 없거나(상폐·데이터 결손) published_at 이후 진입할 캔들이 없는 종목은
조용히 빼지 않고 MissingPick으로 분류한다 (§3 규칙 5, 생존편향 방지).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import datetime
from typing import Any

from . import backtest
from .summaries import Mention, Summary, actionable_mentions
from .tradingdays import find_entry_index

DEFAULT_HORIZONS: tuple[int, ...] = (5, 20, 60, 120)

# 비용 모델 기본값(§3). 국내 매도 거래세·토스 실제 수수료율은 아직 확인 전이라(BLOCKED 참고)
# 스펙이 제시한 자리표시자 기본값을 그대로 쓴다 — 실제값 확인 전까지 하드코딩 금지.
DEFAULT_FEE_BPS = 15.0
DEFAULT_TAX_BPS = 15.0
DEFAULT_SLIPPAGE_BPS = 10.0

# M8 라벨링 기본값(§3 규칙 3/4, §8).
DEFAULT_POST_HOC_THRESHOLD_DAYS = 3
DEFAULT_MIN_SAMPLE = 30


def _is_post_hoc(summary: Summary, threshold_days: int = DEFAULT_POST_HOC_THRESHOLD_DAYS) -> bool:
    """summary_written_at이 published_at보다 threshold_days 넘게 늦으면 True.

    형식이 이상해서 판단할 수 없으면(파싱 실패) 보수적으로 False — 없는 사실을 지어내지 않는다.
    """
    if not summary.summary_written_at:
        return False
    try:
        published_date = datetime.fromisoformat(summary.published_at).date()
        written_date = _date.fromisoformat(summary.summary_written_at[:10])
    except ValueError:
        return False
    return (written_date - published_date).days > threshold_days

# market -> 벤치마크 심볼. 2026-08-30에 실제 API(`GET /api/v1/market-indicators/prices`)로
# 확인한 결과 지수 엔드포인트가 허용하는 심볼은 KOSPI/KOSDAQ/KR 국채뿐이고 미국 지수(NASDAQ 등)는
# 아예 지원하지 않는다 (400 unsupported-symbol). 그래서 US는 진짜 지수가 아니라 QQQ ETF를
# NASDAQ-100 대용으로 쓰기로 사용자와 합의했다 (docs/BACKTEST_PROGRESS.md 로그 참고).
#
# 주의: 가져오는 방법이 다르다 — KOSPI는 지수 전용 엔드포인트
# (market.get_all_index_candles, `/market-indicators/{symbol}/candles`)로,
# QQQ는 일반 종목과 똑같이(market.get_all_candles, `/candles`)로 수집해야 한다.
BENCHMARK_SYMBOL_BY_MARKET: dict[str, str] = {
    "KR": "KOSPI",
    "US": "QQQ",
}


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
    # 지수 벤치마크(M5). benchmark_symbol이 None이면(현재 US) 이 시장은 벤치마크를 낼 수 없다는 뜻.
    benchmark_symbol: str | None = None
    benchmark_returns_pct: dict[int, float | None] = field(default_factory=dict)
    alpha_pct: dict[int, float | None] = field(default_factory=dict)
    # 비용(수수료/세금/슬리피지) 반영 후 보유기간 수익률(M6). apply_costs() 호출 전에는 비어 있다.
    horizon_returns_pct_after_cost: dict[int, float | None] = field(default_factory=dict)
    # M8 라벨링: summary_written_at이 published_at보다 크게 늦으면 True (사후정보 혼입 의심, §3 규칙 4).
    post_hoc: bool = False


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
        post_hoc=_is_post_hoc(summary),
    )


def attach_benchmark(
    pick: PickResult,
    index_candles: list[dict[str, Any]] | None,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> PickResult:
    """pick과 같은 진입일·보유기간의 지수 수익률(벤치마크)을 계산해 alpha를 채운다.

    `pick.market`에 대응하는 벤치마크가 없거나(BENCHMARK_SYMBOL_BY_MARKET 참고, 현재 US)
    index_candles가 비어 있으면 전부 None으로 둔다 — 조용히 0으로 채우면 "지수 대비 이겼다"는
    거짓 신호가 되므로 반드시 None(계산 불가)으로 구분한다.
    """
    symbol = BENCHMARK_SYMBOL_BY_MARKET.get(pick.market)
    pick.benchmark_symbol = symbol
    if symbol is None or not index_candles:
        pick.benchmark_returns_pct = {h: None for h in horizons}
        pick.alpha_pct = {h: None for h in horizons}
        return pick

    ordered = sorted(index_candles, key=lambda c: str(c.get("timestamp", "")))
    entry_idx = None
    for i, c in enumerate(ordered):
        # 종목 진입일과 "같은 날 또는 그 이후 첫 거래일"의 지수 시가를 쓴다
        # (같은 국내 거래소 캘린더를 공유하므로 보통은 정확히 같은 날짜가 잡힌다).
        if str(c.get("timestamp", "")) >= pick.entry_timestamp:
            entry_idx = i
            break
    if entry_idx is None:
        pick.benchmark_returns_pct = {h: None for h in horizons}
        pick.alpha_pct = {h: None for h in horizons}
        return pick

    entry_price = float(ordered[entry_idx]["openPrice"])
    bench_returns: dict[int, float | None] = {}
    alpha: dict[int, float | None] = {}
    for h in horizons:
        exit_index = entry_idx + h
        stock_ret = pick.horizon_returns_pct.get(h)
        if exit_index >= len(ordered) or stock_ret is None:
            bench_returns[h] = None
            alpha[h] = None
            continue
        exit_close = float(ordered[exit_index]["closePrice"])
        bench_ret = (exit_close / entry_price - 1) * 100
        bench_returns[h] = bench_ret
        alpha[h] = stock_ret - bench_ret

    pick.benchmark_returns_pct = bench_returns
    pick.alpha_pct = alpha
    return pick


def evaluate_picks(
    summaries_list: list[Summary],
    candles_by_symbol: dict[str, list[dict[str, Any]]],
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    index_candles_by_market: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[list[PickResult], list[MissingPick]]:
    """모든 요약본의 actionable(BULLISH/BEARISH) 픽을 평가한다.

    MENTION_ONLY/NEUTRAL은 픽이 아니므로(§2 파서 규칙) 이 함수는 애초에 건드리지 않는다
    — 그런 mention들의 건수 집계는 리포트 단계(M7)의 몫이다.
    `index_candles_by_market`을 주면({"KR": kospi_candles, ...}) 벤치마크/alpha까지 채운다;
    생략하면(기본값 None) M4 때처럼 원시 수익률만 계산한다(하위 호환).
    """
    results: list[PickResult] = []
    missing: list[MissingPick] = []
    for summary in summaries_list:
        for mention in actionable_mentions(summary.mentions):
            outcome = evaluate_pick(summary, mention, candles_by_symbol.get(mention.symbol),
                                     horizons=horizons)
            if isinstance(outcome, MissingPick):
                missing.append(outcome)
                continue
            if index_candles_by_market is not None:
                attach_benchmark(outcome, index_candles_by_market.get(outcome.market),
                                  horizons=horizons)
            results.append(outcome)
    return results, missing


def apply_costs(
    pick: PickResult,
    fee_bps: float = DEFAULT_FEE_BPS,
    tax_bps: float = DEFAULT_TAX_BPS,
    slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> PickResult:
    """왕복 비용(매수 fee+slippage, 매도 fee+tax+slippage)을 반영한 보유기간 수익률을 계산한다.

    이미 계산된 `horizon_returns_pct`와 `entry_price`로부터 청산가를 역산해 쓰므로
    캔들을 다시 조회할 필요가 없다. 데이터 부족으로 원래 None인 지평선은 그대로 None.
    """
    buy_rate = (fee_bps + slippage_bps) / 10000
    sell_rate = (fee_bps + tax_bps + slippage_bps) / 10000
    effective_entry = pick.entry_price * (1 + buy_rate)

    after_cost: dict[int, float | None] = {}
    for h in horizons:
        raw = pick.horizon_returns_pct.get(h)
        if raw is None:
            after_cost[h] = None
            continue
        exit_close = pick.entry_price * (1 + raw / 100)
        effective_exit = exit_close * (1 - sell_rate)
        after_cost[h] = (effective_exit / effective_entry - 1) * 100

    pick.horizon_returns_pct_after_cost = after_cost
    return pick


def _directional_alpha(pick: PickResult, horizon: int) -> float | None:
    """"이 픽의 방향 판단이 맞았는가"를 stance에 맞게 부호 조정한 alpha.

    BULLISH(매수 픽)는 alpha 그대로(지수보다 더 올랐으면 맞은 것).
    BEARISH(회피 픽)는 alpha 부호를 뒤집는다 — 회피하라던 종목이 지수보다 덜 오르거나
    더 빠졌어야(원본 alpha<0) 그 회피 판단이 맞은 것이기 때문 (§2: BEARISH는 회피 픽으로
    별도 집계, 숏 포지션을 잡는 게 아니므로 원본 alpha의 부호가 그대로 "성과"가 아니다).
    """
    a = pick.alpha_pct.get(horizon)
    if a is None:
        return None
    return a if pick.stance == "BULLISH" else -a


def sanity_guard(results: list[PickResult], horizon: int) -> list[str]:
    """스펙 §3 '결과 의심 규칙(sanity guard)'을 특정 지평선(거래일) 기준으로 점검한다.

    - 표본 수 < 30건 → 표본 부족 경고
    - 평균 수익률의 연환산이 100% 초과 → 비현실적/미래참조 의심
    - 승률(초과수익 > 0 비율) > 90% → 미래참조 의심
    - 초과수익이 표본 전체에서 전부 (+) → 미래참조 의심

    벤치마크(alpha)가 아직 없는 픽(=index_candles_by_market 없이 계산한 경우)은
    승률/초과수익 검사에서 자연히 제외된다(alpha_pct가 비어 있으므로).
    """
    warnings: list[str] = []
    sample = [r for r in results if r.horizon_returns_pct.get(horizon) is not None]
    n = len(sample)
    if n < 30:
        warnings.append(f"⚠️ 표본 부족: +{horizon}거래일 기준 유효 픽 {n}건 (최소 30건) — 결론 내리지 말 것")
    if n == 0:
        return warnings

    avg_return = sum(r.horizon_returns_pct[horizon] for r in sample) / n
    annualized = ((1 + avg_return / 100) ** (252 / horizon) - 1) * 100
    if annualized > 100:
        warnings.append(
            f"⚠️ 연환산 수익률 {annualized:.1f}% (+{horizon}거래일 평균 {avg_return:+.2f}%) "
            f"> 100% — 비현실적일 수 있음, 미래참조/과최적화 의심"
        )

    directional = [_directional_alpha(r, horizon) for r in sample]
    directional = [d for d in directional if d is not None]
    if directional:
        win_rate = sum(1 for d in directional if d > 0) / len(directional) * 100
        if win_rate > 90:
            warnings.append(f"⚠️ 승률 {win_rate:.1f}% (n={len(directional)}) > 90% — 미래참조 의심")
        if all(d > 0 for d in directional):
            warnings.append(f"⚠️ 방향 판단이 표본 {len(directional)}건 전부 적중(+) — 미래참조 의심")

    return warnings


def aggregate_by_horizon(
    results: list[PickResult], horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> dict[int, dict[str, Any]]:
    """§5 "전체 집계" — 지평선별 표본 수 n, 평균·중앙값(원시/비용반영), 승률.

    n/median은 이상치에 흔들리기 쉬운 평균만 보지 말라는 스펙 지시(§5)를 그대로 따른다.
    평균·중앙값은 "그 종목을 실제로 들고 있었다면"의 사실값이라 stance와 무관하게 원시
    수익률 그대로 쓰지만, 승률은 "방향 판단이 맞았는가"를 물어야 하므로 BEARISH(회피) 픽은
    `_directional_alpha`로 부호를 뒤집어 계산한다 — 안 그러면 회피 콜이 적중해서 alpha가
    음수로 나온 걸 "패배"로 잘못 세게 된다. `results`에 BULLISH/BEARISH가 섞여 있으면
    `group_picks(results, "stance")`로 나눠서 따로 보는 걸 권장한다(§2: "별도 집계").
    """
    out: dict[int, dict[str, Any]] = {}
    for h in horizons:
        raw = [r.horizon_returns_pct[h] for r in results if r.horizon_returns_pct.get(h) is not None]
        after_cost = [r.horizon_returns_pct_after_cost[h] for r in results
                      if r.horizon_returns_pct_after_cost.get(h) is not None]
        directional = [_directional_alpha(r, h) for r in results]
        directional = [d for d in directional if d is not None]
        out[h] = {
            "n": len(raw),
            "mean_pct": (sum(raw) / len(raw)) if raw else None,
            "median_pct": statistics.median(raw) if raw else None,
            "mean_after_cost_pct": (sum(after_cost) / len(after_cost)) if after_cost else None,
            "alpha_n": len(directional),
            "win_rate_pct": (sum(1 for d in directional if d > 0) / len(directional) * 100)
                            if directional else None,
        }
    return out


GROUP_KEYS: dict[str, Any] = {
    "conviction": lambda r: r.conviction,
    "market": lambda r: r.market,
    "stance": lambda r: r.stance,
    "year": lambda r: r.published_at[:4],
}


def group_picks(results: list[PickResult], group: str) -> dict[str, list[PickResult]]:
    """`group`(conviction/market/stance/year) 기준으로 픽을 묶는다. 그룹 라벨은 정렬된 순서로 반환."""
    key_fn = GROUP_KEYS.get(group)
    if key_fn is None:
        raise ValueError(f"지원하지 않는 --group 값이에요: {group!r} (허용: {sorted(GROUP_KEYS)})")
    buckets: dict[str, list[PickResult]] = {}
    for r in results:
        buckets.setdefault(key_fn(r), []).append(r)
    return dict(sorted(buckets.items()))


def quality_labels(
    results: list[PickResult],
    coverage_pct: float | None = None,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> list[str]:
    """§3/§8 라벨링 — 커버리지 부족 / 사후작성 / 표본 부족을 사람이 바로 알아볼 문구로 만든다.

    표본 부족(sanity_guard가 지평선별로 이미 경고)과 달리, 여기 세 라벨은 리포트 맨 위에
    한 번만 붙는 전체 데이터셋 품질 표시다.
    """
    labels: list[str] = []

    if coverage_pct is None:
        labels.append("ℹ️ 커버리지 미기록 — 대상 기간에 채널이 올린 영상 수 대비 요약본 비율을 확인하지 않았어요")
    elif coverage_pct < 80:
        labels.append(f"🚩 [커버리지 부족] {coverage_pct:.1f}% (< 80%) — 선택 편향 의심, 결과 해석에 주의하세요")
    else:
        labels.append(f"✅ 커버리지 {coverage_pct:.1f}%")

    post_hoc_n = sum(1 for r in results if r.post_hoc)
    if post_hoc_n:
        labels.append(
            f"🚩 [사후작성] 픽 {post_hoc_n}/{len(results)}건이 영상 발행 "
            f"{DEFAULT_POST_HOC_THRESHOLD_DAYS}일 이후에 요약이 작성됐어요 — "
            f"stance/conviction 판단에 사후 정보가 섞였을 수 있어요"
        )

    if len(results) < min_sample:
        labels.append(f"🚩 [표본 부족] 픽 {len(results)}건 (< {min_sample}건) — 통계적 결론을 내리지 마세요")

    return labels


def compare_strategy_to_hold(
    pick: PickResult,
    candles: list[dict[str, Any]],
    index_candles: list[dict[str, Any]] | None,
    strategy: str,
    **strategy_kwargs: Any,
) -> dict[str, Any]:
    """§5 "픽 + 타이밍 전략 조합" — 픽 진입 시점부터 단순보유 vs 전략(vote/combo 등) 적용 vs
    지수보유 3열을 비교한다. 판정 기준은 스펙 그대로 수익률이 아니라 MDD 감소 여부다.

    전략이 요구하는 워밍업 기간(예: combo 기본 200일선)을 캔들이 못 채우면 해당 항목만
    None으로 두고(에러로 리포트 전체를 죽이지 않음), `mdd_improved`도 None(판단 불가)이 된다.
    """
    runner = backtest.STRATEGY_RUNNERS.get(strategy)
    if runner is None:
        raise ValueError(f"지원하지 않는 전략이에요: {strategy!r} (선택지: {sorted(backtest.STRATEGY_RUNNERS)})")

    ordered = sorted(candles, key=lambda c: str(c.get("timestamp", "")))
    sliced = ordered[pick.entry_index:]

    def _safe_run(fn: Any) -> Any:
        try:
            return fn()
        except ValueError:
            return None

    hold = _safe_run(lambda: backtest.run_buy_and_hold(pick.symbol, sliced))
    strat = _safe_run(lambda: runner(pick.symbol, sliced, **strategy_kwargs))

    index_hold = None
    if index_candles:
        idx_ordered = sorted(index_candles, key=lambda c: str(c.get("timestamp", "")))
        idx_entry = next(
            (i for i, c in enumerate(idx_ordered) if str(c.get("timestamp", "")) >= pick.entry_timestamp),
            None,
        )
        if idx_entry is not None:
            index_hold = _safe_run(
                lambda: backtest.run_buy_and_hold(pick.benchmark_symbol or "INDEX", idx_ordered[idx_entry:])
            )

    mdd_improved = None
    if hold is not None and strat is not None:
        mdd_improved = strat.max_drawdown_pct < hold.max_drawdown_pct

    return {"hold": hold, "strategy": strat, "index_hold": index_hold, "mdd_improved": mdd_improved}
