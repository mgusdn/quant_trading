"""오프라인 mock 테스트: 실제 API 없이 인증·재시도·파싱 로직 검증."""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import io
import json
import math
import os
import random
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from toss import TossClient, market, account, backtest, cache, order, picks, summaries, tradingdays
from toss.client import LIVE_TRADING_CONFIRMATION, LIVE_TRADING_ENV, TossApiError
from toss.config import Credentials
from toss.ws import TossStream
from offline_evaluation import build_cases, evaluate
from main import (
    cmd_backtest, cmd_cancel, cmd_compare, cmd_fetch, cmd_optimize, cmd_picks,
    cmd_picks_strategy, cmd_signal, cmd_stresstest, cmd_trade, cmd_validate,
)


class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}
        self.content = json.dumps(self._body).encode()
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


def make_client():
    return TossClient(creds=Credentials("id", "secret", "12345"))


def test_token_and_prices():
    c = make_client()
    calls = []

    def fake_request(method, url, **kw):
        calls.append((method, url))
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok123", "expires_in": 3600})
        assert kw["headers"]["Authorization"] == "Bearer tok123"
        return FakeResp(200, {"result": [
            {"symbol": "005930", "lastPrice": 79000, "currency": "KRW",
             "timestamp": "2026-08-21T10:00:00+09:00"}]})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        rows = market.get_prices(c, ["005930"])
    assert rows[0]["lastPrice"] == 79000
    # 토큰 캐시 확인: 두 번째 호출은 토큰 재발급 없이
    with mock.patch.object(c.session, "request", side_effect=fake_request):
        market.get_prices(c, ["005930"])
    token_calls = [u for _, u in calls if u.endswith("/oauth2/token")]
    assert len(token_calls) == 1, "토큰이 캐시되지 않았어요"
    print("✅ 토큰 발급/캐시 + 현재가 파싱 OK")


def test_429_retry_and_candles():
    c = make_client()
    state = {"n": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        state["n"] += 1
        if state["n"] == 1:
            return FakeResp(429, {"error": "rate"}, {"Retry-After": "0"})
        return FakeResp(200, {"result": [{
            "candles": [{"timestamp": "2026-08-21", "openPrice": 1, "highPrice": 2,
                         "lowPrice": 0.5, "closePrice": 1.5, "volume": 100,
                         "currency": "KRW"}],
            "nextBefore": None}]})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        page = market.get_candles(c, "005930", "1d", 10)
    assert page["candles"][0]["closePrice"] == 1.5
    assert state["n"] == 2, "429 후 재시도가 일어나지 않았어요"
    print("✅ 429 Retry-After 재시도 + 캔들 파싱 OK")


def test_401_reauth():
    c = make_client()
    state = {"tokens": 0, "api": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            state["tokens"] += 1
            return FakeResp(200, {"access_token": f"tok{state['tokens']}",
                                  "expires_in": 3600})
        state["api"] += 1
        if state["api"] == 1:
            return FakeResp(401, {"error": "expired"})
        assert kw["headers"]["Authorization"] == "Bearer tok2"
        return FakeResp(200, {"result": []})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        market.get_prices(c, ["AAPL"])
    assert state["tokens"] == 2, "401 후 토큰 재발급이 일어나지 않았어요"
    print("✅ 401 → 토큰 재발급 → 재시도 OK")


def test_accounts_and_holdings():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/accounts"):
            assert "X-Tossinvest-Account" not in kw["headers"], \
                "accounts 조회에는 계좌 헤더가 필요 없어요"
            return FakeResp(200, {"result": [
                {"accountNo": "111-222", "accountSeq": 12345, "accountType": "BROKERAGE"}]})
        if url.endswith("/api/v1/holdings"):
            assert kw["headers"].get("X-Tossinvest-Account") == "12345"
            return FakeResp(200, {"result": {
                "marketValue": {"amount": 1000000},
                "profitLoss": {"amount": 50000, "rate": 0.05},
                "items": [{"symbol": "005930", "name": "삼성전자", "quantity": 10,
                           "lastPrice": 79000, "averagePurchasePrice": 75000,
                           "profitLoss": {"rate": 0.0533}}]}})
        raise AssertionError(f"예상치 못한 URL: {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        accts = account.get_accounts(c)
        assert accts[0]["accountSeq"] == 12345
        c.creds = Credentials("id", "secret", "12345")  # accounts 조회로 얻은 값 설정
        ov = account.get_holdings(c)
    assert ov["items"][0]["symbol"] == "005930"
    print("✅ 계좌 목록(헤더 없음) + 보유종목(헤더 있음) 조회 OK")


def test_sma():
    assert backtest.sma([1, 2, 3, 4, 5], 3) == [None, None, 2.0, 3.0, 4.0]
    print("✅ SMA 계산 OK")


def test_ma_crossover_round_trip():
    # 평평한 구간(MA 동일) → 상승(골든크로스 매수) → 하락(데드크로스 매도)
    # 선형 상승/하락만 이어붙이면 두 이평선이 처음부터 벌어진 채 시작해 교차가
    # 감지되지 않으므로, 교차가 실제로 "발생"하도록 평평한 구간을 앞에 둔다.
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)

    assert len(result.equity_curve) == len(candles) - 1
    assert len(result.closed_trades) >= 1, "상승 후 하락 구간에서 최소 1거래는 체결돼야 해요"
    # 상승장 매수 → 고점 부근 매도이므로 첫 거래는 이익이어야 함
    first = result.closed_trades[0]
    assert first.return_pct > 0, f"첫 거래가 손실이에요: {first.return_pct}"
    assert result.max_drawdown_pct >= 0
    print(f"✅ MA 크로스 백테스트 OK (수익률 {result.total_return_pct:+.2f}%, "
          f"거래 {len(result.closed_trades)}회, MDD {result.max_drawdown_pct:.2f}%)")


def _trend_candles():
    flat = [100] * 10
    up = [100 + i for i in range(1, 31)]
    down = [130 - i for i in range(1, 31)]
    closes = flat + up + down
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p}
        for i, p in enumerate(closes)
    ]


def test_ma_crossover_fees_and_slippage_reduce_return():
    candles = _trend_candles()
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    costly = backtest.run_ma_crossover(
        "TEST", candles, short_window=3, long_window=6,
        fee_bps=20, slippage_bps=10,
    )
    assert costly.total_return_pct < plain.total_return_pct, \
        "수수료/슬리피지가 있으면 수익률이 더 낮아야 해요"
    assert len(costly.closed_trades) == len(plain.closed_trades), \
        "비용 반영이 거래 시점 자체를 바꾸면 안 돼요 (같은 크로스 시점이어야 함)"
    print(f"✅ 수수료/슬리피지 반영 시 수익률 하락 확인 "
          f"(무비용 {plain.total_return_pct:+.2f}% vs 유비용 {costly.total_return_pct:+.2f}%)")


def test_ma_crossover_position_pct_partial_invest():
    candles = _trend_candles()
    full = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                      position_pct=1.0)
    half = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                      position_pct=0.5)
    assert half.total_return_pct < full.total_return_pct, \
        "절반만 투입하면 상승장에서 전액매수보다 수익률이 낮아야 해요"
    assert half.total_return_pct > 0
    print(f"✅ position_pct 분할매수 반영 OK (전액 {full.total_return_pct:+.2f}% "
          f"vs 50% {half.total_return_pct:+.2f}%)")

    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=0)
        raise AssertionError("position_pct=0 은 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=1.5)
        raise AssertionError("position_pct>1 은 에러여야 해요")
    except ValueError:
        pass


def test_ma_crossover_metrics():
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    assert result.profit_factor is None or result.profit_factor > 0
    assert result.avg_win_pct is not None and result.avg_win_pct > 0
    assert result.cagr_pct is not None
    assert result.sharpe_ratio is not None
    print(f"✅ 확장 지표 계산 OK (CAGR {result.cagr_pct:+.2f}%, "
          f"Sharpe {result.sharpe_ratio:.2f}, PF {result.profit_factor})")


def _crash_candles():
    """골든크로스 이후 하루 만에 급락(-3% 손절선을 즉시 뚫음)하는 캔들.

    급락 폭이 워낙 커서 데드크로스(이평선 역전)도 결국 같은 날 발생하므로,
    "손절 없이도 같은 날/같은 가격에 청산되지만 사유가 다르게 기록돼야 한다"를 검증한다.
    이평선(느림)보다 원시 종가 기준 손절(빠름)이 우선 적용되는지 확인하는 게 핵심.
    """
    flat = [100] * 10
    up = [100 + i for i in range(1, 11)]   # 101..110, 완만한 상승 (골든크로스 유발)
    crash = [90] * 11                       # 하루 만에 -3%선(≈97.97) 아래로 급락 후 유지
    closes = flat + up + crash
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p}
        for i, p in enumerate(closes)
    ]


def test_ma_crossover_stop_loss_labels_exit_reason():
    candles = _crash_candles()
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    protected = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                           stop_loss_pct=3)
    assert protected.closed_trades, "손절 버전에도 최소 1거래는 체결돼야 해요"
    first = protected.closed_trades[0]
    assert first.exit_reason == "stop_loss", f"손절로 청산돼야 하는데 {first.exit_reason}"
    assert plain.closed_trades[0].exit_reason == "cross", \
        "손절 미사용 시엔 같은 청산이 데드크로스로 기록돼야 해요"
    assert protected.total_return_pct >= plain.total_return_pct, \
        "손절이 있으면 급락 구간에서 손실이 더 크지 않아야 해요"
    print(f"✅ stop_loss_pct 손절 우선 트리거/사유 기록 OK (무손절 {plain.total_return_pct:+.2f}% "
          f"vs 손절 {protected.total_return_pct:+.2f}%)")


def test_ma_crossover_take_profit_locks_in_gains():
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                        take_profit_pct=3)
    first = result.closed_trades[0]
    assert first.exit_reason == "take_profit", f"익절로 청산돼야 하는데 {first.exit_reason}"
    # 종가가 하루 단위(정수)로만 움직이는 합성 데이터라 3% 목표를 살짝 넘겨 체결될 수 있음
    assert 0 < first.return_pct <= 5, f"익절 목표(3%) 근처에서 청산돼야 하는데 {first.return_pct}"
    print(f"✅ take_profit_pct 익절 트리거 OK (첫 거래 {first.return_pct:+.2f}%, "
          f"사유={first.exit_reason})")

    try:
        backtest.run_ma_crossover("TEST", candles, stop_loss_pct=0)
        raise AssertionError("stop_loss_pct=0 은 에러여야 해요")
    except ValueError:
        pass


def test_buy_and_hold_benchmark():
    candles = _trend_candles()
    bench = backtest.run_buy_and_hold("TEST", candles)
    assert len(bench.closed_trades) == 1
    assert bench.closed_trades[0].exit_reason == "end_of_data"
    # 첫 종가(100) 대비 마지막 종가(100) 라운드트립이라 대략 본전 근처여야 함
    assert -1 < bench.total_return_pct < 1
    print(f"✅ 바이앤홀드 벤치마크 OK (수익률 {bench.total_return_pct:+.2f}%)")


def test_buy_and_hold_charges_round_trip_costs():
    candles = [_mk_bar(i, 100, 100, 100, 100) for i in range(5)]
    result = backtest.run_buy_and_hold(
        "TEST", candles, fee_bps=5, slippage_bps=5,
    )
    cost_rate = 10 / 10_000
    expected = (1 - cost_rate) / (1 + cost_rate)
    assert abs(result.final_equity - expected) < 1e-12, \
        "바이앤홀드는 마지막 매도 비용까지 최종 자산에 반영해야 해요"
    print("✅ 바이앤홀드 왕복 수수료/슬리피지 최종 자산 반영 OK")


def test_signal_exit_updates_same_bar_equity():
    closes = [10, 10, 10, 11, 12, 11, 9, 8]
    candles = [_mk_bar(i, p, p, p, p) for i, p in enumerate(closes)]
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
        fee_bps=5, slippage_bps=5,
    )
    trade = result.closed_trades[-1]
    assert trade.exit_time == candles[-1]["timestamp"]
    expected = (1 / trade.entry_price) * trade.exit_price
    assert abs(result.final_equity - expected) < 1e-12, \
        "실행 봉의 청산 비용이 같은 봉의 최종 자산에 반영돼야 해요"
    print("✅ 신호 다음 실행 봉 비용 최종 자산 반영 OK")


def test_ma_signals_execute_at_next_open():
    closes = [10, 10, 10, 11, 12, 11, 9, 8]
    opens = [10, 10, 10, 11, 20, 11, 9, 7]
    candles = [
        _mk_bar(i, o, max(o, c), min(o, c), c)
        for i, (o, c) in enumerate(zip(opens, closes))
    ]
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
    )
    trade = result.closed_trades[-1]
    assert trade.entry_time == candles[4]["timestamp"]
    assert trade.entry_price == 20, \
        "종가로 확인된 골든크로스는 다음 봉 시가에 체결돼야 해요"
    assert trade.exit_time == candles[7]["timestamp"]
    assert trade.exit_price == 7, \
        "종가로 확인된 데드크로스는 다음 봉 시가에 체결돼야 해요"
    print("✅ MA 종가 신호 다음 봉 시가 체결 OK")


def test_optimize_ma_crossover():
    candles = _trend_candles()
    ranked = backtest.optimize_ma_crossover(
        "TEST", candles, short_windows=[3, 4], long_windows=[6, 8],
    )
    assert len(ranked) > 0
    # 내림차순 정렬 확인
    returns = [r.total_return_pct for _, _, r in ranked]
    assert returns == sorted(returns, reverse=True)
    best_s, best_l, best_r = ranked[0]
    assert best_s < best_l
    print(f"✅ 파라미터 그리드서치 OK (최고 조합 MA({best_s},{best_l}) "
          f"{best_r.total_return_pct:+.2f}%)")


