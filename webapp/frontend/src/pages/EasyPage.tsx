import { useState } from "react"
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

export function EasyPage({ onStudy }: { onStudy: (target: StudyTarget, handoff: StudyHandoff) => void }) {
  const [symbol, setSymbol] = useState("")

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
  const chartData = rows.map((r) => ({
    name: r.strategy,
    label: r.strategy_label,
    value: r.metrics.total_return_pct,
  }))
  const best = rows[0]
  const bench = rows.find((r) => r.strategy === "buyhold")
  const isBench = best?.strategy === "buyhold"

  const stressRow = best ? stressCall.data?.results[best.strategy] : undefined
  const stressEvaluated = !!stressRow && stressRow.error === undefined
  const optimizeBest = optimizeCall.data?.ranked[0]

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
          <span className="eyebrow">Strategy Lab</span>
          <h1>쉬운 모드</h1>
          <div className="page-sub">
            종목만 입력하면 백테스트·전략 비교·파라미터 최적화·스트레스 테스트·신호 확인을 한 번에
            돌려서 결과만 알려드려요. 세부 설정은 신경 안 써도 돼요.
          </div>
        </div>
      </div>

      <div className="card">
        <div className="field-grid">
          <Field label="종목" hint="회사 이름(예: 삼성전자)이나 코드(예: 005930, AAPL)를 입력하세요.">
            <SymbolPicker value={symbol} onChange={setSymbol} placeholder="회사 이름 또는 종목 코드" />
          </Field>
        </div>
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" onClick={handleRun} disabled={compareCall.loading || !symbol}>
            {compareCall.loading ? <span className="spinner" /> : "결과 보기"}
          </button>
          {compareCall.error && <span className="error-box">{compareCall.error}</span>}
        </div>
      </div>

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

          <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
            <span style={{ fontSize: 15, fontWeight: 600 }}>
              {isBench
                ? "그냥 사서 계속 들고 있는 게(바이앤홀드) 가장 좋았어요"
                : `${best.strategy_label} 전략이 가장 좋았어요`}
            </span>
            <PctTick value={best.metrics.total_return_pct} />
          </div>

          {!isBench && bench && (
            <div className="hint" style={{ marginTop: 10 }}>
              그냥 사서 계속 들고 있기(바이앤홀드)보다{" "}
              <PctTick value={best.metrics.total_return_pct - bench.metrics.total_return_pct} suffix="%p" /> 더 좋았어요.
            </div>
          )}

          <div className="hint" style={{ marginTop: 6 }}>
            다만 이 기간 중 최고점 대비 최대 -{best.metrics.max_drawdown_pct.toFixed(1)}%까지 떨어진 적이 있었어요 — 그만큼의
            손실은 견딜 각오가 필요해요.
          </div>

          {skipped.length > 0 && (
            <div className="hint" style={{ marginTop: 6 }}>
              {skipped.map((s) => s.strategy_label).join(", ")} 전략은 데이터가 부족해서 계산하지 못했어요.
            </div>
          )}

          <hr className="divider" />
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
              <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
                <span
                  className={`badge ${
                    signalCall.data.action === "BUY" ? "rise" : signalCall.data.action === "SELL" ? "fall" : "accent"
                  }`}
                  style={{ fontSize: 13, padding: "6px 14px" }}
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
            <div style={{ fontSize: 14, lineHeight: 1.7 }}>
              최근 데이터를 1년 단위로 겹치게 나눠 반복 검증했을 때, {best.strategy_label} 전략은 평균{" "}
              <PctTick value={stressRow.mean_return_pct} />, 승률{" "}
              {stressRow.win_rate_pct !== undefined ? `${stressRow.win_rate_pct.toFixed(1)}%` : "—"}였고, 최악의
              구간에서는 <PctTick value={stressRow.worst_return_pct} />까지도 났었어요.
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
            <div style={{ fontSize: 14, lineHeight: 1.7 }}>
              혹시 MA 크로스 전략을 쓴다면, 여러 구간에서 반복 검증했을 때 단기 {String(optimizeBest.short_window)}일 / 장기{" "}
              {String(optimizeBest.long_window)}일 조합이 가장 안정적이었어요 (승률 {optimizeBest.win_rate_pct.toFixed(1)}%, 평균{" "}
              <PctTick value={optimizeBest.mean_return_pct} />).
              <div className="hint" style={{ marginTop: 6 }}>
                다만 이건 과거 데이터에 맞춰본 결과일 뿐이라 앞으로도 그대로 통한다는 보장은 없어요 — 참고만 하세요.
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
