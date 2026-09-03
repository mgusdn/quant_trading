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
    python main.py backtest 005930 --trailing-stop 3  # 고점 대비 3% 하락 시 즉시 청산
    python main.py backtest AAPL -i 1m -n 5000        # 분봉 백테스트 (연율화 자동 보정)
    python main.py backtest 005930 --json             # 결과를 표 대신 JSON으로 출력
    python main.py backtest 005930 --csv trades.csv    # 거래 내역을 CSV로 저장
    python main.py optimize 005930            # MA(short,long) 조합 그리드서치, 상위 10개 출력
    python main.py optimize AAPL --metric sharpe_ratio --top 5
    python main.py validate 005930           # 학습 70%/검증 30%로 나눠 과최적화 여부 점검
    python main.py backtest 005930 --strategy ibs     # IBS 평균회귀
    python main.py backtest 005930 --strategy combo   # 추세필터+RSI(2)+IBS 콤보
    python main.py backtest 005930 --strategy vbo -k 0.6  # 변동성 돌파
    python main.py compare 005930            # ma/ibs/combo/vbo + 바이앤홀드 성과 한 번에 비교
    python main.py stresstest 005930         # 1년 구간을 반년씩 밀어가며 전략별 일관성 진단
    python main.py stresstest 005930 --window-days 126 --step-days 63
    python main.py screen --watchlist         # 하드코딩 후보군 대신 관심종목(data/watchlist.json) 스크리닝
    python main.py screen --json              # 표 대신 JSON으로 출력(스크립트 후처리용)

    ── 4단계: 수동 확인 매매 (계좌 지정 필요) ──
    python main.py signal 005930               # 지금 MA 크로스 신호가 있는지만 확인 (주문 없음)
    python main.py signal 005930 --telegram    # BUY/SELL 신호일 때 텔레그램으로도 알림
    python main.py buying-power                # 매수가능금액 (KRW/USD) 조회
    python main.py sellable 005930             # 매도가능수량 조회
    python main.py trade 005930 buy            # 매수 미리보기만 (기본은 dry-run, 주문 안 나감)
    python main.py trade 005930 buy --live     # 실제 매수 (y/n 확인 후 시장가 주문)
    python main.py trade 005930 sell --live    # 보유 전량 시장가 매도 (y/n 확인)
    python main.py trade 005930 buy --limit 79000       # 79,000원 지정가 매수 미리보기
    python main.py trade 005930 sell --quantity 3 --live  # 보유 중 3주만 부분 매도
    python main.py trade 005930 buy --live --telegram-confirm  # y/n 대기 중 텔레그램에도 안내
    python main.py orders                      # 최근 주문 내역
    python main.py orders <orderId>             # 주문 상세
    python main.py cancel <orderId>              # 주문 취소

    ── 5단계: 실시간 체결/호가 스트림 (Ctrl+C 로 종료) ──
    python main.py watch 005930 AAPL            # 체결가 실시간 스트림
    python main.py watch 005930 --orderbook     # 호가까지 함께 구독
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import sys

from toss import TossClient, market, account, backtest, order, screen, tax, rebalance, notify_telegram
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