def test_ma_crossover_dedupes_duplicate_timestamps():
    # market.get_all_candles 의 페이지네이션 경계에서 같은 캔들이 중복 수집될 수 있음
    candles = _trend_candles()
    duplicated = candles + [candles[20], candles[21], candles[20]]  # 임의로 중복 삽입
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    with_dupes = backtest.run_ma_crossover("TEST", duplicated, short_window=3, long_window=6)
    assert with_dupes.total_return_pct == plain.total_return_pct, \
        "중복 캔들이 있어도 결과가 같아야 해요 (내부적으로 timestamp 기준 중복 제거)"
    assert len(with_dupes.equity_curve) == len(plain.equity_curve)
    print("✅ 중복 timestamp 캔들 자동 제거 OK")


def test_split_train_test():
    candles = _trend_candles()
    train, test = backtest.split_train_test(candles, train_ratio=0.7)
    assert len(train) + len(test) == len(candles)
    assert len(train) == int(len(candles) * 0.7)
    assert train[-1]["timestamp"] < test[0]["timestamp"], "학습 구간이 검증 구간보다 앞서야 해요"
    try:
        backtest.split_train_test(candles, train_ratio=1.0)
        raise AssertionError("train_ratio=1.0 은 에러여야 해요")
    except ValueError:
        pass
    print("✅ train/test 시간순 분할 OK")


def test_split_train_test_dedupes_boundary():
    candles = [
        {"timestamp": ts, "closePrice": float(i + 1)}
        for i, ts in enumerate(("1", "2", "3", "3", "4", "5"))
    ]
    train, test = backtest.split_train_test(candles, 0.5)
    train_times = {c["timestamp"] for c in train}
    test_times = {c["timestamp"] for c in test}
    assert train_times.isdisjoint(test_times), \
        "동일 timestamp가 학습/검증 양쪽에 들어가면 데이터 누수예요"
    assert len(train) + len(test) == 5
    print("✅ train/test 경계 중복 timestamp 제거 OK")


def test_walk_forward_validate():
    candles = _trend_candles()
    out = backtest.walk_forward_validate(
        "TEST", candles, train_ratio=0.5,
        short_windows=[3, 4], long_windows=[6, 8],
    )
    assert out["train_result"] is not None
    assert set(out) == {"short_window", "long_window", "train_result", "test_result"}
    print(f"✅ walk-forward 검증 OK (선택된 MA({out['short_window']},{out['long_window']}), "
          f"학습 {out['train_result'].total_return_pct:+.2f}%, "
          f"검증 {out['test_result'].total_return_pct if out['test_result'] else 'N/A'})")


def _mk_bar(i: int, o: float, h: float, l: float, c: float) -> dict:
    start = date(2026, 1, 1)
    return {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
            "openPrice": o, "highPrice": h, "lowPrice": l, "closePrice": c}


def test_rsi():
    # 순수 상승 구간 → RSI 는 100 에 수렴
    up = [100 + i for i in range(30)]
    r = backtest.rsi(up, 14)
    assert r[13] is None and r[14] is not None
    assert r[-1] == 100.0
    # 순수 하락 구간 → RSI 는 0 에 수렴
    down = [130 - i for i in range(30)]
    r2 = backtest.rsi(down, 14)
    assert r2[-1] == 0.0
    print("✅ RSI(Wilder) 계산 OK")


def test_ibs_value():
    assert backtest.ibs_value({"highPrice": 110, "lowPrice": 100, "closePrice": 110}) == 1.0
    assert backtest.ibs_value({"highPrice": 110, "lowPrice": 100, "closePrice": 100}) == 0.0
    assert backtest.ibs_value({"highPrice": 100, "lowPrice": 100, "closePrice": 100}) is None
    print("✅ IBS(Internal Bar Strength) 계산 OK")


def test_run_ibs_mean_reversion():
    bars = [
        _mk_bar(0, 100, 102, 98, 100),
        _mk_bar(1, 100, 102, 95, 96),    # IBS=(96-95)/(102-95)≈0.14 < 0.2 → 매수
        _mk_bar(2, 96, 110, 95, 109),    # IBS=(109-95)/(110-95)≈0.93 > 0.8 → 매도
        _mk_bar(3, 109, 111, 107, 108),
    ]
    r = backtest.run_ibs("TEST", bars, buy_threshold=0.2, sell_threshold=0.8)
    assert len(r.closed_trades) == 1
    t = r.closed_trades[0]
    assert t.entry_price == 96.0 and t.exit_price == 109.0
    assert t.entry_time == bars[2]["timestamp"]
    assert t.exit_time == bars[3]["timestamp"]
    assert t.exit_reason == "signal"
    assert r.strategy == "ibs"
    print(f"✅ run_ibs 평균회귀 매매 OK (수익률 {r.total_return_pct:+.2f}%)")


def test_run_volatility_breakout_no_lookahead():
    bars = [
        _mk_bar(0, 100, 105, 98, 102),    # 레인지 7
        _mk_bar(1, 103, 112, 102, 110),   # 목표가=103+0.5*7=106.5, 고가 112 ≥ 목표가 → 진입
        _mk_bar(2, 111, 113, 109, 112),   # 전날 진입분 → 오늘 시가(111)에 청산
    ]
    r = backtest.run_volatility_breakout("TEST", bars, k=0.5)
    assert len(r.closed_trades) == 1
    t = r.closed_trades[0]
    assert t.entry_price == 106.5, f"목표가(전일 레인지 기준)에 진입해야 하는데 {t.entry_price}"
    assert t.exit_price == 111.0, f"익일 시가에 청산해야 하는데 {t.exit_price}"
    assert t.exit_reason == "next_open"
    assert r.strategy == "vbo"

    # 당일 레인지가 아무리 커도(=미래참조라면 뚫렸을 상황) 첫날은 목표가 계산에 쓰이지 않아야 함
    bars_huge_day0_range = [
        _mk_bar(0, 100, 500, 1, 102),     # 당일 레인지가 극단적으로 커도
        _mk_bar(1, 103, 106, 102, 104),   # 전일(=day0) 레인지 기준 목표가가 매우 높아 진입 안 돼야
        _mk_bar(2, 104, 106, 103, 105),
    ]
    r2 = backtest.run_volatility_breakout("TEST", bars_huge_day0_range, k=0.5)
    assert len(r2.closed_trades) == 0, "전일 레인지가 크면 목표가도 높아져 진입하지 않아야 해요"
    print("✅ run_volatility_breakout 진입가/청산 시점 + 목표가가 '전일' 레인지 기준인지 확인 OK")

    try:
        backtest.run_volatility_breakout("TEST", bars, k=0)
        raise AssertionError("k=0 은 에러여야 해요")
    except ValueError:
        pass


def test_run_trend_meanrev_combo():
    bars = []
    price = 100.0
    for i in range(20):
        price += 0.8
        bars.append(_mk_bar(i, price - 0.3, price + 0.5, price - 0.5, price))
    price -= 1.2
    bars.append(_mk_bar(20, price + 1.2, price + 1.3, price - 0.1, price))  # 눌림목 시작
    price -= 0.8
    bars.append(_mk_bar(21, price + 0.8, price + 0.9, price - 0.05, price))  # RSI(2)/IBS 과매도
    for i in range(22, 32):
        price += 1.0
        bars.append(_mk_bar(i, price - 0.2, price + 0.3, price - 1.1, price))  # 반등 → RSI 과매수

    r = backtest.run_trend_meanrev_combo(
        "TEST", bars, ma_filter=10, rsi_period=2, rsi_buy=25, rsi_sell=70,
        ibs_buy=0.3, max_hold_days=5, stop_loss_pct=-10,
    )
    assert len(r.closed_trades) >= 1, "추세 안의 눌림목에서 최소 1거래는 체결돼야 해요"
    first = r.closed_trades[0]
    assert first.entry_time == "2026-01-22T00:00:00+09:00"
    assert first.exit_reason == "signal"
    assert r.strategy == "combo"

    try:
        backtest.run_trend_meanrev_combo("TEST", bars, stop_loss_pct=1)
        raise AssertionError("stop_loss_pct 는 양수면 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ run_trend_meanrev_combo(추세필터+RSI(2)+IBS) OK "
          f"(진입 {first.entry_time[:10]}, 청산사유={first.exit_reason})")


def _trend_bars():
    """_trend_candles() 와 같은 종가 흐름에 OHLC 를 덧붙인 버전 (ibs/vbo 러너용)."""
    closes = [c["closePrice"] for c in _trend_candles()]
    return [_mk_bar(i, p - 0.2, p + 0.5, p - 0.5, p) for i, p in enumerate(closes)]


def test_strategy_registry():
    assert set(backtest.STRATEGY_RUNNERS) == {"ma", "ibs", "combo", "vbo", "vote", "portfolio"}
    assert set(backtest.STRATEGY_LABELS) == set(backtest.STRATEGY_RUNNERS)
    bars = _trend_bars()
    for key, runner in backtest.STRATEGY_RUNNERS.items():
        if key == "combo":
            result = runner("TEST", bars, ma_filter=6)
        elif key == "portfolio":
            result = runner("TEST", bars, {"ma": 0.5, "ibs": 0.5})  # 기본 조합은 200일선 필요
        else:
            result = runner("TEST", bars)
        assert result.strategy == key
    print("✅ STRATEGY_RUNNERS/STRATEGY_LABELS 레지스트리 OK")


def test_run_rule_strategy_entry_exit_by_trend_and_max_hold():
    bars = _daily_series("2026-01-05", n=15, start=100.0, step=1.0)
    # rsi_buy=101/rsi_sell=1000 은 RSI 범위(0~100) 밖이라 사실상 "항상 참/항상 거짓" —
    # 그러면 진입은 추세필터(ma_filter)만으로, 청산은 max_hold_days만으로 결정되게 격리된다.
    rule = summaries.Rule(id="test-rule", description="설명", kind="entry_exit",
                           params={"ma_filter": 5, "rsi_period": 2, "rsi_buy": 101,
                                   "rsi_sell": 1000, "max_hold_days": 3})
    result = backtest.run_rule_strategy("TEST", bars, rule)
    assert result.strategy == "rule:test-rule"
    assert len(result.trades) >= 1
    first = result.trades[0]
    assert first.entry_price == 105.0   # open[5], trend(SMA5)[4]=103 최초로 조건 충족되는 시점
    assert first.exit_price == 108.0    # open[8] (진입 3거래일 뒤 시간청산)
    assert first.exit_reason == "max_hold_days"
    print("✅ run_rule_strategy: 추세필터 진입 + max_hold_days 시간청산 OK")


def test_run_rule_strategy_unsupported_kind_raises():
    bars = _daily_series("2026-01-05", n=15)
    rule = summaries.Rule(id="x", description="d", kind="something_else", params={})
    try:
        backtest.run_rule_strategy("TEST", bars, rule)
        raise AssertionError("지원 안 하는 kind인데 에러가 안 났어요")
    except NotImplementedError:
        pass
    print("✅ run_rule_strategy: kind='entry_exit' 아니면 NotImplementedError OK")


def test_run_rule_strategy_missing_params_raises():
    bars = _daily_series("2026-01-05", n=15)
    rule = summaries.Rule(id="x", description="d", kind="entry_exit", params={"ma_filter": 5})
    try:
        backtest.run_rule_strategy("TEST", bars, rule)
        raise AssertionError("필수 params 누락인데 에러가 안 났어요")
    except ValueError as e:
        assert "rsi_period" in str(e)
    print("✅ run_rule_strategy: 필수 params 누락 시 ValueError(누락 키 포함) OK")


def test_cmd_backtest_rule_strategy_looks_up_and_runs():
    bars = _daily_series("2026-01-05", n=15)
    with tempfile.TemporaryDirectory() as summaries_dir:
        text = """---
video_id: v1
url: https://youtu.be/v1
channel: 채널
title: "제목"
published_at: 2026-01-01T00:00:00+09:00

mentions: []
rules:
  - id: test-rule
    description: "설명"
    kind: entry_exit
    params:
      ma_filter: 5
      rsi_period: 2
      rsi_buy: 101
      rsi_sell: 1000
      max_hold_days: 3
---
"""
        (Path(summaries_dir) / "s.md").write_text(text, encoding="utf-8")
        c = make_client()
        with mock.patch("main.market.get_all_candles", return_value=bars):
            out = _capture_stdout(cmd_backtest, c, _backtest_args(
                strategy="rule:test-rule", symbol="TEST", summaries_dir=summaries_dir,
            ))
    assert "rule:test-rule" in out or "총 수익률" in out
    assert "바이앤홀드 대비" in out
    print("✅ cmd_backtest --strategy rule:{id}: 요약본에서 규칙 조회 후 백테스트 실행 OK")


def test_cmd_backtest_rule_not_found_errors_gracefully():
    with tempfile.TemporaryDirectory() as summaries_dir:
        c = make_client()
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), mock.patch("main.market.get_all_candles",
                                                           return_value=_daily_series("2026-01-05", n=15)):
            cmd_backtest(c, _backtest_args(strategy="rule:no-such-id", symbol="TEST",
                                            summaries_dir=summaries_dir))
    assert "no-such-id" in buf.getvalue()
    print("✅ cmd_backtest --strategy rule:{없는id}: 죽지 않고 에러 메시지만 출력 OK")


