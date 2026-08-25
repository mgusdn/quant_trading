import { useState } from "react"
import { api } from "../api"
import { EquityChart } from "../components/EquityChart"
import { MetricsGrid } from "../components/MetricsGrid"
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
          <div className="field">
            <label>종목 코드</label>
            <input value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="005930 / AAPL" />
          </div>
          <div className="field">
            <label>전략</label>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value as Strategy)}>
              {STRATEGIES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>캔들 개수</label>
            <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
          </div>

          {strategy === "ma" && (
            <>
              <div className="field">
                <label>단기 MA</label>
                <input type="number" value={short} onChange={(e) => setShort(Number(e.target.value))} />
              </div>
              <div className="field">
                <label>장기 MA</label>
                <input type="number" value={long} onChange={(e) => setLong(Number(e.target.value))} />
              </div>
              <div className="field">
                <label>손절 %(선택)</label>
                <input value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} placeholder="예: 5" />
              </div>
              <div className="field">
                <label>익절 %(선택)</label>
                <input value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} placeholder="예: 10" />
              </div>
            </>
          )}

          {strategy === "ibs" && (
            <>
              <div className="field">
                <label>매수 임계값</label>
                <input type="number" step="0.05" value={ibsBuy} onChange={(e) => setIbsBuy(Number(e.target.value))} />
              </div>
              <div className="field">
                <label>매도 임계값</label>
                <input type="number" step="0.05" value={ibsSell} onChange={(e) => setIbsSell(Number(e.target.value))} />
              </div>
            </>
          )}

          {strategy === "vbo" && (
            <div className="field">
              <label>돌파 계수 k</label>
              <input type="number" step="0.1" value={k} onChange={(e) => setK(Number(e.target.value))} />
            </div>
          )}

          {strategy === "vote" && (
            <div className="field">
              <label>필요 투표 수</label>
              <input type="number" min={1} max={3} value={minVotes} onChange={(e) => setMinVotes(Number(e.target.value))} />
            </div>
          )}

          {strategy === "portfolio" && (
            <div className="field" style={{ minWidth: 220 }}>
              <label>배분 (전략:비중,...)</label>
              <input value={allocations} onChange={(e) => setAllocations(e.target.value)} />
            </div>
          )}

          {strategy !== "portfolio" && (
            <>
              <div className="field">
                <label>수수료 bp</label>
                <input type="number" value={feeBps} onChange={(e) => setFeeBps(Number(e.target.value))} />
              </div>
              <div className="field">
                <label>슬리피지 bp</label>
                <input type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
              </div>
              <div className="field">
                <label>레짐 지수(선택)</label>
                <input value={regimeIndex} onChange={(e) => setRegimeIndex(e.target.value)} placeholder="예: KOSPI" />
              </div>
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
