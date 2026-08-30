"""유튜브 픽 "현재까지" 수익률 리포트.

main.py picks는 고정 지평선(+20/+60/+120거래일)만 계산한다. 이 스크립트는 같은
picks.evaluate_picks()를 재사용하되, 각 픽의 entry_price를 캐시된 "가장 최근" 캔들
종가와 비교해서 오늘 기준 수익률을 낸다. 지수 대비 alpha도 같은 방식으로 계산한다
(로직은 toss/picks.py의 attach_benchmark()와 동일한 "entry_timestamp 이후 첫 지수 캔들"
규칙을 따른다).

사용법: python current_returns_report.py [--json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from toss import cache, picks, summaries

CACHE_DIR = Path("data/cache")
SUMMARIES_DIR = Path("summaries")


def _load_cached_or_empty(symbol: str) -> list[dict]:
    try:
        return cache.load_candles(None, symbol, need=1, cache_dir=CACHE_DIR)
    except ValueError:
        return []


def _latest_close_and_ts(candles: list[dict]) -> tuple[float | None, str | None]:
    if not candles:
        return None, None
    ordered = sorted(candles, key=lambda c: str(c.get("timestamp", "")))
    latest = ordered[-1]
    return float(latest["closePrice"]), str(latest.get("timestamp", ""))


def _index_entry_price(index_candles: list[dict], entry_timestamp: str) -> float | None:
    """attach_benchmark()와 동일한 규칙: entry_timestamp 이후 첫 지수 캔들의 시가."""
    if not index_candles:
        return None
    ordered = sorted(index_candles, key=lambda c: str(c.get("timestamp", "")))
    for c in ordered:
        if str(c.get("timestamp", "")) >= entry_timestamp:
            return float(c["openPrice"])
    return None


def build_rows() -> tuple[list[dict], list]:
    parsed = summaries.load_summaries(SUMMARIES_DIR)
    mention_symbols = sorted({m.symbol for s in parsed for m in s.mentions})
    candles_by_symbol = {sym: _load_cached_or_empty(sym) for sym in mention_symbols}
    index_candles_by_market = {
        mkt: _load_cached_or_empty(sym) for mkt, sym in picks.BENCHMARK_SYMBOL_BY_MARKET.items()
    }

    results, missing = picks.evaluate_picks(
        parsed, candles_by_symbol, index_candles_by_market=index_candles_by_market,
    )

    mention_by_key = {(s.video_id, m.symbol): m for s in parsed for m in s.mentions}
    summary_by_video = {s.video_id: s for s in parsed}

    rows = []
    for r in results:
        mention = mention_by_key.get((r.video_id, r.symbol))
        summary = summary_by_video.get(r.video_id)
        if mention is None or summary is None:
            continue

        latest_close, latest_ts = _latest_close_and_ts(candles_by_symbol.get(r.symbol, []))
        current_return = (
            (latest_close - r.entry_price) / r.entry_price * 100 if latest_close is not None else None
        )

        idx_candles = index_candles_by_market.get(r.market, [])
        idx_entry = _index_entry_price(idx_candles, r.entry_timestamp)
        idx_latest_close, _ = _latest_close_and_ts(idx_candles)
        idx_return = (
            (idx_latest_close - idx_entry) / idx_entry * 100
            if idx_entry is not None and idx_latest_close is not None else None
        )
        alpha = (current_return - idx_return) if (current_return is not None and idx_return is not None) else None

        rows.append({
            "channel": summary.channel,
            "video_title": summary.title,
            "symbol": r.symbol,
            "name": mention.name,
            "stance": r.stance,
            "conviction": r.conviction,
            "quote": mention.quote,
            "published_at": summary.published_at,
            "entry_timestamp": r.entry_timestamp,
            "entry_price": r.entry_price,
            "latest_price": latest_close,
            "latest_timestamp": latest_ts,
            "current_return_pct": current_return,
            "benchmark_symbol": r.benchmark_symbol,
            "benchmark_return_pct": idx_return,
            "alpha_pct": alpha,
        })
    return rows, missing


def _fmt_pct(v: float | None) -> str:
    return f"{v:+.1f}%" if v is not None else "-"


def print_table(rows: list[dict]) -> None:
    def sort_key(row):
        # 회피(BEARISH) 픽은 alpha가 음수여야 맞은 것이므로 정렬 방향을 반전시켜 보여준다.
        alpha = row["alpha_pct"]
        if alpha is None:
            return (1, 0)
        signed = -alpha if row["stance"] == "BEARISH" else alpha
        return (0, -signed)

    rows_sorted = sorted(rows, key=sort_key)

    header = f"{'종목':<10}{'스탠스':<8}{'확신':<6}{'수익률':>9}{'지수대비':>9}  매수(회피)한 이유"
    print(header)
    print("-" * len(header) * 2)
    for row in rows_sorted:
        stance_label = "매수" if row["stance"] == "BULLISH" else "회피"
        quote = row["quote"]
        if len(quote) > 40:
            quote = quote[:40] + "…"
        print(
            f"{row['name']:<10}{stance_label:<8}{row['conviction']:<6}"
            f"{_fmt_pct(row['current_return_pct']):>9}{_fmt_pct(row['alpha_pct']):>9}  \"{quote}\""
        )


if __name__ == "__main__":
    rows, missing = build_rows()
    print_table(rows)
    if missing:
        print(f"\nMISSING(캔들 없음): {', '.join(sorted({m.symbol for m in missing}))}")
    if "--json" in sys.argv:
        Path("reports").mkdir(exist_ok=True)
        out = Path("reports") / "current_returns.json"
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n💾 저장: {out}")