def _cyclic_bars(n=150):
    """MA(5,20) 등 기본 파라미터로도 실제 크로스 신호가 나오는 사인파 기반 합성 데이터."""
    closes = [100 + 15 * math.sin(i / 10) + i * 0.05 for i in range(n)]
    return [_mk_bar(i, p - 0.2, p + 0.5, p - 0.5, p) for i, p in enumerate(closes)]


def _noisy_bars(n=1000, seed=7):
    """일별 노이즈가 있는 결정론적 랜덤워크 — 사인파와 달리 combo(RSI(2)/IBS 과매도)도
    실제로 거래가 나올 만큼 들쭉날쭉하다. 여러 전략을 동시에 굴리는 테스트(포트폴리오 등)에 쓴다."""
    rng = random.Random(seed)
    bars = []
    price = 100.0
    for i in range(n):
        o = price
        price += rng.uniform(-1.5, 1.6)
        h = max(o, price) + rng.uniform(0, 1)
        low = min(o, price) - rng.uniform(0, 1)
        bars.append(_mk_bar(i, o, h, low, price))
    return bars


def test_run_portfolio():
    bars = _cyclic_bars()

    # 단일 전략 100% 배분은 그 전략 단독 실행과 수익률이 일치해야
    solo = backtest.run_ma_crossover("TEST", bars)
    port_solo = backtest.run_portfolio("TEST", bars, {"ma": 1.0})
    assert port_solo.strategy == "portfolio"
    assert abs(port_solo.total_return_pct - solo.total_return_pct) < 1e-6, \
        f"단일 전략 100% 배분은 단독 실행과 일치해야: {port_solo.total_return_pct} vs {solo.total_return_pct}"

    # 가중치 합 ≠ 1.0 이면 에러
    try:
        backtest.run_portfolio("TEST", bars, {"ma": 0.5, "ibs": 0.6})
        raise AssertionError("가중치 합이 1.0이 아니면 에러여야 해요")
    except ValueError:
        pass

    # 두 전략 혼합 시 거래가 합쳐지고 시간순 정렬돼야
    mixed = backtest.run_portfolio("TEST", bars, {"ma": 0.5, "ibs": 0.5})
    entry_times = [t.entry_time for t in mixed.trades]
    assert entry_times == sorted(entry_times), "포트폴리오 거래는 시간순 정렬돼야 해요"
    assert any(":" in (t.exit_reason or "") or t.exit_reason in ("ma", "ibs")
               for t in mixed.trades if t.exit_reason), "거래에 출처 전략 표시가 있어야 해요"

    try:
        backtest.run_portfolio("TEST", bars, {"portfolio": 1.0})
        raise AssertionError("allocations 에 portfolio 자기 자신은 금지돼야 해요")
    except ValueError:
        pass

    # 두 전략 이상이면 구성 전략 간 상관관계가 채워지고, 단일 전략이면 None 이어야
    # (ibs 는 이 합성 데이터에서 한 번도 거래가 없어 무상관 → vbo 로 검증: 둘 다 확실히 거래함)
    assert port_solo.correlations is None, "단일 전략 배분은 상관관계가 없어야 해요"
    corr_pair = backtest.run_portfolio("TEST", bars, {"ma": 0.5, "vbo": 0.5})
    assert corr_pair.correlations is not None and "ma-vbo" in corr_pair.correlations, \
        f"정렬된 키 조합('ma-vbo')이어야 하는데: {corr_pair.correlations}"
    assert -1.0 <= corr_pair.correlations["ma-vbo"] <= 1.0
    print(f"✅ run_portfolio 단일전략 재현 + 가중치 검증 + 거래 병합/정렬 + 상관관계 측정 OK "
          f"(50:50 혼합 수익률 {mixed.total_return_pct:+.2f}%, "
          f"ma-vbo 상관계수 {corr_pair.correlations['ma-vbo']:+.4f})")


def test_portfolio_propagates_costs():
    bars = _cyclic_bars()
    plain = backtest.run_portfolio("TEST", bars, {"ma": 1.0})
    costly = backtest.run_portfolio(
        "TEST", bars, {"ma": 1.0}, fee_bps=5, slippage_bps=5,
    )
    direct_costly = backtest.run_ma_crossover(
        "TEST", bars, fee_bps=5, slippage_bps=5,
    )
    assert costly.total_return_pct < plain.total_return_pct
    assert abs(costly.total_return_pct - direct_costly.total_return_pct) < 1e-6
    assert costly.fee_bps == 5 and costly.slippage_bps == 5
    print("✅ portfolio 구성 전략 수수료/슬리피지 전달 OK")


def test_ema_macd():
    # 계단형 점프 직후: EMA 는 SMA 보다 최신값에 더 민감하게 반응해야 함
    step = [100] * 20 + [200] * 10
    e, s = backtest.ema(step, 10), backtest.sma(step, 10)
    i = 23
    assert abs(e[i] - step[i]) < abs(s[i] - step[i]), \
        f"EMA가 SMA보다 최신값에 민감해야 하는데 EMA={e[i]} SMA={s[i]} (가격={step[i]})"

    # MACD: 가속 상승(복리 성장) 구간에서는 단기 EMA가 장기 EMA를 계속 앞서가
    # macd_line 이 signal_line 을 웃돌며 히스토그램이 양수가 돼야 함
    # (참고: 순수 선형 상승은 EMA 지연폭이 즉시 상수로 수렴해 macd_line 이 평평해지고
    #  histogram≈0 이 되는 특수 케이스라 이 검증에는 부적합함)
    up = [100 * (1.02 ** i) for i in range(60)]
    _m, _sig, hist = backtest.macd(up, fast=12, slow=26, signal=9)
    valid = [h for h in hist if h is not None]
    assert valid and valid[-1] > 0, "가속 상승 구간에서 MACD 히스토그램은 양수여야 해요"
    print("✅ EMA(최신값 민감도) + MACD(히스토그램 부호) OK")


def test_rolling_indicators():
    # z-score: 튄 값은 큰(양수) z-score 를 가져야
    vals = [100] * 20 + [130]
    z = backtest.rolling_zscore(vals, window=10)
    assert z[8] is None and z[9] is not None  # window=10 → 첫 유효값은 인덱스 9
    assert z[-1] is not None and z[-1] > 2, f"급등 직후 z-score 는 커야 하는데 {z[-1]}"

    # 상관계수: 동일 시계열 → +1, 완전 반대 시계열 → -1
    x = [i + (i % 3) for i in range(30)]
    same = backtest.rolling_correlation(x, x, window=30)
    assert abs(same[-1] - 1.0) < 1e-9
    inverse = backtest.rolling_correlation(x, [-v for v in x], window=30)
    assert abs(inverse[-1] - (-1.0)) < 1e-9
    try:
        backtest.rolling_correlation([1, 2], [1, 2, 3], window=2)
        raise AssertionError("길이가 다르면 에러여야 해요")
    except ValueError:
        pass

    # 롤링 MDD: 직전 window 안의 고점→저점 낙폭만 봐야 (전체 누적 MDD와 다름)
    eq = [1.0, 1.1, 1.2, 0.9, 1.0]
    mdd = backtest.rolling_max_drawdown(eq, window=5)
    assert abs(mdd[-1] - 25.0) < 0.01, f"1.2→0.9 은 -25%인데 {mdd[-1]}"
    print(f"✅ rolling_zscore/rolling_correlation/rolling_max_drawdown "
          f"(gs-quant 알고리즘 이식) OK")


def test_evaluate_strategy_windows():
    bars = _cyclic_bars(n=600)

    out = backtest.evaluate_strategy_windows(
        "TEST", bars, window_days=200, step_days=100,
        strategies={"ma": backtest.run_ma_crossover, "vbo": backtest.run_volatility_breakout},
    )
    assert out["symbol"] == "TEST"
    assert out["windows_used"] >= 2, "600일을 200일 구간/100일 스텝으로 자르면 여러 구간이 나와야 해요"
    ma_res = out["results"]["ma"]
    assert ma_res["windows_evaluated"] == out["windows_used"]
    assert 0 <= ma_res["win_rate_pct"] <= 100
    assert ma_res["worst_return_pct"] <= ma_res["mean_return_pct"] <= ma_res["best_return_pct"]

    # 구간이 그 전략의 워밍업 기간보다 짧으면 스킵되고 error 로 표시돼야
    out2 = backtest.evaluate_strategy_windows(
        "TEST", bars, window_days=100, step_days=100,
        strategies={"combo": backtest.run_trend_meanrev_combo},  # 기본 ma_filter=200 > window=100
    )
    assert "error" in out2["results"]["combo"]
    assert out2["results"]["combo"]["skipped"] == out2["windows_used"]

    # 전체 데이터보다 window_days 가 크면 에러
    try:
        backtest.evaluate_strategy_windows("TEST", bars, window_days=10_000)
        raise AssertionError("데이터보다 큰 window_days 는 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ evaluate_strategy_windows 롤링 구간 진단 OK "
          f"(윈도우 {out['windows_used']}개, ma 승률 {ma_res['win_rate_pct']}%)")


def test_optimize_ma_crossover_robust():
    bars = _cyclic_bars(n=600)

    ranked = backtest.optimize_ma_crossover_robust(
        "TEST", bars, short_windows=[3, 5], long_windows=[15, 20],
        window_days=200, step_days=100,
    )
    assert ranked, "유효한 조합이 하나는 나와야 해요"
    # win_rate_pct 기준 내림차순 정렬 확인 (동점이면 mean_return_pct 로 2차 정렬)
    win_rates = [r["win_rate_pct"] for r in ranked]
    assert win_rates == sorted(win_rates, reverse=True)
    for a, b in zip(ranked, ranked[1:]):
        if a["win_rate_pct"] == b["win_rate_pct"]:
            assert a["mean_return_pct"] >= b["mean_return_pct"], \
                "승률이 같으면 평균 수익률로 2차 정렬돼야 해요"
    best = ranked[0]
    assert set(best) >= {"short_window", "long_window", "windows_evaluated",
                          "mean_return_pct", "win_rate_pct", "worst_mdd_pct"}

    # 일반 optimize_ma_crossover 는 전체 기간 단일 수익률로만 순위를 매기므로
    # robust 버전과 순위 기준(metric)이 다르다는 걸 확인 — 최소한 함수가 별개로 동작함을 보장
    plain = backtest.optimize_ma_crossover(
        "TEST", bars, short_windows=[3, 5], long_windows=[15, 20],
    )
    assert len(plain) > 0

    try:
        backtest.optimize_ma_crossover_robust("TEST", bars, window_days=100_000)
        raise AssertionError("데이터보다 큰 window_days 는 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ optimize_ma_crossover_robust 롤링 구간 기반 파라미터 선택 OK "
          f"(최고 조합 MA({best['short_window']},{best['long_window']}) "
          f"승률 {best['win_rate_pct']}%, 평균수익 {best['mean_return_pct']:+.2f}%)")


def test_atr():
    # 레인지가 항상 10(고가105/저가95)으로 일정하면 ATR도 10으로 수렴해야
    bars = [_mk_bar(i, 100, 105, 95, 100) for i in range(30)]
    a = backtest.atr(bars, period=14)
    assert a[13] is None and a[14] is not None
    assert abs(a[-1] - 10) < 0.01, f"ATR이 10으로 수렴해야 하는데 {a[-1]}"
    print(f"✅ ATR(Wilder) 수렴 확인 OK (수렴값 {a[-1]:.2f})")


def test_donchian_no_lookahead():
    bars = [_mk_bar(i, 100, 101, 99, 100) for i in range(24)]
    bars.append(_mk_bar(24, 100, 200, 99, 150))  # 당일에만 급등(고가 200)
    upper, _lower = backtest.donchian(bars, period=20)
    assert upper[24] is not None
    assert upper[24] < 150, f"당일 고가(200)가 상단 계산에 섞이면 안 되는데 upper={upper[24]}"
    assert upper[24] == 101.0, f"직전 20개 봉의 최고가(101)여야 하는데 {upper[24]}"
    print("✅ donchian 당일 봉 미포함(미래참조 방지) 확인 OK")


def test_voting_requires_majority():
    bars = _trend_bars()  # flat(10) + up(30, 골든크로스+MACD+돈치안 결국 모두 강세로 수렴) + down(30)
    r = backtest.run_voting_ensemble(
        "TEST", bars, min_votes=2, ma_short=5, ma_long=15,
        macd_fast=5, macd_slow=13, macd_signal=4,
        donchian_entry=15, donchian_exit=7,
    )
    assert len(r.trades) >= 1, "3종 추세추종이 결국 동조하는 상승장에서 최소 1거래는 있어야 해요"
    assert r.strategy == "vote"

    # 만장일치(min_votes=3)는 과반(2)보다 진입이 더 늦거나 같아야(더 보수적) 함
    unanimous = backtest.run_voting_ensemble(
        "TEST", bars, min_votes=3, ma_short=5, ma_long=15,
        macd_fast=5, macd_slow=13, macd_signal=4,
        donchian_entry=15, donchian_exit=7,
    )
    if unanimous.trades and r.trades:
        assert unanimous.trades[0].entry_time >= r.trades[0].entry_time, \
            "만장일치 모드는 과반 모드보다 먼저 진입할 수 없어요"

    try:
        backtest.run_voting_ensemble("TEST", bars, min_votes=0)
        raise AssertionError("min_votes=0 은 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ 투표 앙상블 과반 요구 OK (과반 거래 {len(r.trades)}건, "
          f"만장일치 거래 {len(unanimous.trades)}건)")


