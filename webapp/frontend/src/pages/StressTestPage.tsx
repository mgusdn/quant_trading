import { useState } from "react"
import { api } from "../api"
import { PctTick } from "../components/PctTick"
import { useAsync } from "../useAsync"
import type { StressTestWindowResult } from "../types"

function isEvaluated(r: StressTestWindowResult): boolean {
  return r.error === undefined
}

export function StressTestPage() {
  const [symbol, setSymbol] = useState("005930")
  const [count, setCount] = useState(1000)
  const [windowDays, setWindowDays] = useState(252)
  const [stepDays, setStepDays] = useState(126)
  const [feeBps, setFeeBps] = useState(5)
  const [slippageBps, setSlippageBps] = useState(5)

  const { data, error, loading, run } = useAsync(api.stresstest)

  const handleRun = () => {
    run({
      symbol, count, window_days: windowDays, step_days: stepDays,
      fee_bps: feeBps, slippage_bps: slippageBps,
    })
  }

  const rows = data ? Object.entries(data.results) : []

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>스트레스 테스트</h1>
          <div className="page-sub">
            전체 기간 한 번의 백테스트는 우연한 상승장에 좌우될 수 있어요 — 겹치는 롤링 구간으로
            나눠 전략이 얼마나 일관되게 통하는지 봅니다.
          </div>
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
            <label>수집 캔들 개수</label>
            <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
          </div>
          <div className="field">
            <label>구간 길이(거래일)</label>
            <input type="number" value={windowDays} onChange={(e) => setWindowDays(Number(e.target.value))} />
          </div>
          <div className="field">
            <label>이동 간격(거래일)</label>
            <input type="number" value={stepDays} onChange={(e) => setStepDays(Number(e.target.value))} />
          </div>
          <div className="field">
            <label>수수료 bp</label>
            <input type="number" value={feeBps} onChange={(e) => setFeeBps(Number(e.target.value))} />
          </div>
          <div className="field">
            <label>슬리피지 bp</label>
            <input type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
          </div>
        </div>
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" onClick={handleRun} disabled={loading || !symbol}>
            {loading ? <span className="spinner" /> : "스트레스 테스트 실행"}
          </button>
          {error && <span className="error-box">{error}</span>}
        </div>
      </div>

      {data && (
        <div className="card">
          <div className="card-title">
            <span>
              {data.symbol} · 구간 {data.window_days}일 / {data.step_days}일 간격
            </span>
            <span className="hint">
              캔들 {data.candle_count}개 → 구간 {data.windows_used}개
            </span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>전략</th>
                  <th>평균</th>
                  <th>중앙값</th>
                  <th>최악</th>
                  <th>최선</th>
                  <th>승률</th>
                  <th>최악 MDD</th>
                  <th>거래수</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(([key, r]) => (
                  <tr key={key}>
                    <td>{r.strategy_label}</td>
                    {isEvaluated(r) ? (
                      <>
                        <td>
                          <PctTick value={r.mean_return_pct} />
                        </td>
                        <td>
                          <PctTick value={r.median_return_pct} />
                        </td>
                        <td>
                          <PctTick value={r.worst_return_pct} />
                        </td>
                        <td>
                          <PctTick value={r.best_return_pct} />
                        </td>
                        <td className="mono">
                          {r.win_rate_pct !== undefined ? `${r.win_rate_pct.toFixed(1)}%` : "—"}
                        </td>
                        <td className="fall">
                          {r.worst_mdd_pct !== undefined ? `-${r.worst_mdd_pct.toFixed(2)}%` : "—"}
                        </td>
                        <td className="mono">{r.total_trades}</td>
                      </>
                    ) : (
                      <td colSpan={7} className="hint">
                        스킵 — {r.error} ({r.skipped}개 구간)
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <hr className="divider" />
          <div className="hint">
            ⚠️ 같은 종목의 겹치는 과거 구간이라 서로 완전히 독립적인 검증은 아니에요. 승률이 낮거나
            최악구간 손실이 크면 그 전략은 이 종목에서 일관성이 부족하다는 신호예요.
          </div>
        </div>
      )}
    </div>
  )
}
