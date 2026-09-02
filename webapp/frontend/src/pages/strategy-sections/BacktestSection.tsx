import { useEffect, useState } from "react"
import { api } from "../../api"
import { EquityChart } from "../../components/EquityChart"
import { Field } from "../../components/Field"
import { MetricsGrid } from "../../components/MetricsGrid"
import { PctTick } from "../../components/PctTick"
import { TradesTable } from "../../components/TradesTable"
import { useAsync } from "../../useAsync"
import {
  DEFAULT_COUNT, ROBUST_COUNT, STRATEGY_OPTIMIZE_HINT,
  describeRobustParams, mapRobustParamsToApiParams,
} from "../../strategyMeta"
import type { BacktestResponse, OptimizeRobustRanked, Strategy } from "../../types"

interface AutoResult {
  description: string
  robust: OptimizeRobustRanked
  backtest: BacktestResponse
}

export function BacktestSection({
  strategy,
  symbol,
}: {
  strategy: Strategy
  symbol: string
}) {
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [mode, setMode] = useState<"auto" | "manual" | null>(null)

  // "직접 설정(고급)" 전용 — 평소엔 안 보임.
  const [count, setCount] = useState(300)
  const [short, setShort] = useState(5)
  const [long, setLong] = useState(20)
  const [stopLoss, setStopLoss] = useState("")
  const [takeProfit, setTakeProfit] = useState("")
  const [trailingStop, setTrailingStop] = useState("")
  const [ibsBuy, setIbsBuy] = useState(0.2)
  const [ibsSell, setIbsSell] = useState(0.8)
  const [k, setK] = useState(0.5)
  const [minVotes, setMinVotes] = useState(2)
  const [allocations, setAllocations] = useState("combo:0.5,vote:0.5")
  const [feeBps, setFeeBps] = useState(0)
  const [slippageBps, setSlippageBps] = useState(0)
  const [regimeIndex, setRegimeIndex] = useState("")

  const autoCall = useAsync(async (): Promise<AutoResult> => {
    const robustRes = await api.optimizeRobust({
      symbol, strategy, count: ROBUST_COUNT, top: 1,
      window_days: 252, step_days: 126, metric: "win_rate_pct",
      fee_bps: 0, slippage_bps: 0,
    })
    const best = robustRes.ranked[0]
    if (!best) {
      throw new Error(
        "이 종목·구간에서는 여러 구간에 걸쳐 안정적인 조합을 찾지 못했어요 — 캔들이 부족하거나 " +
        "변동성이 너무 낮을 수 있어요. \"직접 설정(고급)\"에서 캔들 개수를 늘려 다시 시도해보세요.",
      )
    }
    const mapped = mapRobustParamsToApiParams(strategy, best)
    const bt = await api.backtest({
      symbol, strategy, count: DEFAULT_COUNT, fee_bps: 0, slippage_bps: 0, ...mapped,
    })
    return { description: describeRobustParams(strategy, best), robust: best, backtest: bt }
  })

  const manualCall = useAsync(api.backtest)

  const runAuto = () => {
    setMode("auto")
    autoCall.run()
  }
  const runManual = () => {
    setMode("manual")
    manualCall.run({
      symbol, strategy, count, short, long,
      stop_loss: stopLoss || undefined, take_profit: takeProfit || undefined,
      trailing_stop: trailingStop || undefined,
      ibs_buy: ibsBuy, ibs_sell: ibsSell, k, min_votes: minVotes, allocations,
      fee_bps: feeBps, slippage_bps: slippageBps, regime_index: regimeIndex || undefined,
    })
  }

  // 탭을 열자마자(=이 컴포넌트가 마운트되자마자) 자동 프리셋으로 바로 결과를 보여준다 —
  // "백테스트"/"신호 확인" 탭을 누르는 것 자체가 실행 버튼을 누르는 것과 같아야 한다.
  useEffect(() => {
    if (!symbol) return
    runAuto()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const loading = mode === "auto" ? autoCall.loading : manualCall.loading
  const error = mode === "auto" ? autoCall.error : manualCall.error
  const auto = mode === "auto" ? autoCall.data : null
  const manual = mode === "manual" ? manualCall.data : null

  return (
    <>
      <div className="card">
        <div className="btn-row" style={{ justifyContent: "space-between" }}>
          <button className="btn" onClick={runAuto} disabled={loading || !symbol}>
            {loading && mode === "auto" ? <span className="spinner" /> : "백테스트 실행"}
          </button>
          <button className="study-link" onClick={() => setAdvancedOpen((v) => !v)}>
            직접 설정(고급) {advancedOpen ? "▴" : "▾"}
          </button>
        </div>
        {error && <div className="error-box" style={{ marginTop: 12 }}>{error}</div>}

        {advancedOpen && (
          <>
            <hr className="divider" />
            <div className="field-grid">
              <Field label="캔들 개수" hint="이 개수만큼 과거 봉을 가져와요. 200일선을 쓰는 콤보/투표/포트폴리오는 최소 300개 이상 필요해요.">
                <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
              </Field>

              {strategy === "ma" && (
                <>
                  <Field label="단기 MA" hint="짧은 이동평균 기간(기본 5). 값이 작을수록 신호는 빨라지지만 가짜 신호도 늘어요.">
                    <input type="number" value={short} onChange={(e) => setShort(Number(e.target.value))} />
                  </Field>
                  <Field label="장기 MA" hint="긴 이동평균 기간(기본 20). 값이 클수록 추세 판단은 신중해지지만 진입·청산이 늦어져요.">
                    <input type="number" value={long} onChange={(e) => setLong(Number(e.target.value))} />
                  </Field>
                  <Field label="손절 %(선택)" hint="진입가 대비 이 비율만큼 종가가 떨어지면 즉시 매도해요 (예: 5 → -5%). 비워두면 손절 없이 데드크로스만 기다려요.">
                    <input value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} placeholder="예: 5" />
                  </Field>
                  <Field label="익절 %(선택)" hint="진입가 대비 이 비율만큼 종가가 오르면 즉시 매도해요 (예: 10 → +10%). 비워두면 익절 없이 계속 보유해요.">
                    <input value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} placeholder="예: 10" />
                  </Field>
                  <Field label="트레일링 스탑 %(선택)" hint="진입 이후 고점(종가 기준) 대비 이 비율만큼 하락하면 즉시 매도해요 (예: 3 → 고점 대비 -3%). 비워두면 미사용.">
                    <input value={trailingStop} onChange={(e) => setTrailingStop(e.target.value)} placeholder="예: 3" />
                  </Field>
                </>
              )}

              {strategy === "ibs" && (
                <>
                  <Field label="매수 임계값" hint="종가 위치(IBS)가 이 값보다 낮으면 매수해요 (기본 0.2=저가 근처). 낮출수록 더 확실한 저점에서만 진입해 매매가 줄어요.">
                    <input type="number" step="0.05" value={ibsBuy} onChange={(e) => setIbsBuy(Number(e.target.value))} />
                  </Field>
                  <Field label="매도 임계값" hint="IBS가 이 값보다 높으면 매도해요 (기본 0.8=고가 근처). 높일수록 더 오래 들고 가요.">
                    <input type="number" step="0.05" value={ibsSell} onChange={(e) => setIbsSell(Number(e.target.value))} />
                  </Field>
                </>
              )}

              {strategy === "vbo" && (
                <Field label="돌파 계수 k" hint="전일 변동폭(고가-저가)에 곱해 오늘 목표가를 정해요 (기본 0.5). 작을수록 쉽게 돌파해 매매가 잦아지고, 클수록 확실한 돌파만 잡아요.">
                  <input type="number" step="0.1" value={k} onChange={(e) => setK(Number(e.target.value))} />
                </Field>
              )}

              {strategy === "vote" && (
                <Field label="필요 투표 수" hint="MA·MACD·돈치안 3개 중 몇 개가 동의해야 매매할지예요 (기본 2=과반). 3으로 올리면 만장일치라 더 신중해지고 매매는 줄어요.">
                  <input type="number" min={1} max={3} value={minVotes} onChange={(e) => setMinVotes(Number(e.target.value))} />
                </Field>
              )}

              {strategy === "portfolio" && (
                <Field
                  label="배분 (전략:비중,...)"
                  hint="전략:비중 쌍을 콤마로 나열, 비중 합은 반드시 1.0 (예: combo:0.5,vote:0.5). 상관관계 낮은 전략끼리 섞을수록 효과가 커요."
                  style={{ minWidth: 220 }}
                >
                  <input value={allocations} onChange={(e) => setAllocations(e.target.value)} />
                </Field>
              )}

              {strategy !== "portfolio" && (
                <>
                  <Field label="수수료 bp" hint="1bp = 0.01%. 매수·매도마다 각각 적용돼요 (예: 15 → 0.15%). 실제 증권사 수수료율에 맞춰 입력하세요.">
                    <input type="number" value={feeBps} onChange={(e) => setFeeBps(Number(e.target.value))} />
                  </Field>
                  <Field label="슬리피지 bp" hint="실제 체결가가 예상가보다 불리하게 벌어지는 정도를 bp로 반영해요. 기본 0이면 반영 안 함.">
                    <input type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
                  </Field>
                  <Field label="레짐 지수(선택)" hint="지정하면 이 지수가 200일선 아래인 날은 신규 매수만 막아요 (예: KOSPI). 이미 보유한 포지션의 매도는 그대로 허용돼요.">
                    <input value={regimeIndex} onChange={(e) => setRegimeIndex(e.target.value)} placeholder="예: KOSPI" />
                  </Field>
                </>
              )}
            </div>

            <div className="btn-row" style={{ marginTop: 16 }}>
              <button className="btn btn-secondary" onClick={runManual} disabled={manualCall.loading || !symbol}>
                {manualCall.loading ? <span className="spinner" /> : "직접 파라미터로 실행"}
              </button>
            </div>
          </>
        )}
      </div>

      {auto && (
        <div className="card">
          <div className="card-title">
            <span>
              {auto.backtest.result.strategy_label} · {auto.backtest.result.symbol}
            </span>
            <span className="hint">캔들 {auto.backtest.candle_count}개</span>
          </div>
          <div className="hint" style={{ marginBottom: 14 }}>
            💡 자동으로 고른 파라미터: <b>{auto.description}</b> — 최근 여러 구간(1년씩 반년 간격)에서
            승률이 가장 높았던 조합이에요. {STRATEGY_OPTIMIZE_HINT[strategy]}
          </div>

          <MetricsGrid m={auto.backtest.result.metrics} />

          <hr className="divider" />
          <div className="eyebrow" style={{ marginBottom: 8 }}>
            롤링 구간 일관성 (구간 {auto.robust.windows_evaluated}개)
          </div>
          <div className="stat-grid">
            <div className="stat">
              <div className="stat-label">평균 수익률</div>
              <div className="stat-value"><PctTick value={auto.robust.mean_return_pct} /></div>
            </div>
            <div className="stat">
              <div className="stat-label">최악 구간</div>
              <div className="stat-value"><PctTick value={auto.robust.worst_return_pct} /></div>
            </div>
            <div className="stat">
              <div className="stat-label">최선 구간</div>
              <div className="stat-value"><PctTick value={auto.robust.best_return_pct} /></div>
            </div>
            <div className="stat">
              <div className="stat-label">승률</div>
              <div className="stat-value">{auto.robust.win_rate_pct.toFixed(1)}%</div>
            </div>
            <div className="stat">
              <div className="stat-label">최악 MDD</div>
              <div className="stat-value fall">-{auto.robust.worst_mdd_pct.toFixed(2)}%</div>
            </div>
          </div>

          {auto.backtest.regime_coverage && (
            <div className="hint" style={{ marginTop: 12 }}>
              레짐 필터({auto.backtest.regime_coverage.index}) 커버리지: 전체{" "}
              {auto.backtest.regime_coverage.total_days}일 중 {auto.backtest.regime_coverage.covered_days}일에
              지수 데이터가 적용됐어요 ({auto.backtest.regime_coverage.coverage_pct}%).
            </div>
          )}

          {auto.backtest.result.correlations && (
            <div className="hint" style={{ marginTop: 12 }}>
              구성전략 상관계수:{" "}
              {Object.entries(auto.backtest.result.correlations).map(([pair, v], i) => (
                <span key={pair} className="mono">
                  {i > 0 && ", "}
                  {pair}=<span className={v >= 0 ? "rise" : "fall"}>{v >= 0 ? "+" : ""}{v.toFixed(2)}</span>
                </span>
              ))}
              {" "}— 낮을수록(0에 가까울수록) 분산 효과가 큼
            </div>
          )}

          <hr className="divider" />
          <EquityChart
            series={[
              { name: auto.backtest.result.strategy_label, color: "var(--accent)", curve: auto.backtest.result.equity_curve },
              ...(auto.backtest.benchmark
                ? [{ name: "바이앤홀드", color: "var(--text-faint)", curve: auto.backtest.benchmark.equity_curve }]
                : []),
            ]}
          />

          <hr className="divider" />
          <TradesTable trades={auto.backtest.result.trades} />
        </div>
      )}

      {manual && (
        <div className="card">
          <div className="card-title">
            <span>
              {manual.result.strategy_label} · {manual.result.symbol} · 직접 설정
            </span>
            <span className="hint">캔들 {manual.candle_count}개</span>
          </div>
          <MetricsGrid m={manual.result.metrics} />

          {manual.regime_coverage && (
            <div className="hint" style={{ marginTop: 12 }}>
              레짐 필터({manual.regime_coverage.index}) 커버리지: 전체{" "}
              {manual.regime_coverage.total_days}일 중 {manual.regime_coverage.covered_days}일에 지수
              데이터가 적용됐어요 ({manual.regime_coverage.coverage_pct}%).
            </div>
          )}

          {manual.result.correlations && (
            <div className="hint" style={{ marginTop: 12 }}>
              구성전략 상관계수:{" "}
              {Object.entries(manual.result.correlations).map(([pair, v], i) => (
                <span key={pair} className="mono">
                  {i > 0 && ", "}
                  {pair}=<span className={v >= 0 ? "rise" : "fall"}>{v >= 0 ? "+" : ""}{v.toFixed(2)}</span>
                </span>
              ))}
              {" "}— 낮을수록(0에 가까울수록) 분산 효과가 큼
            </div>
          )}

          <hr className="divider" />
          <EquityChart
            series={[
              { name: manual.result.strategy_label, color: "var(--accent)", curve: manual.result.equity_curve },
              ...(manual.benchmark
                ? [{ name: "바이앤홀드", color: "var(--text-faint)", curve: manual.benchmark.equity_curve }]
                : []),
            ]}
          />

          <hr className="divider" />
          <TradesTable trades={manual.result.trades} />
        </div>
      )}
    </>
  )
}