def test_regime_filter_blocks_buy():
    stock_bars = _trend_bars()
    n = len(stock_bars)

    # 지수가 계속 하락(항상 자기 10일선 아래) → 전 구간 신규 매수 차단돼야
    declining_index = [_mk_bar(i, p, p + 1, p - 1, p)
                        for i, p in enumerate(200 - i * 0.5 for i in range(n))]
    plain = backtest.run_ma_crossover("TEST", stock_bars, short_window=3, long_window=6)
    assert plain.trades, "필터 없이는 최소 1거래가 있어야 해요 (전제 조건 확인)"

    wrapped = backtest.apply_index_regime_filter(
        backtest.run_ma_crossover, declining_index, ma_period=10,
    )
    filtered = wrapped("TEST", stock_bars, short_window=3, long_window=6)
    assert len(filtered.trades) == 0, \
        "지수가 계속 이평선 아래면 신규 매수가 전혀 없어야 해요"

    # 지수가 상승 중일 때 이미 진입한 포지션은, 이후 지수가 하락 전환해도 청산은 허용돼야
    rising_then_falling_index = (
        [_mk_bar(i, p, p + 1, p - 1, p) for i, p in enumerate(100 + i * 0.3 for i in range(30))]
        + [_mk_bar(i, p, p + 1, p - 1, p)
           for i, p in enumerate((200 - i * 2 for i in range(n - 30)), start=30)]
    )
    wrapped2 = backtest.apply_index_regime_filter(
        backtest.run_ma_crossover, rising_then_falling_index, ma_period=10,
    )
    filtered2 = wrapped2("TEST", stock_bars, short_window=3, long_window=6)
    assert len(filtered2.closed_trades) == len(plain.closed_trades), \
        "진입 시점에 지수가 강세였다면 이후 지수가 약세로 바뀌어도 청산은 막히면 안 돼요"

    # index_filter 를 안 만들면(직접 러너 호출) 항상 기존과 동일해야
    assert backtest.run_ma_crossover(
        "TEST", stock_bars, short_window=3, long_window=6,
    ).total_return_pct == plain.total_return_pct

    # index_filter 미지원 러너(run_portfolio)에 적용하면 감싸는 시점에 바로 에러
    try:
        backtest.apply_index_regime_filter(backtest.run_portfolio, declining_index)
        raise AssertionError("run_portfolio 에 적용하면 에러여야 해요")
    except ValueError:
        pass
    print("✅ apply_index_regime_filter 신규 매수 차단 + 기존 청산 허용 확인 OK")


def test_order_quantity_or_amount_validation():
    c = make_client()
    # 둘 다 안 주거나 둘 다 주면 에러
    try:
        order.create_market_order(c, "005930", "BUY")
        raise AssertionError("quantity/order_amount 둘 다 없으면 에러여야 해요")
    except ValueError:
        pass
    try:
        order.create_market_order(c, "005930", "BUY", quantity=1, order_amount=10)
        raise AssertionError("quantity/order_amount 둘 다 있으면 에러여야 해요")
    except ValueError:
        pass
    # 국내 종목은 금액 주문 불가
    try:
        order.create_market_order(c, "005930", "BUY", order_amount=100000)
        raise AssertionError("국내 종목은 order_amount 를 거부해야 해요")
    except ValueError:
        pass
    print("✅ 주문 파라미터 검증(quantity/order_amount 배타, KR 금액주문 거부) OK")


def test_order_mutations_blocked_by_default():
    c = make_client()
    with mock.patch.dict(os.environ, {}, clear=True):
        try:
            order.create_market_order(
                c, "005930", "BUY", quantity=1, live_confirmed=True,
            )
            raise AssertionError("환경 안전 해제 없이는 주문이 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)

        try:
            c.post(
                "/api/v1/orders", json={"symbol": "005930"}, account=True,
                allow_order_mutation=True,
            )
            raise AssertionError("HTTP 클라이언트 직접 호출도 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)

        try:
            order.cancel_order(c, "ord-1", live_confirmed=True)
            raise AssertionError("주문 취소도 기본 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)
    print("✅ 실거래 주문 생성/취소 + HTTP 직접 호출 기본 차단 OK")


def test_order_create_and_buying_power():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            assert kw["headers"].get("X-Tossinvest-Account") == "12345"
            assert kw["params"]["currency"] == "KRW"
            return FakeResp(200, {"result": {"currency": "KRW", "cashBuyingPower": 500000}})
        if url.endswith("/api/v1/sellable-quantity"):
            assert kw["params"]["symbol"] == "005930"
            return FakeResp(200, {"result": {"sellableQuantity": 3}})
        if url.endswith("/api/v1/orders") and method == "POST":
            body = kw["json"]
            assert body["symbol"] == "005930"
            assert body["side"] == "BUY"
            assert body["orderType"] == "MARKET"
            assert body["quantity"] == 5
            return FakeResp(200, {"result": {"orderId": "ord-1", "clientOrderId": None}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        cash = order.get_buying_power(c, "KRW")
        assert cash == 500000
        qty = order.get_sellable_quantity(c, "005930")
        assert qty == 3
        with mock.patch.dict(
            os.environ, {LIVE_TRADING_ENV: LIVE_TRADING_CONFIRMATION}, clear=False,
        ):
            result = order.create_market_order(
                c, "005930", "BUY", quantity=5, live_confirmed=True,
            )
        assert result["orderId"] == "ord-1"
    print("✅ 매수가능금액/매도가능수량 조회 + 시장가 매수 주문 생성 OK")


def test_order_mutations_are_not_retried():
    c = make_client()
    state = {"order_calls": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/orders"):
            state["order_calls"] += 1
            return FakeResp(503, {"error": "unknown outcome"})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch.dict(
             os.environ, {LIVE_TRADING_ENV: LIVE_TRADING_CONFIRMATION}, clear=False,
         ):
        try:
            order.create_market_order(
                c, "005930", "BUY", quantity=1, live_confirmed=True,
            )
            raise AssertionError("503 주문 응답은 오류여야 해요")
        except TossApiError as e:
            assert e.status == 503
    assert state["order_calls"] == 1, "결과 불명 주문을 자동 재시도하면 안 돼요"
    print("✅ 주문 변경 요청 5xx 자동 재시도 금지 OK")


def test_cancel_requires_live_and_confirmation():
    c = make_client()
    with mock.patch("main.order.cancel_order", return_value={"ok": True}) as cancel:
        cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=False))
        cancel.assert_not_called()

        with mock.patch("builtins.input", return_value="n"):
            cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=True))
        cancel.assert_not_called()

        with mock.patch("builtins.input", return_value="y"):
            cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=True))
        cancel.assert_called_once_with(c, "ord-1", live_confirmed=True)
    print("✅ 주문 취소 --live + 대화형 확인 이중 장치 OK")


def _capture_stdout(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


def _backtest_args(**overrides) -> SimpleNamespace:
    """cmd_backtest 의 argparse 기본값을 그대로 흉내낸 SimpleNamespace (main.py 의 p_bt 정의와 동기화)."""
    defaults = dict(
        symbol="TEST", strategy="ma", count=300, fee_bps=0.0, slippage_bps=0.0,
        position_pct=1.0, no_benchmark=False,
        short=5, long=20, stop_loss=None, take_profit=None,
        ibs_buy=0.2, ibs_sell=0.8,
        ma_filter=200, rsi_period=2, rsi_buy=10.0, rsi_sell=70.0,
        combo_ibs_buy=0.2, max_hold_days=5, combo_stop_loss=-4.0,
        k=0.5,
        min_votes=2, vote_ma_short=5, vote_ma_long=20,
        macd_fast=12, macd_slow=26, macd_signal=9,
        donchian_entry=20, donchian_exit=10,
        allocations="combo:0.5,vote:0.5",
        regime_index=None, regime_ma_period=200,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_cmd_backtest_ma_and_portfolio_output():
    c = make_client()
    with mock.patch("main.market.get_all_candles", return_value=_cyclic_bars(n=600)):
        ma_out = _capture_stdout(cmd_backtest, c, _backtest_args(strategy="ma"))
    # 사인파 데이터는 combo 가 한 번도 거래를 안 해 상관계수가 비어버리므로,
    # combo/vote 둘 다 실제로 거래가 나오는 노이즈 있는 랜덤워크로 포트폴리오를 검증한다.
    with mock.patch("main.market.get_all_candles", return_value=_noisy_bars(n=1000)):
        port_out = _capture_stdout(
            cmd_backtest, c, _backtest_args(strategy="portfolio", count=1000),
        )
    assert "MA 크로스" in ma_out and "총 수익률" in ma_out and "바이앤홀드 대비" in ma_out
    assert "포트폴리오" in port_out and "구성전략 상관계수" in port_out
    print("✅ cmd_backtest(ma/portfolio) 출력 OK")


def test_cmd_backtest_unsupported_regime_strategy_warns_and_continues():
    # main.py 의 CLI 는 (webapp API 와 달리) 지원 안 하는 조합에서 에러로 끊지 않고
    # 경고만 찍은 뒤 필터 없이 정상 진행한다 — 의도된 그레이스풀 디그레이드.
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_backtest, c, _backtest_args(
            strategy="portfolio", count=1000, regime_index="KOSPI",
        ))
    assert "지원하지 않아요" in out and "필터 없이 진행" in out
    assert "총 수익률" in out, "경고 후에도 백테스트 자체는 끝까지 실행돼야 해요"
    print("✅ cmd_backtest portfolio+regime_index 조합 경고 후 정상 진행 OK")


def test_cmd_compare_lists_all_strategies():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_compare, c, SimpleNamespace(symbol="TEST", count=1000))
    for label in backtest.STRATEGY_LABELS.values():
        assert label in out, f"compare 출력에 '{label}' 가 없어요"
    assert "바이앤홀드" in out
    print("✅ cmd_compare 전략 라벨 전체 출력 OK")


def test_cmd_optimize_plain_and_robust():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    common = dict(symbol="TEST", count=1000, short_min=3, short_max=8,
                  long_min=15, long_max=30, step=5, top=3,
                  fee_bps=0.0, slippage_bps=0.0)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        plain_out = _capture_stdout(cmd_optimize, c, SimpleNamespace(
            **common, metric="total_return_pct", robust=False,
            window_days=252, step_days=126, robust_metric="win_rate_pct",
        ))
        robust_out = _capture_stdout(cmd_optimize, c, SimpleNamespace(
            **common, metric="total_return_pct", robust=True,
            window_days=252, step_days=126, robust_metric="win_rate_pct",
        ))
    assert "상위" in plain_out and "총수익률" in plain_out
    assert "롤링 구간 일관성" in robust_out and "승률" in robust_out
    print("✅ cmd_optimize 일반/--robust 두 경로 출력 OK")


def test_cmd_validate_walk_forward_output():
    c = make_client()
    bars = _cyclic_bars(n=600)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_validate, c, SimpleNamespace(
            symbol="TEST", count=600, train_ratio=0.7,
            short_min=3, short_max=8, long_min=15, long_max=30, step=5,
            metric="total_return_pct", fee_bps=0.0, slippage_bps=0.0,
        ))
    assert "선택된 파라미터" in out and "학습" in out
    print("✅ cmd_validate walk-forward 출력 OK")


def test_cmd_stresstest_output():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_stresstest, c, SimpleNamespace(
            symbol="TEST", count=1000, window_days=252, step_days=126,
            fee_bps=5.0, slippage_bps=5.0,
        ))
    assert "롤링 구간 스트레스 테스트" in out
    assert "MA 크로스" in out
    print("✅ cmd_stresstest 출력 OK")


def test_cmd_signal_output():
    c = make_client()
    bars = _cyclic_bars(n=120)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_signal, c, SimpleNamespace(symbol="TEST", short=5, long=20))
    assert "MA(5,20)" in out
    assert any(k in out for k in ("BUY", "SELL", "HOLD"))
    print("✅ cmd_signal 출력 OK")


def test_cmd_trade_dry_run_does_not_order():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {"cashBuyingPower": 500000}})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch("main.order.create_market_order") as create_order:
        out = _capture_stdout(cmd_trade, c, SimpleNamespace(symbol="005930", side="buy", live=False))
    create_order.assert_not_called()
    assert "미리보기" in out and "dry-run" in out
    print("✅ cmd_trade dry-run 시 실제 주문 미호출 확인 OK")