def _tofloat(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmd_tax(client: TossClient, _args) -> None:
    """보유 종목별 "미실현" 손익 기준 절세 참고 정보를 표로 출력한다.

    ⚠️ 완전한 세금 계산이 아니다 — 이 프로젝트는 체결 내역 전체를 저장하지 않아 올해
    이미 실현한 손익 합계를 추적할 방법이 없다. 그래서 올해 실현손익을 0으로 두고
    "지금 이 보유 종목을 팔면 대략 이런 상황"만 toss.tax.suggest_sell_for_tax() 로
    계산한다 — 참고용, 실제 세무 판단은 세무사·국세청(홈택스) 안내를 따를 것.
    종목별 미실현 손익은 quantity/lastPrice/averagePurchasePrice 로 직접 계산한다
    ((현재가 - 평단가) * 수량) — profitLoss.amount 필드 형태가 문서에 불명확해서다.
    """
    ov = account.get_holdings(client)
    items = ov.get("items", [])
    if not items:
        print("보유 종목이 없어요.")
        return

    exchange_rate: float | None = None
    try:
        exchange_rate = market.get_exchange_rate(client)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ 환율 조회 실패({e}) — 해외 종목은 원화 환산 없이 건너뜁니다.")

    print("-" * 100)
    print(f"{'종목':<8} {'종목명':<14} {'통화':<5} {'미실현손익(원화)':>18}  안내")
    print("-" * 100)
    for it in items:
        currency = str(it.get("currency") or "KRW").upper()
        qty = _tofloat(it.get("quantity"))
        last = _tofloat(it.get("lastPrice"))
        avg = _tofloat(it.get("averagePurchasePrice"))
        gain_native = (last - avg) * qty if None not in (qty, last, avg) else None

        if gain_native is None:
            gain_krw = None
        elif currency == "KRW":
            gain_krw = gain_native
        elif exchange_rate is not None:
            gain_krw = gain_native * exchange_rate
        else:
            gain_krw = None

        gain_str = f"{gain_krw:,.0f}원" if gain_krw is not None else "-"
        if gain_krw is not None:
            hint = tax.suggest_sell_for_tax([], gain_krw)["recommendation"]
        else:
            hint = "환율 조회 실패로 계산할 수 없어요."
        print(f"{it.get('symbol', '-'):<8} {str(it.get('name', '-'))[:14]:<14} "
              f"{currency:<5} {gain_str:>18}  {hint}")

    print("\n⚠️ 참고용 계산이에요 — 올해 이미 실현한 손익 합계는 반영하지 못했어요. "
          "실제 세금 판단·신고는 세무사 또는 국세청(홈택스) 안내를 따르세요.")


def _holdings_value_by_symbol(
    items: list[dict], exchange_rate: float | None,
) -> dict[str, float]:
    """보유 종목 리스트를 종목별 평가금액(원화 환산) dict 로 변환한다.

    평가금액은 quantity × lastPrice 로 직접 계산한다 — 항목별 marketValue 필드가 통화별로
    어떻게 나뉘는지 문서에 불명확해서, 확실히 문서화된 quantity/lastPrice 로 직접 계산하는
    tax 계산(cmd_tax/api_tax_summary)과 같은 방식을 쓴다. 해외 종목은 환율로 원화 환산하고,
    환율을 모르면(조회 실패) 원화 단일 통화 가정이 깨지므로 그 종목은 계산에서 제외한다.
    """
    result: dict[str, float] = {}
    for it in items:
        symbol = it.get("symbol")
        qty = _tofloat(it.get("quantity"))
        last = _tofloat(it.get("lastPrice"))
        if not symbol or qty is None or last is None:
            continue
        value_native = qty * last
        currency = str(it.get("currency") or "KRW").upper()
        if currency == "KRW":
            value_krw = value_native
        elif exchange_rate is not None:
            value_krw = value_native * exchange_rate
        else:
            continue
        result[symbol] = result.get(symbol, 0.0) + value_krw
    return result


def cmd_rebalance(client: TossClient, args) -> None:
    """실제 계좌 보유 비중이 목표 비중에서 얼마나 벗어났는지 계산해 표로 보여준다.

    Hummingbot의 Inventory Skew 아이디어를 참고했지만, 여기서는 마켓메이킹이 아니라
    "실제 계좌"의 보유 종목 시가총액 비중을 목표 비중과 비교해 안내만 한다.

    ⚠️ 제안만 한다 — 이 명령은 어떤 주문도 내지 않는다. 리밸런싱하려면 사람이 직접
    확인해서 `trade` 명령으로 실행해야 한다(이 프로젝트의 실주문 안전 원칙과 동일).
    """
    target_weights = backtest.parse_allocations(args.target)
    holdings = account.get_holdings(client)
    items = holdings.get("items", [])

    exchange_rate: float | None = None
    try:
        exchange_rate = market.get_exchange_rate(client)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ 환율 조회 실패({e}) — 해외 종목은 계산에서 제외됩니다.")

    values = _holdings_value_by_symbol(items, exchange_rate)
    try:
        plan = rebalance.compute_rebalance_plan(
            values, target_weights, threshold_pct=args.threshold,
        )
    except ValueError as e:
        print(f"❌ 오류: {e}", file=sys.stderr)
        return

    print(f"전체 평가금액(원화 환산): {plan['total_value']:,.0f}원")
    print("-" * 70)
    print(f"{'종목':<10} {'현재비중':>10} {'목표비중':>10} {'차이':>10}")
    print("-" * 70)
    for symbol in sorted(plan["current_weights"]):
        cur = plan["current_weights"][symbol]
        tgt = plan["target_weights"][symbol]
        print(f"{symbol:<10} {cur:>9.2f}% {tgt:>9.2f}% {cur - tgt:>+9.2f}%p")

    if not plan["suggestions"]:
        print(f"\n✅ 모든 종목이 목표 비중과 {args.threshold:.1f}%p 이내로 맞춰져 있어요 "
              "— 리밸런싱 제안 없음.")
        return

    print("\n⚠️ 리밸런싱 제안 (참고용 — 실제 매매는 직접 판단 후 trade 명령으로 실행하세요):")
    for s in plan["suggestions"]:
        print(f"  {s['symbol']}: {s['action']} 약 {s['amount']:,.0f}원 "
              f"(현재 {s['current_pct']:.2f}% → 목표 {s['target_pct']:.2f}%)")


def cmd_backtest(client: TossClient, args) -> None:
    use_json = getattr(args, "json", False)
    if args.strategy not in backtest.STRATEGY_RUNNERS:
        print(f"❌ 오류: 지원하지 않는 --strategy 예요: {args.strategy!r} "
              f"(선택지: {', '.join(backtest.STRATEGY_RUNNERS)})",
              file=sys.stderr)
        return

    count = max(args.count, backtest.STRATEGY_MIN_COUNT.get(args.strategy, 0))
    if count != args.count and not use_json:
        print(f"'{args.strategy}' 전략은 장기 지표를 써서 수집량을 {args.count} → {count}로 올려요.")
    interval_label = "일봉" if args.interval == "1d" else "분봉"
    if not use_json:
        print(f"{args.symbol} {interval_label} {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval=args.interval, limit=count)

    runner = backtest.STRATEGY_RUNNERS[args.strategy]
    if args.regime_index:
        if args.strategy not in backtest.REGIME_SUPPORTED_STRATEGIES:
            if not use_json:
                print(f"⚠️  '{args.strategy}' 전략은 --regime-index 를 지원하지 않아요 "
                      f"(지원: {', '.join(sorted(backtest.REGIME_SUPPORTED_STRATEGIES))}). 필터 없이 진행해요.")
        else:
            if not use_json:
                print(f"지수 {args.regime_index} 캔들 수집 중... (레짐 필터, MA{args.regime_ma_period})")
            index_candles = market.get_all_index_candles(
                client, args.regime_index, interval="1d",
                limit=max(count, args.regime_ma_period + 50),
            )
            runner = backtest.apply_index_regime_filter(
                runner, index_candles, ma_period=args.regime_ma_period,
            )

    periods_per_year = backtest.PERIODS_PER_YEAR_BY_INTERVAL[args.interval]
    result = runner(args.symbol, candles, periods_per_year=periods_per_year,
                     **backtest.strategy_kwargs(args.strategy, vars(args)))

    bench = None
    if not args.no_benchmark:
        bench = backtest.run_buy_and_hold(
            args.symbol, candles, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
            periods_per_year=periods_per_year,
        )

    if use_json:
        payload = {
            "result": backtest.result_to_dict(result),
            "candle_count": len(candles),
            "benchmark": backtest.result_to_dict(bench) if bench is not None else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_backtest_result(result, len(candles))
        if bench is not None:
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

    csv_path = getattr(args, "csv", None)
    if csv_path:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            fieldnames = ["entry_time", "entry_price", "exit_time", "exit_price",
                          "exit_reason", "return_pct"]
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for t in result.trades:
                writer.writerow(backtest.trade_to_dict(t))
        print(f"✅ 거래 내역을 {csv_path}에 저장했어요 ({len(result.trades)}건)")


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
    use_json = getattr(args, "json", False)
    count = max(args.count, max(backtest.STRATEGY_MIN_COUNT.values()))
    if not use_json:
        print(f"{args.symbol} 일봉 {count}개 수집 중... (모든 전략 비교)")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)

    bench = backtest.run_buy_and_hold(args.symbol, candles)
    rows: list[dict] = [{"strategy": "buyhold", "label": "바이앤홀드(기준선)",
                          "result": backtest.result_to_dict(bench)}]

    if not use_json:
        print(f"\n=== {args.symbol} 전략 비교 (캔들 {len(candles)}개) ===")
        print(f"{'전략':<28} {'수익률':>10} {'MDD':>8} {'거래수':>6} {'승률':>8}")
        print("-" * 66)
        print(f"{'바이앤홀드(기준선)':<28} {bench.total_return_pct:>9.2f}% "
              f"{bench.max_drawdown_pct:>7.2f}% {'-':>6} {'-':>8}")

    for key, runner in backtest.STRATEGY_RUNNERS.items():
        label = backtest.STRATEGY_LABELS[key]
        try:
            result = runner(args.symbol, candles)
        except ValueError as e:
            if use_json:
                rows.append({"strategy": key, "label": label, "error": str(e)})
            else:
                print(f"{label:<28} 스킵 ({e})")
            continue
        if use_json:
            rows.append({"strategy": key, "label": label, "result": backtest.result_to_dict(result)})
        else:
            win_rate = f"{result.win_rate_pct:.1f}%" if result.win_rate_pct is not None else "-"
            print(f"{label:<28} {result.total_return_pct:>9.2f}% {result.max_drawdown_pct:>7.2f}% "
                  f"{len(result.closed_trades):>6} {win_rate:>8}")

    if use_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    print("\n⚠️  각 전략 기본 파라미터 기준이에요. 실전 적용 전 --strategy 옵션으로 개별 검증하세요.")


def cmd_optimize(client: TossClient, args) -> None:
    if args.robust:
        cmd_optimize_robust(client, args)
        return

    use_json = getattr(args, "json", False)
    if not use_json:
        print(f"{args.symbol} 일봉 {args.count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=args.count)
    if not use_json:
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
        if use_json:
            print(json.dumps([], ensure_ascii=False, indent=2))
        else:
            print("유효한 (short, long) 조합이 없어요 (short < long 조건을 만족하는 조합이 없음).")
        return

    if use_json:
        payload = [
            {"short_window": s, "long_window": l, "result": backtest.result_to_dict(r)}
            for s, l, r in ranked[: args.top]
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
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
    use_json = getattr(args, "json", False)
    count = max(args.count, args.window_days)
    if not use_json:
        print(f"{args.symbol} 일봉 {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)
    if not use_json:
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
        if use_json:
            print(json.dumps([], ensure_ascii=False, indent=2))
        else:
            print("유효한 (short, long) 조합이 없어요 (구간 워밍업을 채운 조합이 없을 수 있어요).")
        return

    if use_json:
        print(json.dumps(ranked[: args.top], ensure_ascii=False, indent=2))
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
    use_json = getattr(args, "json", False)
    if not use_json:
        print(f"{args.symbol} 일봉 {args.count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=args.count)
    if not use_json:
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

    if use_json:
        payload = {
            "short_window": out["short_window"], "long_window": out["long_window"],
            "train_result": backtest.result_to_dict(train),
            "test_result": backtest.result_to_dict(test) if test else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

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
    use_json = getattr(args, "json", False)
    count = max(args.count, max(backtest.STRATEGY_MIN_COUNT.values()), args.window_days)
    if not use_json:
        print(f"{args.symbol} 일봉 {count}개 수집 중...")
    candles = market.get_all_candles(client, args.symbol, interval="1d", limit=count)
    if not use_json:
        print(f"{args.window_days}일 구간을 {args.step_days}일씩 밀어가며 전략별 일관성 진단 중...")
    out = backtest.evaluate_strategy_windows(
        args.symbol, candles, window_days=args.window_days, step_days=args.step_days,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
    )

    if use_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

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


ACCOUNT_LABELS = {"isa": "ISA(국내)", "overseas": "해외계좌"}


def cmd_screen(client: TossClient, args) -> None:
    """ISA/해외계좌용 후보군 또는 사용자 관심종목을 한 번에 스크리닝 — 종목별 최적 전략 +
    walk-forward 검증 + 롤링 구간 일관성을 표(또는 JSON)로 보여준다. 후보군은 기본적으로
    toss/screen.py 에 하드코딩돼 있지만(ISA/해외계좌 모두 매수 가능 상품이 애초에 한정적이라
    소수 후보 비교가 자연스럽다), --watchlist 를 주면 data/watchlist.json 의 관심종목을
    대신 스크리닝한다(이 경우 --account 는 무시)."""
    use_json = getattr(args, "json", False)
    use_watchlist = getattr(args, "watchlist", False)

    if use_watchlist:
        candidates = screen.load_watchlist_candidates()
        if not candidates:
            print("관심종목이 비어있어요. 웹 콘솔의 '관심 종목' 탭이나 API로 먼저 담아주세요.")
            return
        groups = [("watchlist", candidates)]
    elif args.account == "all":
        groups = list(screen.ACCOUNT_CANDIDATES.items())
    else:
        groups = [(args.account, screen.ACCOUNT_CANDIDATES[args.account])]

    all_rows: list[dict] = []
    for account_key, candidates in groups:
        label = ACCOUNT_LABELS.get(account_key, "관심종목" if account_key == "watchlist" else account_key)
        candles_by_symbol: dict[str, list] = {}
        names: dict[str, str] = {}
        for c in candidates:
            symbol = c["symbol"]
            names[symbol] = c["name"]
            if not use_json:
                print(f"{symbol}({c['name']}) 일봉 {args.count}개 수집 중...")
            candles_by_symbol[symbol] = market.get_all_candles(
                client, symbol, interval="1d", limit=args.count,
            )

        rows = screen.screen_universe(
            candles_by_symbol, names=names,
            train_ratio=args.train_ratio, window_days=args.window_days,
            step_days=args.step_days, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
        )
        if use_json:
            all_rows.extend(rows)
        else:
            _print_screen_table(label, rows)

    if use_json:
        print(json.dumps(all_rows, ensure_ascii=False, indent=2))
        return

    print("\n⚠️  각 종목 기본 파라미터 기준 최적 전략이에요. 실전 적용 전 backtest/validate "
          "명령으로 개별 재검증하세요. ISA 계좌는 국내 상장 종목·ETF만 매수 가능해요.")


def _print_screen_table(label: str, rows: list[dict]) -> None:
    print(f"\n=== {label} 후보 스크리닝 결과 ===")
    print(f"{'종목':<26} {'최적전략':<12} {'연환산 수익률':>12} {'최대 낙폭':>10} "
          f"{'수익률/변동성':>12}  {'검증':<20} {'구간을 변동하며 계산한 승률':>16}")
    print("-" * 118)
    for r in rows:
        tag = f"{r['symbol']}({r['name']})" if r.get("name") else r["symbol"]
        if "error" in r:
            print(f"{tag:<26} 스킵 ({r['error']})")
            continue
        cagr = f"{r['cagr_pct']:+.2f}%" if r["cagr_pct"] is not None else "-"
        sharpe = f"{r['sharpe_ratio']:.2f}" if r["sharpe_ratio"] is not None else "-"
        stress = f"{r['stress_win_rate_pct']:.1f}%" if r["stress_win_rate_pct"] is not None else "-"
        print(f"{tag:<26} {r['best_strategy_label']:<12} {cagr:>12} "
              f"{r['max_drawdown_pct']:>9.2f}% {sharpe:>12}  {r['validate_note']:<20} {stress:>16}")


def cmd_signal(client: TossClient, args) -> None:
    candles = market.get_all_candles(client, args.symbol, interval="1d",
                                     limit=max(args.long * 3, 100))
    sig = backtest.latest_signal(
        candles, args.short, args.long,
        guard_max_consecutive_losses=getattr(args, "guard_max_losses", None),
        guard_max_drawdown_pct=getattr(args, "guard_max_drawdown", None),
    )
    icon = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⚪"}[sig]
    print(f"{icon} {args.symbol} MA({args.short},{args.long}) 현재 신호: {sig}")
    if sig != "HOLD":
        print(f"→ 실제로 매매하려면: python main.py trade {args.symbol} "
              f"{'buy' if sig == 'BUY' else 'sell'} --live")
        if getattr(args, "telegram", False):
            notify_telegram.send_message(
                f"{icon} {args.symbol} MA({args.short},{args.long}) 신호: {sig}\n"
                f"실제로 매매하려면 터미널에서: python main.py trade {args.symbol} "
                f"{'buy' if sig == 'BUY' else 'sell'} --live"
            )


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
    limit_price = getattr(args, "limit_price", None)
    quantity_arg = getattr(args, "quantity", None)

    if quantity_arg is not None and side == "BUY":
        print("❌ --quantity 는 매도(sell)에서만 사용할 수 있어요. "
              "매수는 예산 기반 자동 계산만 지원해요.")
        return

    order_type = "LIMIT" if limit_price is not None else "MARKET"
    preview_kwargs: dict = {"order_type": order_type, "price": limit_price}
    if side == "SELL" and quantity_arg is not None:
        preview_kwargs["quantity"] = quantity_arg

    preview = order.preview_market_order(client, symbol, side, **preview_kwargs)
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
    order_kwargs["order_type"] = order_type
    order_kwargs["price"] = limit_price

    if not args.live:
        print("\n💡 지금은 dry-run이에요 (실제 주문 안 나감). "
              "실제로 주문하려면 `--live` 옵션을 추가하세요.")
        return

    print("\n⚠️  이 주문은 실제 계좌에서 실제 돈으로 체결돼요.")
    if getattr(args, "telegram_confirm", False):
        notify_telegram.send_message(
            f"⏳ 주문 확인 요청 — {symbol} {side} {preview['note']}\n"
            "30초 안에 CLI 터미널에서 y/n으로 답해주세요."
        )
    answer = input("정말 주문할까요? (y/n): ").strip().lower()
    if answer != "y":
        print("취소했어요.")
        return

    result = order.create_market_order(
        client, symbol, side, live_confirmed=True, **order_kwargs,
    )
    print(f"✅ 주문 접수 완료: orderId={result.get('orderId')}")
    print("체결 여부는 `python main.py orders <orderId>` 로 확인하세요.")
    notify_telegram.send_message(
        f"✅ {symbol} {side} 주문 접수 완료: orderId={result.get('orderId')}"
    )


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

    # ⚠️ 아직 main() 아래 명령어 dispatch 딕셔너리에는 등록하지 않음(한 번에 등록 예정) —
    # 함수/파서만 준비해둔다. cmd_tax(client, args) 시그니처는 다른 cmd_* 와 동일하게 맞춰뒀다.
    sub.add_parser("tax", help="보유 종목별 절세 참고 정보 (미실현 손익 기준, 참고용)")

    # ⚠️ cmd_tax 와 마찬가지로 dispatch 딕셔너리에는 아직 등록하지 않음(한 번에 등록 예정) —
    # 함수/파서만 준비해둔다. cmd_rebalance(client, args) 시그니처는 다른 cmd_* 와 동일하게 맞춰뒀다.
    p_rebalance = sub.add_parser(
        "rebalance", help="실제 계좌 보유 비중 vs 목표 비중 리밸런싱 제안 (참고용, 매매 실행 없음)")
    p_rebalance.add_argument(
        "--target", required=True,
        help="목표 비중 'symbol:weight,...' 형식 (예: 005930:0.4,069500:0.6, 합 1.0)")
    p_rebalance.add_argument(
        "--threshold", type=float, default=5.0,
        help="현재 비중과 목표 비중 차이가 이 %%p 이내면 제안에서 제외 (기본 5.0)")

    p_bt = sub.add_parser("backtest", help="전략 백테스트 (ma/ibs/combo/vbo)")
    p_bt.add_argument("symbol", help="종목 코드")
    p_bt.add_argument("--strategy", default="ma",
                       help="백테스트할 전략: ma/ibs/combo/vbo/vote/portfolio (기본 ma)")
    p_bt.add_argument("-n", "--count", type=int, default=300, help="수집할 캔들 개수 (기본 300)")
    p_bt.add_argument("-i", "--interval", default="1d", choices=["1d", "1m"],
                       help="캔들 주기: 1d(일봉)/1m(분봉) (기본 1d)")
    p_bt.add_argument("--fee-bps", type=float, default=0.0,
                       help="매수/매도 편도 수수료 bp, 1bp=0.01%% (기본 0)")
    p_bt.add_argument("--slippage-bps", type=float, default=0.0,
                       help="매수/매도 편도 슬리피지 bp (기본 0)")
    p_bt.add_argument("--position-pct", type=float, default=1.0,
                       help="매수 시 가용 현금 대비 투입 비율, 0~1 (기본 1.0 = 전액매수)")
    p_bt.add_argument("--no-benchmark", action="store_true",
                       help="바이앤홀드 벤치마크 비교를 생략")
    p_bt.add_argument("--json", action="store_true", help="결과를 표 대신 JSON으로 출력")
    p_bt.add_argument("--csv", default=None, metavar="PATH",
                       help="거래 내역을 이 경로에 CSV로 저장(표 출력은 그대로 유지)")
    # ma 전용
    p_bt.add_argument("-s", "--short", type=int, default=5, help="[ma] 단기 이평 기간 (기본 5)")
    p_bt.add_argument("-l", "--long", type=int, default=20, help="[ma] 장기 이평 기간 (기본 20)")
    p_bt.add_argument("--stop-loss", type=float, default=None, metavar="PCT",
                       help="[ma] 진입가 대비 이 %% 하락 시 즉시 손절 (예: 5). 기본 미사용")
    p_bt.add_argument("--take-profit", type=float, default=None, metavar="PCT",
                       help="[ma] 진입가 대비 이 %% 상승 시 즉시 익절 (예: 10). 기본 미사용")
    p_bt.add_argument("--trailing-stop", type=float, default=None, metavar="PCT", dest="trailing_stop",
                       help="[ma] 고점 대비 이 %% 하락 시 즉시 청산(트레일링 스탑). 기본 미사용")
    p_bt.add_argument("--trailing-take-profit", type=float, default=None, metavar="PCT",
                       dest="trailing_take_profit",
                       help="[ma] 활성화 후 고점 대비 이 %% 하락 시 청산(트레일링 테이크프로핏). "
                            "--trailing-take-profit-activate 와 함께 지정. 기본 미사용")
    p_bt.add_argument("--trailing-take-profit-activate", type=float, default=None, metavar="PCT",
                       dest="trailing_take_profit_activate",
                       help="[ma] 진입가 대비 이 %% 이상 이익나야 트레일링 테이크프로핏이 활성화됨")
    p_bt.add_argument("--scale-out-pct", type=float, default=None, metavar="PCT",
                       dest="scale_out_pct",
                       help="[ma] 진입가 대비 이 %% 이익 도달 시 일부 물량 부분청산(1회). "
                            "--scale-out-fraction 과 함께 지정. 기본 미사용")
    p_bt.add_argument("--scale-out-fraction", type=float, default=None, metavar="FRACTION",
                       dest="scale_out_fraction",
                       help="[ma] 부분청산 시 청산할 보유 수량 비율, 0~1 (예: 0.5=절반)")
    p_bt.add_argument("--guard-max-losses", type=int, default=None, metavar="N",
                       dest="guard_max_losses",
                       help="[ma] 최근 연속 손절 N회 이상이면 신규 진입 차단(보유분 청산은 허용). "
                            "기본 미사용")
    p_bt.add_argument("--guard-max-drawdown", type=float, default=None, metavar="PCT",
                       dest="guard_max_drawdown",
                       help="[ma] 현재 낙폭이 이 %% 이상이면 신규 진입 차단(보유분 청산은 허용). "
                            "기본 미사용")
    p_bt.add_argument("--dca-trigger", type=float, default=None, metavar="PCT",
                       dest="dca_trigger",
                       help="[ma] 평단가 대비 이 %% 하락 시 추가매수(물타기). "
                            "--dca-fraction/--dca-max-adds 와 함께 지정. 기본 미사용")
    p_bt.add_argument("--dca-fraction", type=float, default=None, metavar="FRACTION",
                       dest="dca_fraction",
                       help="[ma] 추가매수 시 가용 현금 중 투입할 비율, 0~1 (예: 0.5)")
    p_bt.add_argument("--dca-max-adds", type=int, default=None, metavar="N",
                       dest="dca_max_adds",
                       help="[ma] 한 포지션당 최대 추가매수 횟수")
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
    p_opt.add_argument("--json", action="store_true", help="결과를 표 대신 JSON으로 출력")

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
    p_val.add_argument("--json", action="store_true", help="결과를 표 대신 JSON으로 출력")

    p_cmp = sub.add_parser("compare", help="전략(ma/ibs/combo/vbo) 성과 한 번에 비교")
    p_cmp.add_argument("symbol", help="종목 코드")
    p_cmp.add_argument("-n", "--count", type=int, default=400,
                        help="수집할 일봉 개수 (기본 400, 장기 지표 전략 감안)")
    p_cmp.add_argument("--json", action="store_true", help="결과를 표 대신 JSON으로 출력")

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
    p_stress.add_argument("--json", action="store_true", help="결과를 표 대신 JSON으로 출력")

    p_screen = sub.add_parser("screen", help="ISA/해외계좌 후보군 스크리닝 (최적 전략 + 검증 한 번에)")
    p_screen.add_argument("--account", choices=["isa", "overseas", "all"], default="all",
                           help="후보군 선택: isa(국내 ETF)/overseas(미국 ETF)/all (기본 all, "
                                "--watchlist 지정 시 무시됨)")
    p_screen.add_argument("--watchlist", action="store_true",
                           help="하드코딩된 후보군 대신 관심종목(data/watchlist.json) 스크리닝 "
                                "(--account 보다 우선)")
    p_screen.add_argument("--json", action="store_true", help="표 대신 JSON으로 출력")
    p_screen.add_argument("-n", "--count", type=int, default=1000,
                           help="종목당 수집할 일봉 개수 (기본 1000)")
    p_screen.add_argument("--train-ratio", type=float, default=0.7,
                           help="walk-forward 학습 구간 비율 (기본 0.7)")
    p_screen.add_argument("--window-days", type=int, default=252,
                           help="스트레스테스트 구간 길이(거래일), 기본 252")
    p_screen.add_argument("--step-days", type=int, default=126,
                           help="스트레스테스트 이동 간격(거래일), 기본 126")
    p_screen.add_argument("--fee-bps", type=float, default=5.0, help="편도 수수료 bp (기본 5)")
    p_screen.add_argument("--slippage-bps", type=float, default=5.0,
                           help="편도 슬리피지 bp (기본 5)")

    p_sig = sub.add_parser("signal", help="지금 MA 크로스 신호 확인 (주문 없음)")
    p_sig.add_argument("symbol", help="종목 코드")
    p_sig.add_argument("-s", "--short", type=int, default=5)
    p_sig.add_argument("-l", "--long", type=int, default=20)
    p_sig.add_argument("--guard-max-losses", type=int, default=None, dest="guard_max_losses",
                        help="최근 연속 손절 N회 이상이면 BUY 신호를 HOLD로 강제")
    p_sig.add_argument("--guard-max-drawdown", type=float, default=None, dest="guard_max_drawdown",
                        help="현재 낙폭이 이 %% 이상이면 BUY 신호를 HOLD로 강제")
    p_sig.add_argument("--telegram", action="store_true",
                        help="신호가 BUY/SELL이면 텔레그램으로도 알림 전송 (기본 꺼짐, "
                             "TOSS_TELEGRAM_BOT_TOKEN/CHAT_ID 필요)")

    sub.add_parser("buying-power", help="매수가능금액(KRW/USD) 조회")

    p_sellable = sub.add_parser("sellable", help="매도가능수량 조회")
    p_sellable.add_argument("symbol", help="종목 코드")

    p_trade = sub.add_parser("trade", help="시장가 매수/매도 (기본 dry-run)")
    p_trade.add_argument("symbol", help="종목 코드")
    p_trade.add_argument("side", choices=["buy", "sell"], help="buy 또는 sell")
    p_trade.add_argument("--live", action="store_true",
                         help="실제 주문 전송 (없으면 미리보기만 하고 끝남)")
    p_trade.add_argument("--limit", type=float, default=None, dest="limit_price",
                         help="지정가 매수/매도 가격 (미지정 시 시장가)")
    p_trade.add_argument("--quantity", type=float, default=None,
                         help="매도 시 부분 매도할 수량 (매수에는 사용 불가)")
    p_trade.add_argument("--telegram-confirm", action="store_true", dest="telegram_confirm",
                         help="--live 확인 대기 중 텔레그램으로도 안내 메시지 전송 (y/n 입력은 "
                              "여전히 터미널에서만 받음, TOSS_TELEGRAM_BOT_TOKEN/CHAT_ID 필요)")

    p_orders = sub.add_parser("orders", help="주문 내역 조회")
    p_orders.add_argument("order_id", nargs="?", default=None, help="특정 주문 상세 (선택)")

    p_cancel = sub.add_parser("cancel", help="주문 취소")
    p_cancel.add_argument("order_id", help="취소할 주문 ID")
    p_cancel.add_argument("--live", action="store_true",
                          help="실제 취소 요청 전송 (없으면 요청하지 않고 끝남)")

    p_watch = sub.add_parser("watch", help="실시간 체결/호가 스트림 (Ctrl+C 로 종료)")
    p_watch.add_argument("symbols", nargs="+", help="종목 코드 (여러 개 가능)")
    p_watch.add_argument("--orderbook", action="store_true", help="호가도 함께 구독")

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
            "screen": cmd_screen, "tax": cmd_tax, "rebalance": cmd_rebalance,
            "buying-power": cmd_buying_power, "sellable": cmd_sellable,
            "trade": cmd_trade, "orders": cmd_orders, "cancel": cmd_cancel,
            "watch": cmd_watch,
        }[args.command](client, args)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"❌ 오류: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
