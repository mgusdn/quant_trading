import { useState } from "react"
import { api } from "../api"
import { EquityChart } from "../components/EquityChart"
import { Field } from "../components/Field"
import { MetricsGrid } from "../components/MetricsGrid"
import { SymbolPicker } from "../components/SymbolPicker"
import { TradesTable } from "../components/TradesTable"
import { useAsync } from "../useAsync"
import type { Strategy } from "../types"

const STRATEGIES: { value: Strategy; label: string }[] = [
  { value: "ma", label: "MA 크로스" },
  { value: "ibs", label: "IBS 평균회귀" },
  { value: "combo", label: "추세필터+RSI(2)+IBS 콤보" },
  { value: "vbo", label: "변동성 돌파" },
  { value: "vote", label: "투표 앙상블" },
  { value: "portfolio", label: "포트폴리오" },
]

const STRATEGY_HELP: Record<Strategy, string> = {
  ma: "단기/장기 이동평균이 교차할 때 매매해요. 신호는 빠르지만 횡보장에서 가짜 신호(휩쏘)가 잦아요.",
  ibs: "종가가 그날 저가 근처면 매수, 고가 근처면 매도하는 평균회귀예요. 추세장보다 박스권에서 잘 맞아요.",
  combo: "장기 추세가 살아있을 때만 단기 되돌림을 노려요. 필터를 통과한 신호만 쓰니 매매는 줄고 신중해져요.",
  vbo: "전일 변동폭에 계수를 곱한 목표가를 당일 돌파하면 매수, 다음날 시가에 항상 청산하는 단타형이에요.",
  vote: "MA·MACD·돈치안 3개 추세 신호를 투표시켜 과반이 동의할 때만 매매해요. 단독 전략보다 가짜 신호가 줄어요.",
  portfolio: "성격이 반대인 전략들에 자본을 나눠 동시에 운용해요. 한쪽이 부진해도 다른 쪽이 메꿔 낙폭이 줄어요.",
}

export function BacktestPage() {
  const [symbol, setSymbol] = useState("005930")
  const [strategy, setStrategy] = useState<Strategy>("ma")
  const [count, setCount] = useState(300)
  const [short, setShort] = useState(5)
  const [long, setLong] = useState(20)
  const [stopLoss, setStopLoss] = useState("")
  const [takeProfit, setTakeProfit] = useState("")
  const [ibsBuy, setIbsBuy] = useState(0.2)
  const [ibsSell, setIbsSell] = useState(0.8)
  const [k, setK] = useState(0.5)
  const [minVotes, setMinVotes] = useState(2)
  const [allocations, setAllocations] = useState("combo:0.5,vote:0.5")
  const [feeBps, setFeeBps] = useState(0)
  const [slippageBps, setSlippageBps] = useState(0)
  const [regimeIndex, setRegimeIndex] = useState("")

  const { data, error, loading, run } = useAsync(api.backtest)

  const handleRun = () => {
    run({
      symbol,
      strategy,
      count,
      short,
      long,
      stop_loss: stopLoss || undefined,
      take_profit: takeProfit || undefined,
      ibs_buy: ibsBuy,
      ibs_sell: ibsSell,
      k,
      min_votes: minVotes,
      allocations,
      fee_bps: feeBps,
      slippage_bps: slippageBps,
      regime_index: regimeIndex || undefined,
    })
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>백테스트</h1>
          <div className="page-sub">과거 데이터로 전략 하나를 시뮬레이션하고 바이앤홀드와 비교해요.</div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">파라미터</div>
        <div className="field-grid">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
          <Field label="전략" hint={STRATEGY_HELP[strategy]}>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value as Strategy)}>
              {STRATEGIES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </Field>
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
          <button className="btn" onClick={handleRun} disabled={loading || !symbol}>
            {loading ? <span className="spinner" /> : "백테스트 실행"}
          </button>
          {error && <span className="error-box">{error}</span>}
        </div>
      </div>

      {data && (
        <div className="card">
          <div className="card-title">
            <span>
              {data.result.strategy_label} · {data.result.symbol}
            </span>
            <span className="hint">캔들 {data.candle_count}개</span>
          </div>
          <MetricsGrid m={data.result.metrics} />

          {data.regime_coverage && (
            <div className="hint" style={{ marginTop: 12 }}>
              레짐 필터({data.regime_coverage.index}) 커버리지: 전체{" "}
              {data.regime_coverage.total_days}일 중 {data.regime_coverage.covered_days}일에 지수
              데이터가 적용됐어요 ({data.regime_coverage.coverage_pct}%). 나머지는 이동평균
              계산에 필요한 준비 구간이거나 그 지수에 데이터가 없는 날이에요 — 특히 준비 구간은
              레짐 이평 기간이 길수록(기본 200일) 자연스럽게 늘어나요. 수치가 눈에 띄게 낮다면
              (예: 캔들 개수 대비 기대보다 훨씬 적다면) 지수 심볼이 맞는지 확인해보세요.
            </div>
          )}

          {data.result.correlations && (
            <div className="hint" style={{ marginTop: 12 }}>
              구성전략 상관계수:{" "}
              {Object.entries(data.result.correlations).map(([pair, v], i) => (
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
              { name: data.result.strategy_label, color: "var(--accent)", curve: data.result.equity_curve },
              ...(data.benchmark
                ? [{ name: "바이앤홀드", color: "var(--text-faint)", curve: data.benchmark.equity_curve }]
                : []),
            ]}
          />

          <hr className="divider" />
          <TradesTable trades={data.result.trades} />
        </div>
      )}
    </div>
  )
}