def test_preview_market_order():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {"cashBuyingPower": 500000}})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        if url.endswith("/api/v1/sellable-quantity"):
            return FakeResp(200, {"result": {"sellableQuantity": 3}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        buy = order.preview_market_order(c, "005930", "BUY")
        assert buy["quantity"] == 1  # TRADE_AMOUNT_KRW(기본 10만원) // 79000
        assert buy["order_amount"] is None
        assert buy["buying_power"] == 500000

        sell = order.preview_market_order(c, "005930", "SELL")
        assert sell["quantity"] == 3
        assert sell["buying_power"] is None  # 매도는 매수가능금액과 무관
    print(f"✅ preview_market_order 미리보기 계산 OK "
          f"(매수 {buy['quantity']}주, 매도 {sell['quantity']}주)")


def test_ws_subscribe_unsubscribe_state():
    stream = TossStream(make_client())
    stream.subscribe("trade:kr", ["005930", "000660"])
    stream.subscribe("trade:kr", ["005930"])  # 중복 추가는 set 이라 무시됨
    assert stream.subscriptions == {"trade:kr": {"005930", "000660"}}

    stream.unsubscribe("trade:kr", ["000660"])
    assert stream.subscriptions == {"trade:kr": {"005930"}}

    stream.unsubscribe("trade:kr")  # codes 생략하면 채널 전체 해제
    assert stream.subscriptions == {}

    stream.unsubscribe("trade:kr")  # 이미 없는 채널 해제는 조용히 무시
    print("✅ TossStream subscribe/unsubscribe 상태 관리 OK")


def test_ws_payload_is_declarative_full_list():
    stream = TossStream(make_client())
    stream.subscribe("trade:kr", ["005930"])
    stream.subscribe("orderbook:us", ["TSLA", "AAPL"])
    payload = stream._payload()
    assert {"type": "trade:kr", "codes": ["005930"]} in payload
    assert {"type": "orderbook:us", "codes": ["AAPL", "TSLA"]} in payload  # codes 는 정렬됨
    assert len(payload) == 2
    print("✅ TossStream _payload() 선언형 전체 구독 목록 생성 OK")


def test_ws_run_requires_at_least_one_subscription():
    stream = TossStream(make_client())
    try:
        asyncio.run(stream.run())
        raise AssertionError("구독 없이 run() 하면 ValueError 가 나야 해요")
    except ValueError:
        pass
    print("✅ TossStream run() 구독 없이 호출 시 ValueError OK")


def test_ws_dispatch_calls_sync_and_async_callbacks():
    received: list[tuple[str, dict]] = []
    sync_stream = TossStream(make_client(), on_message=lambda d: received.append(("sync", d)))
    asyncio.run(sync_stream._dispatch(json.dumps({"type": "trade:kr", "data": {"code": "005930"}})))
    assert received == [("sync", {"type": "trade:kr", "data": {"code": "005930"}})]

    async def on_message(d):
        received.append(("async", d))

    async_stream = TossStream(make_client(), on_message=on_message)
    asyncio.run(async_stream._dispatch(json.dumps({"type": "pong"})))
    assert received[-1] == ("async", {"type": "pong"})
    print("✅ TossStream _dispatch() 동기/비동기 콜백 모두 호출 OK")


def test_ws_dispatch_handles_error_frame_and_bad_json():
    received: list[dict] = []
    stream = TossStream(make_client(), on_message=lambda d: received.append(d))

    asyncio.run(stream._dispatch(json.dumps(
        {"type": "error", "error": {"code": "x", "message": "y"}})))
    assert received[-1]["type"] == "error"  # 에러 프레임도 콜백에는 그대로 전달됨(로그만 추가)

    asyncio.run(stream._dispatch("이건 JSON이 아니에요"))
    assert len(received) == 1  # JSON 파싱에 실패하면 콜백을 호출하지 않음
    print("✅ TossStream _dispatch() 에러 프레임 로깅 + 잘못된 JSON 무시 OK")


def test_offline_evaluation_fixture():
    cases = build_cases()
    assert set(cases) == {
        "up_252", "up_756", "down_252", "down_756",
        "sideways_252", "sideways_756", "mixed_756",
    }
    for candles in cases.values():
        assert [c["timestamp"] for c in candles] == sorted(
            c["timestamp"] for c in candles
        )
        for previous, current in zip(candles, candles[1:]):
            assert current["openPrice"] == previous["closePrice"]
            assert current["highPrice"] >= max(current["openPrice"], current["closePrice"])
            assert current["lowPrice"] <= min(current["openPrice"], current["closePrice"])

    results = evaluate()
    assert results["costs"] == {"fee_bps_per_side": 5.0, "slippage_bps_per_side": 5.0}
    assert set(results["aggregates"]) == {
        "ma", "ibs", "combo", "vbo", "vote", "portfolio",
    }
    assert all(v["case_count"] == 7 for v in results["aggregates"].values())
    print("✅ 결정론적 다기간 상승/하락/횡보 오프라인 평가 fixture OK")


def test_summary_parser():
    text = """---
video_id: dQw4w9WgXcQ
url: https://www.youtube.com/watch?v=dQw4w9WgXcQ
channel: 소수몽키
title: "테스트 영상"
published_at: 2026-08-20T19:30:00+09:00
summary_written_at: 2026-08-29

mentions:
  - symbol: "005930"
    name: 삼성전자
    market: KR
    stance: BULLISH
    conviction: HIGH
    horizon_months: 6
    quote: "지금 이 가격대는 무조건 모아간다"

  - symbol: "AAPL"
    name: 애플
    market: US
    stance: MENTION_ONLY
    conviction: LOW
    horizon_months: null
    quote: "지켜보고는 있다 정도의 언급"

rules:
  - id: rsi2-200ma
    description: "200일선 위 + RSI(2) < 10 매수"
    kind: entry_exit
    params:
      ma_filter: 200
      rsi_period: 2
---

본문은 파싱하지 않는다.
"""
    summary = summaries.parse_summary_text(text, path="sample.md")
    assert summary is not None
    assert summary.video_id == "dQw4w9WgXcQ"
    assert summary.channel == "소수몽키"
    assert summary.published_at == "2026-08-20T19:30:00+09:00"
    assert summary.summary_written_at == "2026-08-29"
    assert len(summary.mentions) == 2

    m0, m1 = summary.mentions
    assert (m0.symbol, m0.market, m0.stance, m0.horizon_months) == ("005930", "KR", "BULLISH", 6)
    assert (m1.symbol, m1.stance, m1.horizon_months) == ("AAPL", "MENTION_ONLY", None)

    assert len(summary.rules) == 1
    assert summary.rules[0].id == "rsi2-200ma"
    assert summary.rules[0].params == {"ma_filter": 200, "rsi_period": 2}

    picks = summaries.actionable_mentions(summary.mentions)
    assert [m.symbol for m in picks] == ["005930"], "MENTION_ONLY는 픽에서 제외돼야 해요"
    print("✅ 요약본 frontmatter 파싱 + MENTION_ONLY 제외 OK")


def test_summary_parser_skips_file_missing_required_key():
    bad_text = """---
video_id: abc123
url: https://youtu.be/abc123
channel: 테스트채널
title: "제목만 있음"
---
본문
"""
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        result = summaries.parse_summary_text(bad_text, path="bad.md")
    assert result is None, "published_at 누락 시 None을 반환해야 해요"
    assert "WARN" in buf.getvalue() and "published_at" in buf.getvalue()
    print("✅ 필수 키 누락 파일 스킵 + WARN 출력 OK")


def test_summary_parser_skips_invalid_mention_keeps_others():
    text = """---
video_id: v2
url: https://youtu.be/v2
channel: 채널
title: "제목"
published_at: 2026-01-01T00:00:00+09:00

mentions:
  - symbol: "000660"
    name: SK하이닉스
    market: KR
    stance: BOGUS_STANCE
    conviction: HIGH
    quote: "잘못된 stance 값"

  - symbol: "MU"
    name: 마이크론
    market: US
    stance: BULLISH
    conviction: MID
    quote: "정상 항목"

rules: []
---
"""
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        summary = summaries.parse_summary_text(text, path="mixed.md")
    assert summary is not None, "개별 mention 오류로 파일 전체를 버리면 안 돼요"
    assert len(summary.mentions) == 1
    assert summary.mentions[0].symbol == "MU"
    assert "WARN" in buf.getvalue() and "stance" in buf.getvalue()
    print("✅ 잘못된 mention 항목만 스킵하고 나머지는 정상 파싱 OK")


def test_load_summaries_ignores_underscore_and_broken_files():
    with tempfile.TemporaryDirectory() as tmpdir:
        d = Path(tmpdir)
        (d / "_TEMPLATE.md").write_text("---\nvideo_id: x\n---\n", encoding="utf-8")
        (d / "broken.md").write_text("frontmatter가 없는 파일\n", encoding="utf-8")
        (d / "2026-01-01_채널_제목.md").write_text("""---
video_id: v1
url: https://youtu.be/v1
channel: 채널
title: "제목"
published_at: 2026-01-01T00:00:00+09:00

mentions: []
rules: []
---
""", encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            results = summaries.load_summaries(d)

    assert len(results) == 1, "_로 시작하는 파일과 손상된 파일은 제외돼야 해요"
    assert results[0].video_id == "v1"
    print("✅ summaries/ 디렉터리 스캔: '_' 파일 무시 + 손상 파일 스킵 OK")


def test_cache_load_reads_existing_file_without_client():
    bars = _cyclic_bars(n=30)
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("TEST", "1d", bars, cache_dir=tmpdir)
        # client=None 이어도 캐시 파일이 있으면 네트워크 없이 읽어야 한다.
        loaded = cache.load_candles(None, "TEST", need=30, cache_dir=tmpdir)
    assert len(loaded) == 30
    assert loaded[0]["timestamp"] == bars[0]["timestamp"]
    print("✅ cache.load_candles: 캐시 파일이 있으면 client 없이도 오프라인으로 읽음 OK")


def test_cache_load_fetches_and_saves_when_missing():
    bars = _cyclic_bars(n=50)
    c = make_client()
    with tempfile.TemporaryDirectory() as tmpdir:
        with mock.patch("toss.cache.market.get_all_candles", return_value=bars) as fake:
            loaded = cache.load_candles(c, "NEWSYM", need=50, cache_dir=tmpdir)
        assert fake.call_count == 1
        # 저장까지 됐는지: 다시 읽을 때는 get_all_candles 가 또 호출되면 안 된다.
        with mock.patch("toss.cache.market.get_all_candles",
                         side_effect=AssertionError("캐시가 있는데 네트워크를 또 불렀어요")):
            loaded_again = cache.load_candles(c, "NEWSYM", need=50, cache_dir=tmpdir)
    assert len(loaded) == 50 and len(loaded_again) == 50
    print("✅ cache.load_candles: 캐시 없으면 수집 후 저장, 다음부터는 재사용 OK")


def test_cache_load_raises_on_insufficient_candles():
    bars = _cyclic_bars(n=10)
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("SHORT", "1d", bars, cache_dir=tmpdir)
        try:
            cache.load_candles(None, "SHORT", need=20, cache_dir=tmpdir)
            raise AssertionError("캔들 부족인데 예외가 안 났어요")
        except ValueError as e:
            assert "20" in str(e) and "10" in str(e)
    print("✅ cache.load_candles: 캔들 부족 시 필요/현재 개수 포함 ValueError OK")


def test_cache_load_refresh_forces_refetch():
    old_bars = _cyclic_bars(n=20)
    new_bars = _cyclic_bars(n=40)
    c = make_client()
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("SYM", "1d", old_bars, cache_dir=tmpdir)
        with mock.patch("toss.cache.market.get_all_candles", return_value=new_bars) as fake:
            loaded = cache.load_candles(c, "SYM", need=40, refresh=True, cache_dir=tmpdir)
        assert fake.call_count == 1
    assert len(loaded) == 40
    print("✅ cache.load_candles: refresh=True 면 캐시 있어도 강제로 재수집 OK")


def test_fetch_symbols_skips_cached_and_sleeps_between_network_calls():
    bars = _cyclic_bars(n=15)
    c = make_client()
    sleep_calls = []
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("CACHED", "1d", bars, cache_dir=tmpdir)
        with mock.patch("toss.cache.market.get_all_candles", return_value=bars) as fake, \
             mock.patch("toss.cache.time.sleep", side_effect=sleep_calls.append):
            counts = cache.fetch_symbols(
                c, ["CACHED", "NEW1", "NEW2"], need=15, cache_dir=tmpdir,
            )
    assert counts == {"CACHED": 15, "NEW1": 15, "NEW2": 15}
    assert fake.call_count == 2, "이미 캐시된 CACHED는 네트워크를 부르면 안 돼요"
    assert len(sleep_calls) == 1, "실제 네트워크 호출 2건 사이에만 1번 sleep 해야 해요"
    print("✅ cache.fetch_symbols: 캐시된 종목 스킵 + 네트워크 호출 사이만 sleep OK")


def _fake_stock(symbol: str, name: str) -> dict:
    return {"symbol": symbol, "name": name, "securityType": "STOCK",
            "isCommonShare": True, "isinCode": f"ISIN-{symbol}"}


def test_get_all_stocks_calls_correct_endpoint_and_validates_market():
    c = make_client()
    with mock.patch.object(c, "get", return_value={"result": [_fake_stock("005930", "삼성전자")]}) as fake_get:
        rows = market.get_all_stocks(c, "KOSPI")
    fake_get.assert_called_once_with(
        "/api/v1/stocks/all",
        params={"market": "KOSPI", "securityType": "STOCK", "commonShare": "true"})
    assert rows[0]["name"] == "삼성전자"
    try:
        market.get_all_stocks(c, "MARS")
        raise AssertionError("잘못된 market 인데 예외가 안 났어요")
    except ValueError:
        pass
    print("✅ market.get_all_stocks: 엔드포인트 파라미터 + market 검증 OK")


def test_cache_load_all_stocks_aggregates_markets_and_tags_market_field():
    c = make_client()
    per_market = {
        "KOSPI": [_fake_stock("005930", "삼성전자")],
        "KOSDAQ": [_fake_stock("035720", "카카오")],
        "NYSE": [],
        "NASDAQ": [_fake_stock("AAPL", "Apple")],
        "AMEX": [],
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        with mock.patch("toss.cache.market.get_all_stocks",
                         side_effect=lambda client, mkt: per_market[mkt]) as fake, \
             mock.patch("toss.cache.time.sleep"):
            stocks = cache.load_all_stocks(c, cache_dir=tmpdir)
        assert fake.call_count == 5
        by_symbol = {s["symbol"]: s for s in stocks}
        assert by_symbol["005930"]["market"] == "KOSPI"
        assert by_symbol["AAPL"]["market"] == "NASDAQ"
        # 캐시 저장 후 재호출 시 네트워크 없이 재사용
        with mock.patch("toss.cache.market.get_all_stocks",
                         side_effect=AssertionError("캐시가 있는데 또 호출했어요")):
            cached = cache.load_all_stocks(c, cache_dir=tmpdir)
        assert len(cached) == len(stocks)
    print("✅ cache.load_all_stocks: 마켓별 수집·market 태깅 + 캐시 재사용 OK")


def test_cache_load_all_stocks_refreshes_after_max_age():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_all_stocks([_fake_stock("005930", "삼성전자")], cache_dir=tmpdir)
        path = Path(tmpdir) / "stocks_all.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        path.write_text(json.dumps(payload), encoding="utf-8")

        c = make_client()
        with mock.patch("toss.cache.market.get_all_stocks",
                         return_value=[_fake_stock("035720", "카카오")]) as fake, \
             mock.patch("toss.cache.time.sleep"):
            stocks = cache.load_all_stocks(c, markets=("KOSPI",), max_age_hours=24, cache_dir=tmpdir)
        assert fake.call_count == 1
        assert stocks[0]["symbol"] == "035720"
    print("✅ cache.load_all_stocks: max_age_hours 지나면 재수집 OK")


def test_cache_search_stocks_ranks_symbol_then_name_then_contains():
    with tempfile.TemporaryDirectory() as tmpdir:
        stocks = [
            {**_fake_stock("005930", "삼성전자"), "market": "KOSPI"},
            {**_fake_stock("000660", "SK하이닉스"), "market": "KOSPI"},
            {**_fake_stock("005935", "삼성전자우"), "market": "KOSPI"},
        ]
        cache.save_all_stocks(stocks, cache_dir=tmpdir)
        results = cache.search_stocks(None, "삼성전자", cache_dir=tmpdir)
    assert [r["symbol"] for r in results] == ["005930", "005935"]
    print("✅ cache.search_stocks: 이름 시작일치 우선 정렬 OK")


def test_cache_search_stocks_matches_symbol_case_insensitively():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_all_stocks(
            [{**_fake_stock("AAPL", "Apple Inc."), "market": "NASDAQ"}], cache_dir=tmpdir)
        results = cache.search_stocks(None, "aapl", cache_dir=tmpdir)
    assert results[0]["symbol"] == "AAPL"
    print("✅ cache.search_stocks: 심볼 대소문자 무시 매칭 OK")


def test_cache_search_stocks_blank_query_returns_empty_without_loading():
    results = cache.search_stocks(None, "   ", cache_dir="/nonexistent/should/not/be/read")
    assert results == []
    print("✅ cache.search_stocks: 빈 검색어는 캐시 조회 없이 빈 리스트 OK")


def test_cmd_fetch_from_summaries_collects_all_mentioned_symbols():
    good = """---
video_id: v1
url: https://youtu.be/v1
channel: 채널
title: "제목"
published_at: 2026-01-01T00:00:00+09:00

mentions:
  - symbol: "005930"
    name: 삼성전자
    market: KR
    stance: BULLISH
    conviction: HIGH
    quote: "인용1"
  - symbol: "AAPL"
    name: 애플
    market: US
    stance: MENTION_ONLY
    conviction: LOW
    quote: "인용2"
rules: []
---
"""
    bars = _cyclic_bars(n=10)
    c = make_client()
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        (Path(summaries_dir) / "2026-01-01_채널_제목.md").write_text(good, encoding="utf-8")
        with mock.patch("toss.cache.market.get_all_candles", return_value=bars):
            out = _capture_stdout(cmd_fetch, c, SimpleNamespace(
                from_summaries=True, refresh=False, count=10,
                summaries_dir=summaries_dir, cache_dir=cache_dir,
            ))
        assert (Path(cache_dir) / "005930_1d.json").exists()
        assert (Path(cache_dir) / "AAPL_1d.json").exists()
    assert "005930" in out and "AAPL" in out and "종목 2개" in out
    print("✅ cmd_fetch --from-summaries: 요약본 등장 종목 전체 캐시 수집 OK")


def _week_bar(day: str, o: float, h: float, l: float, c: float, hour: str = "09") -> dict:
    return {"timestamp": f"{day}T{hour}:00:00+09:00",
            "openPrice": o, "highPrice": h, "lowPrice": l, "closePrice": c}


def test_entry_next_trading_day():
    # 월요일 장중/장마감 후 캔들만 있고, 화요일 캔들이 다음 거래일.
    candles = [
        _week_bar("2026-07-13", 100, 106, 99, 105),   # 월
        _week_bar("2026-07-14", 106, 112, 105, 110),  # 화
        _week_bar("2026-07-15", 110, 115, 108, 112),  # 수
    ]
    # 월요일 장 마감 후(저녁 8시) 업로드 → 월요일 종가(105)로 잡히면 안 되고 화요일 시가(106)로 진입.
    entry = tradingdays.entry_candle(candles, "2026-07-13T20:00:00+09:00")
    assert entry is not None
    assert entry["timestamp"].startswith("2026-07-14")
    assert entry["openPrice"] == 106, "당일 종가가 아니라 다음 거래일 시가여야 해요"
    print("✅ 진입 시점: 장마감 후 업로드 → 다음 거래일 시가 OK (당일 종가로 잡히면 실패)")


def test_entry_skips_holiday():
    # 금요일 캔들과 (주말 캔들 없이) 다음 월요일 캔들만 존재.
    candles = [
        _week_bar("2026-07-17", 120, 126, 119, 125),  # 금
        _week_bar("2026-07-20", 130, 136, 129, 135),  # 월 (토/일 캔들 없음)
    ]
    entry = tradingdays.entry_candle(candles, "2026-07-17T21:00:00+09:00")
    assert entry is not None
    assert entry["timestamp"].startswith("2026-07-20")
    assert entry["openPrice"] == 130
    print("✅ 진입 시점: 금요일 저녁 업로드 → 주말 건너뛰고 월요일 진입 OK")


def test_entry_excludes_exact_timestamp_match():
    candles = [
        _week_bar("2026-07-13", 100, 106, 99, 105),
        _week_bar("2026-07-14", 106, 112, 105, 110),
    ]
    # published_at이 캔들 timestamp와 정확히 같으면 "그 이후"가 아니므로 제외돼야 한다.
    idx = tradingdays.find_entry_index(candles, "2026-07-13T09:00:00+09:00")
    assert idx == 1, "동일 시각 캔들 자체를 진입으로 쓰면 미래참조가 될 수 있어요"
    print("✅ 진입 시점: published_at과 정확히 같은 timestamp는 제외(엄격한 '이후') OK")


def test_entry_returns_none_when_no_future_candle():
    candles = [_week_bar("2026-07-13", 100, 106, 99, 105)]
    assert tradingdays.entry_candle(candles, "2026-07-20T09:00:00+09:00") is None
    assert tradingdays.find_entry_index(candles, "2026-07-20T09:00:00+09:00") is None
    print("✅ 진입 시점: published_at 이후 캔들이 없으면 None(데이터 부족) OK")


def test_entry_candle_sorts_unordered_input():
    # 캐시 원본이 API 응답 순서 그대로라 정렬 안 돼 있을 수 있음 — 함수가 알아서 정렬해야 한다.
    candles = [
        _week_bar("2026-07-15", 110, 115, 108, 112),
        _week_bar("2026-07-13", 100, 106, 99, 105),
        _week_bar("2026-07-14", 106, 112, 105, 110),
    ]
    entry = tradingdays.entry_candle(candles, "2026-07-13T20:00:00+09:00")
    assert entry["timestamp"].startswith("2026-07-14")
    print("✅ 진입 시점: 정렬 안 된 캔들 입력도 내부에서 정렬 후 처리 OK")


def _daily_series(day0_iso: str, n: int, start: float = 100.0, step: float = 1.0) -> list[dict]:
    """day0_iso부터 매일 open->open+step 으로 오르는 결정론적 연속 시가·종가 캔들 n개.
    close[i] = start + (i+1)*step, open[i] = start + i*step."""
    y, m, d = map(int, day0_iso.split("-"))
    base = date(y, m, d)
    bars = []
    price = start
    for i in range(n):
        o = price
        price = o + step
        h = max(o, price) + 0.3
        l = min(o, price) - 0.3
        day = (base + timedelta(days=i)).isoformat()
        bars.append({"timestamp": f"{day}T09:00:00+09:00",
                     "openPrice": o, "highPrice": h, "lowPrice": l, "closePrice": price})
    return bars


def _make_summary(published_at: str, mentions: list, video_id: str = "vid1") -> summaries.Summary:
    return summaries.Summary(
        path=Path("dummy.md"), video_id=video_id, url="https://youtu.be/" + video_id,
        channel="채널", title="제목", published_at=published_at, summary_written_at=None,
        mentions=mentions, rules=[],
    )


def test_evaluate_pick_computes_holding_returns_and_mfe_mae():
    bars = _daily_series("2026-01-05", n=25)  # idx0 close=101 ... idx24 close=125
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])  # published 전날 저녁
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")

    result = picks.evaluate_pick(summary, mention, bars)
    assert isinstance(result, picks.PickResult)
    assert result.entry_index == 0
    assert result.entry_price == 100.0
    assert result.entry_timestamp.startswith("2026-01-05")

    # +5 거래일: close[5] = 100 + 6*1 = 106 → +6.0%
    assert round(result.horizon_returns_pct[5], 4) == 6.0
    # +20 거래일: close[20] = 100 + 21*1 = 121 → +21.0%
    assert round(result.horizon_returns_pct[20], 4) == 21.0
    # 데이터가 25개뿐이라 +60/+120은 아직 계산 불가 → None (MISSING이 아니라 그 지평선만 미확정)
    assert result.horizon_returns_pct[60] is None
    assert result.horizon_returns_pct[120] is None

    # +5 구간(idx0~5) MFE: 최고가는 idx5의 high=101.3+5=106.3 → (106.3/100-1)*100
    assert round(result.mfe_pct[5], 4) == round((106.3 / 100 - 1) * 100, 4)
    # +5 구간 MAE: 최저가는 idx0의 low=99.7 → -0.3%
    assert round(result.mae_pct[5], 4) == round((99.7 / 100 - 1) * 100, 4)
    print("✅ evaluate_pick: 보유기간 수익률(+5/+20) + 지평선 데이터부족(None) + MFE/MAE OK")


def test_evaluate_pick_missing_when_no_candles():
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="DELISTED", name="상폐종목", market="KR",
                                 stance="BEARISH", conviction="MID", quote="q")
    result = picks.evaluate_pick(summary, mention, [])
    assert isinstance(result, picks.MissingPick)
    assert result.reason == "candles_not_found"
    assert result.symbol == "DELISTED"
    print("✅ evaluate_pick: 캔들이 아예 없으면 MissingPick(candles_not_found) OK")


def test_evaluate_pick_missing_when_no_entry_after_published():
    bars = _daily_series("2026-01-05", n=10)
    # published_at을 캔들 마지막 날짜보다도 훨씬 뒤로 설정 → 진입할 다음 거래일이 없음
    summary = _make_summary("2026-06-01T00:00:00+09:00", [])
    mention = summaries.Mention(symbol="STALE", name="캐시오래됨", market="US",
                                 stance="BULLISH", conviction="LOW", quote="q")
    result = picks.evaluate_pick(summary, mention, bars)
    assert isinstance(result, picks.MissingPick)
    assert result.reason == "no_entry_after_published"
    print("✅ evaluate_pick: published_at 이후 캔들이 없으면 MissingPick(no_entry_after_published) OK")


def test_attach_benchmark_computes_alpha_for_kr():
    stock_bars = _daily_series("2026-01-05", n=25, start=100.0, step=1.0)
    index_bars = _daily_series("2026-01-05", n=25, start=2000.0, step=5.0)
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="005930", name="삼성전자", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")

    pick = picks.evaluate_pick(summary, mention, stock_bars)
    picks.attach_benchmark(pick, index_bars)

    assert pick.benchmark_symbol == "KOSPI"
    # 지수 +5: close[5]=2000+6*5=2030 → +1.5%. 종목 +5는 +6.0% → alpha +4.5%p
    assert round(pick.benchmark_returns_pct[5], 4) == 1.5
    assert round(pick.alpha_pct[5], 4) == round(6.0 - 1.5, 4)
    # 지수 +20: close[20]=2000+21*5=2105 → +5.25%. 종목 +20은 +21.0% → alpha +15.75%p
    assert round(pick.benchmark_returns_pct[20], 4) == 5.25
    assert round(pick.alpha_pct[20], 4) == round(21.0 - 5.25, 4)
    # 데이터 부족한 지평선(+60/+120)은 종목/지수 둘 다 None
    assert pick.benchmark_returns_pct[60] is None and pick.alpha_pct[60] is None
    print("✅ attach_benchmark: KOSPI 대비 초과수익(alpha) 계산 OK")


def test_attach_benchmark_computes_alpha_for_us_using_qqq_proxy():
    # 토스 API가 미국 지수(NASDAQ 등)를 지원하지 않아 QQQ ETF를 대용 지수로 쓰기로 함
    # (docs/BACKTEST_PROGRESS.md 참고). 가져오는 방식만 다를 뿐 계산 로직은 KR과 동일.
    stock_bars = _daily_series("2026-01-05", n=25, start=100.0, step=1.0)
    qqq_bars = _daily_series("2026-01-05", n=25, start=400.0, step=2.0)
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="AAPL", name="애플", market="US",
                                 stance="BULLISH", conviction="HIGH", quote="q")

    pick = picks.evaluate_pick(summary, mention, stock_bars)
    picks.attach_benchmark(pick, qqq_bars)

    assert pick.benchmark_symbol == "QQQ"
    # QQQ +5: close[5]=400+6*2=412 → +3.0%. 종목 +5는 +6.0% → alpha +3.0%p
    assert round(pick.benchmark_returns_pct[5], 4) == 3.0
    assert round(pick.alpha_pct[5], 4) == round(6.0 - 3.0, 4)
    print("✅ attach_benchmark: 미국은 QQQ ETF를 NASDAQ 대용으로 alpha 계산 OK")


