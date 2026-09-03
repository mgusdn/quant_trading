import { useEffect, useState } from "react"
import { api } from "../api"
import type { StudyTarget } from "../App"
import { EquityChart } from "../components/EquityChart"
import { Field } from "../components/Field"
import { PctTick } from "../components/PctTick"
import { PriceChart } from "../components/PriceChart"
import { StrategyResultsTable } from "../components/StrategyResultsTable"
import { StrategyReturnChart } from "../components/StrategyReturnChart"
import { SymbolPicker } from "../components/SymbolPicker"
import { useAsync } from "../useAsync"
import { DEFAULT_COUNT, ROBUST_COUNT } from "../strategyMeta"
import type { BacktestResult, Strategy, StudyHandoff } from "../types"

const SIGNAL_LABEL: Record<string, string> = { BUY: "매수 신호", SELL: "매도 신호", HOLD: "관망" }

function isResult(r: unknown): r is BacktestResult {
  return typeof r === "object" && r !== null && "metrics" in r
}

export function EasyPage({
  onStudy,
  initialSymbol,
  onSeedConsumed,
}: {
  onStudy: (target: StudyTarget, handoff: StudyHandoff) => void
  initialSymbol?: string
  onSeedConsumed?: () => void
}) {
  const [symbol, setSymbol] = useState(initialSymbol ?? "")

  // 관심 종목/계좌 현황에서 "쉬운 모드 보기"로 다른 종목을 다시 넘길 때, 이 페이지는 이미
  // 마운트돼 있는 채로 재사용되므로(App.tsx가 key를 안 줌) mount 시점 useState 초기값만으로는
  // 못 따라간다 — initialSymbol이 바뀔 때마다 symbol을 갱신하고 seed를 소비 처리해야 한다.
  useEffect(() => {
    if (initialSymbol === undefined) return
    setSymbol(initialSymbol)
    onSeedConsumed?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSymbol])

  const compareCall = useAsync(api.compareAll)
  const signalCall = useAsync(api.signal)
  const stressCall = useAsync(api.stresstest)
  const optimizeCall = useAsync(api.optimizeRobust)

  // 총수익률 내림차순 — 1등이 곧 "추천 전략".
  const rows = (compareCall.data?.results.filter(isResult) ?? [])
    .sort((a, b) => b.metrics.total_return_pct - a.metrics.total_return_pct)
  const skipped = (compareCall.data?.results ?? []).filter(
    (r): r is { strategy: string; strategy_label: string; error: string } => !isResult(r),
  )
  // X축엔 내부 코드(buyhold/ma/ibs/...)가 아니라 한국어 라벨을 써야 읽을 수 있다.
  const chartData = rows.map((r) => ({
    name: r.strategy_label,
    label: r.strategy_label,
    value: r.metrics.total_return_pct,
  }))
  const best = rows[0]
  const bench = rows.find((r) => r.strategy === "buyhold")
  const isBench = best?.strategy === "buyhold"

  const stressRow = best ? stressCall.data?.results[best.strategy] : undefined
  const stressEvaluated = !!stressRow && stressRow.error === undefined
  const optimizeBest = optimizeCall.data?.ranked[0]
  const benchmarkDiff = best && bench && !isBench
    ? best.metrics.total_return_pct - bench.metrics.total_return_pct
    : null
  const drawdownLabel = best
    ? best.metrics.max_drawdown_pct >= 35
      ? "낙폭 큼"
      : best.metrics.max_drawdown_pct >= 20
        ? "주의"
        : "완만"
    : "-"
  const stressLabel = stressEvaluated && stressRow?.win_rate_pct !== undefined
    ? `${stressRow.win_rate_pct.toFixed(1)}%`
    : isBench
      ? "대상 아님"
      : "계산 전"
  const drawdownBadgeTone =
    drawdownLabel === "낙폭 큼" ? "warning" : drawdownLabel === "주의" ? "fall" : "neutral"

  // "오늘 판단" 카드 — 오늘 신호(매수/매도/관망)와 위험(최대낙폭)을 합쳐 하나의 결론으로 보여준다.
  // 낙폭이 크면 신호가 무엇이든 위험 쪽을 우선 보여줘서 "수익률만 보고 들어가는" 걸 막는다.
  const highRisk = drawdownLabel === "낙폭 큼"
  const signalAction = signalCall.data?.action
  const verdictTone = highRisk ? "risk" : signalAction === "BUY" ? "buy" : signalAction === "SELL" ? "sell" : "watch"
  const verdictLabel = highRisk
    ? "위험 높음"
    : signalAction === "BUY"
      ? "매수 후보"
      : signalAction === "SELL"
        ? "매도 검토"
        : "관망"
  const signalPhrase =
    signalAction === "BUY"
      ? "오늘 새 매수 신호가 떴고"
      : signalAction === "SELL"
        ? "오늘 매도 신호가 떴고"
        : "지금 새 매수 신호는 없고"
  const perfPhrase =
    best && best.metrics.total_return_pct >= 0 ? "과거 성과는 좋았지만" : "과거 성과도 아쉬웠고"
  const riskPhrase =
    drawdownLabel === "낙폭 큼"
      ? "중간에 낙폭이 컸어요."
      : drawdownLabel === "주의"
        ? "중간 낙폭도 주의가 필요해요."
        : "중간 낙폭은 완만한 편이었어요."
  const verdictDesc = `${signalPhrase} ${perfPhrase} ${riskPhrase}`

  // API 4개가 동시에 실행되지만 사용자에게는 대략적인 진행 단계로만 보여준다(정확한
  // 1:1 매핑은 어려워서 compareCall=전략 비교, signalCall=오늘 신호로 단순화).
  const running = compareCall.loading || signalCall.loading || stressCall.loading || optimizeCall.loading
  const progressSteps = [
    {
      label: "시세 확인 중",
      done: !!compareCall.data || !!signalCall.data,
      active: running && !compareCall.data && !signalCall.data,
    },
    { label: "전략 비교 중", done: !!compareCall.data, active: compareCall.loading },
    { label: "오늘 신호 확인 중", done: !!signalCall.data, active: signalCall.loading },
  ]

  const handleRun = () => {
    signalCall.run({ symbol, strategy: "ma", short: 5, long: 20 })
    stressCall.run({
      symbol, count: ROBUST_COUNT, window_days: 252, step_days: 126, fee_bps: 5, slippage_bps: 5,
    })
    // win_rate_pct(승률) 기준 롤링 최적화 — 특정 구간에만 맞는 조합을 "최적"이라 부르지 않으려고
    // 전체기간 총수익률(plain) 대신 여러 구간 승률로 순위를 매기는 robust 모드를 쓴다.
    optimizeCall.run({
      symbol, strategy: "ma", count: ROBUST_COUNT, top: 1, metric: "win_rate_pct",
      window_days: 252, step_days: 126, fee_bps: 0, slippage_bps: 0,
    })
    compareCall.run(symbol, DEFAULT_COUNT)
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">종목 분석</span>
          <h1>쉬운 모드</h1>
          <div className="page-sub">
            회사 이름이나 종목 코드를 입력하면, 이 종목을 지금 지켜볼지·살지·팔지 판단할 힌트를
            보여드려요. 어려운 설정 없이 오늘의 신호, 과거 성과, 위험도를 한 번에 확인해요.
          </div>
        </div>
      </div>

      <div className="card run-card">
        <div className="field-grid">
          <Field label="종목" hint="회사 이름(예: 삼성전자)이나 코드(예: 005930, AAPL)를 입력하세요.">
            <SymbolPicker value={symbol} onChange={setSymbol} placeholder="회사 이름 또는 종목 코드" />
          </Field>
        </div>
        <div className="inline-cluster">
          {[
            { name: "삼성전자", symbol: "005930" },
            { name: "애플", symbol: "AAPL" },
            { name: "테슬라", symbol: "TSLA" },
          ].map((chip) => (
            <button
              key={chip.symbol}
              type="button"
              className="badge neutral"
              style={{ cursor: "pointer" }}
              onClick={() => setSymbol(chip.symbol)}
            >
              {chip.name}
            </button>
          ))}
        </div>
        <div className="btn-row">
          <button className="btn" onClick={handleRun} disabled={compareCall.loading || !symbol}>
            {compareCall.loading ? <span className="spinner" /> : "결과 보기"}
          </button>
          {compareCall.error && <span className="error-box">{compareCall.error}</span>}
        </div>
        {running && (
          <div className="progress-steps">
            {progressSteps.flatMap((s, i) => [
              <span
                key={`step-${i}`}
                className={`progress-step ${s.done ? "done" : ""} ${s.active ? "active" : ""}`}
              >
                <span className="progress-step-dot" />
                {s.label}
              </span>,
              ...(i < progressSteps.length - 1
                ? [
                    <span key={`sep-${i}`} className="progress-step-sep">
                      →
                    </span>,
                  ]
                : []),
            ])}
          </div>
        )}
      </div>

      {best && signalCall.data && (
        <div className={`verdict-card ${verdictTone}`}>
          <span className="verdict-label">{compareCall.data?.symbol} 오늘의 판단</span>
          <span className="verdict-value">{verdictLabel}</span>
          <span className="verdict-desc">{verdictDesc}</span>
          <div className="summary-lines">
            <div className="summary-line">
              <strong>오늘 신호</strong>
              <span>
                {signalAction === "BUY"
                  ? "MA 크로스 기준으로 새 매수 신호가 떴어요."
                  : signalAction === "SELL"
                    ? "MA 크로스 기준으로 매도 신호가 떴어요."
                    : "MA 크로스 기준으로 특별한 신호 없이 관망 구간이에요."}
              </span>
            </div>
            <div className="summary-line">
              <strong>과거 성과</strong>
              <span>
                {isBench ? "바이앤홀드(사서 계속 보유)" : best.strategy_label}가 비교한 전략 중 총수익률{" "}
                {best.metrics.total_return_pct >= 0 ? "+" : ""}
                {best.metrics.total_return_pct.toFixed(1)}%로 가장 좋았어요.
              </span>
            </div>
            <div className="summary-line">
              <strong>위험 해석</strong>
              <span>
                최대낙폭 -{best.metrics.max_drawdown_pct.toFixed(1)}%({drawdownLabel}) — 이 정도 하락 구간을
                버틸 수 있는지 먼저 생각해보세요.
              </span>
            </div>
          </div>
        </div>
      )}

      {best && (
        <div className="card">
          <div className="card-title">
            <span>{compareCall.data?.symbol} 추천 전략</span>
            {!isBench && (
              <button
                className="study-link"
                onClick={() => onStudy(best.strategy as Strategy, { symbol, section: "backtest" })}
              >
                {best.strategy_label}에서 조정해보기 →
              </button>
            )}
          </div>

          <div className="result-hero">
            <div>
              <div className="result-title">
                {isBench
                  ? "바이앤홀드가 가장 높았습니다"
                  : `${best.strategy_label} 전략이 가장 높았습니다`}
              </div>
              <div className="hint">
                총수익률 기준 비교 결과입니다. 실전 판단 전에는 낙폭과 구간별 일관성을 같이 보세요.
              </div>
            </div>
            <div>
              <div className="result-value">
                <PctTick value={best.metrics.total_return_pct} />
              </div>
              <div style={{ marginTop: 6, textAlign: "right" }}>
                <span className={`badge lg ${drawdownBadgeTone}`}>낙폭 {drawdownLabel}</span>
              </div>
            </div>
          </div>

          <div className="insight-grid">
            <div className="insight">
              <div className="insight-label">바이앤홀드 대비</div>
              <div className="insight-value">
                {benchmarkDiff !== null ? <PctTick value={benchmarkDiff} suffix="%p" /> : "기준 전략"}
              </div>
            </div>
            <div className="insight">
              <div className="insight-label">최대낙폭</div>
              <div className="insight-value fall">
                -{best.metrics.max_drawdown_pct.toFixed(1)}% · {drawdownLabel}
              </div>
            </div>
            <div className="insight">
              <div className="insight-label">구간 승률</div>
              <div className="insight-value">{stressLabel}</div>
            </div>
          </div>

          {skipped.length > 0 && (
            <div className="surface-note" style={{ marginTop: 14 }}>
              <span className="surface-note-dot" />
              <span>
              {skipped.map((s) => s.strategy_label).join(", ")} 전략은 데이터가 부족해서 계산하지 못했어요.
              </span>
            </div>
          )}

          <hr className="divider" />
          <div className="hint" style={{ marginBottom: 8 }}>
            이 차트는 과거에 어떤 방식이 제일 잘 맞았는지 비교합니다.
          </div>
          <StrategyReturnChart data={chartData} />

          <hr className="divider" />
          <details>
            <summary>자세히 보기 (전략별 세부 지표)</summary>
            <div style={{ marginTop: 12 }}>
              <StrategyResultsTable rows={rows} />
            </div>
          </details>
        </div>
      )}

      {best && (
        <div className="card">
          <div className="card-title">
            <span>수익 곡선</span>
            <span className="hint">{isBench ? "바이앤홀드" : `${best.strategy_label} vs 바이앤홀드`}</span>
          </div>
          <EquityChart
            series={[
              { name: best.strategy_label, color: "var(--accent)", curve: best.equity_curve },
              ...(!isBench && bench
                ? [{ name: "바이앤홀드", color: "var(--text-faint)", curve: bench.equity_curve }]
                : []),
            ]}
          />
        </div>
      )}

      {(signalCall.data || signalCall.loading || signalCall.error) && (
        <div className="card">
          <div className="card-title">
            <span>오늘의 신호 (MA 크로스 기준)</span>
            <button className="study-link" onClick={() => onStudy("ma", { symbol, section: "signal" })}>
              신호 확인에서 조정해보기 →
            </button>
          </div>
          {signalCall.loading && <span className="spinner" />}
          {signalCall.error && <span className="error-box">{signalCall.error}</span>}
          {signalCall.data && (
            <>
              <div className="inline-cluster">
                <span
                  className={`badge ${
                    signalCall.data.action === "BUY" ? "rise" : signalCall.data.action === "SELL" ? "fall" : "accent"
                  }`}
                >
                  {SIGNAL_LABEL[signalCall.data.action] ?? signalCall.data.action}
                </span>
                <span className="hint">
                  MA5 = 최근 5거래일 종가 평균, MA20 = 최근 20거래일 종가 평균 — MA5선과 MA20선이 교차할 때
                  신호가 떠요.
                </span>
              </div>
              <hr className="divider" />
              <PriceChart
                dates={signalCall.data.dates}
                closes={signalCall.data.closes}
                shortMa={signalCall.data.short_ma}
                longMa={signalCall.data.long_ma}
                shortLabel={signalCall.data.short_label}
                longLabel={signalCall.data.long_label}
              />
            </>
          )}
        </div>
      )}

      {best && (
        <div className="card">
          <div className="card-title">
            <span>일관성 체크</span>
            {!isBench && (
              <button
                className="study-link"
                onClick={() => onStudy(best.strategy as Strategy, { symbol, section: "backtest" })}
              >
                {best.strategy_label} 페이지에서 확인 →
              </button>
            )}
          </div>
          {stressCall.loading && <span className="spinner" />}
          {stressCall.error && <span className="error-box">{stressCall.error}</span>}
          {stressCall.data && isBench && (
            <div className="hint">바이앤홀드는 별도 매매 규칙이 없어서 구간별 일관성 검증 대상이 아니에요.</div>
          )}
          {stressCall.data && !isBench && stressEvaluated && stressRow && (
            <div className="surface-note">
              <span className="surface-note-dot" />
              <div>
              최근 데이터를 1년 단위로 겹치게 나눠 반복 검증했을 때, {best.strategy_label} 전략은 평균{" "}
              <PctTick value={stressRow.mean_return_pct} />, 승률{" "}
              {stressRow.win_rate_pct !== undefined ? `${stressRow.win_rate_pct.toFixed(1)}%` : "—"}였고, 최악의
              구간에서는 <PctTick value={stressRow.worst_return_pct} />까지도 났었어요.
              </div>
            </div>
          )}
          {stressCall.data && !isBench && !stressEvaluated && (
            <div className="hint">데이터가 부족해서 구간별 검증을 하지 못했어요.</div>
          )}
        </div>
      )}

      {(optimizeCall.data || optimizeCall.loading || optimizeCall.error) && (
        <div className="card">
          <div className="card-title">
            <span>MA 크로스 참고</span>
            <button className="study-link" onClick={() => onStudy("ma", { symbol, section: "backtest" })}>
              MA 크로스 페이지에서 확인 →
            </button>
          </div>
          {optimizeCall.loading && <span className="spinner" />}
          {optimizeCall.error && <span className="error-box">{optimizeCall.error}</span>}
          {optimizeCall.data && optimizeBest && (
            <div className="surface-note">
              <span className="surface-note-dot" />
              <div>
              혹시 MA 크로스 전략을 쓴다면, 여러 구간에서 반복 검증했을 때 단기 {String(optimizeBest.short_window)}일 / 장기{" "}
              {String(optimizeBest.long_window)}일 조합이 가장 안정적이었어요 (승률 {optimizeBest.win_rate_pct.toFixed(1)}%, 평균{" "}
              <PctTick value={optimizeBest.mean_return_pct} />).
              <div className="hint" style={{ marginTop: 6 }}>
                다만 이건 과거 데이터에 맞춰본 결과일 뿐이라 앞으로도 그대로 통한다는 보장은 없어요 — 참고만 하세요.
              </div>
              </div>
            </div>
          )}
          {optimizeCall.data && !optimizeBest && (
            <div className="hint">이 종목·구간에서는 뚜렷하게 안정적인 조합을 찾지 못했어요.</div>
          )}
        </div>
      )}
    </div>
  )
}
