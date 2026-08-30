#!/usr/bin/env python3
"""토스증권 Open API 1~4단계: 시세·계좌 조회 + 백테스팅 + 수동 확인 매매 CLI.

사용법:
    python main.py token                      # 토큰 발급 테스트
    python main.py price 005930 AAPL          # 현재가 (여러 종목 가능)
    python main.py candles 005930             # 일봉 100개
    python main.py candles AAPL -i 1m -n 30   # 분봉 30개
    python main.py accounts                   # 내 계좌 목록 + accountSeq 확인
    python main.py holdings                   # 보유 종목 + 손익 (.env 의 TOSS_ACCOUNT_SEQ 필요)
    python main.py backtest 005930            # MA(5,20) 크로스 전략 백테스트 (일봉 300개)
    python main.py backtest AAPL -s 10 -l 60 -n 500
    python main.py backtest 005930 --fee-bps 5 --slippage-bps 5 --position-pct 0.5
    python main.py backtest 005930 --stop-loss 5 --take-profit 10  # 손절/익절 라인 적용
    python main.py optimize 005930            # MA(short,long) 조합 그리드서치, 상위 10개 출력
    python main.py optimize AAPL --metric sharpe_ratio --top 5
    python main.py validate 005930           # 학습 70%/검증 30%로 나눠 과최적화 여부 점검
    python main.py backtest 005930 --strategy ibs     # IBS 평균회귀
    python main.py backtest 005930 --strategy combo   # 추세필터+RSI(2)+IBS 콤보
    python main.py backtest 005930 --strategy vbo -k 0.6  # 변동성 돌파
    python main.py compare 005930            # ma/ibs/combo/vbo + 바이앤홀드 성과 한 번에 비교
    python main.py stresstest 005930         # 1년 구간을 반년씩 밀어가며 전략별 일관성 진단
    python main.py stresstest 005930 --window-days 126 --step-days 63

    ── 4단계: 수동 확인 매매 (계좌 지정 필요) ──
    python main.py signal 005930               # 지금 MA 크로스 신호가 있는지만 확인 (주문 없음)
    python main.py buying-power                # 매수가능금액 (KRW/USD) 조회
    python main.py sellable 005930             # 매도가능수량 조회
    python main.py trade 005930 buy            # 매수 미리보기만 (기본은 dry-run, 주문 안 나감)
    python main.py trade 005930 buy --live     # 실제 매수 (y/n 확인 후 시장가 주문)
    python main.py trade 005930 sell --live    # 보유 전량 시장가 매도 (y/n 확인)
    python main.py orders                      # 최근 주문 내역
    python main.py orders <orderId>             # 주문 상세
    python main.py cancel <orderId>              # 주문 취소

    ── 5단계: 실시간 체결/호가 스트림 (Ctrl+C 로 종료) ──
    python main.py watch 005930 AAPL            # 체결가 실시간 스트림
    python main.py watch 005930 --orderbook     # 호가까지 함께 구독

    ── 6단계: 유튜브 요약본 기반 백테스트 (docs/youtube-backtest-spec.md) ──
    python main.py fetch --from-summaries        # summaries/ 에 등장한 모든 종목 캔들 캐시 수집
    python main.py fetch --from-summaries --refresh   # 캐시 무시하고 강제로 다시 수집
    python main.py picks                          # 픽 이벤트 스터디 리포트 (+5/20/60/120거래일)
    python main.py picks --horizon 20,60,120 --group conviction
    python main.py picks --json                   # reports/picks_{YYYYMMDD}.json 저장
    python main.py backtest 005930 --strategy rule:rsi2-200ma   # 영상 매매 규칙 단독 백테스트
    python main.py picks-strategy --strategy vote   # 픽 단순보유 vs vote전략 vs 지수보유 (MDD 비교)
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import sys
from datetime import date
from pathlib import Path

from toss import TossClient, market, account, backtest, cache, order, picks, summaries
from toss.ws import TossStream


def cmd_token(client: TossClient, _args) -> None:
    token = client.tokens.get_token()
    print(f"✅ 토큰 발급 성공: {token[:16]}... (전체 {len(token)}자)")


def cmd_price(client: TossClient, args) -> None:
    rows = market.get_prices(client, args.symbols)
    if not rows:
        print("결과가 없어요. 종목 코드를 확인해 주세요.")
        return
    print(f"{'종목':<10} {'현재가':>15} {'통화':>5}  시각")
    print("-" * 55)
    for r in rows:
        price = r.get("lastPrice")
        price_s = f"{float(price):,.2f}" if price is not None else "-"
        print(f"{r.get('symbol', '-'):<10} {price_s:>15} "
              f"{str(r.get('currency', '-')):>5}  {r.get('timestamp', '-')}")


def cmd_candles(client: TossClient, args) -> None:
    page = market.get_candles(client, args.symbol, args.interval, args.count)
    candles = page.get("candles", [])
    if not candles:
        print("캔들 데이터가 없어요.")
        return
    print(f"{args.symbol} {args.interval} 캔들 {len(candles)}개")
    print(f"{'시각':<26} {'시가':>12} {'고가':>12} {'저가':>12} {'종가':>12} {'거래량':>14}")
    print("-" * 95)
    for c in candles:
        print(f"{str(c.get('timestamp', '-')):<26} "
              f"{_num(c.get('openPrice')):>12} {_num(c.get('highPrice')):>12} "
              f"{_num(c.get('lowPrice')):>12} {_num(c.get('closePrice')):>12} "
              f"{_num(c.get('volume')):>14}")
    if page.get("nextBefore"):
        print(f"\n(더 과거 데이터: before={page['nextBefore']})")


def _num(v) -> str:
    try:
        return f"{float(v):,.2f}"
    except (TypeError, ValueError):
        return "-"


def cmd_accounts(client: TossClient, _args) -> None:
    rows = account.get_accounts(client)
    if not rows:
        print("연결된 계좌가 없어요.")
        return
    print(f"{'계좌번호':<16} {'accountSeq':>12}  계좌유형")
    print("-" * 45)
    for r in rows:
        print(f"{r.get('accountNo', '-'):<16} {r.get('accountSeq', '-'):>12}  "
              f"{r.get('accountType', '-')}")
    print("\n💡 위 accountSeq 값을 .env 의 TOSS_ACCOUNT_SEQ 에 넣으면 "
          "holdings 등 계좌 관련 API를 쓸 수 있어요.")


def cmd_holdings(client: TossClient, args) -> None:
    ov = account.get_holdings(client, args.symbol)
    items = ov.get("items", [])
    pl = ov.get("profitLoss") or {}
    mv = ov.get("marketValue") or {}
    print(f"평가금액: {_num(mv.get('amount'))}   "
          f"손익: {_num(pl.get('amount'))} ({_pct(pl.get('rate'))})")
    if not items:
        print("보유 종목이 없어요.")
        return
    print("-" * 90)
    print(f"{'종목':<8} {'종목명':<14} {'수량':>10} {'현재가':>12} {'평단가':>12} {'손익률':>8}")
    print("-" * 90)
    for it in items:
        item_pl = it.get("profitLoss") or {}
        print(f"{it.get('symbol', '-'):<8} {str(it.get('name', '-'))[:14]:<14} "
              f"{_num(it.get('quantity')):>10} {_num(it.get('lastPrice')):>12} "
              f"{_num(it.get('averagePurchasePrice')):>12} {_pct(item_pl.get('rate')):>8}")


def _pct(v) -> str:
    try:
        return f"{float(v) * 100:+.2f}%"
    except (TypeError, ValueError):
        return "-"


# 200일선 등 장기 지표를 쓰는 전략은 데이터가 부족하면 무의미해서 수집량을 자동 상향한다.
STRATEGY_MIN_COUNT = {"combo": 400, "vote": 400, "portfolio": 400}


def _parse_allocations(raw: str) -> dict[str, float]:
    """"combo:0.5,vote:0.5" 형식 문자열을 {"combo":0.5,"vote":0.5} 로 파싱."""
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


def _strategy_kwargs(strategy: str, args) -> dict:
    common = dict(fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
                  position_pct=args.position_pct)
    if strategy == "portfolio":
        return {**common, "allocations": _parse_allocations(args.allocations)}
    if strategy == "ma":
        return {**common, "short_window": args.short, "long_window": args.long,
                "stop_loss_pct": args.stop_loss, "take_profit_pct": args.take_profit}
    if strategy == "ibs":
        return {**common, "buy_threshold": args.ibs_buy, "sell_threshold": args.ibs_sell}
    if strategy == "combo":
        return {**common, "ma_filter": args.ma_filter, "rsi_period": args.rsi_period,
                "rsi_buy": args.rsi_buy, "rsi_sell": args.rsi_sell,
                "ibs_buy": args.combo_ibs_buy, "max_hold_days": args.max_hold_days,
                "stop_loss_pct": args.combo_stop_loss}
    if strategy == "vbo":
        return {**common, "k": args.k}
    if strategy == "vote":
        return {**common, "min_votes": args.min_votes,
                "ma_short": args.vote_ma_short, "ma_long": args.vote_ma_long,
                "macd_fast": args.macd_fast, "macd_slow": args.macd_slow,
                "macd_signal": args.macd_signal,
                "donchian_entry": args.donchian_entry, "donchian_exit": args.donchian_exit}
    raise ValueError(f"알 수 없는 전략: {strategy}")


REGIME_SUPPORTED_STRATEGIES = {"ma", "ibs", "combo", "vbo", "vote"}


def cmd_backtest(client: TossClient, args) -> None:
    if args.strategy.startswith("rule:"):
        rule_id = args.strategy.split(":", 1)[1]
        parsed = summaries.load_summaries(args.summaries_dir)
        rule = next((r for s in parsed for r in s.rules if r.id == rule_id), None)
        if rule is None:
            print(f"❌ 오류: {args.summaries_dir}/ 에서 rule id={rule_id!r} 를 찾을 수 없어요.",
                  file=sys.stderr)
            return
        print(f"{args.symbol} 일봉 {args.count}개 수집 중...")
        candles = market.get_all_candles(client, args.symbol, interval="1d", limit=args.count)
        result = backtest.run_rule_strategy(
            args.symbol, candles, rule,
            fee_bps=args.fee_bps, slippage_bps=args.slippage_bps, position_pct=args.position_pct,
        )
        _print_backtest_result(result, len(candles))
        if not args.no_benchmark:
            bench = backtest.run_buy_and_hold(
                args.symbol, candles, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
            )
            diff = result.total_return_pct - bench.total_return_pct
            print(f"\n바이앤홀드 대비: {'+' if diff >= 0 else ''}{diff:.2f}%p "
                  f"(바이앤홀드 {bench.total_return_pct:+.2f}%)")
        return

    if args.strategy not in backtest.STRATEGY_RUNNERS:
        print(f"❌ 오류: 지원하지 않는 --strategy 예요: {args.strategy!r} "
              f"(선택지: {', '.join(backtest.STRATEGY_RUNNERS)}, 또는 rule:{{요약본의 rule id}})",
              file=sys.stderr)
        return

    count = max(args.count, STRATEGY_MIN_COUNT.get(args.strategy, 0))
    if count != args.count:
        print(f"'{args.strategy}' 전략은 장기 지표를 써서 수집량을 {args.count} → {count}로 올려요.")
    print(f"{args.symbol} 일봉 {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)

    runner = backtest.STRATEGY_RUNNERS[args.strategy]
    if args.regime_index:
        if args.strategy not in REGIME_SUPPORTED_STRATEGIES:
            print(f"⚠️  '{args.strategy}' 전략은 --regime-index 를 지원하지 않아요 "
                  f"(지원: {', '.join(sorted(REGIME_SUPPORTED_STRATEGIES))}). 필터 없이 진행해요.")
        else:
            print(f"지수 {args.regime_index} 캔들 수집 중... (레짐 필터, MA{args.regime_ma_period})")
            index_candles = market.get_all_index_candles(
                client, args.regime_index, interval="1d",
                limit=max(count, args.regime_ma_period + 50),
            )
            runner = backtest.apply_index_regime_filter(
                runner, index_candles, ma_period=args.regime_ma_period,
            )

    result = runner(args.symbol, candles, **_strategy_kwargs(args.strategy, args))
    _print_backtest_result(result, len(candles))

    if not args.no_benchmark:
        bench = backtest.run_buy_and_hold(
            args.symbol, candles, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
        )
        diff = result.total_return_pct - bench.total_return_pct
        print(f"\n바이앤홀드 대비: {'+' if diff >= 0 else ''}{diff:.2f}%p "
              f"(바이앤홀드 {bench.total_return_pct:+.2f}%)")

    if args.fee_bps == 0 and args.slippage_bps == 0:
        print("\n⚠️  단순 시뮬레이션이에요 (수수료·세금·슬리피지 미반영, "
              "--fee-bps/--slippage-bps 로 반영 가능). "
              "실전 적용 전 반드시 다른 종목/구간으로도 검증하세요.")
    else:
        print("\n⚠️  국내 매도세 등 세금은 여전히 미반영이에요. "
              "실전 적용 전 반드시 다른 종목/구간으로도 검증하세요.")


def _print_backtest_result(result: backtest.BacktestResult, candle_count: int) -> None:
    label = backtest.STRATEGY_LABELS.get(result.strategy, result.strategy)
    header = f"{label} MA({result.short_window},{result.long_window})" \
        if result.strategy == "ma" else label
    print(f"\n=== {result.symbol} {header} 백테스트 ===")
    print(f"기간: {len(result.equity_curve)}거래일 (수집된 캔들 {candle_count}개)")
    print(f"총 수익률   : {result.total_return_pct:+.2f}%")
    if result.cagr_pct is not None:
        print(f"연환산(CAGR): {result.cagr_pct:+.2f}%")
    print(f"최대 낙폭   : -{result.max_drawdown_pct:.2f}%")
    if result.sharpe_ratio is not None:
        print(f"샤프비율    : {result.sharpe_ratio:.2f}")
    closed = result.closed_trades
    print(f"거래 횟수   : {len(closed)}회 (미청산 {len(result.trades) - len(closed)}건)")
    if result.win_rate_pct is not None:
        print(f"승률        : {result.win_rate_pct:.1f}%")
    if result.profit_factor is not None:
        print(f"손익비(PF)  : {result.profit_factor:.2f}")
    if result.avg_win_pct is not None:
        print(f"평균 수익거래: {result.avg_win_pct:+.2f}%")
    if result.avg_loss_pct is not None:
        print(f"평균 손실거래: {result.avg_loss_pct:+.2f}%")
    if result.correlations:
        pairs = ", ".join(f"{k}={v:+.2f}" for k, v in result.correlations.items())
        print(f"구성전략 상관계수: {pairs}")

    if closed:
        print("\n최근 거래 내역:")
        print(f"{'진입시각':<26} {'진입가':>12} {'청산시각':<26} {'청산가':>12} {'수익률':>8}")
        print("-" * 90)
        for t in closed[-10:]:
            print(f"{t.entry_time:<26} {t.entry_price:>12,.2f} "
                  f"{t.exit_time:<26} {t.exit_price:>12,.2f} {t.return_pct:>+7.2f}%")


def cmd_compare(client: TossClient, args) -> None:
    count = max(args.count, max(STRATEGY_MIN_COUNT.values()))
    print(f"{args.symbol} 일봉 {count}개 수집 중... (모든 전략 비교)")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)

    print(f"\n=== {args.symbol} 전략 비교 (캔들 {len(candles)}개) ===")
    print(f"{'전략':<28} {'수익률':>10} {'MDD':>8} {'거래수':>6} {'승률':>8}")
    print("-" * 66)
    bench = backtest.run_buy_and_hold(args.symbol, candles)
    print(f"{'바이앤홀드(기준선)':<28} {bench.total_return_pct:>9.2f}% "
          f"{bench.max_drawdown_pct:>7.2f}% {'-':>6} {'-':>8}")
    for key, runner in backtest.STRATEGY_RUNNERS.items():
        label = backtest.STRATEGY_LABELS[key]
        try:
            result = runner(args.symbol, candles)
        except ValueError as e:
            print(f"{label:<28} 스킵 ({e})")
            continue
        win_rate = f"{result.win_rate_pct:.1f}%" if result.win_rate_pct is not None else "-"
        print(f"{label:<28} {result.total_return_pct:>9.2f}% {result.max_drawdown_pct:>7.2f}% "
              f"{len(result.closed_trades):>6} {win_rate:>8}")

    print("\n⚠️  각 전략 기본 파라미터 기준이에요. 실전 적용 전 --strategy 옵션으로 개별 검증하세요.")


def cmd_optimize(client: TossClient, args) -> None:
    if args.robust:
        cmd_optimize_robust(client, args)
        return

    print(f"{args.symbol} 일봉 {args.count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=args.count)
    print(f"MA(short,long) 조합 탐색 중... (short {args.short_min}~{args.short_max}, "
          f"long {args.long_min}~{args.long_max}, 기준 {args.metric})")
    ranked = backtest.optimize_ma_crossover(
        args.symbol, candles,
        short_windows=list(range(args.short_min, args.short_max + 1, args.step)),
        long_windows=list(range(args.long_min, args.long_max + 1, args.step)),
        metric=args.metric,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
    )
    if not ranked:
        print("유효한 (short, long) 조합이 없어요 (short < long 조건을 만족하는 조합이 없음).")
        return

    print(f"\n=== 상위 {min(args.top, len(ranked))}개 조합 (기준: {args.metric}) ===")
    print(f"{'순위':<4} {'short':>6} {'long':>6} {'총수익률':>10} {'MDD':>8} {'샤프':>7} {'거래수':>6}")
    print("-" * 60)
    for rank, (s, l, r) in enumerate(ranked[: args.top], start=1):
        sharpe = f"{r.sharpe_ratio:.2f}" if r.sharpe_ratio is not None else "-"
        print(f"{rank:<4} {s:>6} {l:>6} {r.total_return_pct:>9.2f}% "
              f"{r.max_drawdown_pct:>7.2f}% {sharpe:>7} {len(r.closed_trades):>6}")

    print("\n⚠️  같은 데이터로 고른 최적 파라미터는 과최적화(overfitting) 위험이 있어요. "
          "다른 종목/구간으로 반드시 교차 검증하세요 (validate 명령, --robust 옵션 참고).")


def cmd_optimize_robust(client: TossClient, args) -> None:
    count = max(args.count, args.window_days)
    print(f"{args.symbol} 일봉 {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)
    print(f"{args.window_days}일 구간을 {args.step_days}일씩 밀어가며 MA(short,long) 조합의 "
          f"일관성(기준: {args.robust_metric}) 탐색 중...")
    ranked = backtest.optimize_ma_crossover_robust(
        args.symbol, candles,
        short_windows=list(range(args.short_min, args.short_max + 1, args.step)),
        long_windows=list(range(args.long_min, args.long_max + 1, args.step)),
        window_days=args.window_days, step_days=args.step_days,
        metric=args.robust_metric,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
    )
    if not ranked:
        print("유효한 (short, long) 조합이 없어요 (구간 워밍업을 채운 조합이 없을 수 있어요).")
        return

    print(f"\n=== 상위 {min(args.top, len(ranked))}개 조합 — 롤링 구간 일관성 "
          f"(기준: {args.robust_metric}) ===")
    print(f"{'순위':<4} {'short':>6} {'long':>6} {'평균':>8} {'승률':>7} "
          f"{'최악':>8} {'최악MDD':>8} {'구간수':>6}")
    print("-" * 62)
    for rank, r in enumerate(ranked[: args.top], start=1):
        print(f"{rank:<4} {r['short_window']:>6} {r['long_window']:>6} "
              f"{r['mean_return_pct']:>7.2f}% {r['win_rate_pct']:>6.1f}% "
              f"{r['worst_return_pct']:>7.2f}% {r['worst_mdd_pct']:>7.2f}% "
              f"{r['windows_evaluated']:>6}")

    print("\n💡 전체 기간 단일 수익률이 아니라 여러 겹치는 구간에서의 승률/평균을 기준으로 "
          "고른 조합이라 optimize(비-robust)보다 과최적화에 덜 취약해요. 그래도 같은 종목의 "
          "겹치는 과거 구간이라 완전히 독립적인 검증은 아니에요.")


def cmd_validate(client: TossClient, args) -> None:
    print(f"{args.symbol} 일봉 {args.count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=args.count)
    print(f"학습 {args.train_ratio:.0%} / 검증 {1 - args.train_ratio:.0%} 로 나눠 "
          f"학습 구간에서 최적 파라미터를 고른 뒤 검증 구간에서 재검증 중...")
    out = backtest.walk_forward_validate(
        args.symbol, candles, train_ratio=args.train_ratio,
        short_windows=list(range(args.short_min, args.short_max + 1, args.step)),
        long_windows=list(range(args.long_min, args.long_max + 1, args.step)),
        metric=args.metric,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
    )
    train, test = out["train_result"], out["test_result"]
    print(f"\n선택된 파라미터: MA({out['short_window']},{out['long_window']}) "
          f"(학습 구간 기준 {args.metric} 최고)")
    print(f"{'구간':<8} {'총수익률':>10} {'MDD':>8} {'샤프':>7} {'거래수':>6}")
    print("-" * 45)
    train_sharpe = f"{train.sharpe_ratio:.2f}" if train.sharpe_ratio is not None else "-"
    print(f"{'학습':<8} {train.total_return_pct:>9.2f}% {train.max_drawdown_pct:>7.2f}% "
          f"{train_sharpe:>7} {len(train.closed_trades):>6}")
    if test is not None:
        test_sharpe = f"{test.sharpe_ratio:.2f}" if test.sharpe_ratio is not None else "-"
        print(f"{'검증':<8} {test.total_return_pct:>9.2f}% {test.max_drawdown_pct:>7.2f}% "
              f"{test_sharpe:>7} {len(test.closed_trades):>6}")
        if test.total_return_pct < train.total_return_pct * 0.5:
            print("\n⚠️  검증 구간 성과가 학습 구간보다 많이 낮아요 — 과최적화 신호일 수 있어요. "
                  "이 파라미터를 실전에 그대로 쓰지 마세요.")
    else:
        print("검증     캔들 부족으로 계산 불가 (--count 를 늘려보세요)")


def cmd_stresstest(client: TossClient, args) -> None:
    count = max(args.count, max(STRATEGY_MIN_COUNT.values()), args.window_days)
    print(f"{args.symbol} 일봉 {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)
    print(f"{args.window_days}일 구간을 {args.step_days}일씩 밀어가며 전략별 일관성 진단 중...")
    out = backtest.evaluate_strategy_windows(
        args.symbol, candles, window_days=args.window_days, step_days=args.step_days,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
    )

    print(f"\n=== {args.symbol} 롤링 구간 스트레스 테스트 (구간 {out['windows_used']}개, "
          f"수수료+슬리피지 편도 {args.fee_bps}bp+{args.slippage_bps}bp) ===")
    print(f"{'전략':<28} {'평균':>8} {'중앙값':>8} {'최악':>8} {'최선':>8} "
          f"{'승률':>7} {'최악MDD':>8} {'거래수':>6}")
    print("-" * 92)
    for key, res in out["results"].items():
        label = backtest.STRATEGY_LABELS.get(key, key)
        if "error" in res:
            print(f"{label:<28} 스킵 ({res['error']}, {res['skipped']}개 구간)")
            continue
        print(f"{label:<28} {res['mean_return_pct']:>7.2f}% {res['median_return_pct']:>7.2f}% "
              f"{res['worst_return_pct']:>7.2f}% {res['best_return_pct']:>7.2f}% "
              f"{res['win_rate_pct']:>6.1f}% {res['worst_mdd_pct']:>7.2f}% "
              f"{res['total_trades']:>6}")

    print("\n⚠️  같은 종목의 겹치는 과거 구간들이라 서로 완전히 독립적인 검증은 아니에요. "
          "승률이 낮거나 최악구간 손실이 크면 그 전략은 이 종목에서 일관성이 부족하다는 신호예요.")


def cmd_signal(client: TossClient, args) -> None:
    candles = market.get_all_candles(client, args.symbol, interval="1d",
                                     limit=max(args.long * 3, 100))
    sig = backtest.latest_signal(candles, args.short, args.long)
    icon = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⚪"}[sig]
    print(f"{icon} {args.symbol} MA({args.short},{args.long}) 현재 신호: {sig}")
    if sig != "HOLD":
        print(f"→ 실제로 매매하려면: python main.py trade {args.symbol} "
              f"{'buy' if sig == 'BUY' else 'sell'} --live")


def cmd_buying_power(client: TossClient, _args) -> None:
    krw = order.get_buying_power(client, "KRW")
    usd = order.get_buying_power(client, "USD")
    print(f"매수가능금액 (KRW): {krw:,.0f}원")
    print(f"매수가능금액 (USD): ${usd:,.2f}")


def cmd_sellable(client: TossClient, args) -> None:
    qty = order.get_sellable_quantity(client, args.symbol)
    print(f"{args.symbol} 매도가능수량: {qty:,g}주")


def cmd_trade(client: TossClient, args) -> None:
    symbol, side = args.symbol, args.side.upper()

    preview = order.preview_market_order(client, symbol, side)
    if side == "SELL" and preview["quantity"] == 0:
        print(f"{symbol} {preview['note']}")
        return
    if preview["buying_power"] is not None:
        bp_str = (f"{preview['buying_power']:,.0f}원" if preview["buying_power_currency"] == "KRW"
                  else f"${preview['buying_power']:,.2f}")
        print(f"[미리보기] {preview['note']} (매수가능금액 {bp_str})")
    else:
        print(f"[미리보기] {preview['note']}")
    order_kwargs = (
        {"quantity": preview["quantity"]} if preview["quantity"] is not None
        else {"order_amount": preview["order_amount"]}
    )

    if not args.live:
        print("\n💡 지금은 dry-run이에요 (실제 주문 안 나감). "
              "실제로 주문하려면 `--live` 옵션을 추가하세요.")
        return

    print("\n⚠️  이 주문은 실제 계좌에서 실제 돈으로 체결돼요.")
    answer = input("정말 주문할까요? (y/n): ").strip().lower()
    if answer != "y":
        print("취소했어요.")
        return

    result = order.create_market_order(
        client, symbol, side, live_confirmed=True, **order_kwargs,
    )
    print(f"✅ 주문 접수 완료: orderId={result.get('orderId')}")
    print("체결 여부는 `python main.py orders <orderId>` 로 확인하세요.")


def cmd_orders(client: TossClient, args) -> None:
    if args.order_id:
        o = order.get_order(client, args.order_id)
        print(o)
        return
    rows = order.get_orders(client)
    if not rows:
        print("주문 내역이 없어요.")
        return
    for o in rows:
        print(o)


def cmd_cancel(client: TossClient, args) -> None:
    if not args.live:
        print("💡 지금은 dry-run이에요 (취소 요청 안 나감). "
              "실제로 취소하려면 `--live` 옵션을 추가하세요.")
        return

    print("⚠️  실제 계좌의 주문을 취소합니다.")
    answer = input("정말 취소할까요? (y/n): ").strip().lower()
    if answer != "y":
        print("취소 요청을 보내지 않았어요.")
        return

    result = order.cancel_order(client, args.order_id, live_confirmed=True)
    print(f"✅ 취소 요청 완료: {result}")


def _print_ws_message(data: dict) -> None:
    msg_type = data.get("type")
    if msg_type == "subscriptions":
        print(f"📡 구독 확인: {data.get('subscriptions', data)}")
    elif msg_type == "error":
        err = data.get("error", {})
        print(f"❌ 서버 에러: {err.get('code')} {err.get('message')}")
    elif msg_type == "pong":
        pass  # 조용히 무시 (연결 유지 확인용)
    elif msg_type in ("trade:kr", "trade:us"):
        d = data.get("data", data)
        print(f"💹 {d.get('code', '?')} 체결가 {d.get('price', '?')} "
              f"수량 {d.get('volume', d.get('quantity', '?'))}")
    elif msg_type in ("orderbook:kr", "orderbook:us"):
        d = data.get("data", data)
        print(f"📊 {d.get('code', '?')} 호가 업데이트")
    else:
        print(data)


def cmd_watch(client: TossClient, args) -> None:
    stream = TossStream(client, on_message=_print_ws_message)
    for symbol in args.symbols:
        channel = "trade:kr" if order.is_kr_symbol(symbol) else "trade:us"
        stream.subscribe(channel, [symbol])
        if args.orderbook:
            ob_channel = "orderbook:kr" if order.is_kr_symbol(symbol) else "orderbook:us"
            stream.subscribe(ob_channel, [symbol])

    print(f"📡 구독 시작: {stream.subscriptions} (Ctrl+C 로 종료)")
    try:
        asyncio.run(stream.run())
    except KeyboardInterrupt:
        print("\n종료할게요.")


def cmd_fetch(client: TossClient, args) -> None:
    if not args.from_summaries:
        print("❌ 오류: --from-summaries 플래그가 필요해요 (다른 수집 방식은 아직 없어요).",
              file=sys.stderr)
        return

    parsed = summaries.load_summaries(args.summaries_dir)
    if not parsed:
        print(f"{args.summaries_dir}/ 에 유효한 요약본이 없어요.")
        return

    symbols: set[str] = set()
    for s in parsed:
        for m in s.mentions:
            symbols.add(m.symbol)
    ordered = sorted(symbols)

    print(f"요약본 {len(parsed)}개에서 종목 {len(ordered)}개 발견: {', '.join(ordered)}")
    counts = cache.fetch_symbols(
        client, ordered, need=args.count, refresh=args.refresh, cache_dir=args.cache_dir,
    )
    for symbol in ordered:
        n = counts[symbol]
        print(f"  ✅ {symbol}: 캔들 {n}개 → {args.cache_dir}/{symbol}_1d.json")


def _load_cached_or_empty(symbol: str, cache_dir: str) -> list[dict]:
    """리포트용: 캐시가 없거나 부족해도 리포트 전체를 중단시키지 않고 빈 리스트로 처리한다
    (해당 종목/지수는 자연히 MissingPick 또는 벤치마크 None으로 반영됨)."""
    try:
        return cache.load_candles(None, symbol, need=1, cache_dir=cache_dir)
    except ValueError:
        return []


def _fmt_pct(v: float | None) -> str:
    return f"{v:+.2f}%" if v is not None else "-"


def _print_picks_table(results: list, horizons: tuple[int, ...]) -> None:
    agg = picks.aggregate_by_horizon(results, horizons)
    print(f"{'지평선':>10s} {'표본':>5s} {'평균':>9s} {'중앙값':>9s} {'비용반영평균':>12s} {'승률(alpha)':>14s}")
    print("-" * 66)
    for h in horizons:
        a = agg[h]
        win = f"{a['win_rate_pct']:.1f}%(n={a['alpha_n']})" if a["win_rate_pct"] is not None else "-"
        print(f"{'+' + str(h) + '거래일':>10s} {a['n']:>5d} {_fmt_pct(a['mean_pct']):>9s} "
              f"{_fmt_pct(a['median_pct']):>9s} {_fmt_pct(a['mean_after_cost_pct']):>12s} {win:>14s}")


def _picks_summary_paragraph(results: list, missing: list, horizons: tuple[int, ...]) -> str:
    agg = picks.aggregate_by_horizon(results, horizons)
    parts = [f"이 채널의 픽 {len(results)}건(매수/회피 합산)을 분석했습니다."]
    for h in horizons:
        a = agg[h]
        if a["n"] == 0:
            continue
        win_s = f"{a['win_rate_pct']:.0f}%(n={a['alpha_n']})" if a["win_rate_pct"] is not None else "계산 불가"
        parts.append(f"+{h}거래일 기준 평균 {a['mean_pct']:+.1f}%(표본 {a['n']}건), 지수 대비 승률 {win_s}.")
    if missing:
        syms = ", ".join(sorted({m.symbol for m in missing}))
        parts.append(f"캔들 데이터가 없어 MISSING 처리된 종목 {len(missing)}건: {syms}.")
    parts.append("표본이 30건 미만이거나 위 sanity guard 경고가 있다면 결론을 내리지 마세요.")
    return " ".join(parts)


def cmd_picks(client: TossClient, args) -> None:
    parsed = summaries.load_summaries(args.summaries_dir)
    if not parsed:
        print(f"{args.summaries_dir}/ 에 유효한 요약본이 없어요.")
        return

    horizons = tuple(sorted(int(h.strip()) for h in args.horizon.split(",") if h.strip()))

    mention_symbols = sorted({m.symbol for s in parsed for m in s.mentions})
    candles_by_symbol = {sym: _load_cached_or_empty(sym, args.cache_dir) for sym in mention_symbols}
    index_candles_by_market = {
        market_code: _load_cached_or_empty(symbol, args.cache_dir)
        for market_code, symbol in picks.BENCHMARK_SYMBOL_BY_MARKET.items()
    }

    results, missing = picks.evaluate_picks(
        parsed, candles_by_symbol, horizons=horizons, index_candles_by_market=index_candles_by_market,
    )
    for r in results:
        picks.apply_costs(r, fee_bps=args.fee_bps, tax_bps=args.tax_bps,
                           slippage_bps=args.slippage_bps, horizons=horizons)

    print(f"=== 유튜브 픽 이벤트 스터디 (요약본 {len(parsed)}개, 픽 {len(results)}건, "
          f"MISSING {len(missing)}건) ===")
    for label in picks.quality_labels(results, coverage_pct=args.coverage_pct):
        print(label)
    print()
    if missing:
        by_reason: dict[str, list[str]] = {}
        for m in missing:
            by_reason.setdefault(m.reason, []).append(m.symbol)
        for reason, syms in by_reason.items():
            print(f"  MISSING({reason}): {', '.join(sorted(set(syms)))}")
    print()

    # 매수(BULLISH)/회피(BEARISH) 픽은 항상 나눠서 보여준다 (§2: BEARISH는 "별도 집계") —
    # 합쳐서 승률을 내면 회피 콜이 적중한 경우(alpha<0)까지 "패배"로 셀 위험이 있다.
    stance_groups = picks.group_picks(results, "stance")
    for stance_label, group_results in stance_groups.items():
        title = "매수(BULLISH)" if stance_label == "BULLISH" else "회피(BEARISH)"
        print(f"--- {title} 픽 (n={len(group_results)}) ---")
        _print_picks_table(group_results, horizons)
        if stance_label == "BEARISH":
            print("  ※ 회피 픽은 alpha(초과수익)가 음수여야 판단이 맞은 것 — "
                  "위 승률은 이미 그렇게 부호 보정된 값입니다.")
        print()

    if args.group and args.group != "stance":
        for label, group_results in picks.group_picks(results, args.group).items():
            print(f"--- {args.group}={label} (n={len(group_results)}) ---")
            _print_picks_table(group_results, horizons)
            print()

    print("--- 전체 합산 (매수+회피 혼합 — 위 stance별 표를 우선 참고하세요) ---")
    _print_picks_table(results, horizons)
    print()

    any_warning = False
    for h in horizons:
        for w in picks.sanity_guard(results, h):
            print(f"[+{h}거래일] {w}")
            any_warning = True
    if not any_warning:
        print("✅ sanity guard 경고 없음.")
    print()

    print(_picks_summary_paragraph(results, missing, horizons))

    if args.json:
        reports_dir = Path(args.reports_dir)
        reports_dir.mkdir(parents=True, exist_ok=True)
        out_path = reports_dir / f"picks_{date.today():%Y%m%d}.json"
        payload = {
            "generated_at": date.today().isoformat(),
            "horizons": list(horizons),
            "cost_bps": {"fee": args.fee_bps, "tax": args.tax_bps, "slippage": args.slippage_bps},
            "summary_count": len(parsed),
            "pick_count": len(results),
            "coverage_pct": args.coverage_pct,
            "quality_labels": picks.quality_labels(results, coverage_pct=args.coverage_pct),
            "missing": [dataclasses.asdict(m) for m in missing],
            "aggregate": {str(h): v for h, v in picks.aggregate_by_horizon(results, horizons).items()},
            "picks": [dataclasses.asdict(r) for r in results],
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n💾 저장: {out_path}")


def cmd_picks_strategy(client: TossClient, args) -> None:
    parsed = summaries.load_summaries(args.summaries_dir)
    if not parsed:
        print(f"{args.summaries_dir}/ 에 유효한 요약본이 없어요.")
        return

    mention_symbols = sorted({m.symbol for s in parsed for m in s.mentions})
    candles_by_symbol = {sym: _load_cached_or_empty(sym, args.cache_dir) for sym in mention_symbols}
    index_candles_by_market = {
        market_code: _load_cached_or_empty(symbol, args.cache_dir)
        for market_code, symbol in picks.BENCHMARK_SYMBOL_BY_MARKET.items()
    }

    results, missing = picks.evaluate_picks(
        parsed, candles_by_symbol, index_candles_by_market=index_candles_by_market,
    )
    label = backtest.STRATEGY_LABELS.get(args.strategy, args.strategy)
    print(f"=== 픽 종목 타이밍전략 비교: 단순보유 vs {label} vs 지수보유 (판정 기준: MDD 감소) ===")
    print(f"{'종목':8s} {'단순%':>8s} {'단순MDD':>9s} {'전략%':>8s} {'전략MDD':>9s} "
          f"{'지수%':>8s} {'MDD개선':>8s}")
    print("-" * 66)

    def f(v: float | None) -> str:
        return f"{v:+.1f}%" if v is not None else "-"

    evaluated = 0
    improved = 0
    for r in results:
        cmp = picks.compare_strategy_to_hold(
            r, candles_by_symbol.get(r.symbol, []), index_candles_by_market.get(r.market), args.strategy,
        )
        hold, strat, idx = cmp["hold"], cmp["strategy"], cmp["index_hold"]
        if hold is None or strat is None:
            print(f"{r.symbol:8s}  데이터 부족 ('{args.strategy}' 전략의 최소 캔들 수 미달)")
            continue
        evaluated += 1
        if cmp["mdd_improved"]:
            improved += 1
        print(f"{r.symbol:8s} {f(hold.total_return_pct):>8s} {f(hold.max_drawdown_pct):>9s} "
              f"{f(strat.total_return_pct):>8s} {f(strat.max_drawdown_pct):>9s} "
              f"{f(idx.total_return_pct) if idx else '-':>8s} "
              f"{'YES' if cmp['mdd_improved'] else 'no':>8s}")

    print()
    if evaluated:
        print(f"MDD 개선 종목: {improved}/{evaluated}건 ({improved / evaluated * 100:.0f}%) "
              "— 판정 기준은 수익률이 아니라 MDD 감소입니다.")
    else:
        print(f"'{args.strategy}' 전략을 적용할 만큼 캔들이 쌓인 종목이 없어요 "
              "(최소 캔들 수 미달 — data/cache를 --refresh 로 더 오래 수집해보세요).")


def main() -> int:
    parser = argparse.ArgumentParser(description="토스증권 Open API 시세 조회")
    parser.add_argument("-v", "--verbose", action="store_true", help="디버그 로그")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("token", help="토큰 발급 테스트")

    p_price = sub.add_parser("price", help="현재가 조회")
    p_price.add_argument("symbols", nargs="+",
                         help="종목 코드 (국내: 005930, 미국: AAPL)")

    p_candles = sub.add_parser("candles", help="캔들 조회")
    p_candles.add_argument("symbol", help="종목 코드")
    p_candles.add_argument("-i", "--interval", default="1d", choices=["1m", "1d"])
    p_candles.add_argument("-n", "--count", type=int, default=100)

    sub.add_parser("accounts", help="내 계좌 목록 조회 (accountSeq 확인용)")

    p_holdings = sub.add_parser("holdings", help="보유 종목 + 손익 조회")
    p_holdings.add_argument("symbol", nargs="?", default=None, help="특정 종목만 필터 (선택)")

    p_bt = sub.add_parser("backtest", help="전략 백테스트 (ma/ibs/combo/vbo)")
    p_bt.add_argument("symbol", help="종목 코드")
    p_bt.add_argument("--strategy", default="ma",
                       help="백테스트할 전략: ma/ibs/combo/vbo/vote/portfolio, "
                            "또는 rule:{요약본 rule id} (기본 ma)")
    p_bt.add_argument("--summaries-dir", default="summaries",
                       help="--strategy rule:{id} 조회용 요약본 디렉터리 (기본 summaries)")
    p_bt.add_argument("-n", "--count", type=int, default=300, help="수집할 일봉 개수 (기본 300)")
    p_bt.add_argument("--fee-bps", type=float, default=0.0,
                       help="매수/매도 편도 수수료 bp, 1bp=0.01%% (기본 0)")
    p_bt.add_argument("--slippage-bps", type=float, default=0.0,
                       help="매수/매도 편도 슬리피지 bp (기본 0)")
    p_bt.add_argument("--position-pct", type=float, default=1.0,
                       help="매수 시 가용 현금 대비 투입 비율, 0~1 (기본 1.0 = 전액매수)")
    p_bt.add_argument("--no-benchmark", action="store_true",
                       help="바이앤홀드 벤치마크 비교를 생략")
    # ma 전용
    p_bt.add_argument("-s", "--short", type=int, default=5, help="[ma] 단기 이평 기간 (기본 5)")
    p_bt.add_argument("-l", "--long", type=int, default=20, help="[ma] 장기 이평 기간 (기본 20)")
    p_bt.add_argument("--stop-loss", type=float, default=None, metavar="PCT",
                       help="[ma] 진입가 대비 이 %% 하락 시 즉시 손절 (예: 5). 기본 미사용")
    p_bt.add_argument("--take-profit", type=float, default=None, metavar="PCT",
                       help="[ma] 진입가 대비 이 %% 상승 시 즉시 익절 (예: 10). 기본 미사용")
    # ibs 전용
    p_bt.add_argument("--ibs-buy", type=float, default=0.2, help="[ibs] 매수 임계값 (기본 0.2)")
    p_bt.add_argument("--ibs-sell", type=float, default=0.8, help="[ibs] 매도 임계값 (기본 0.8)")
    # combo 전용
    p_bt.add_argument("--ma-filter", type=int, default=200, help="[combo] 추세 필터 기간 (기본 200)")
    p_bt.add_argument("--rsi-period", type=int, default=2, help="[combo] RSI 기간 (기본 2)")
    p_bt.add_argument("--rsi-buy", type=float, default=10.0, help="[combo] RSI 매수 임계값 (기본 10)")
    p_bt.add_argument("--rsi-sell", type=float, default=70.0, help="[combo] RSI 매도 임계값 (기본 70)")
    p_bt.add_argument("--combo-ibs-buy", type=float, default=0.2,
                       help="[combo] IBS 확인 임계값 (기본 0.2)")
    p_bt.add_argument("--max-hold-days", type=int, default=5, help="[combo] 최대 보유일수 (기본 5)")
    p_bt.add_argument("--combo-stop-loss", type=float, default=-4.0, metavar="PCT",
                       help="[combo] 손절 기준 %%, 음수로 입력 (기본 -4.0)")
    # vbo 전용
    p_bt.add_argument("-k", type=float, default=0.5, help="[vbo] 변동성 돌파 계수 (기본 0.5)")
    # vote 전용
    p_bt.add_argument("--min-votes", type=int, default=2,
                       help="[vote] 매매에 필요한 과반 투표 수, 1~3 (기본 2)")
    p_bt.add_argument("--vote-ma-short", type=int, default=5, help="[vote] MA 단기 (기본 5)")
    p_bt.add_argument("--vote-ma-long", type=int, default=20, help="[vote] MA 장기 (기본 20)")
    p_bt.add_argument("--macd-fast", type=int, default=12, help="[vote] MACD 단기 (기본 12)")
    p_bt.add_argument("--macd-slow", type=int, default=26, help="[vote] MACD 장기 (기본 26)")
    p_bt.add_argument("--macd-signal", type=int, default=9, help="[vote] MACD 시그널 (기본 9)")
    p_bt.add_argument("--donchian-entry", type=int, default=20,
                       help="[vote] 돈치안 진입 채널 기간 (기본 20)")
    p_bt.add_argument("--donchian-exit", type=int, default=10,
                       help="[vote] 돈치안 이탈 채널 기간 (기본 10)")
    # portfolio 전용
    p_bt.add_argument("--allocations", default="combo:0.5,vote:0.5",
                       help="[portfolio] '전략:비중' 콤마 구분, 합 1.0 (기본 combo:0.5,vote:0.5)")
    # 지수 레짐 필터 (ma/ibs/combo/vbo/vote 전용)
    p_bt.add_argument("--regime-index", default=None, metavar="SYMBOL",
                       help="지수 코드를 주면 그 지수가 이평선 아래인 날엔 신규 매수를 건너뜀 "
                            "(보유분 청산은 그대로 허용). 기본 미사용")
    p_bt.add_argument("--regime-ma-period", type=int, default=200,
                       help="레짐 필터 기준 지수 이평선 기간 (기본 200)")

    p_opt = sub.add_parser("optimize", help="MA(short,long) 파라미터 그리드서치")
    p_opt.add_argument("symbol", help="종목 코드")
    p_opt.add_argument("-n", "--count", type=int, default=300, help="수집할 일봉 개수 (기본 300)")
    p_opt.add_argument("--short-min", type=int, default=3)
    p_opt.add_argument("--short-max", type=int, default=13)
    p_opt.add_argument("--long-min", type=int, default=15)
    p_opt.add_argument("--long-max", type=int, default=60)
    p_opt.add_argument("--step", type=int, default=2, help="탐색 간격 (기본 2)")
    p_opt.add_argument("--metric", default="total_return_pct",
                        choices=["total_return_pct", "sharpe_ratio", "cagr_pct"],
                        help="정렬 기준 (기본 total_return_pct)")
    p_opt.add_argument("--top", type=int, default=10, help="출력할 상위 조합 개수 (기본 10)")
    p_opt.add_argument("--fee-bps", type=float, default=0.0)
    p_opt.add_argument("--slippage-bps", type=float, default=0.0)
    p_opt.add_argument("--robust", action="store_true",
                        help="전체 기간 단일 수익률 대신, 롤링 구간별 승률/평균으로 순위를 매김 "
                             "(과최적화에 덜 취약). --window-days/--step-days/--robust-metric 사용")
    p_opt.add_argument("--window-days", type=int, default=252,
                        help="[--robust] 구간 길이(거래일), 기본 252")
    p_opt.add_argument("--step-days", type=int, default=126,
                        help="[--robust] 이동 간격(거래일), 기본 126")
    p_opt.add_argument("--robust-metric", default="win_rate_pct",
                        choices=["win_rate_pct", "mean_return_pct", "worst_return_pct"],
                        help="[--robust] 정렬 기준 (기본 win_rate_pct)")

    p_val = sub.add_parser("validate", help="학습/검증 구간 분할로 과최적화 여부 점검 (walk-forward)")
    p_val.add_argument("symbol", help="종목 코드")
    p_val.add_argument("-n", "--count", type=int, default=300, help="수집할 일봉 개수 (기본 300)")
    p_val.add_argument("--train-ratio", type=float, default=0.7,
                        help="학습 구간 비율, 0~1 (기본 0.7)")
    p_val.add_argument("--short-min", type=int, default=3)
    p_val.add_argument("--short-max", type=int, default=13)
    p_val.add_argument("--long-min", type=int, default=15)
    p_val.add_argument("--long-max", type=int, default=60)
    p_val.add_argument("--step", type=int, default=2, help="탐색 간격 (기본 2)")
    p_val.add_argument("--metric", default="total_return_pct",
                        choices=["total_return_pct", "sharpe_ratio", "cagr_pct"])
    p_val.add_argument("--fee-bps", type=float, default=0.0)
    p_val.add_argument("--slippage-bps", type=float, default=0.0)

    p_cmp = sub.add_parser("compare", help="전략(ma/ibs/combo/vbo) 성과 한 번에 비교")
    p_cmp.add_argument("symbol", help="종목 코드")
    p_cmp.add_argument("-n", "--count", type=int, default=400,
                        help="수집할 일봉 개수 (기본 400, 장기 지표 전략 감안)")

    p_stress = sub.add_parser("stresstest", help="롤링 구간으로 전략별 일관성 진단")
    p_stress.add_argument("symbol", help="종목 코드")
    p_stress.add_argument("-n", "--count", type=int, default=1000,
                           help="수집할 일봉 개수 (기본 1000)")
    p_stress.add_argument("--window-days", type=int, default=252,
                           help="구간 하나의 길이(거래일), 기본 252(약 1년)")
    p_stress.add_argument("--step-days", type=int, default=126,
                           help="다음 구간으로 밀어가는 간격(거래일), 기본 126(약 반년)")
    p_stress.add_argument("--fee-bps", type=float, default=5.0,
                           help="편도 수수료 bp (기본 5)")
    p_stress.add_argument("--slippage-bps", type=float, default=5.0,
                           help="편도 슬리피지 bp (기본 5)")

    p_sig = sub.add_parser("signal", help="지금 MA 크로스 신호 확인 (주문 없음)")
    p_sig.add_argument("symbol", help="종목 코드")
    p_sig.add_argument("-s", "--short", type=int, default=5)
    p_sig.add_argument("-l", "--long", type=int, default=20)

    sub.add_parser("buying-power", help="매수가능금액(KRW/USD) 조회")

    p_sellable = sub.add_parser("sellable", help="매도가능수량 조회")
    p_sellable.add_argument("symbol", help="종목 코드")

    p_trade = sub.add_parser("trade", help="시장가 매수/매도 (기본 dry-run)")
    p_trade.add_argument("symbol", help="종목 코드")
    p_trade.add_argument("side", choices=["buy", "sell"], help="buy 또는 sell")
    p_trade.add_argument("--live", action="store_true",
                         help="실제 주문 전송 (없으면 미리보기만 하고 끝남)")

    p_orders = sub.add_parser("orders", help="주문 내역 조회")
    p_orders.add_argument("order_id", nargs="?", default=None, help="특정 주문 상세 (선택)")

    p_cancel = sub.add_parser("cancel", help="주문 취소")
    p_cancel.add_argument("order_id", help="취소할 주문 ID")
    p_cancel.add_argument("--live", action="store_true",
                          help="실제 취소 요청 전송 (없으면 요청하지 않고 끝남)")

    p_watch = sub.add_parser("watch", help="실시간 체결/호가 스트림 (Ctrl+C 로 종료)")
    p_watch.add_argument("symbols", nargs="+", help="종목 코드 (여러 개 가능)")
    p_watch.add_argument("--orderbook", action="store_true", help="호가도 함께 구독")

    p_fetch = sub.add_parser("fetch", help="요약본에 등장한 종목 캔들을 캐시에 수집 (로컬 전용)")
    p_fetch.add_argument("--from-summaries", action="store_true",
                          help="summaries/ 안의 모든 종목을 수집 대상으로 삼음")
    p_fetch.add_argument("--refresh", action="store_true",
                          help="캐시 무시하고 강제로 다시 수집")
    p_fetch.add_argument("-n", "--count", type=int, default=800,
                          help="종목별 수집할 일봉 개수 (기본 800)")
    p_fetch.add_argument("--summaries-dir", default="summaries", help="요약본 디렉터리 (기본 summaries)")
    p_fetch.add_argument("--cache-dir", default="data/cache", help="캔들 캐시 디렉터리 (기본 data/cache)")

    p_picks = sub.add_parser("picks", help="유튜브 픽 이벤트 스터디 리포트 (오프라인, 캐시 기반)")
    p_picks.add_argument("--horizon", default="5,20,60,120",
                          help="보유기간(거래일) 콤마구분 (기본 5,20,60,120)")
    p_picks.add_argument("--group", choices=["conviction", "market", "stance", "year"], default=None,
                          help="이 기준별 세부 표도 함께 출력 (기본: 전체 합산만)")
    p_picks.add_argument("--fee-bps", type=float, default=picks.DEFAULT_FEE_BPS,
                          help=f"편도 수수료 bp (기본 {picks.DEFAULT_FEE_BPS})")
    p_picks.add_argument("--tax-bps", type=float, default=picks.DEFAULT_TAX_BPS,
                          help=f"매도세 bp (기본 {picks.DEFAULT_TAX_BPS}, 매도 시에만 적용)")
    p_picks.add_argument("--slippage-bps", type=float, default=picks.DEFAULT_SLIPPAGE_BPS,
                          help=f"편도 슬리피지 bp (기본 {picks.DEFAULT_SLIPPAGE_BPS})")
    p_picks.add_argument("--summaries-dir", default="summaries", help="요약본 디렉터리 (기본 summaries)")
    p_picks.add_argument("--cache-dir", default="data/cache", help="캔들 캐시 디렉터리 (기본 data/cache)")
    p_picks.add_argument("--json", action="store_true",
                          help="reports/picks_{YYYYMMDD}.json 으로도 저장")
    p_picks.add_argument("--reports-dir", default="reports", help="--json 저장 위치 (기본 reports)")
    p_picks.add_argument("--coverage-pct", type=float, default=None,
                          help="대상 기간 채널 영상 수 대비 요약본 비율(%%) — 사람이 직접 확인해 입력 (기본: 미기록)")

    p_ps = sub.add_parser("picks-strategy",
                           help="픽 종목에 타이밍 전략(vote/combo) 적용 시 MDD 개선 여부 비교")
    p_ps.add_argument("--strategy", default="vote", choices=["vote", "combo"],
                       help="적용할 타이밍 전략 (기본 vote)")
    p_ps.add_argument("--summaries-dir", default="summaries", help="요약본 디렉터리 (기본 summaries)")
    p_ps.add_argument("--cache-dir", default="data/cache", help="캔들 캐시 디렉터리 (기본 data/cache)")

    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        client = TossClient()
        {
            "token": cmd_token, "price": cmd_price, "candles": cmd_candles,
            "accounts": cmd_accounts, "holdings": cmd_holdings,
            "backtest": cmd_backtest, "optimize": cmd_optimize, "validate": cmd_validate,
            "compare": cmd_compare, "stresstest": cmd_stresstest, "signal": cmd_signal,
            "buying-power": cmd_buying_power, "sellable": cmd_sellable,
            "trade": cmd_trade, "orders": cmd_orders, "cancel": cmd_cancel,
            "watch": cmd_watch, "fetch": cmd_fetch, "picks": cmd_picks,
            "picks-strategy": cmd_picks_strategy,
        }[args.command](client, args)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"❌ 오류: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