def test_attach_benchmark_none_when_index_data_missing():
    stock_bars = _daily_series("2026-01-05", n=25)
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="000660", name="SK하이닉스", market="KR",
                                 stance="BEARISH", conviction="MID", quote="q")
    pick = picks.evaluate_pick(summary, mention, stock_bars)
    picks.attach_benchmark(pick, [])  # 지수 캐시가 아직 없는 상황
    assert pick.benchmark_symbol == "KOSPI"
    assert all(v is None for v in pick.benchmark_returns_pct.values())
    print("✅ attach_benchmark: 지수 데이터가 없으면 심볼은 알되 값은 전부 None OK")


def test_evaluate_picks_with_index_benchmark_end_to_end():
    stock_bars = _daily_series("2026-01-05", n=25, start=100.0, step=1.0)
    index_bars = _daily_series("2026-01-05", n=25, start=2000.0, step=5.0)
    mention = summaries.Mention(symbol="005930", name="삼성전자", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    summary = _make_summary("2026-01-04T20:00:00+09:00", [mention])

    results, missing = picks.evaluate_picks(
        [summary], {"005930": stock_bars}, index_candles_by_market={"KR": index_bars},
    )
    assert not missing
    assert len(results) == 1
    assert results[0].benchmark_symbol == "KOSPI"
    assert round(results[0].alpha_pct[5], 4) == round(6.0 - 1.5, 4)
    print("✅ evaluate_picks: index_candles_by_market 넘기면 벤치마크까지 한 번에 계산 OK")


def test_evaluate_picks_without_index_param_stays_backward_compatible():
    stock_bars = _daily_series("2026-01-05", n=25)
    mention = summaries.Mention(symbol="005930", name="삼성전자", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    summary = _make_summary("2026-01-04T20:00:00+09:00", [mention])
    results, _ = picks.evaluate_picks([summary], {"005930": stock_bars})  # index 파라미터 생략
    assert results[0].benchmark_symbol is None
    assert results[0].benchmark_returns_pct == {}
    print("✅ evaluate_picks: index_candles_by_market 생략 시 M4 때와 동일(하위호환) OK")


def test_apply_costs_zero_cost_matches_raw_return():
    stock_bars = _daily_series("2026-01-05", n=25)
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    pick = picks.evaluate_pick(summary, mention, stock_bars)
    picks.apply_costs(pick, fee_bps=0, tax_bps=0, slippage_bps=0)
    assert pick.horizon_returns_pct_after_cost[5] == pick.horizon_returns_pct[5]
    assert pick.horizon_returns_pct_after_cost[60] is None
    print("✅ apply_costs: 비용 0이면 원시 수익률과 동일 + 데이터부족 지평선은 None 유지 OK")


def test_apply_costs_matches_manual_round_trip_formula():
    stock_bars = _daily_series("2026-01-05", n=25)
    summary = _make_summary("2026-01-04T20:00:00+09:00", [])
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    pick = picks.evaluate_pick(summary, mention, stock_bars)
    fee_bps, tax_bps, slippage_bps = picks.DEFAULT_FEE_BPS, picks.DEFAULT_TAX_BPS, picks.DEFAULT_SLIPPAGE_BPS
    picks.apply_costs(pick, fee_bps=fee_bps, tax_bps=tax_bps, slippage_bps=slippage_bps)

    entry_price = pick.entry_price
    for h in (5, 20):
        raw = pick.horizon_returns_pct[h]
        exit_close = entry_price * (1 + raw / 100)
        expected_entry = entry_price * (1 + (fee_bps + slippage_bps) / 10000)
        expected_exit = exit_close * (1 - (fee_bps + tax_bps + slippage_bps) / 10000)
        expected = (expected_exit / expected_entry - 1) * 100
        assert round(pick.horizon_returns_pct_after_cost[h], 8) == round(expected, 8)
        assert pick.horizon_returns_pct_after_cost[h] < raw, "왕복 비용 반영 후에는 항상 원시 수익률보다 낮아야 해요"
    print("✅ apply_costs: 매수(fee+slippage)/매도(fee+tax+slippage) 공식과 일치 + 항상 원시보다 낮음 OK")


def _make_pick_result(return_pct: float | None, alpha_val: float | None, horizon: int = 5) -> "picks.PickResult":
    return picks.PickResult(
        video_id="v", published_at="2026-01-01T00:00:00+09:00", symbol="X", market="KR",
        stance="BULLISH", conviction="HIGH", entry_index=0, entry_price=100.0,
        entry_timestamp="2026-01-02T09:00:00+09:00",
        horizon_returns_pct={horizon: return_pct}, mfe_pct={horizon: None}, mae_pct={horizon: None},
        benchmark_symbol="KOSPI",
        benchmark_returns_pct={horizon: 0.0 if alpha_val is not None else None},
        alpha_pct={horizon: alpha_val},
    )


def test_sanity_guard_flags_small_sample():
    sample = [_make_pick_result(1.0, 0.5) for _ in range(5)]
    warnings = picks.sanity_guard(sample, horizon=5)
    assert any("표본 부족" in w and "5건" in w for w in warnings)
    print("✅ sanity_guard: 표본 30건 미만이면 표본 부족 경고 OK")


def test_sanity_guard_flags_high_win_rate_and_all_positive_alpha():
    sample = [_make_pick_result(1.0, 2.0) for _ in range(30)]  # alpha 전부 +2.0
    warnings = picks.sanity_guard(sample, horizon=5)
    assert not any("표본 부족" in w for w in warnings)
    assert any("승률" in w and "90" in w for w in warnings)
    assert any("전부 적중" in w for w in warnings)
    print("✅ sanity_guard: 승률>90% + 방향판단 전부적중 미래참조 의심 경고 OK")


def test_sanity_guard_flags_annualized_over_100():
    # +5거래일에 +10%면 연환산이 천문학적으로 커진다. alpha는 None으로 둬서 이 검사만 격리.
    sample = [_make_pick_result(10.0, None) for _ in range(30)]
    warnings = picks.sanity_guard(sample, horizon=5)
    assert any("연환산" in w and "100%" in w for w in warnings)
    assert not any("승률" in w or "전부 적중" in w for w in warnings), "alpha가 없으면 승률 검사는 건너뛰어야 해요"
    print("✅ sanity_guard: 연환산 수익률 100% 초과 경고 + alpha 없으면 승률검사 스킵 OK")


def test_directional_alpha_flips_sign_for_bearish():
    bullish_win = _make_pick_result(1.0, 3.0)             # BULLISH 기본값, alpha +3 → 맞음
    bearish_win = _make_pick_result(1.0, -3.0)
    bearish_win.stance = "BEARISH"                          # 회피한 종목이 지수보다 덜 올랐음 → 맞음
    bearish_lose = _make_pick_result(1.0, 3.0)
    bearish_lose.stance = "BEARISH"                         # 회피한 종목이 지수보다 더 올랐음(오라클처럼) → 틀림

    assert picks._directional_alpha(bullish_win, 5) == 3.0
    assert picks._directional_alpha(bearish_win, 5) == 3.0
    assert picks._directional_alpha(bearish_lose, 5) == -3.0
    print("✅ _directional_alpha: BULLISH는 그대로, BEARISH는 부호 반전 OK")


def test_aggregate_by_horizon_win_rate_uses_directional_alpha():
    correct_bearish = _make_pick_result(1.0, -5.0)
    correct_bearish.stance = "BEARISH"   # 맞은 회피 콜 (alpha 음수)
    wrong_bearish = _make_pick_result(1.0, 5.0)
    wrong_bearish.stance = "BEARISH"     # 틀린 회피 콜 (alpha 양수 — 오라클 사례처럼 오히려 상승)
    agg = picks.aggregate_by_horizon([correct_bearish, wrong_bearish], horizons=(5,))
    assert agg[5]["win_rate_pct"] == 50.0, "맞은 회피 콜 1건/틀린 회피 콜 1건이면 승률 50%여야 해요"
    print("✅ aggregate_by_horizon: BEARISH 승률이 부호보정 없이 뒤집혀 계산되지 않음 확인 OK")


def test_sanity_guard_no_warnings_for_healthy_sample():
    # 30건, +20거래일 평균 +1%(연환산 약 13%), alpha는 절반 +/- 로 승률 50% → 아무 경고도 없어야 함
    sample = ([_make_pick_result(1.0, 1.0, horizon=20) for _ in range(15)]
              + [_make_pick_result(1.0, -1.0, horizon=20) for _ in range(15)])
    warnings = picks.sanity_guard(sample, horizon=20)
    assert warnings == [], f"건강한 표본인데 경고가 떴어요: {warnings}"
    print("✅ sanity_guard: 정상 범위 표본은 경고 없음 OK")


def test_evaluate_picks_skips_mention_only_and_collects_missing():
    bars = _daily_series("2026-01-05", n=25)
    good_mention = summaries.Mention(symbol="GOOD", name="굿", market="KR",
                                      stance="BULLISH", conviction="HIGH", quote="q1")
    ignored_mention = summaries.Mention(symbol="IGNORED", name="무시됨", market="KR",
                                         stance="MENTION_ONLY", conviction="LOW", quote="q2")
    missing_mention = summaries.Mention(symbol="MISSING_SYM", name="결손", market="US",
                                         stance="BEARISH", conviction="MID", quote="q3")
    summary = _make_summary("2026-01-04T20:00:00+09:00",
                             [good_mention, ignored_mention, missing_mention])

    results, missing = picks.evaluate_picks([summary], {"GOOD": bars})
    assert [r.symbol for r in results] == ["GOOD"], "MENTION_ONLY는 애초에 평가 대상이 아니어야 해요"
    assert len(missing) == 1 and missing[0].symbol == "MISSING_SYM"
    print("✅ evaluate_picks: MENTION_ONLY 제외 + MISSING 종목 집계 OK")


def test_evaluate_pick_flags_post_hoc_summary():
    stock_bars = _daily_series("2026-01-05", n=25)
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    late_summary = summaries.Summary(
        path=Path("d.md"), video_id="v1", url="u", channel="c", title="t",
        published_at="2026-01-04T20:00:00+09:00", summary_written_at="2026-08-30",
        mentions=[mention], rules=[],
    )
    on_time_summary = dataclasses.replace(late_summary, summary_written_at="2026-01-05")

    late_pick = picks.evaluate_pick(late_summary, mention, stock_bars)
    on_time_pick = picks.evaluate_pick(on_time_summary, mention, stock_bars)

    assert late_pick.post_hoc is True
    assert on_time_pick.post_hoc is False
    print("✅ evaluate_pick: summary_written_at이 한참 늦으면 post_hoc=True, 당일이면 False OK")


def test_quality_labels_flags_coverage_post_hoc_and_sample():
    post_hoc_pick = _make_pick_result(1.0, 1.0)
    post_hoc_pick.post_hoc = True
    results = [post_hoc_pick] + [_make_pick_result(1.0, 1.0) for _ in range(4)]

    labels_low_coverage = picks.quality_labels(results, coverage_pct=50.0)
    assert any("커버리지 부족" in l for l in labels_low_coverage)
    assert any("사후작성" in l and "1/5" in l for l in labels_low_coverage)
    assert any("표본 부족" in l and "5건" in l for l in labels_low_coverage)

    labels_no_coverage = picks.quality_labels(results, coverage_pct=None)
    assert any("커버리지 미기록" in l for l in labels_no_coverage)

    labels_healthy = picks.quality_labels([_make_pick_result(1.0, 1.0) for _ in range(30)], coverage_pct=90.0)
    assert labels_healthy == ["✅ 커버리지 90.0%"]
    print("✅ quality_labels: 커버리지/사후작성/표본부족 라벨 + 건강한 경우 커버리지만 표시 OK")


def _write_summary_file(directory: Path, filename: str, video_id: str, published_at: str,
                         symbol: str, market: str, stance: str, conviction: str,
                         summary_written_at: str | None = None) -> None:
    written_line = f"summary_written_at: {summary_written_at}\n" if summary_written_at else ""
    text = f"""---
video_id: {video_id}
url: https://youtu.be/{video_id}
channel: 채널
title: "제목"
published_at: {published_at}
{written_line}
mentions:
  - symbol: "{symbol}"
    name: 종목
    market: {market}
    stance: {stance}
    conviction: {conviction}
    quote: "인용"

rules: []
---
"""
    (directory / filename).write_text(text, encoding="utf-8")


def _picks_args(**overrides) -> SimpleNamespace:
    defaults = dict(horizon="5,20", group=None, fee_bps=0.0, tax_bps=0.0, slippage_bps=0.0,
                     summaries_dir="summaries", cache_dir="data/cache",
                     json=False, reports_dir="reports", coverage_pct=None)
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_cmd_picks_end_to_end_table_and_summary():
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "2026-01-01_ch_a.md", "v1",
                             "2026-01-04T20:00:00+09:00", "005930", "KR", "BULLISH", "HIGH")
        cache.save_candles("005930", "1d", _daily_series("2026-01-05", n=25), cache_dir=cache_dir)
        cache.save_candles("KOSPI", "1d",
                            _daily_series("2026-01-05", n=25, start=2000.0, step=5.0), cache_dir=cache_dir)

        out = _capture_stdout(cmd_picks, make_client(),
                               _picks_args(summaries_dir=summaries_dir, cache_dir=cache_dir))

    assert "픽 1건" in out and "MISSING 0건" in out
    assert "전체 합산" in out
    assert "+5거래일" in out and "+20거래일" in out
    assert "표본 부족" in out, "표본 1건이면 sanity guard가 경고해야 해요"
    print("✅ cmd_picks: 실제 파일 기반 end-to-end 표 + 요약문단 + sanity guard 출력 OK")


def test_cmd_picks_prints_quality_labels_with_coverage_pct():
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "2026-01-01_ch_a.md", "v1",
                             "2026-01-04T20:00:00+09:00", "005930", "KR", "BULLISH", "HIGH",
                             summary_written_at="2026-08-30")  # published보다 8개월 가까이 늦게 작성 → 사후작성
        cache.save_candles("005930", "1d", _daily_series("2026-01-05", n=25), cache_dir=cache_dir)
        cache.save_candles("KOSPI", "1d",
                            _daily_series("2026-01-05", n=25, start=2000.0, step=5.0), cache_dir=cache_dir)
        out = _capture_stdout(cmd_picks, make_client(), _picks_args(
            summaries_dir=summaries_dir, cache_dir=cache_dir, coverage_pct=50.0,
        ))
    assert "커버리지 부족" in out and "50.0%" in out
    assert "사후작성" in out and "1/1" in out
    assert "표본 부족" in out
    print("✅ cmd_picks: --coverage-pct 반영 + 커버리지/사후작성/표본부족 라벨 출력 OK")


