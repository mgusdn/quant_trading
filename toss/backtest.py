"""3단계: 전략 백테스팅 — 이동평균(MA) 크로스 전략.

외부 라이브러리(pandas 등) 없이 순수 파이썬으로 구현했다.
전략: 단기 MA가 장기 MA를 상향 돌파(골든크로스)하면 매수,
      하향 돌파(데드크로스)하면 매도. 롱온리, 동시 보유 1종목.

수수료(fee_bps)·슬리피지(slippage_bps)를 옵션으로 반영할 수 있다(기본값 0 = 미반영).
그래도 호가 단위, 체결 실패 가능성, 세금(국내 매도세 등)은 고려하지 않으니
실전 배팅 전 반드시 소액 검증하세요.
"""
from __future__ import annotations

import inspect
import itertools
import statistics
from dataclasses import dataclass, field
from typing import Any, Callable


def sma(values: list[float], window: int) -> list[float | None]:
    """단순 이동평균. 앞의 (window-1)개는 데이터 부족으로 None."""
    if window < 1:
        raise ValueError("window 는 1 이상이어야 해요.")
    out: list[float | None] = [None] * len(values)
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= window:
            running -= values[i - window]
        if i >= window - 1:
            out[i] = running / window
    return out


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    """Wilder 방식 RSI. 앞 period개는 데이터 부족으로 None."""
    if period < 1:
        raise ValueError("period 는 1 이상이어야 해요.")
    n = len(values)
    out: list[float | None] = [None] * n
    if n <= period:
        return out

    gains = losses = 0.0
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain, avg_loss = gains / period, losses / period
    out[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)

    for i in range(period + 1, n):
        change = values[i] - values[i - 1]
        gain, loss = max(change, 0.0), max(-change, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def ibs_value(candle: dict[str, Any]) -> float | None:
    """Internal Bar Strength = (종가-저가)/(고가-저가). 0에 가까울수록 그날 저가 근처에서
    마감(과매도 신호로 흔히 해석), 1에 가까울수록 고가 근처에서 마감. 고가==저가면 None."""
    high = float(candle["highPrice"])
    low = float(candle["lowPrice"])
    if high == low:
        return None
    return (float(candle["closePrice"]) - low) / (high - low)


def ema(values: list[float], period: int) -> list[float | None]:
    """지수이동평균. 첫 유효값(인덱스 period-1)은 앞 period개의 SMA로 시드하고,
    이후 승수 2/(period+1) 을 적용해 이어간다."""
    if period < 1:
        raise ValueError("period 는 1 이상이어야 해요.")
    n = len(values)
    out: list[float | None] = [None] * n
    if n < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    multiplier = 2 / (period + 1)
    prev = seed
    for i in range(period, n):
        prev = (values[i] - prev) * multiplier + prev
        out[i] = prev
    return out


def macd(
    values: list[float], fast: int = 12, slow: int = 26, signal: int = 9,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """(macd_line, signal_line, histogram) 반환.

    macd_line = EMA(fast) - EMA(slow), signal_line = EMA(macd_line, signal),
    histogram = macd_line - signal_line.
    """
    if fast >= slow:
        raise ValueError("fast 는 slow 보다 작아야 해요.")
    if signal < 1:
        raise ValueError("signal 은 1 이상이어야 해요.")
    ema_fast, ema_slow = ema(values, fast), ema(values, slow)
    macd_line: list[float | None] = [
        (f - s) if f is not None and s is not None else None
        for f, s in zip(ema_fast, ema_slow)
    ]

    valid_start = next((i for i, v in enumerate(macd_line) if v is not None), len(macd_line))
    signal_raw = ema([v for v in macd_line[valid_start:] if v is not None], signal)  # type: ignore[arg-type]
    signal_line: list[float | None] = [None] * len(macd_line)
    for offset, v in enumerate(signal_raw):
        signal_line[valid_start + offset] = v

    histogram: list[float | None] = [
        (m - s) if m is not None and s is not None else None
        for m, s in zip(macd_line, signal_line)
    ]
    return macd_line, signal_line, histogram


def atr(candles: list[dict[str, Any]], period: int = 14) -> list[float | None]:
    """Average True Range (Wilder 평활, rsi 와 동일 방식).

    TR = max(고가-저가, |고가-전일종가|, |저가-전일종가|). 앞 period개(+ 첫날)는 None.
    """
    if period < 1:
        raise ValueError("period 는 1 이상이어야 해요.")
    bars = _dedupe_bars(candles)
    n = len(bars)
    out: list[float | None] = [None] * n
    if n < 2:
        return out

    trs: list[float] = [0.0] * n  # trs[0] 는 전일 데이터가 없어 미사용
    for i in range(1, n):
        high = float(bars[i]["highPrice"])
        low = float(bars[i]["lowPrice"])
        prev_close = float(bars[i - 1]["closePrice"])
        trs[i] = max(high - low, abs(high - prev_close), abs(low - prev_close))

    if n <= period:
        return out
    avg = sum(trs[1:period + 1]) / period
    out[period] = avg
    for i in range(period + 1, n):
        avg = (avg * (period - 1) + trs[i]) / period
        out[i] = avg
    return out


def donchian(
    candles: list[dict[str, Any]], period: int = 20,
) -> tuple[list[float | None], list[float | None]]:
    """(upper, lower) = 당일을 제외한 직전 period개 봉의 최고가·최저가.

    ⚠️ 당일 봉을 포함하면 미래참조(look-ahead bias)가 된다 — 반드시 '직전 period개'로 계산.
    """
    if period < 1:
        raise ValueError("period 는 1 이상이어야 해요.")
    bars = _dedupe_bars(candles)
    n = len(bars)
    upper: list[float | None] = [None] * n
    lower: list[float | None] = [None] * n
    highs = [float(b["highPrice"]) for b in bars]
    lows = [float(b["lowPrice"]) for b in bars]

    for i in range(period, n):
        upper[i] = max(highs[i - period:i])   # [i-period, i) — 당일(i) 제외
        lower[i] = min(lows[i - period:i])
    return upper, lower


def rolling_zscore(values: list[float], window: int) -> list[float | None]:
    """롤링 z-score = (현재값 - 롤링평균) / 롤링표준편차.

    gs-quant(goldmansachs/gs-quant) 의 timeseries.statistics.zscores 알고리즘을 참고해
    외부 의존성(pandas/numpy) 없이 순수 파이썬으로 이식했다. 평균회귀 신호를 RSI/IBS보다
    일반적인 형태로 보고 싶을 때 쓴다 — 값이 예: -2 면 최근 window 구간 평균보다 2표준편차
    아래에 있다는 뜻(과매도 후보).
    """
    if window < 2:
        raise ValueError("window 는 2 이상이어야 해요.")
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(window - 1, n):
        window_vals = values[i - window + 1:i + 1]
        mean = sum(window_vals) / window
        variance = sum((v - mean) ** 2 for v in window_vals) / window
        std = variance ** 0.5
        out[i] = (values[i] - mean) / std if std > 0 else 0.0
    return out


def rolling_correlation(x: list[float], y: list[float], window: int) -> list[float | None]:
    """롤링 피어슨 상관계수(-1~1).

    gs-quant 의 timeseries.econometrics.correlation 알고리즘을 참고해 순수 파이썬으로 이식.
    두 시계열 길이가 같아야 한다. 표준편차가 0인 구간(둘 중 하나가 완전히 평평)은 None.
    전체 구간 상관계수 하나만 필요하면 window=len(x) 로 호출해 마지막 값만 쓰면 된다.
    """
    if len(x) != len(y):
        raise ValueError("x, y 길이가 같아야 해요.")
    if window < 2:
        raise ValueError("window 는 2 이상이어야 해요.")
    n = len(x)
    out: list[float | None] = [None] * n
    for i in range(window - 1, n):
        xs, ys = x[i - window + 1:i + 1], y[i - window + 1:i + 1]
        mx, my = sum(xs) / window, sum(ys) / window
        cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / window
        sx = (sum((a - mx) ** 2 for a in xs) / window) ** 0.5
        sy = (sum((b - my) ** 2 for b in ys) / window) ** 0.5
        out[i] = cov / (sx * sy) if sx > 0 and sy > 0 else None
    return out


def rolling_max_drawdown(values: list[float], window: int) -> list[float | None]:
    """직전 window개 구간만 놓고 본 최대낙폭(%, 양수). 전체 구간 누적 MDD와 달리
    "최근에 얼마나 아팠는지"를 알려준다. gs-quant 의 timeseries.econometrics.max_drawdown
    알고리즘을 참고해 순수 파이썬으로 이식."""
    if window < 2:
        raise ValueError("window 는 2 이상이어야 해요.")
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(window - 1, n):
        window_vals = values[i - window + 1:i + 1]
        peak = window_vals[0]
        mdd = 0.0
        for v in window_vals:
            peak = max(peak, v)
            if peak > 0:
                mdd = max(mdd, (peak - v) / peak * 100)
        out[i] = mdd
    return out


def _dedupe_bars(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """캔들을 timestamp 순으로 정렬하고 중복 timestamp 는 하나로 합친다.

    market.get_all_candles 의 페이지네이션 경계에서 같은 캔들이 중복 수집될 수 있는데,
    중복을 그대로 두면 이평선·RSI 등 지표가 왜곡된다.
    """
    by_ts: dict[str, dict[str, Any]] = {}
    for c in candles:
        by_ts[str(c.get("timestamp", ""))] = c
    return [by_ts[t] for t in sorted(by_ts)]


def _rolling_windows(
    bars: list[dict[str, Any]], window_days: int, step_days: int,
) -> list[list[dict[str, Any]]]:
    """중복 제거된 봉 목록을 겹치는 고정 길이 구간으로 자른다 (뒤쪽 남는 조각은 버림)."""
    windows: list[list[dict[str, Any]]] = []
    start = 0
    while start + window_days <= len(bars):
        windows.append(bars[start:start + window_days])
        start += step_days
    return windows


def _window_aggregate(
    runner: Callable[..., BacktestResult],
    symbol: str,
    windows: list[list[dict[str, Any]]],
    **kwargs: Any,
) -> dict[str, Any] | None:
    """러너를 각 구간에 돌려 승률·평균/최악/최선 수익률 등을 집계한다.

    구간에 필요한 워밍업 기간을 못 채우는 등 ValueError 가 나는 구간은 건너뛴다.
    전 구간이 스킵되면 None.
    """
    returns: list[float] = []
    mdds: list[float] = []
    total_trades = 0
    skipped = 0
    for w in windows:
        try:
            r = runner(symbol, w, **kwargs)
        except ValueError:
            skipped += 1
            continue
        returns.append(r.total_return_pct)
        mdds.append(r.max_drawdown_pct)
        total_trades += len(r.closed_trades)

    if not returns:
        return None
    positive = sum(1 for v in returns if v > 0)
    return {
        "windows_evaluated": len(returns),
        "windows_skipped": skipped,
        "mean_return_pct": round(sum(returns) / len(returns), 4),
        "median_return_pct": round(statistics.median(returns), 4),
        "worst_return_pct": round(min(returns), 4),
        "best_return_pct": round(max(returns), 4),
        "win_rate_pct": round(positive / len(returns) * 100, 1),
        "worst_mdd_pct": round(max(mdds), 4),
        "total_trades": total_trades,
    }


def _ordered_closes_times(candles: list[dict[str, Any]]) -> tuple[list[float], list[str]]:
    """캔들을 timestamp 순으로 정렬(중복 제거)해 (종가 목록, 시각 목록)을 반환."""
    bars = _dedupe_bars(candles)
    closes = [float(b["closePrice"]) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    return closes, times


def _require_candles(candles: list[dict[str, Any]], long_window: int) -> None:
    unique_count = len(_dedupe_bars(candles))
    if unique_count < long_window + 1:
        raise ValueError(
            f"캔들이 최소 {long_window + 1}개 필요해요 (중복 제거 후 {unique_count}개). "
            "market.get_all_candles(limit=더 큰 값) 으로 더 많이 수집하세요."
        )


def _regime_allows(index_filter: dict[str, bool] | None, timestamp: str) -> bool:
    """index_filter 가 없거나 해당 날짜 데이터가 없으면 통과(매수 허용) — 데이터 결손이
    전략을 왜곡하지 않도록. 날짜(YYYY-MM-DD) 단위로 매칭한다."""
    if index_filter is None:
        return True
    return index_filter.get(timestamp[:10], True)


@dataclass
class Trade:
    entry_time: str
    entry_price: float
    exit_time: str | None = None
    exit_price: float | None = None
    exit_reason: str | None = None  # "cross" | "stop_loss" | "take_profit" | "trailing_stop"
                                     # | "trailing_take_profit" | "end_of_data" 등
                                     # (scale-out 이 있었으면 "(scale-out N% 선청산)" 접미 표시)

    @property
    def return_pct(self) -> float | None:
        if self.exit_price is None:
            return None
        return (self.exit_price - self.entry_price) / self.entry_price * 100


@dataclass
class BacktestResult:
    symbol: str
    short_window: int
    long_window: int
    strategy: str = "ma"
    trades: list[Trade] = field(default_factory=list)
    equity_curve: list[float] = field(default_factory=list)  # 시작 자본 1.0 기준
    start_capital: float = 1.0
    fee_bps: float = 0.0
    slippage_bps: float = 0.0
    position_pct: float = 1.0
    periods_per_year: int = 252
    correlations: dict[str, float] | None = None  # "portfolio" 전략에서만 채워짐
    guard_triggered_count: int = 0  # 거래정지 가드(연속손절/낙폭)로 신규 진입이 스킵된 횟수

    @property
    def final_equity(self) -> float:
        return self.equity_curve[-1] if self.equity_curve else self.start_capital

    @property
    def total_return_pct(self) -> float:
        return (self.final_equity - self.start_capital) / self.start_capital * 100

    @property
    def closed_trades(self) -> list[Trade]:
        return [t for t in self.trades if t.exit_price is not None]

    @property
    def win_rate_pct(self) -> float | None:
        closed = self.closed_trades
        if not closed:
            return None
        wins = sum(1 for t in closed if t.return_pct and t.return_pct > 0)
        return wins / len(closed) * 100

    @property
    def profit_factor(self) -> float | None:
        """총이익 / 총손실(절대값). 손실 거래가 없으면 None(무한대에 가까움을 의미)."""
        closed = self.closed_trades
        if not closed:
            return None
        gains = sum(t.return_pct for t in closed if t.return_pct and t.return_pct > 0)
        losses = sum(-t.return_pct for t in closed if t.return_pct and t.return_pct < 0)
        if losses == 0:
            return None
        return gains / losses

    @property
    def avg_win_pct(self) -> float | None:
        wins = [t.return_pct for t in self.closed_trades if t.return_pct and t.return_pct > 0]
        return statistics.mean(wins) if wins else None

    @property
    def avg_loss_pct(self) -> float | None:
        losses = [t.return_pct for t in self.closed_trades if t.return_pct and t.return_pct < 0]
        return statistics.mean(losses) if losses else None

    @property
    def max_drawdown_pct(self) -> float:
        """최대 낙폭(MDD). 고점 대비 최대 하락폭(%, 양수로 표현)."""
        peak = self.start_capital
        mdd = 0.0
        for eq in self.equity_curve:
            peak = max(peak, eq)
            drawdown = (peak - eq) / peak * 100
            mdd = max(mdd, drawdown)
        return mdd

    @property
    def cagr_pct(self) -> float | None:
        """연복리 성장률. 기간(캔들 개수/periods_per_year)이 0이면 None."""
        n = len(self.equity_curve)
        if n == 0 or self.periods_per_year <= 0:
            return None
        years = n / self.periods_per_year
        if years <= 0 or self.final_equity <= 0:
            return None
        return ((self.final_equity / self.start_capital) ** (1 / years) - 1) * 100

    @property
    def sharpe_ratio(self) -> float | None:
        """무위험 수익률 0 가정, 캔들 주기 기준 연율화 샤프비율."""
        eq = self.equity_curve
        if len(eq) < 2:
            return None
        rets = []
        prev = self.start_capital
        for cur in eq:
            if prev > 0:
                rets.append((cur - prev) / prev)
            prev = cur
        if len(rets) < 2:
            return None
        stdev = statistics.pstdev(rets)
        if stdev == 0:
            return None
        mean = statistics.mean(rets)
        return mean / stdev * (self.periods_per_year ** 0.5)


def _guard_blocks_entry(
    trades: list[Trade],
    equity_curve: list[float],
    start_capital: float,
    guard_max_consecutive_losses: int | None,
    guard_max_drawdown_pct: float | None,
) -> bool:
    """거래정지 가드(freqtrade 의 StoplossGuard/MaxDrawdown Protection 참고).

    최근 청산 거래의 연속 손실 횟수나 현재까지의 낙폭이 기준을 넘으면 True(신규 진입 차단).
    둘 중 하나만 걸려도 차단(OR 조건). 보유 중 포지션의 청산에는 절대 적용하지 않는다
    (_regime_allows 와 같은 원칙 — 신규 매수만 막고 청산은 항상 허용).
    """
    if guard_max_consecutive_losses is not None:
        streak = 0
        for t in reversed(trades):
            if t.exit_price is None:
                continue
            if t.return_pct is not None and t.return_pct <= 0:
                streak += 1
            else:
                break
        if streak >= guard_max_consecutive_losses:
            return True
    if guard_max_drawdown_pct is not None and equity_curve:
        peak = max([start_capital, *equity_curve])
        current = equity_curve[-1]
        if peak > 0 and (peak - current) / peak * 100 >= guard_max_drawdown_pct:
            return True
    return False


def run_ma_crossover(
    symbol: str,
    candles: list[dict[str, Any]],
    short_window: int = 5,
    long_window: int = 20,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
    stop_loss_pct: float | None = None,
    take_profit_pct: float | None = None,
    trailing_stop_pct: float | None = None,
    trailing_take_profit_pct: float | None = None,
    trailing_take_profit_activate_pct: float | None = None,
    scale_out_pct: float | None = None,
    scale_out_fraction: float | None = None,
    guard_max_consecutive_losses: int | None = None,
    guard_max_drawdown_pct: float | None = None,
    dca_trigger_pct: float | None = None,
    dca_add_fraction: float | None = None,
    dca_max_adds: int | None = None,
    index_filter: dict[str, bool] | None = None,
) -> BacktestResult:
    """골든/데드크로스 전략을 캔들 목록에 대해 시뮬레이션한다.

    종가로 확정된 신호는 다음 캔들의 시가에 체결한다. 신호를 계산하는 데 사용한 종가에
    동시에 체결하는 look-ahead 성격의 가정을 피하기 위해서다.

    candles: market.get_all_candles() 반환값 그대로 사용 가능
             (timestamp, closePrice 필드만 있으면 됨. 순서는 상관없이 정렬함)
    fee_bps: 매수·매도 시 각각 부과되는 수수료 (베이시스 포인트, 1bp = 0.01%)
    slippage_bps: 매수·매도 시 각각 불리하게 반영되는 슬리피지 (베이시스 포인트)
    position_pct: 매수 시 가용 현금 대비 투입 비율 (0 초과 1 이하, 기본 1.0 = 전액매수)
    periods_per_year: CAGR·샤프비율 연율화에 쓰는 연간 캔들 수 (일봉 252, 분봉 등은 조정 필요)
    stop_loss_pct: 진입가 대비 이 비율(%)만큼 종가가 하락하면 데드크로스를 기다리지 않고
                   즉시 손절 (예: 5 → -5% 도달 시 매도). None 이면 미사용.
    take_profit_pct: 진입가 대비 이 비율(%)만큼 종가가 상승하면 즉시 익절. None 이면 미사용.
                   주의: 종가 기준 판정이라 일중 고가/저가에서의 실제 체결과는 다를 수 있어요.
    trailing_stop_pct: 진입 이후 고점(종가 기준) 대비 이 비율(%)만큼 하락하면 즉시 청산
                   (트레일링 스탑). 진입 즉시부터 추적한다(손실 방어용). None 이면 미사용.
    trailing_take_profit_pct: trailing_take_profit_activate_pct 로 활성화된 뒤, 활성화 이후
                   고점(종가 기준) 대비 이 비율(%)만큼 하락하면 즉시 청산(트레일링
                   테이크프로핏 — 이익을 살리며 트레일링). 두 값을 항상 함께 지정해야 하고,
                   둘 다 None 이면 미사용.
    trailing_take_profit_activate_pct: 진입가 대비 이 비율(%) 이상 이익이 나야 트레일링
                   테이크프로핏이 활성화된다(활성화 전에는 고점을 추적하지 않음 — 트레일링
                   스탑과 달리 손실 구간에서는 절대 발동하지 않음).
    scale_out_pct: 진입가 대비 이 비율(%)만큼 이익이 나면 보유 수량 중 scale_out_fraction
                   만큼을 부분청산한다(한 포지션당 최대 1회). scale_out_fraction 과 항상
                   함께 지정해야 하고, 둘 다 None 이면 미사용. Trade 는 진입 1건=청산 1건
                   구조를 그대로 유지하며, 부분청산가와 최종청산가는 수량가중평균으로
                   Trade.exit_price 하나에 합쳐진다(승률·손익비 등 기존 지표 그대로 정확).
    scale_out_fraction: 부분청산 시 청산할 보유 수량 비율 (0 초과 1 미만 — 전량청산은
                   포지션을 연 채로 남겨 DCA의 guard 우회 재진입을 유발하므로 금지).
    guard_max_consecutive_losses: 청산된 거래를 최근 것부터 훑어 연속 손실(수익률<=0) 건수가
                   이 값 이상이면 신규 진입을 차단한다(freqtrade StoplossGuard 참고). 보유 중
                   포지션의 청산은 그대로 허용. None 이면 미사용.
    guard_max_drawdown_pct: 현재까지의 equity_curve 고점 대비 낙폭이 이 비율(%) 이상이면
                   신규 진입을 차단한다(MaxDrawdown Protection 참고). 보유 중 청산은 그대로
                   허용. None 이면 미사용. guard_max_consecutive_losses 와 동시 사용 시 OR 조건.
    dca_trigger_pct: 보유 중 평단가 대비 이 비율(%)만큼 종가가 하락하면 추가매수한다
                   (3Commas DCA봇의 "물타기" 방식). dca_add_fraction, dca_max_adds 와
                   항상 함께 지정해야 하고, 셋 다 None 이면 미사용. 추가매수 후
                   Trade.entry_price 는 수량가중평균 평단가로 갱신되므로, 이후의
                   stop_loss_pct/take_profit_pct/trailing_stop_pct 등은 자동으로 갱신된
                   평단가를 기준으로 계산된다.
    dca_add_fraction: 추가매수 시 그 시점의 가용 현금(cash) 중 투입할 비율 (0 초과 1 이하).
    dca_max_adds: 한 포지션당 최대 추가매수 횟수 (1 이상).
    index_filter: build_regime_filter() 로 만든 날짜→매수허용여부 맵. 지수가 약세인 날의
                   신규 매수만 차단하고 보유 중 청산은 그대로 허용한다. None 이면 미사용.
    """
    if short_window >= long_window:
        raise ValueError("short_window 는 long_window 보다 작아야 해요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if stop_loss_pct is not None and stop_loss_pct <= 0:
        raise ValueError("stop_loss_pct 는 0보다 커야 해요.")
    if take_profit_pct is not None and take_profit_pct <= 0:
        raise ValueError("take_profit_pct 는 0보다 커야 해요.")
    if trailing_stop_pct is not None and trailing_stop_pct <= 0:
        raise ValueError("trailing_stop_pct 는 0보다 커야 해요.")
    if (trailing_take_profit_pct is None) != (trailing_take_profit_activate_pct is None):
        raise ValueError(
            "트레일링 테이크프로핏은 두 값을 함께 지정해야 해요 "
            "(trailing_take_profit_pct, trailing_take_profit_activate_pct)."
        )
    if trailing_take_profit_pct is not None and trailing_take_profit_pct <= 0:
        raise ValueError("trailing_take_profit_pct 는 0보다 커야 해요.")
    if trailing_take_profit_activate_pct is not None and trailing_take_profit_activate_pct <= 0:
        raise ValueError("trailing_take_profit_activate_pct 는 0보다 커야 해요.")
    if (scale_out_pct is None) != (scale_out_fraction is None):
        raise ValueError("scale_out_pct 와 scale_out_fraction 은 함께 지정해야 해요.")
    if scale_out_pct is not None and scale_out_pct <= 0:
        raise ValueError("scale_out_pct 는 0보다 커야 해요.")
    if scale_out_fraction is not None and not 0 < scale_out_fraction < 1:
        raise ValueError(
            "scale_out_fraction 은 0보다 크고 1 미만이어야 해요 "
            "(1.0을 넣으면 전량청산이 되어 포지션이 열린 채로 남고, 이후 DCA가 guard를 "
            "우회해 재진입할 수 있어요 — 전량청산은 take_profit_pct 를 쓰세요)."
        )
    if guard_max_consecutive_losses is not None and guard_max_consecutive_losses < 1:
        raise ValueError("guard_max_consecutive_losses 는 1 이상이어야 해요.")
    if guard_max_drawdown_pct is not None and guard_max_drawdown_pct <= 0:
        raise ValueError("guard_max_drawdown_pct 는 0보다 커야 해요.")
    _dca_given = (dca_trigger_pct is not None, dca_add_fraction is not None, dca_max_adds is not None)
    if len(set(_dca_given)) > 1:
        raise ValueError(
            "DCA(추가매수)는 dca_trigger_pct, dca_add_fraction, dca_max_adds 를 "
            "모두 함께 지정해야 해요."
        )
    if dca_trigger_pct is not None and dca_trigger_pct <= 0:
        raise ValueError("dca_trigger_pct 는 0보다 커야 해요.")
    if dca_add_fraction is not None and not 0 < dca_add_fraction <= 1:
        raise ValueError("dca_add_fraction 은 0보다 크고 1 이하여야 해요.")
    if dca_max_adds is not None and dca_max_adds < 1:
        raise ValueError("dca_max_adds 는 1 이상이어야 해요.")
    if dca_trigger_pct is not None and position_pct >= 1.0:
        raise ValueError(
            "DCA(추가매수)를 쓰려면 position_pct 를 1.0 미만으로 낮춰서 진입 시 추가매수용 "
            "현금을 남겨둬야 해요(지금은 진입에 현금을 전부 써서 추가매수할 돈이 없어요)."
        )
    _require_candles(candles, long_window)

    bars = _dedupe_bars(candles)
    closes = [float(b["closePrice"]) for b in bars]
    opens = [float(b.get("openPrice", b["closePrice"])) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    short_ma = sma(closes, short_window)
    long_ma = sma(closes, long_window)

    cost_rate = (fee_bps + slippage_bps) / 10000  # 매수/매도 각 1회당 편도 비용률

    result = BacktestResult(
        symbol=symbol, short_window=short_window, long_window=long_window,
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    cash = result.start_capital  # 미투입 현금
    shares = 0.0  # 보유 수량 비율
    position: Trade | None = None
    peak_price = 0.0  # 진입 이후 종가 기준 고점 (트레일링 스탑 계산용)
    ttp_active = False  # 트레일링 테이크프로핏 활성화 여부 (포지션마다 리셋)
    ttp_peak = 0.0  # 활성화 이후 종가 기준 고점
    scaled_out = False  # 이번 포지션에서 이미 부분청산했는지 (한 포지션당 최대 1회)
    realized_proceeds = 0.0  # 부분청산으로 이미 확보한 매도대금 누적
    realized_shares = 0.0  # 부분청산으로 이미 판 수량 누적
    guard_skipped = 0  # 가드로 인해 신규 진입을 건너뛴 횟수
    dca_adds_used = 0  # 이번 포지션에서 이미 추가매수한 횟수

    for i in range(1, len(closes)):
        price = closes[i]
        execution_price = opens[i]

        # 전일 종가까지 확정된 신호만 사용하고 당일 시가에 체결한다.
        equity = cash + shares * price
        result.equity_curve.append(equity)

        if i < 2 or price <= 0 or execution_price <= 0:
            continue

        s_prev, l_prev = short_ma[i - 2], long_ma[i - 2]
        s_cur, l_cur = short_ma[i - 1], long_ma[i - 1]
        if s_prev is None or l_prev is None or s_cur is None or l_cur is None:
            continue

        golden_cross = s_prev <= l_prev and s_cur > l_cur
        dead_cross = s_prev >= l_prev and s_cur < l_cur
        signal_price = closes[i - 1]

        if position is None:
            if golden_cross and _regime_allows(index_filter, times[i - 1]):
                if (guard_max_consecutive_losses is not None or guard_max_drawdown_pct is not None) \
                        and _guard_blocks_entry(result.trades, result.equity_curve, result.start_capital,
                                                 guard_max_consecutive_losses, guard_max_drawdown_pct):
                    guard_skipped += 1
                else:
                    buy_price = execution_price * (1 + cost_rate)
                    invest = cash * position_pct
                    shares = invest / buy_price
                    cash -= invest
                    position = Trade(entry_time=times[i], entry_price=buy_price)
                    peak_price = position.entry_price
                    ttp_active = False
                    ttp_peak = 0.0
                    scaled_out = False
                    realized_proceeds = 0.0
                    realized_shares = 0.0
                    dca_adds_used = 0
        else:
            peak_price = max(peak_price, signal_price)

            # DCA(추가매수): 평단가 대비 하락 시 가용 현금 일부를 추가 투입하고, 평단가를
            # 수량가중평균으로 갱신한다 — 이후의 손절/익절/트레일링은 자동으로 새 평단가 기준.
            if (dca_trigger_pct is not None and dca_adds_used < dca_max_adds
                    and signal_price <= position.entry_price * (1 - dca_trigger_pct / 100)):
                add_invest = cash * dca_add_fraction
                if add_invest > 0:
                    add_buy_price = execution_price * (1 + cost_rate)
                    add_shares = add_invest / add_buy_price
                    new_shares = shares + add_shares
                    if new_shares > 0:
                        position.entry_price = (
                            (shares * position.entry_price + add_shares * add_buy_price) / new_shares
                        )
                    shares = new_shares
                    cash -= add_invest
                    dca_adds_used += 1

            # 트레일링 테이크프로핏: 활성화 전에는 고점을 추적하지 않다가, 이익이
            # activate_pct 이상 나는 순간부터 활성화되어 계속 유지된다.
            if trailing_take_profit_pct is not None:
                if not ttp_active and signal_price >= position.entry_price * (
                        1 + trailing_take_profit_activate_pct / 100):
                    ttp_active = True
                    ttp_peak = signal_price
                elif ttp_active:
                    ttp_peak = max(ttp_peak, signal_price)

            # 부분청산(scale-out): 목표 이익에 처음 도달했을 때 한 번만 발동, 포지션은 유지.
            if (scale_out_pct is not None and not scaled_out
                    and signal_price >= position.entry_price * (1 + scale_out_pct / 100)):
                sell_qty = shares * scale_out_fraction
                partial_sell_price = execution_price * (1 - cost_rate)
                cash += sell_qty * partial_sell_price
                realized_proceeds += sell_qty * partial_sell_price
                realized_shares += sell_qty
                shares -= sell_qty
                scaled_out = True

            loss_trigger = (
                stop_loss_pct is not None
                and signal_price <= position.entry_price * (1 - stop_loss_pct / 100)
            )
            profit_trigger = (
                take_profit_pct is not None
                and signal_price >= position.entry_price * (1 + take_profit_pct / 100)
            )
            trailing_trigger = (
                trailing_stop_pct is not None
                and signal_price <= peak_price * (1 - trailing_stop_pct / 100)
            )
            ttp_trigger = (
                ttp_active
                and signal_price <= ttp_peak * (1 - trailing_take_profit_pct / 100)
            )
            if loss_trigger or profit_trigger or trailing_trigger or ttp_trigger or dead_cross:
                final_sell_qty = shares  # 부분청산 후 남은 수량 (부분청산 없었으면 전량)
                final_sell_price = execution_price * (1 - cost_rate)
                cash += final_sell_qty * final_sell_price
                total_qty = realized_shares + final_sell_qty
                total_proceeds = realized_proceeds + final_sell_qty * final_sell_price
                shares = 0.0
                position.exit_time = times[i]
                # 부분청산이 있었으면 부분청산가·최종청산가를 수량가중평균으로 합친다 —
                # Trade 구조(진입 1건=청산 1건)를 바꾸지 않고도 실질 평균 청산가를 정확히 반영.
                position.exit_price = total_proceeds / total_qty if total_qty > 0 else final_sell_price
                final_reason = (
                    "stop_loss" if loss_trigger
                    else "take_profit" if profit_trigger
                    else "trailing_stop" if trailing_trigger
                    else "trailing_take_profit" if ttp_trigger
                    else "cross"
                )
                notes = []
                if dca_adds_used > 0:
                    notes.append(f"DCA {dca_adds_used}회 추가매수")
                if scaled_out:
                    notes.append(f"scale-out {scale_out_fraction:.0%} 선청산")
                position.exit_reason = (
                    f"{final_reason}({', '.join(notes)})" if notes else final_reason
                )
                result.trades.append(position)
                position = None

        # 진입/청산 비용을 거래가 일어난 바로 그 봉의 자산가치에 반영한다.
        result.equity_curve[-1] = cash + shares * price

    # 마지막까지 포지션 보유 중이면 마지막 종가로 평가만 하고 거래는 미종료로 남겨둠
    if position is not None:
        result.trades.append(position)  # exit_price=None → 미청산 표시

    result.guard_triggered_count = guard_skipped
    return result


def run_buy_and_hold(
    symbol: str,
    candles: list[dict[str, Any]],
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    periods_per_year: int = 252,
) -> BacktestResult:
    """비교 기준선(벤치마크): 첫 캔들에 전액 매수 후 끝까지 보유.

    MA 크로스 전략이 "아무것도 안 하는 것"보다 나은지 판단할 때 같이 보세요.
    """
    if len(candles) < 2:
        raise ValueError("캔들이 최소 2개 필요해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    closes, times = _ordered_closes_times(candles)
    cost_rate = (fee_bps + slippage_bps) / 10000

    result = BacktestResult(
        symbol=symbol, short_window=0, long_window=0, strategy="buyhold",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=1.0,
        periods_per_year=periods_per_year,
    )
    buy_price = closes[0] * (1 + cost_rate)
    shares = result.start_capital / buy_price
    position = Trade(entry_time=times[0], entry_price=buy_price)

    for i in range(1, len(closes)):
        result.equity_curve.append(shares * closes[i])

    sell_price = closes[-1] * (1 - cost_rate)
    position.exit_time = times[-1]
    position.exit_price = sell_price
    position.exit_reason = "end_of_data"
    result.trades.append(position)
    result.equity_curve[-1] = shares * sell_price
    return result


def optimize_ma_crossover(
    symbol: str,
    candles: list[dict[str, Any]],
    short_windows: list[int] | None = None,
    long_windows: list[int] | None = None,
    metric: str = "total_return_pct",
    **kwargs: Any,
) -> list[tuple[int, int, BacktestResult]]:
    """(short, long) 조합을 격자 탐색해 metric 기준 내림차순으로 정렬한 결과를 반환.

    metric: BacktestResult 의 숫자형 프로퍼티 이름
            ("total_return_pct", "sharpe_ratio", "cagr_pct" 등). None 값은 최하위로 정렬됨.
    **kwargs: run_ma_crossover 에 그대로 전달 (fee_bps, slippage_pct 등)

    주의: 같은 데이터로 파라미터를 탐색해 고른 최적값은 과최적화(overfitting) 위험이 있어요.
          다른 종목·구간으로 반드시 교차 검증하세요.
    """
    short_windows = short_windows or list(range(3, 15, 2))
    long_windows = long_windows or list(range(15, 65, 5))

    results: list[tuple[int, int, BacktestResult]] = []
    for s in short_windows:
        for l in long_windows:
            if s >= l:
                continue
            try:
                r = run_ma_crossover(symbol, candles, s, l, **kwargs)
            except ValueError:
                continue
            results.append((s, l, r))

    def sort_key(item: tuple[int, int, BacktestResult]) -> float:
        value = getattr(item[2], metric)
        return value if value is not None else float("-inf")

    results.sort(key=sort_key, reverse=True)
    return results


def optimize_ma_crossover_robust(
    symbol: str,
    candles: list[dict[str, Any]],
    short_windows: list[int] | None = None,
    long_windows: list[int] | None = None,
    window_days: int = 252,
    step_days: int = 126,
    metric: str = "win_rate_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> list[dict[str, Any]]:
    """optimize_ma_crossover 와 같은 (short,long) 격자를 탐색하지만, 전체 기간 수익률 하나가
    아니라 **겹치는 롤링 구간(window_days)에서의 일관성**으로 순위를 매긴다.

    optimize_ma_crossover 는 "이 기간 전체에 가장 잘 맞는 조합"을 찾을 뿐이라, 한 번의 큰
    상승장이 있었다면 그 상승장에만 맞는 조합을 골라버리는 과최적화 위험이 크다. 이 함수는
    같은 조합을 여러 하위 구간에 나눠 돌려서 "여러 국면에서 두루 통하는" 조합을 우선한다
    (기본 metric=win_rate_pct — 구간 중 몇 %가 플러스 수익이었는지).

    반환: [{"short_window", "long_window", **_window_aggregate 결과}, ...]
          metric 기준 내림차순 정렬. 모든 구간에서 스킵된 조합은 결과에서 제외.

    ⚠️ 이것도 결국 같은 종목의 겹치는 과거 구간들이라 완전히 독립적인 검증은 아니에요.
       다른 종목으로도 확인하세요.
    """
    if window_days < 2:
        raise ValueError("window_days 는 2 이상이어야 해요.")
    if step_days < 1:
        raise ValueError("step_days 는 1 이상이어야 해요.")
    short_windows = short_windows or list(range(3, 15, 2))
    long_windows = long_windows or list(range(15, 65, 5))

    bars = _dedupe_bars(candles)
    windows = _rolling_windows(bars, window_days, step_days)
    if not windows:
        raise ValueError(
            f"캔들이 부족해요 (window_days={window_days}개 필요, 중복 제거 후 {len(bars)}개)."
        )

    ranked: list[dict[str, Any]] = []
    for s in short_windows:
        for l in long_windows:
            if s >= l:
                continue
            agg = _window_aggregate(
                run_ma_crossover, symbol, windows,
                short_window=s, long_window=l, fee_bps=fee_bps, slippage_bps=slippage_bps,
            )
            if agg is not None:
                ranked.append({"short_window": s, "long_window": l, **agg})

    # 동점(예: 승률 100% 여러 개)이면 평균 수익률로 한 번 더 가른다.
    ranked.sort(key=lambda item: (item[metric], item["mean_return_pct"]), reverse=True)
    return ranked


def split_train_test(
    candles: list[dict[str, Any]],
    train_ratio: float = 0.7,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """시간 순서를 지켜 캔들을 학습/검증 구간으로 나눈다 (앞쪽 train_ratio 비율이 학습용).

    무작위 셔플이 아니라 시간순 분할이에요 — 미래 데이터가 학습에 섞이면 안 되니까요.
    """
    if not 0 < train_ratio < 1:
        raise ValueError("train_ratio 는 0과 1 사이여야 해요.")
    ordered = _dedupe_bars(candles)
    split_idx = int(len(ordered) * train_ratio)
    return ordered[:split_idx], ordered[split_idx:]


def walk_forward_validate(
    symbol: str,
    candles: list[dict[str, Any]],
    train_ratio: float = 0.7,
    short_windows: list[int] | None = None,
    long_windows: list[int] | None = None,
    metric: str = "total_return_pct",
    **kwargs: Any,
) -> dict[str, Any]:
    """학습 구간에서 optimize_ma_crossover 로 최적 (short,long)을 고르고,
    그 파라미터를 처음 보는 검증 구간에 그대로 적용해 재검증한다.

    optimize_ma_crossover 단독으로는 "같은 데이터에 가장 잘 맞는 조합"만 찾아줄 뿐 실전에서도
    통할지는 알려주지 않는다 — 학습 구간 성과와 검증 구간 성과의 괴리가 과최적화 여부를 보여주는
    핵심 신호. 검증 성과가 학습보다 크게 나쁘면 그 파라미터를 실전에 쓰지 마세요.

    반환값: {"short_window", "long_window", "train_result", "test_result"}
    test_result 는 검증 구간 캔들이 long_window+1개 미만이라 계산 불가하면 None.
    """
    train_candles, test_candles = split_train_test(candles, train_ratio)
    ranked = optimize_ma_crossover(
        symbol, train_candles, short_windows=short_windows, long_windows=long_windows,
        metric=metric, **kwargs,
    )
    if not ranked:
        raise ValueError("학습 구간에서 유효한 (short, long) 조합을 찾지 못했어요.")
    best_short, best_long, train_result = ranked[0]

    try:
        test_result = run_ma_crossover(symbol, test_candles, best_short, best_long, **kwargs)
    except ValueError:
        test_result = None

    return {
        "short_window": best_short,
        "long_window": best_long,
        "train_result": train_result,
        "test_result": test_result,
    }


def run_ibs(
    symbol: str,
    candles: list[dict[str, Any]],
    buy_threshold: float = 0.2,
    sell_threshold: float = 0.8,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
    index_filter: dict[str, bool] | None = None,
) -> BacktestResult:
    """IBS(Internal Bar Strength) 평균회귀 전략.

    종가가 그날 저가 쪽에 가까우면(IBS < buy_threshold, 과매도) 매수,
    고가 쪽에 가까우면(IBS > sell_threshold) 매도. 롱온리, 1종목만 보유.
    IBS는 완성된 봉으로 계산하고 주문은 다음 봉 시가에 체결한다.
    index_filter: build_regime_filter() 로 만든 날짜→매수허용여부 맵(선택).
    """
    if not 0 <= buy_threshold < sell_threshold <= 1:
        raise ValueError("0 <= buy_threshold < sell_threshold <= 1 이어야 해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")
    bars = _dedupe_bars(candles)
    if len(bars) < 2:
        raise ValueError(f"캔들이 최소 2개 필요해요 (현재 {len(bars)}개).")

    closes = [float(b["closePrice"]) for b in bars]
    opens = [float(b.get("openPrice", b["closePrice"])) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    ibs_vals = [ibs_value(b) for b in bars]
    cost_rate = (fee_bps + slippage_bps) / 10000

    result = BacktestResult(
        symbol=symbol, short_window=0, long_window=0, strategy="ibs",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    cash = result.start_capital
    shares = 0.0
    position: Trade | None = None

    for i in range(1, len(closes)):
        price = closes[i]
        execution_price = opens[i]
        result.equity_curve.append(cash + shares * price)

        ibs = ibs_vals[i - 1]
        if price <= 0 or execution_price <= 0 or ibs is None:
            continue

        if position is None:
            if ibs < buy_threshold and _regime_allows(index_filter, times[i - 1]):
                buy_price = execution_price * (1 + cost_rate)
                invest = cash * position_pct
                shares = invest / buy_price
                cash -= invest
                position = Trade(entry_time=times[i], entry_price=buy_price)
        elif ibs > sell_threshold:
            sell_price = execution_price * (1 - cost_rate)
            cash += shares * sell_price
            shares = 0.0
            position.exit_time = times[i]
            position.exit_price = sell_price
            position.exit_reason = "signal"
            result.trades.append(position)
            position = None

        result.equity_curve[-1] = cash + shares * price

    if position is not None:
        result.trades.append(position)
    return result


def run_volatility_breakout(
    symbol: str,
    candles: list[dict[str, Any]],
    k: float = 0.5,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
    index_filter: dict[str, bool] | None = None,
) -> BacktestResult:
    """변동성 돌파 전략(래리 윌리엄스).

    목표가 = 당일 시가 + k × (전일 고가 - 전일 저가). 당일 고가가 목표가 이상이면
    목표가에 매수(체결 가정), 다음날 시가에 항상 청산(오버나잇 홀드, 데이트레이딩 방식).
    index_filter: build_regime_filter() 로 만든 날짜→매수허용여부 맵(선택).
    """
    if k <= 0:
        raise ValueError("k 는 0보다 커야 해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")
    bars = _dedupe_bars(candles)
    if len(bars) < 2:
        raise ValueError(f"캔들이 최소 2개 필요해요 (현재 {len(bars)}개).")

    times = [str(b.get("timestamp", "")) for b in bars]
    cost_rate = (fee_bps + slippage_bps) / 10000

    result = BacktestResult(
        symbol=symbol, short_window=0, long_window=0, strategy="vbo",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    cash = result.start_capital
    shares = 0.0
    position: Trade | None = None

    for i in range(1, len(bars)):
        today, prev = bars[i], bars[i - 1]
        open_i = float(today["openPrice"])
        high_i = float(today["highPrice"])
        close_i = float(today["closePrice"])

        # 전날 진입한 포지션은 오늘 시가에 항상 청산
        if position is not None:
            sell_price = open_i * (1 - cost_rate)
            cash += shares * sell_price
            shares = 0.0
            position.exit_time = times[i]
            position.exit_price = sell_price
            position.exit_reason = "next_open"
            result.trades.append(position)
            position = None

        # 오늘 새 돌파 진입 시도 (전일 레인지 기준 목표가)
        if open_i > 0 and _regime_allows(index_filter, times[i]):
            target = open_i + k * (float(prev["highPrice"]) - float(prev["lowPrice"]))
            if target > 0 and high_i >= target:
                buy_price = target * (1 + cost_rate)
                invest = cash * position_pct
                shares = invest / buy_price
                cash -= invest
                position = Trade(entry_time=times[i], entry_price=buy_price)

        result.equity_curve.append(cash + shares * close_i)

    if position is not None:
        result.trades.append(position)  # 마지막 날 진입분은 미청산으로 남김
    return result


def run_trend_meanrev_combo(
    symbol: str,
    candles: list[dict[str, Any]],
    ma_filter: int = 200,
    rsi_period: int = 2,
    rsi_buy: float = 10.0,
    rsi_sell: float = 70.0,
    ibs_buy: float = 0.2,
    max_hold_days: int = 5,
    stop_loss_pct: float = -4.0,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
    index_filter: dict[str, bool] | None = None,
) -> BacktestResult:
    """필터 스태킹 앙상블: 장기 추세 필터 위에서만 단기 평균회귀 신호를 취한다.

    진입: 종가 > SMA(ma_filter)(장기 상승추세) AND RSI(rsi_period) < rsi_buy(단기 과매도)
          AND IBS < ibs_buy(그날 저가 근처 마감, 확인 신호) — 셋 다 동시에 만족해야 진입.
    청산: RSI(rsi_period) > rsi_sell(과매도 해소) / 보유 max_hold_days일 경과(타임스톱) /
          진입가 대비 stop_loss_pct% 이하로 하락(손절) — 셋 중 먼저 오는 조건.
    index_filter: build_regime_filter() 로 만든 날짜→매수허용여부 맵(선택).
    """
    if stop_loss_pct >= 0:
        raise ValueError("stop_loss_pct 는 음수여야 해요 (예: -4.0).")
    if not 0 <= ibs_buy <= 1:
        raise ValueError("ibs_buy 는 0~1 사이여야 해요.")
    if rsi_buy >= rsi_sell:
        raise ValueError("rsi_buy 는 rsi_sell 보다 작아야 해요.")
    if max_hold_days < 1:
        raise ValueError("max_hold_days 는 1 이상이어야 해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")
    _require_candles(candles, ma_filter)

    bars = _dedupe_bars(candles)
    closes = [float(b["closePrice"]) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    ibs_vals = [ibs_value(b) for b in bars]
    trend_ma = sma(closes, ma_filter)
    rsi_vals = rsi(closes, rsi_period)
    cost_rate = (fee_bps + slippage_bps) / 10000

    result = BacktestResult(
        symbol=symbol, short_window=rsi_period, long_window=ma_filter, strategy="combo",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    cash = result.start_capital
    shares = 0.0
    position: Trade | None = None
    hold_days = 0

    for i in range(1, len(closes)):
        price = closes[i]
        result.equity_curve.append(cash + shares * price)

        trend, r, ibs = trend_ma[i], rsi_vals[i], ibs_vals[i]
        if price <= 0:
            continue

        if position is None:
            if (trend is not None and r is not None and ibs is not None
                    and price > trend and r < rsi_buy and ibs < ibs_buy
                    and _regime_allows(index_filter, times[i])):
                buy_price = price * (1 + cost_rate)
                invest = cash * position_pct
                shares = invest / buy_price
                cash -= invest
                position = Trade(entry_time=times[i], entry_price=buy_price)
                hold_days = 0
        else:
            hold_days += 1
            loss_pct = (price - position.entry_price) / position.entry_price * 100
            stop_exit = loss_pct <= stop_loss_pct
            time_exit = hold_days >= max_hold_days
            signal_exit = r is not None and r > rsi_sell
            if stop_exit or time_exit or signal_exit:
                sell_price = price * (1 - cost_rate)
                cash += shares * sell_price
                shares = 0.0
                position.exit_time = times[i]
                position.exit_price = sell_price
                position.exit_reason = (
                    "stop_loss" if stop_exit else "max_hold" if time_exit else "signal"
                )
                result.trades.append(position)
                position = None

        result.equity_curve[-1] = cash + shares * price

    if position is not None:
        result.trades.append(position)
    return result


def run_voting_ensemble(
    symbol: str,
    candles: list[dict[str, Any]],
    min_votes: int = 2,
    ma_short: int = 5,
    ma_long: int = 20,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    donchian_entry: int = 20,
    donchian_exit: int = 10,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
    index_filter: dict[str, bool] | None = None,
) -> BacktestResult:
    """신호 투표 앙상블: 추세추종 3종(MA, MACD, 돈치안)이 매 시점의 "현재 상태"를
    +1(강세)/-1(약세)/0(판단불가)로 투표하고, 과반(min_votes)이 동의할 때만 매매한다.

    참여 전략 (이벤트가 아니라 "현재 상태" 로 매김 — 크로스 시점끼리는 거의 안 겹치므로):
    - MA:  단기 SMA > 장기 SMA → +1 / <  → -1
    - MACD: macd_line > signal_line → +1 / < → -1
    - 돈치안: 종가 > 직전 donchian_entry일 최고가 → +1(상태 진입),
              이후 종가 < 직전 donchian_exit일 최저가 전까지 +1 유지(내부 상태 플래그),
              하단 이탈 시 -1 로 전환(다음 상단 돌파까지 유지)

    매수: 포지션 없음 AND 강세 투표 수 ≥ min_votes → 당일 종가 매수
    매도: 포지션 있음 AND 약세 투표 수 ≥ min_votes → 당일 종가 매도
    index_filter: build_regime_filter() 로 만든 날짜→매수허용여부 맵(선택).
    """
    if not 1 <= min_votes <= 3:
        raise ValueError("min_votes 는 1~3 사이여야 해요.")
    if ma_short >= ma_long:
        raise ValueError("ma_short 는 ma_long 보다 작아야 해요.")
    if donchian_exit >= donchian_entry:
        raise ValueError("donchian_exit 는 donchian_entry 보다 작아야 해요.")
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")

    required = max(ma_long, macd_slow + macd_signal, donchian_entry) + 5
    bars = _dedupe_bars(candles)
    if len(bars) < required:
        raise ValueError(
            f"캔들이 최소 {required}개 필요해요 (중복 제거 후 {len(bars)}개). "
            "market.get_all_candles(limit=더 큰 값) 으로 더 많이 수집하세요."
        )

    closes = [float(b["closePrice"]) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    short_ma, long_ma = sma(closes, ma_short), sma(closes, ma_long)
    macd_line, signal_line, _hist = macd(closes, macd_fast, macd_slow, macd_signal)
    entry_upper, _ = donchian(bars, donchian_entry)
    _, exit_lower = donchian(bars, donchian_exit)
    cost_rate = (fee_bps + slippage_bps) / 10000

    result = BacktestResult(
        symbol=symbol, short_window=ma_short, long_window=ma_long, strategy="vote",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    cash = result.start_capital
    shares = 0.0
    position: Trade | None = None
    donchian_state = 0  # 내부 상태 플래그: 1=돌파 유지중, -1=하단 이탈, 0=판단불가

    for i in range(1, len(closes)):
        price = closes[i]
        result.equity_curve.append(cash + shares * price)

        ma_vote = 0
        if short_ma[i] is not None and long_ma[i] is not None:
            if short_ma[i] > long_ma[i]:
                ma_vote = 1
            elif short_ma[i] < long_ma[i]:
                ma_vote = -1

        macd_vote = 0
        if macd_line[i] is not None and signal_line[i] is not None:
            if macd_line[i] > signal_line[i]:
                macd_vote = 1
            elif macd_line[i] < signal_line[i]:
                macd_vote = -1

        up, lo = entry_upper[i], exit_lower[i]
        if up is not None and price > up:
            donchian_state = 1
        elif lo is not None and price < lo:
            donchian_state = -1
        donchian_vote = donchian_state if (up is not None or lo is not None) else 0

        votes = (ma_vote, macd_vote, donchian_vote)
        bull_votes = sum(1 for v in votes if v == 1)
        bear_votes = sum(1 for v in votes if v == -1)

        if position is None and bull_votes >= min_votes and _regime_allows(index_filter, times[i]):
            buy_price = price * (1 + cost_rate)
            invest = cash * position_pct
            shares = invest / buy_price
            cash -= invest
            position = Trade(entry_time=times[i], entry_price=buy_price)
        elif position is not None and bear_votes >= min_votes:
            sell_price = price * (1 - cost_rate)
            cash += shares * sell_price
            shares = 0.0
            position.exit_time = times[i]
            position.exit_price = sell_price
            position.exit_reason = "signal"
            result.trades.append(position)
            position = None

        result.equity_curve[-1] = cash + shares * price

    if position is not None:
        result.trades.append(position)
    return result


def build_regime_filter(
    index_candles: list[dict[str, Any]],
    ma_period: int = 200,
) -> dict[str, bool]:
    """지수(코스피·나스닥 등) 캔들로 날짜(YYYY-MM-DD)→신규 매수 허용 여부 맵을 만든다.

    지수 종가가 ma_period 일선 위 → True(매수 허용), 아래 → False(매수 차단).
    워밍업 구간(SMA 계산 불가)은 맵에 아예 넣지 않는다 — 각 러너의 index_filter 는
    맵에 없는 날짜를 "통과(매수 허용)"로 처리하므로, 지수 데이터 결손이 전략을
    왜곡하지 않는다.
    """
    bars = _dedupe_bars(index_candles)
    closes = [float(b["closePrice"]) for b in bars]
    times = [str(b.get("timestamp", "")) for b in bars]
    ma = sma(closes, ma_period)
    return {
        times[i][:10]: closes[i] > ma[i]
        for i in range(len(closes))
        if ma[i] is not None
    }


def apply_index_regime_filter(
    result_runner: Callable[..., BacktestResult],
    index_candles: list[dict[str, Any]],
    ma_period: int = 200,
) -> Callable[..., BacktestResult]:
    """러너를 감싸, 지수가 ma_period 일선 아래인 날의 '신규 매수'만 무효화한다
    (보유 중인 포지션의 청산은 그대로 허용).

    반환된 함수는 원래 러너와 동일하게 (symbol, candles, **kwargs) 로 호출하면 된다.
    내부적으로는 build_regime_filter() 로 만든 맵을 각 러너의 index_filter 인자에
    자동으로 주입하는 방식으로 동작한다 — 매매 로직 자체는 건드리지 않는다.

    ⚠️ ma/ibs/combo/vbo/vote 5개 러너만 index_filter 를 지원한다
    (run_buy_and_hold, run_portfolio 에는 적용할 수 없음 — 감싸는 시점에 바로 에러).
    """
    if "index_filter" not in inspect.signature(result_runner).parameters:
        name = getattr(result_runner, "__name__", str(result_runner))
        raise ValueError(
            f"'{name}' 은(는) index_filter 를 지원하지 않아요 "
            "(지원: run_ma_crossover, run_ibs, run_trend_meanrev_combo, "
            "run_volatility_breakout, run_voting_ensemble)."
        )
    filter_map = build_regime_filter(index_candles, ma_period)

    def wrapped(symbol: str, candles: list[dict[str, Any]], **kwargs: Any) -> BacktestResult:
        return result_runner(symbol, candles, index_filter=filter_map, **kwargs)

    return wrapped


def run_portfolio(
    symbol: str,
    candles: list[dict[str, Any]],
    allocations: dict[str, float] | None = None,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    position_pct: float = 1.0,
    periods_per_year: int = 252,
) -> BacktestResult:
    """자본 분할 포트폴리오: 성격이 다른 전략들에 자본을 나눠 동시 운용한다.

    각 전략을 독립적으로(기본 파라미터로) 실행한 뒤, 각 equity_curve 를 시작값 1.0 기준으로
    정규화하고 자본 비중(weight)으로 가중 합산한다. 러너마다 필요한 워밍업 기간이 달라
    equity_curve 길이가 다를 수 있으므로, 가장 짧은 길이에 맞춰 **끝을 기준으로** 정렬한다
    (최근 구간을 우선 반영 — 오래된 구간을 자르는 쪽).

    allocations: {전략키: 비중}, 합이 1.0이어야 함(오차 허용 1e-6). 기본값은
    추세추종(vote)과 평균회귀(combo)를 절반씩 섞은 조합 — 상관관계가 낮아 앙상블 효과가 크다.
    periods_per_year: CAGR·샤프비율 연율화에 쓰는 연간 캔들 수 (다른 러너들과 동일한 의미).
    """
    if allocations is None:
        allocations = {"combo": 0.5, "vote": 0.5}
    if fee_bps < 0 or slippage_bps < 0:
        raise ValueError("fee_bps, slippage_bps 는 음수일 수 없어요.")
    if not 0 < position_pct <= 1:
        raise ValueError("position_pct 는 0보다 크고 1 이하여야 해요.")
    if not allocations:
        raise ValueError("allocations 가 비어 있어요.")
    if abs(sum(allocations.values()) - 1.0) > 1e-6:
        raise ValueError(
            f"allocations 의 합은 1.0 이어야 해요 (현재 {sum(allocations.values())})."
        )
    if "portfolio" in allocations:
        raise ValueError("allocations 에 'portfolio' 는 넣을 수 없어요 (자기 자신 참조).")
    unknown = set(allocations) - set(STRATEGY_RUNNERS)
    if unknown:
        raise ValueError(f"알 수 없는 전략 키: {sorted(unknown)} (사용 가능: "
                          f"{sorted(STRATEGY_RUNNERS)})")

    sub_results = {
        key: STRATEGY_RUNNERS[key](
            symbol, candles, fee_bps=fee_bps,
            slippage_bps=slippage_bps, position_pct=position_pct,
        )
        for key in allocations
    }
    min_len = min(len(r.equity_curve) for r in sub_results.values())
    if min_len == 0:
        raise ValueError("전략 결과 중 equity_curve 가 비어 있어요 (캔들 부족일 수 있어요).")

    normalized: dict[str, list[float]] = {}
    for key, r in sub_results.items():
        tail = r.equity_curve[-min_len:]
        base = tail[0]
        normalized[key] = [v / base for v in tail] if base > 0 else [1.0] * min_len

    result = BacktestResult(
        symbol=symbol, short_window=0, long_window=0, strategy="portfolio",
        fee_bps=fee_bps, slippage_bps=slippage_bps, position_pct=position_pct,
        periods_per_year=periods_per_year,
    )
    for i in range(min_len):
        result.equity_curve.append(sum(w * normalized[key][i] for key, w in allocations.items()))

    all_trades: list[Trade] = []
    for key, r in sub_results.items():
        for t in r.trades:
            reason = f"{key}:{t.exit_reason}" if t.exit_reason else key
            all_trades.append(Trade(entry_time=t.entry_time, entry_price=t.entry_price,
                                     exit_time=t.exit_time, exit_price=t.exit_price,
                                     exit_reason=reason))
    all_trades.sort(key=lambda t: t.entry_time)
    result.trades = all_trades

    # 구성 전략 간 상관관계(일간 수익률 기준) — "상관관계 낮은 전략을 섞으라"는 원칙을
    # 문서로만 말하지 않고 실제로 측정해서 보여준다.
    keys = sorted(allocations)
    if len(keys) >= 2 and min_len >= 3:
        returns = {
            key: [(normalized[key][i] - normalized[key][i - 1]) / normalized[key][i - 1]
                  for i in range(1, min_len)]
            for key in keys
        }
        result.correlations = {}
        for a, b in itertools.combinations(keys, 2):
            series = rolling_correlation(returns[a], returns[b], window=len(returns[a]))
            corr = series[-1] if series else None
            if corr is not None:
                result.correlations[f"{a}-{b}"] = round(corr, 4)

    return result


def _ma_raw_action(closes: list[float], short_window: int, long_window: int) -> str:
    """가드를 고려하지 않은 순수 MA 크로스 신호. latest_signal/latest_signal_for 공용."""
    short_ma = sma(closes, short_window)
    long_ma = sma(closes, long_window)
    s_prev, l_prev = short_ma[-2], long_ma[-2]
    s_cur, l_cur = short_ma[-1], long_ma[-1]
    if s_prev is None or l_prev is None or s_cur is None or l_cur is None:
        return "HOLD"
    if s_prev <= l_prev and s_cur > l_cur:
        return "BUY"
    if s_prev >= l_prev and s_cur < l_cur:
        return "SELL"
    return "HOLD"


def latest_signal(
    candles: list[dict[str, Any]],
    short_window: int = 5,
    long_window: int = 20,
    guard_max_consecutive_losses: int | None = None,
    guard_max_drawdown_pct: float | None = None,
) -> str:
    """가장 최근 캔들 시점의 MA 크로스 신호. "BUY" / "SELL" / "HOLD" 중 하나.

    4단계(수동 확인 매매)에서 "지금 신호가 있는지"만 빠르게 확인할 때 쓴다.
    실제 매매 여부는 사람이 y/n 으로 최종 확인해야 한다.

    guard_max_consecutive_losses / guard_max_drawdown_pct: run_ma_crossover 와 같은 의미의
    거래정지 가드. 지정하면 같은 candles/파라미터로 run_ma_crossover 를 실행해 "지금
    시점"에 신규 진입 가드가 걸려 있는지 판단하고, 걸려 있으면 BUY 신호를 HOLD 로 강제한다
    (SELL 청산 신호는 그대로 통과 — 청산은 항상 허용).
    """
    _require_candles(candles, long_window)
    closes, _times = _ordered_closes_times(candles)
    action = _ma_raw_action(closes, short_window, long_window)

    if action == "BUY" and (guard_max_consecutive_losses is not None or guard_max_drawdown_pct is not None):
        sim = run_ma_crossover(
            "__GUARD_CHECK__", candles, short_window, long_window,
            guard_max_consecutive_losses=guard_max_consecutive_losses,
            guard_max_drawdown_pct=guard_max_drawdown_pct,
        )
        if _guard_blocks_entry(sim.trades, sim.equity_curve, sim.start_capital,
                                guard_max_consecutive_losses, guard_max_drawdown_pct):
            return "HOLD"
    return action


STRATEGY_RUNNERS: dict[str, Callable[..., BacktestResult]] = {
    "ma": run_ma_crossover,
    "ibs": run_ibs,
    "combo": run_trend_meanrev_combo,
    "vbo": run_volatility_breakout,
    "vote": run_voting_ensemble,
    "portfolio": run_portfolio,
}

STRATEGY_LABELS: dict[str, str] = {
    "ma": "MA 크로스",
    "ibs": "IBS 평균회귀",
    "combo": "추세추종 콤보",
    "vbo": "변동성 돌파",
    "vote": "투표 앙상블",
    "portfolio": "포트폴리오",
}

# 국내 정규장(09:00~15:30, 6.5시간=390분) 기준 근사치 — 다른 시장/시간대는 다를 수 있어 참고값.
PERIODS_PER_YEAR_BY_INTERVAL: dict[str, int] = {"1d": 252, "1m": 252 * 390}

# 200일선 등 장기 지표를 쓰는 전략은 데이터가 부족하면 무의미해서 수집량을 자동 상향한다.
# main.py(CLI)와 webapp/backend/app.py(웹 API) 양쪽이 같은 기준을 써야 해서 여기 하나로 모았다.
STRATEGY_MIN_COUNT: dict[str, int] = {"combo": 400, "vote": 400, "portfolio": 400}

REGIME_SUPPORTED_STRATEGIES = {"ma", "ibs", "combo", "vbo", "vote"}


def parse_allocations(raw: str) -> dict[str, float]:
    """"combo:0.5,vote:0.5" 형식 문자열을 {"combo":0.5,"vote":0.5} 로 파싱.

    main.py(CLI)와 webapp/backend/app.py(웹 API) 양쪽에서 --allocations/allocations
    파라미터를 같은 규칙으로 파싱해야 해서 여기 하나로 모았다.
    """
    allocations: dict[str, float] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"'전략:비중' 형식이어야 해요 (예: combo:0.5): '{part}'")
        key, _, weight = part.partition(":")
        allocations[key.strip()] = float(weight)
    return allocations


def strategy_kwargs(strategy: str, p: dict[str, Any]) -> dict[str, Any]:
    """사용자 입력 파라미터(dict) 를 전략별 run_* 함수의 키워드 인자로 변환한다.

    main.py 는 argparse Namespace 를 `vars(args)` 로, webapp/backend/app.py 는 쿼리 파라미터를
    dict 로 넘긴다 — 두 쪽 모두 같은 키 이름(short/long/stop_loss/ibs_buy/... 등)을 쓰므로
    변환 로직을 여기 하나로 모았다.
    """
    common = dict(fee_bps=p["fee_bps"], slippage_bps=p["slippage_bps"],
                  position_pct=p["position_pct"])
    if strategy == "portfolio":
        return {**common, "allocations": parse_allocations(p["allocations"])}
    if strategy == "ma":
        return {**common, "short_window": p["short"], "long_window": p["long"],
                "stop_loss_pct": p["stop_loss"], "take_profit_pct": p["take_profit"],
                "trailing_stop_pct": p["trailing_stop"],
                "trailing_take_profit_pct": p["trailing_take_profit"],
                "trailing_take_profit_activate_pct": p["trailing_take_profit_activate"],
                "scale_out_pct": p["scale_out_pct"], "scale_out_fraction": p["scale_out_fraction"],
                "guard_max_consecutive_losses": p["guard_max_losses"],
                "guard_max_drawdown_pct": p["guard_max_drawdown"],
                "dca_trigger_pct": p["dca_trigger"], "dca_add_fraction": p["dca_fraction"],
                "dca_max_adds": p["dca_max_adds"]}
    if strategy == "ibs":
        return {**common, "buy_threshold": p["ibs_buy"], "sell_threshold": p["ibs_sell"]}
    if strategy == "combo":
        return {**common, "ma_filter": p["ma_filter"], "rsi_period": p["rsi_period"],
                "rsi_buy": p["rsi_buy"], "rsi_sell": p["rsi_sell"],
                "ibs_buy": p["combo_ibs_buy"], "max_hold_days": p["max_hold_days"],
                "stop_loss_pct": p["combo_stop_loss"]}
    if strategy == "vbo":
        return {**common, "k": p["k"]}
    if strategy == "vote":
        return {**common, "min_votes": p["min_votes"],
                "ma_short": p["vote_ma_short"], "ma_long": p["vote_ma_long"],
                "macd_fast": p["macd_fast"], "macd_slow": p["macd_slow"],
                "macd_signal": p["macd_signal"],
                "donchian_entry": p["donchian_entry"], "donchian_exit": p["donchian_exit"]}
    raise ValueError(f"알 수 없는 전략: {strategy}")


def evaluate_strategy_windows(
    symbol: str,
    candles: list[dict[str, Any]],
    window_days: int = 252,
    step_days: int = 126,
    fee_bps: float = 5.0,
    slippage_bps: float = 5.0,
    strategies: dict[str, Callable[..., BacktestResult]] | None = None,
) -> dict[str, Any]:
    """실제 종목 데이터를 겹치는 롤링 구간(window_days)으로 잘라 여러 전략을 반복 실행하고,
    구간마다 얼마나 일관되게 통했는지 진단한다.

    단일 전체 기간 백테스트는 그 기간에 우연히 있었던 한 번의 상승장/하락장에 결과가
    좌우될 수 있다 — offline_evaluation.py 가 합성 데이터로 하던 "여러 국면에서 검증"을
    실제 종목의 과거 데이터에 대해서도 할 수 있게 일반화한 버전이다. 다만 이것도 결국
    같은 종목의 겹치는 과거 구간들이라 서로 독립적이지 않다는 한계는 있다.

    strategies: 기본값은 STRATEGY_RUNNERS 전체. 커스텀 러너 dict 를 넘겨도 됨.
    반환: {symbol, window_days, step_days, windows_used, results: {전략키: {...집계}}}
    """
    if window_days < 2:
        raise ValueError("window_days 는 2 이상이어야 해요.")
    if step_days < 1:
        raise ValueError("step_days 는 1 이상이어야 해요.")
    strategies = strategies or STRATEGY_RUNNERS

    bars = _dedupe_bars(candles)
    windows = _rolling_windows(bars, window_days, step_days)
    if not windows:
        raise ValueError(
            f"캔들이 부족해요 (window_days={window_days}개 필요, 중복 제거 후 {len(bars)}개)."
        )

    results: dict[str, Any] = {}
    for name, runner in strategies.items():
        agg = _window_aggregate(runner, symbol, windows, fee_bps=fee_bps, slippage_bps=slippage_bps)
        results[name] = agg if agg is not None else {
            "error": "모든 구간에서 캔들 부족으로 실행 불가", "skipped": len(windows),
        }

    return {
        "symbol": symbol,
        "window_days": window_days,
        "step_days": step_days,
        "windows_used": len(windows),
        "fee_bps": fee_bps,
        "slippage_bps": slippage_bps,
        "results": results,
    }


# ── 전략별 파라미터 최적화 + 신호 확인 (MA 전용 함수들의 일반화 버전) ──────────
#
# optimize_ma_crossover 류는 main.py CLI(backtest/optimize/validate 명령)가 그대로 쓰므로
# 건드리지 않고, 웹 콘솔이 "전략별 페이지"에서 6개 전략 전부에 파라미터 최적화·신호확인을
# 붙일 수 있도록 여기 아래에 일반화된 버전을 추가한다.

STRATEGY_PARAM_GRIDS: dict[str, dict[str, list[Any]]] = {
    "ma": {"short_window": [3, 5, 7, 9, 11, 13], "long_window": [15, 20, 25, 30, 40, 50, 60]},
    "ibs": {"buy_threshold": [0.1, 0.15, 0.2, 0.25, 0.3],
            "sell_threshold": [0.7, 0.75, 0.8, 0.85, 0.9]},
    "vbo": {"k": [0.3, 0.4, 0.5, 0.6, 0.7, 0.8]},
    "combo": {"rsi_buy": [5, 10, 15, 20], "rsi_sell": [60, 70, 75, 80]},
    "vote": {"min_votes": [1, 2, 3]},
}


def optimize_strategy(
    symbol: str,
    candles: list[dict[str, Any]],
    strategy: str,
    param_grid: dict[str, list[Any]] | None = None,
    metric: str = "total_return_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> list[dict[str, Any]]:
    """optimize_ma_crossover 의 일반화 버전 — ma 뿐 아니라 임의 전략의 파라미터를 격자탐색한다.

    param_grid: {파라미터명: [후보값...]}. 기본값은 STRATEGY_PARAM_GRIDS[strategy].
    portfolio 는 배분 비중이 스칼라 파라미터가 아니라 여기서 지원하지 않는다
    (optimize_portfolio_allocations 사용).

    반환: [{**파라미터, "result": BacktestResult}, ...] metric 기준 내림차순.

    ⚠️ 같은 데이터로 고른 최적값은 과최적화 위험이 있어요. optimize_strategy_robust 나
       다른 종목으로 반드시 교차 검증하세요.
    """
    if strategy == "portfolio":
        raise ValueError("portfolio 전략은 optimize_portfolio_allocations 를 쓰세요.")
    if strategy not in STRATEGY_RUNNERS:
        raise ValueError(f"알 수 없는 전략: {strategy} (사용 가능: {sorted(STRATEGY_RUNNERS)})")
    runner = STRATEGY_RUNNERS[strategy]
    grid = param_grid or STRATEGY_PARAM_GRIDS.get(strategy)
    if not grid:
        raise ValueError(f"'{strategy}' 전략은 탐색할 파라미터 격자가 정의돼 있지 않아요.")

    keys = list(grid.keys())
    results: list[dict[str, Any]] = []
    for combo in itertools.product(*grid.values()):
        params = dict(zip(keys, combo))
        try:
            r = runner(symbol, candles, fee_bps=fee_bps, slippage_bps=slippage_bps, **params)
        except ValueError:
            continue
        results.append({**params, "result": r})

    def sort_key(item: dict[str, Any]) -> float:
        value = getattr(item["result"], metric)
        return value if value is not None else float("-inf")

    results.sort(key=sort_key, reverse=True)
    return results


def optimize_strategy_robust(
    symbol: str,
    candles: list[dict[str, Any]],
    strategy: str,
    param_grid: dict[str, list[Any]] | None = None,
    window_days: int = 252,
    step_days: int = 126,
    metric: str = "win_rate_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> list[dict[str, Any]]:
    """optimize_ma_crossover_robust 의 일반화 버전. optimize_strategy 와 같은 격자를
    겹치는 롤링 구간(window_days)에서의 일관성(기본 metric=win_rate_pct)으로 순위 매긴다.
    """
    if strategy == "portfolio":
        raise ValueError("portfolio 전략은 optimize_portfolio_allocations_robust 를 쓰세요.")
    if strategy not in STRATEGY_RUNNERS:
        raise ValueError(f"알 수 없는 전략: {strategy} (사용 가능: {sorted(STRATEGY_RUNNERS)})")
    if window_days < 2:
        raise ValueError("window_days 는 2 이상이어야 해요.")
    if step_days < 1:
        raise ValueError("step_days 는 1 이상이어야 해요.")
    runner = STRATEGY_RUNNERS[strategy]
    grid = param_grid or STRATEGY_PARAM_GRIDS.get(strategy)
    if not grid:
        raise ValueError(f"'{strategy}' 전략은 탐색할 파라미터 격자가 정의돼 있지 않아요.")

    bars = _dedupe_bars(candles)
    windows = _rolling_windows(bars, window_days, step_days)
    if not windows:
        raise ValueError(
            f"캔들이 부족해요 (window_days={window_days}개 필요, 중복 제거 후 {len(bars)}개)."
        )

    keys = list(grid.keys())
    ranked: list[dict[str, Any]] = []
    for combo in itertools.product(*grid.values()):
        params = dict(zip(keys, combo))
        agg = _window_aggregate(
            runner, symbol, windows, fee_bps=fee_bps, slippage_bps=slippage_bps, **params,
        )
        if agg is not None:
            ranked.append({**params, **agg})

    ranked.sort(key=lambda item: (item[metric], item["mean_return_pct"]), reverse=True)
    return ranked


def walk_forward_validate_strategy(
    symbol: str,
    candles: list[dict[str, Any]],
    strategy: str,
    param_grid: dict[str, list[Any]] | None = None,
    train_ratio: float = 0.7,
    metric: str = "total_return_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """walk_forward_validate 의 일반화 버전. 학습 구간에서 optimize_strategy 로 고른
    파라미터를 처음 보는 검증 구간에 그대로 적용해 재검증한다.

    반환: {"params", "train_result", "test_result"}. test_result 는 검증 구간 캔들 부족 시 None.
    """
    if strategy == "portfolio":
        raise ValueError("portfolio 전략은 walk_forward_validate_portfolio 를 쓰세요.")
    train_candles, test_candles = split_train_test(candles, train_ratio)
    ranked = optimize_strategy(
        symbol, train_candles, strategy, param_grid=param_grid, metric=metric,
        fee_bps=fee_bps, slippage_bps=slippage_bps,
    )
    if not ranked:
        raise ValueError("학습 구간에서 유효한 파라미터 조합을 찾지 못했어요.")
    best = ranked[0]
    params = {k: v for k, v in best.items() if k != "result"}
    runner = STRATEGY_RUNNERS[strategy]
    try:
        test_result = runner(symbol, test_candles, fee_bps=fee_bps, slippage_bps=slippage_bps, **params)
    except ValueError:
        test_result = None

    return {"params": params, "train_result": best["result"], "test_result": test_result}


def optimize_portfolio_allocations(
    symbol: str,
    candles: list[dict[str, Any]],
    combo_weights: list[float] | None = None,
    metric: str = "total_return_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> list[dict[str, Any]]:
    """포트폴리오는 스칼라 파라미터가 아니라 배분 비중이 탐색 대상이라 optimize_strategy 로
    다룰 수 없어 따로 만들었다. combo 비중을 훑고 vote 비중 = 1 - combo 비중으로 짝짓는다
    (run_portfolio 기본 구성과 동일하게 combo/vote 2종 배분만 다룸).

    반환: [{"combo_weight", "vote_weight", "result": BacktestResult}, ...] metric 기준 내림차순.
    """
    combo_weights = combo_weights or [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]
    results: list[dict[str, Any]] = []
    for w in combo_weights:
        allocations = {"combo": round(w, 4), "vote": round(1 - w, 4)}
        try:
            r = run_portfolio(symbol, candles, allocations=allocations,
                               fee_bps=fee_bps, slippage_bps=slippage_bps)
        except ValueError:
            continue
        results.append({"combo_weight": allocations["combo"], "vote_weight": allocations["vote"],
                         "result": r})

    def sort_key(item: dict[str, Any]) -> float:
        value = getattr(item["result"], metric)
        return value if value is not None else float("-inf")

    results.sort(key=sort_key, reverse=True)
    return results


def optimize_portfolio_allocations_robust(
    symbol: str,
    candles: list[dict[str, Any]],
    combo_weights: list[float] | None = None,
    window_days: int = 252,
    step_days: int = 126,
    metric: str = "win_rate_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> list[dict[str, Any]]:
    """optimize_portfolio_allocations 와 같은 배분 격자를 겹치는 롤링 구간 일관성으로 순위 매긴다."""
    if window_days < 2:
        raise ValueError("window_days 는 2 이상이어야 해요.")
    if step_days < 1:
        raise ValueError("step_days 는 1 이상이어야 해요.")
    combo_weights = combo_weights or [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]

    bars = _dedupe_bars(candles)
    windows = _rolling_windows(bars, window_days, step_days)
    if not windows:
        raise ValueError(
            f"캔들이 부족해요 (window_days={window_days}개 필요, 중복 제거 후 {len(bars)}개)."
        )

    ranked: list[dict[str, Any]] = []
    for w in combo_weights:
        allocations = {"combo": round(w, 4), "vote": round(1 - w, 4)}
        agg = _window_aggregate(
            run_portfolio, symbol, windows, allocations=allocations,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        if agg is not None:
            ranked.append({"combo_weight": allocations["combo"], "vote_weight": allocations["vote"],
                            **agg})

    ranked.sort(key=lambda item: (item[metric], item["mean_return_pct"]), reverse=True)
    return ranked


def walk_forward_validate_portfolio(
    symbol: str,
    candles: list[dict[str, Any]],
    combo_weights: list[float] | None = None,
    train_ratio: float = 0.7,
    metric: str = "total_return_pct",
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """walk_forward_validate_strategy 의 portfolio 전용 버전."""
    train_candles, test_candles = split_train_test(candles, train_ratio)
    ranked = optimize_portfolio_allocations(
        symbol, train_candles, combo_weights=combo_weights, metric=metric,
        fee_bps=fee_bps, slippage_bps=slippage_bps,
    )
    if not ranked:
        raise ValueError("학습 구간에서 유효한 배분 조합을 찾지 못했어요.")
    best = ranked[0]
    allocations = {"combo": best["combo_weight"], "vote": best["vote_weight"]}
    try:
        test_result = run_portfolio(symbol, test_candles, allocations=allocations,
                                     fee_bps=fee_bps, slippage_bps=slippage_bps)
    except ValueError:
        test_result = None

    return {
        "params": {"combo_weight": best["combo_weight"], "vote_weight": best["vote_weight"]},
        "train_result": best["result"], "test_result": test_result,
    }


def latest_signal_for(
    strategy: str,
    candles: list[dict[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    """latest_signal() 의 일반화 버전 — 6개 전략 모두의 "지금 시점" 신호를 계산한다.

    포지션 보유 여부는 모르는 채로 호출되므로, "지금 신규 진입 조건을 만족하는지"와
    "보유 중이라면 청산 조건을 만족하는지"를 함께 판단해 action 하나로 합친다
    (둘 다 아니면 HOLD). 실제 매매 여부는 사람이 최종 확인해야 한다 — 조회 전용.

    strategy 별 kwargs 는 각 run_* 함수와 같은 파라미터명을 쓴다(예: ibs 는 buy_threshold /
    sell_threshold). 반환: {"action": "BUY"|"SELL"|"HOLD"|"MIXED", "detail": str,
    "indicators": {...}, "note": str(선택, 캐릭터 한계 설명)}
    """
    if strategy == "ma":
        short_window = kwargs.get("short_window", 5)
        long_window = kwargs.get("long_window", 20)
        guard_losses = kwargs.get("guard_max_consecutive_losses")
        guard_dd = kwargs.get("guard_max_drawdown_pct")
        action = latest_signal(candles, short_window, long_window,
                                guard_max_consecutive_losses=guard_losses,
                                guard_max_drawdown_pct=guard_dd)
        closes, _times = _ordered_closes_times(candles)
        short_val = sma(closes, short_window)[-1]
        long_val = sma(closes, long_window)[-1]
        detail = (
            f"MA{short_window}={short_val:.2f}, MA{long_window}={long_val:.2f}"
            if short_val is not None and long_val is not None else "데이터 부족"
        )
        # latest_signal() 이 순수 크로스 신호(BUY)를 가드 때문에 HOLD 로 강제한 경우에만
        # 안내 문구를 붙인다 — 크로스 자체가 없어 원래 HOLD 인 경우와 구분하기 위해서.
        if action == "HOLD" and _ma_raw_action(closes, short_window, long_window) == "BUY":
            detail = (
                "⚠️ 거래정지 가드 발동 중(최근 연속손절 또는 낙폭 초과) — 신규 진입 보류. "
                + detail
            )
        return {"action": action, "detail": detail,
                "indicators": {"short_ma": short_val, "long_ma": long_val}}

    if strategy == "ibs":
        buy_threshold = kwargs.get("buy_threshold", 0.2)
        sell_threshold = kwargs.get("sell_threshold", 0.8)
        bars = _dedupe_bars(candles)
        if not bars:
            raise ValueError("캔들이 최소 1개 필요해요.")
        ibs = ibs_value(bars[-1])
        if ibs is None:
            return {"action": "HOLD", "detail": "고가==저가라 IBS 계산 불가", "indicators": {"ibs": None}}
        if ibs < buy_threshold:
            action = "BUY"
        elif ibs > sell_threshold:
            action = "SELL"
        else:
            action = "HOLD"
        return {"action": action,
                "detail": f"IBS={ibs:.3f} (매수<{buy_threshold}, 매도>{sell_threshold})",
                "indicators": {"ibs": ibs}}

    if strategy == "vbo":
        k = kwargs.get("k", 0.5)
        bars = _dedupe_bars(candles)
        if len(bars) < 2:
            raise ValueError(f"캔들이 최소 2개 필요해요 (현재 {len(bars)}개).")
        today, prev = bars[-1], bars[-2]
        open_i, high_i = float(today["openPrice"]), float(today["highPrice"])
        target = open_i + k * (float(prev["highPrice"]) - float(prev["lowPrice"]))
        action = "BUY" if target > 0 and high_i >= target else "HOLD"
        return {"action": action,
                "detail": f"오늘 목표가={target:.2f} (오늘 고가 {high_i:.2f})",
                "indicators": {"target": target, "high": high_i},
                "note": "당일 이미 지난 봉 기준 판정이에요 — 내일 목표가는 내일 시가가 나와야 계산돼요."}

    if strategy == "combo":
        ma_filter = kwargs.get("ma_filter", 200)
        rsi_period = kwargs.get("rsi_period", 2)
        rsi_buy = kwargs.get("rsi_buy", 10.0)
        rsi_sell = kwargs.get("rsi_sell", 70.0)
        ibs_buy = kwargs.get("ibs_buy", 0.2)
        _require_candles(candles, ma_filter)
        bars = _dedupe_bars(candles)
        closes = [float(b["closePrice"]) for b in bars]
        trend = sma(closes, ma_filter)[-1]
        r = rsi(closes, rsi_period)[-1]
        ibs = ibs_value(bars[-1])
        price = closes[-1]
        if trend is None or r is None or ibs is None:
            return {"action": "HOLD", "detail": "데이터 부족", "indicators": {}}
        if price > trend and r < rsi_buy and ibs < ibs_buy:
            action = "BUY"
        elif r > rsi_sell:
            action = "SELL"
        else:
            action = "HOLD"
        return {"action": action,
                "detail": (f"종가={price:.2f}, SMA{ma_filter}={trend:.2f}, "
                           f"RSI{rsi_period}={r:.1f}, IBS={ibs:.3f}"),
                "indicators": {"price": price, "trend_ma": trend, "rsi": r, "ibs": ibs},
                "note": "보유 중 최대 보유일/손절 청산은 반영 안 돼요 — 포지션을 직접 추적해야 정확해요."}

    if strategy == "vote":
        min_votes = kwargs.get("min_votes", 2)
        ma_short = kwargs.get("ma_short", 5)
        ma_long = kwargs.get("ma_long", 20)
        macd_fast = kwargs.get("macd_fast", 12)
        macd_slow = kwargs.get("macd_slow", 26)
        macd_signal = kwargs.get("macd_signal", 9)
        donchian_entry = kwargs.get("donchian_entry", 20)
        donchian_exit = kwargs.get("donchian_exit", 10)
        required = max(ma_long, macd_slow + macd_signal, donchian_entry) + 5
        bars = _dedupe_bars(candles)
        if len(bars) < required:
            raise ValueError(f"캔들이 최소 {required}개 필요해요 (중복 제거 후 {len(bars)}개).")
        closes = [float(b["closePrice"]) for b in bars]
        short_ma, long_ma = sma(closes, ma_short), sma(closes, ma_long)
        macd_line, signal_line, _hist = macd(closes, macd_fast, macd_slow, macd_signal)
        entry_upper, _ = donchian(bars, donchian_entry)
        _, exit_lower = donchian(bars, donchian_exit)

        # 돈치안 상태는 이벤트가 아니라 누적 상태라 처음부터 다시 훑어야 마지막 값이 맞다
        # (run_voting_ensemble 의 donchian_state 추적과 동일한 로직).
        donchian_state = 0
        for i in range(len(closes)):
            up, lo = entry_upper[i], exit_lower[i]
            if up is not None and closes[i] > up:
                donchian_state = 1
            elif lo is not None and closes[i] < lo:
                donchian_state = -1

        i = len(closes) - 1

        def _vote(fast_val: float | None, slow_val: float | None) -> int:
            if fast_val is None or slow_val is None:
                return 0
            if fast_val > slow_val:
                return 1
            if fast_val < slow_val:
                return -1
            return 0

        ma_vote = _vote(short_ma[i], long_ma[i])
        macd_vote = _vote(macd_line[i], signal_line[i])
        donchian_vote = donchian_state if (entry_upper[i] is not None or exit_lower[i] is not None) else 0
        bull = sum(1 for v in (ma_vote, macd_vote, donchian_vote) if v == 1)
        bear = sum(1 for v in (ma_vote, macd_vote, donchian_vote) if v == -1)
        action = "BUY" if bull >= min_votes else "SELL" if bear >= min_votes else "HOLD"
        return {"action": action,
                "detail": (f"강세표 {bull}/{min_votes}, 약세표 {bear}/{min_votes} "
                           f"(MA={ma_vote:+d}, MACD={macd_vote:+d}, 돈치안={donchian_vote:+d})"),
                "indicators": {"ma_vote": ma_vote, "macd_vote": macd_vote, "donchian_vote": donchian_vote}}

    if strategy == "portfolio":
        allocations = kwargs.get("allocations") or {"combo": 0.5, "vote": 0.5}
        sub = {key: latest_signal_for(key, candles) for key in allocations}
        detail = ", ".join(f"{STRATEGY_LABELS.get(k, k)}={v['action']}" for k, v in sub.items())
        return {"action": "MIXED", "detail": detail, "indicators": sub,
                "note": "포트폴리오는 배분된 전략마다 신호가 달라 단일 BUY/SELL로 합치지 않아요."}

    raise ValueError(f"알 수 없는 전략: {strategy}")


# ── CLI(main.py) 전용 직렬화 헬퍼 ────────────────────────────────────────
#
# webapp/backend/app.py 에는 equity_curve 등 웹 화면 전용 필드까지 담는
# serialize_result/serialize_trade 가 이미 있다. CLI(--json/--csv)는 그보다 가벼운
# dict 만 있으면 되고, 두 쪽의 요구사항이 달라(웹은 벤치마크 라벨까지 다루는 반면 CLI는
# STRATEGY_RUNNERS 범위만 다룸) 굳이 합치지 않고 여기 별도 헬퍼로 둔다.

def trade_to_dict(t: Trade) -> dict[str, Any]:
    """Trade 를 JSON 직렬화 가능한 dict 로 변환 (CLI --json/--csv 출력용)."""
    return {"entry_time": t.entry_time, "entry_price": t.entry_price,
            "exit_time": t.exit_time, "exit_price": t.exit_price,
            "exit_reason": t.exit_reason, "return_pct": t.return_pct}


def result_to_dict(r: BacktestResult) -> dict[str, Any]:
    """BacktestResult 를 JSON 직렬화 가능한 dict 로 변환 (CLI --json 출력용)."""
    return {
        "symbol": r.symbol, "strategy": r.strategy,
        "strategy_label": STRATEGY_LABELS.get(r.strategy, r.strategy),
        "short_window": r.short_window, "long_window": r.long_window,
        "trades": [trade_to_dict(t) for t in r.trades],
        "correlations": r.correlations,
        "metrics": {
            "total_return_pct": r.total_return_pct, "cagr_pct": r.cagr_pct,
            "max_drawdown_pct": r.max_drawdown_pct, "sharpe_ratio": r.sharpe_ratio,
            "win_rate_pct": r.win_rate_pct, "profit_factor": r.profit_factor,
            "avg_win_pct": r.avg_win_pct, "avg_loss_pct": r.avg_loss_pct,
            "trade_count": len(r.closed_trades),
            "open_trade_count": len(r.trades) - len(r.closed_trades),
        },
    }