def test_cmd_picks_reports_missing_symbol_without_crashing():
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "2026-01-01_ch_a.md", "v1",
                             "2026-01-04T20:00:00+09:00", "NOPE", "US", "BULLISH", "HIGH")
        # NOPE 종목 캔들 캐시를 아예 만들지 않음 (상폐/캐시 안 됨 시뮬레이션)
        out = _capture_stdout(cmd_picks, make_client(),
                               _picks_args(summaries_dir=summaries_dir, cache_dir=cache_dir))
    assert "픽 0건" in out and "MISSING 1건" in out
    assert "NOPE" in out and "candles_not_found" in out
    print("✅ cmd_picks: 캐시 없는 종목은 죽지 않고 MISSING으로 보고 OK")


def test_cmd_picks_group_by_conviction():
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "2026-01-01_ch_a.md", "v1",
                             "2026-01-04T20:00:00+09:00", "005930", "KR", "BULLISH", "HIGH")
        _write_summary_file(Path(summaries_dir), "2026-01-02_ch_b.md", "v2",
                             "2026-01-04T20:00:00+09:00", "000660", "KR", "BULLISH", "LOW")
        for sym in ("005930", "000660"):
            cache.save_candles(sym, "1d", _daily_series("2026-01-05", n=25), cache_dir=cache_dir)
        cache.save_candles("KOSPI", "1d",
                            _daily_series("2026-01-05", n=25, start=2000.0, step=5.0), cache_dir=cache_dir)

        out = _capture_stdout(cmd_picks, make_client(),
                               _picks_args(summaries_dir=summaries_dir, cache_dir=cache_dir, group="conviction"))
    assert "conviction=HIGH" in out and "conviction=LOW" in out
    print("✅ cmd_picks: --group conviction 세부 표 출력 OK")


def test_cmd_picks_json_writes_report_file():
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir, \
         tempfile.TemporaryDirectory() as reports_dir:
        _write_summary_file(Path(summaries_dir), "2026-01-01_ch_a.md", "v1",
                             "2026-01-04T20:00:00+09:00", "005930", "KR", "BULLISH", "HIGH")
        cache.save_candles("005930", "1d", _daily_series("2026-01-05", n=25), cache_dir=cache_dir)
        cache.save_candles("KOSPI", "1d",
                            _daily_series("2026-01-05", n=25, start=2000.0, step=5.0), cache_dir=cache_dir)

        _capture_stdout(cmd_picks, make_client(), _picks_args(
            summaries_dir=summaries_dir, cache_dir=cache_dir, json=True, reports_dir=reports_dir,
        ))
        out_files = list(Path(reports_dir).glob("picks_*.json"))
        assert len(out_files) == 1
        payload = json.loads(out_files[0].read_text(encoding="utf-8"))
    assert payload["pick_count"] == 1
    assert payload["picks"][0]["symbol"] == "005930"
    assert "5" in payload["aggregate"]
    print("✅ cmd_picks --json: reports/picks_{날짜}.json 저장 OK")


def test_compare_strategy_to_hold_computes_mdd_comparison():
    bars = _noisy_bars(n=60, seed=3)
    index_bars = _noisy_bars(n=60, seed=9)
    summary = _make_summary("2025-12-31T00:00:00+09:00", [])
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    pick = picks.evaluate_pick(summary, mention, bars)
    picks.attach_benchmark(pick, index_bars)

    cmp = picks.compare_strategy_to_hold(pick, bars, index_bars, "vote")
    assert cmp["hold"] is not None and cmp["strategy"] is not None and cmp["index_hold"] is not None
    assert cmp["mdd_improved"] in (True, False)
    print("✅ compare_strategy_to_hold: 단순보유/vote전략/지수보유 3열 + MDD비교 플래그 OK")


def test_compare_strategy_to_hold_none_when_insufficient_data():
    bars = _noisy_bars(n=60, seed=3)  # combo 기본 ma_filter=200 이라 60개론 부족
    summary = _make_summary("2025-12-31T00:00:00+09:00", [])
    mention = summaries.Mention(symbol="TEST", name="테스트", market="KR",
                                 stance="BULLISH", conviction="HIGH", quote="q")
    pick = picks.evaluate_pick(summary, mention, bars)
    cmp = picks.compare_strategy_to_hold(pick, bars, None, "combo")
    assert cmp["strategy"] is None
    assert cmp["mdd_improved"] is None
    print("✅ compare_strategy_to_hold: 전략 최소 캔들 수 미달이면 None(데이터부족) 처리 OK")


def test_cmd_picks_strategy_prints_comparison_table():
    bars = _noisy_bars(n=60, seed=3)
    index_bars = _noisy_bars(n=60, seed=9)
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "s.md", "v1", "2025-12-31T00:00:00+09:00",
                             "005930", "KR", "BULLISH", "HIGH")
        cache.save_candles("005930", "1d", bars, cache_dir=cache_dir)
        cache.save_candles("KOSPI", "1d", index_bars, cache_dir=cache_dir)
        out = _capture_stdout(cmd_picks_strategy, make_client(), SimpleNamespace(
            strategy="vote", summaries_dir=summaries_dir, cache_dir=cache_dir,
        ))
    assert "005930" in out
    assert "MDD 개선" in out
    print("✅ cmd_picks_strategy: 단순보유 vs vote전략 vs 지수보유 비교표 출력 OK")


def test_cmd_picks_strategy_reports_insufficient_data_for_combo():
    bars = _noisy_bars(n=60, seed=3)
    with tempfile.TemporaryDirectory() as summaries_dir, tempfile.TemporaryDirectory() as cache_dir:
        _write_summary_file(Path(summaries_dir), "s.md", "v1", "2025-12-31T00:00:00+09:00",
                             "005930", "KR", "BULLISH", "HIGH")
        cache.save_candles("005930", "1d", bars, cache_dir=cache_dir)
        out = _capture_stdout(cmd_picks_strategy, make_client(), SimpleNamespace(
            strategy="combo", summaries_dir=summaries_dir, cache_dir=cache_dir,
        ))
    assert "데이터 부족" in out
    print("✅ cmd_picks_strategy: combo처럼 캔들이 부족한 전략은 죽지 않고 데이터부족 보고 OK")


def test_cmd_fetch_without_flag_errors_gracefully():
    c = make_client()
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        cmd_fetch(c, SimpleNamespace(from_summaries=False))
    assert "--from-summaries" in buf.getvalue()
    print("✅ cmd_fetch: --from-summaries 없이 호출하면 에러 메시지만 출력 OK")


if __name__ == "__main__":
    test_token_and_prices()
    test_429_retry_and_candles()
    test_401_reauth()
    test_accounts_and_holdings()
    test_sma()
    test_ma_crossover_round_trip()
    test_ma_crossover_fees_and_slippage_reduce_return()
    test_ma_crossover_position_pct_partial_invest()
    test_ma_crossover_metrics()
    test_ma_crossover_stop_loss_labels_exit_reason()
    test_ma_crossover_take_profit_locks_in_gains()
    test_buy_and_hold_benchmark()
    test_buy_and_hold_charges_round_trip_costs()
    test_signal_exit_updates_same_bar_equity()
    test_ma_signals_execute_at_next_open()
    test_optimize_ma_crossover()
    test_ma_crossover_dedupes_duplicate_timestamps()
    test_split_train_test()
    test_split_train_test_dedupes_boundary()
    test_walk_forward_validate()
    test_rsi()
    test_ibs_value()
    test_run_ibs_mean_reversion()
    test_run_volatility_breakout_no_lookahead()
    test_run_trend_meanrev_combo()
    test_strategy_registry()
    test_run_rule_strategy_entry_exit_by_trend_and_max_hold()
    test_run_rule_strategy_unsupported_kind_raises()
    test_run_rule_strategy_missing_params_raises()
    test_cmd_backtest_rule_strategy_looks_up_and_runs()
    test_cmd_backtest_rule_not_found_errors_gracefully()
    test_ema_macd()
    test_atr()
    test_donchian_no_lookahead()
    test_voting_requires_majority()
    test_run_portfolio()
    test_portfolio_propagates_costs()
    test_rolling_indicators()
    test_evaluate_strategy_windows()
    test_optimize_ma_crossover_robust()
    test_regime_filter_blocks_buy()
    test_order_quantity_or_amount_validation()
    test_order_mutations_blocked_by_default()
    test_order_create_and_buying_power()
    test_order_mutations_are_not_retried()
    test_cancel_requires_live_and_confirmation()
    test_cmd_backtest_ma_and_portfolio_output()
    test_cmd_backtest_unsupported_regime_strategy_warns_and_continues()
    test_cmd_compare_lists_all_strategies()
    test_cmd_optimize_plain_and_robust()
    test_cmd_validate_walk_forward_output()
    test_cmd_stresstest_output()
    test_cmd_signal_output()
    test_cmd_trade_dry_run_does_not_order()
    test_preview_market_order()
    test_ws_subscribe_unsubscribe_state()
    test_ws_payload_is_declarative_full_list()
    test_ws_run_requires_at_least_one_subscription()
    test_ws_dispatch_calls_sync_and_async_callbacks()
    test_ws_dispatch_handles_error_frame_and_bad_json()
    test_offline_evaluation_fixture()
    test_summary_parser()
    test_summary_parser_skips_file_missing_required_key()
    test_summary_parser_skips_invalid_mention_keeps_others()
    test_load_summaries_ignores_underscore_and_broken_files()
    test_cache_load_reads_existing_file_without_client()
    test_cache_load_fetches_and_saves_when_missing()
    test_cache_load_raises_on_insufficient_candles()
    test_cache_load_refresh_forces_refetch()
    test_fetch_symbols_skips_cached_and_sleeps_between_network_calls()
    test_get_all_stocks_calls_correct_endpoint_and_validates_market()
    test_cache_load_all_stocks_aggregates_markets_and_tags_market_field()
    test_cache_load_all_stocks_refreshes_after_max_age()
    test_cache_search_stocks_ranks_symbol_then_name_then_contains()
    test_cache_search_stocks_matches_symbol_case_insensitively()
    test_cache_search_stocks_blank_query_returns_empty_without_loading()
    test_cmd_fetch_from_summaries_collects_all_mentioned_symbols()
    test_compare_strategy_to_hold_computes_mdd_comparison()
    test_compare_strategy_to_hold_none_when_insufficient_data()
    test_cmd_picks_strategy_prints_comparison_table()
    test_cmd_picks_strategy_reports_insufficient_data_for_combo()
    test_cmd_fetch_without_flag_errors_gracefully()
    test_entry_next_trading_day()
    test_entry_skips_holiday()
    test_entry_excludes_exact_timestamp_match()
    test_entry_returns_none_when_no_future_candle()
    test_entry_candle_sorts_unordered_input()
    test_evaluate_pick_computes_holding_returns_and_mfe_mae()
    test_evaluate_pick_missing_when_no_candles()
    test_evaluate_pick_missing_when_no_entry_after_published()
    test_evaluate_picks_skips_mention_only_and_collects_missing()
    test_attach_benchmark_computes_alpha_for_kr()
    test_attach_benchmark_computes_alpha_for_us_using_qqq_proxy()
    test_attach_benchmark_none_when_index_data_missing()
    test_evaluate_picks_with_index_benchmark_end_to_end()
    test_evaluate_picks_without_index_param_stays_backward_compatible()
    test_apply_costs_zero_cost_matches_raw_return()
    test_apply_costs_matches_manual_round_trip_formula()
    test_sanity_guard_flags_small_sample()
    test_sanity_guard_flags_high_win_rate_and_all_positive_alpha()
    test_sanity_guard_flags_annualized_over_100()
    test_directional_alpha_flips_sign_for_bearish()
    test_aggregate_by_horizon_win_rate_uses_directional_alpha()
    test_sanity_guard_no_warnings_for_healthy_sample()
    test_evaluate_pick_flags_post_hoc_summary()
    test_quality_labels_flags_coverage_post_hoc_and_sample()
    test_cmd_picks_end_to_end_table_and_summary()
    test_cmd_picks_prints_quality_labels_with_coverage_pct()
    test_cmd_picks_reports_missing_symbol_without_crashing()
    test_cmd_picks_group_by_conviction()
    test_cmd_picks_json_writes_report_file()
    print("\n모든 mock 테스트 통과 🎉")
