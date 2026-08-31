import { useState } from "react"
import { api } from "../api"
import { Field } from "../components/Field"
import { MetricsGrid } from "../components/MetricsGrid"
import { Num, PctTick } from "../components/PctTick"
import { SymbolPicker } from "../components/SymbolPicker"
import { useAsync } from "../useAsync"

type Mode = "plain" | "robust" | "walkforward"

export function OptimizePage() {
  const [mode, setMode] = useState<Mode>("robust")
  const [symbol, setSymbol] = useState("005930")
  const [count, setCount] = useState(1000)
  const [shortMin, setShortMin] = useState(3)
  const [shortMax, setShortMax] = useState(13)
  const [longMin, setLongMin] = useState(15)
  const [longMax, setLongMax] = useState(60)
  const [step, setStep] = useState(2)
  const [top, setTop] = useState(10)
  const [feeBps, setFeeBps] = useState(0)
  const [slippageBps, setSlippageBps] = useState(0)
  // plain 전용
  const [metric, setMetric] = useState("total_return_pct")
  // robust 전용
  const [windowDays, setWindowDays] = useState(252)
  const [stepDays, setStepDays] = useState(126)
  const [robustMetric, setRobustMetric] = useState("win_rate_pct")
  // walkforward 전용
  const [trainRatio, setTrainRatio] = useState(0.7)

  const plainCall = useAsync(api.optimize)
  const robustCall = useAsync(api.optimizeRobust)
  const walkforwardCall = useAsync(api.validate)
  const call = mode === "plain" ? plainCall : mode === "robust" ? robustCall : walkforwardCall

  const handleRun = () => {
    const common = {
      symbol, count, short_min: shortMin, short_max: shortMax,
      long_min: longMin, long_max: longMax, step,
      fee_bps: feeBps, slippage_bps: slippageBps,
    }
    if (mode === "plain") {
      plainCall.run({ ...common, top, metric })
    } else if (mode === "robust") {
      robustCall.run({ ...common, top, window_days: windowDays, step_days: stepDays, metric: robustMetric })
    } else {
      walkforwardCall.run({ ...common, train_ratio: trainRatio, metric })
    }
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>파라미터 최적화</h1>
          <div className="page-sub">
            MA(short,long) 조합을 그리드서치해요. <b>일반</b>은 전체 기간 단일 수익률로,{" "}
            <b>롤링 구간</b>은 겹치는 여러 구간에서의 승률/평균으로, <b>학습/검증 분할</b>은
            앞부분에서 고른 파라미터를 뒷부분에서 재검증해요 — 셋 다 과최적화를 다른 각도로
            점검하는 방법이에요.
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>파라미터</span>
          <div className="btn-row">
            <button
              className={mode === "robust" ? "btn" : "btn btn-secondary"}
              onClick={() => setMode("robust")}
            >
              롤링 구간
            </button>
            <button
              className={mode === "walkforward" ? "btn" : "btn btn-secondary"}
              onClick={() => setMode("walkforward")}
            >
              학습/검증 분할
            </button>
            <button
              className={mode === "plain" ? "btn" : "btn btn-secondary"}
              onClick={() => setMode("plain")}
            >
              일반
            </button>
          </div>
        </div>
        <div className="field-grid">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
          <Field label="캔들 개수" hint="탐색에 쓸 과거 봉 개수예요. 롤링 구간 모드는 구간 길이×횟수만큼 넉넉히 있어야 해요.">
            <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
          </Field>
          <Field label="단기 MA 최소" hint="탐색할 단기 이동평균 하한값이에요. 이 범위 안의 정수를 하나씩 다 시도해요.">
            <input type="number" value={shortMin} onChange={(e) => setShortMin(Number(e.target.value))} />
          </Field>
          <Field label="단기 MA 최대" hint="탐색할 단기 이동평균 상한값이에요(최솟값보다 커야 해요).">
            <input type="number" value={shortMax} onChange={(e) => setShortMax(Number(e.target.value))} />
          </Field>
          <Field label="장기 MA 최소" hint="탐색할 장기 이동평균 하한값이에요. 단기 범위보다 커야 유효한 조합이 나와요.">
            <input type="number" value={longMin} onChange={(e) => setLongMin(Number(e.target.value))} />
          </Field>
          <Field label="장기 MA 최대" hint="탐색할 장기 이동평균 상한값이에요(최솟값보다 커야 해요).">
            <input type="number" value={longMax} onChange={(e) => setLongMax(Number(e.target.value))} />
          </Field>
          <Field label="탐색 간격" hint="범위 안에서 몇 칸씩 건너뛰며 조합을 만들지예요. 값을 키우면 탐색은 빨라지지만 촘촘함이 줄어요.">
            <input type="number" value={step} onChange={(e) => setStep(Number(e.target.value))} />
          </Field>
          {mode !== "walkforward" && (
            <Field label="상위 N개" hint="정렬 기준으로 가장 좋은 조합 몇 개를 표로 보여줄지예요.">
              <input type="number" value={top} onChange={(e) => setTop(Number(e.target.value))} />
            </Field>
          )}
          <Field label="수수료 bp" hint="1bp = 0.01%. 매수·매도마다 각각 적용돼요.">
            <input type="number" value={feeBps} onChange={(e) => setFeeBps(Number(e.target.value))} />
          </Field>
          <Field label="슬리피지 bp" hint="실제 체결가가 예상가보다 불리하게 벌어지는 정도를 bp로 반영해요.">
            <input type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
          </Field>

          {mode === "plain" && (
            <Field label="정렬 기준" hint="전체 기간 단일 성과를 어떤 지표로 줄 세워 상위 N개를 뽑을지예요.">
              <select value={metric} onChange={(e) => setMetric(e.target.value)}>
                <option value="total_return_pct">총수익률</option>
                <option value="sharpe_ratio">샤프비율</option>
                <option value="cagr_pct">CAGR</option>
              </select>
            </Field>
          )}

          {mode === "robust" && (
            <>
              <Field label="구간 길이(거래일)" hint="한 롤링 구간의 길이예요 (기본 252=약 1년치 거래일).">
                <input type="number" value={windowDays} onChange={(e) => setWindowDays(Number(e.target.value))} />
              </Field>
              <Field label="이동 간격(거래일)" hint="다음 구간을 몇 거래일씩 밀어서 겹칠지예요 (기본 126=약 반년). 작을수록 구간 수가 늘어요.">
                <input type="number" value={stepDays} onChange={(e) => setStepDays(Number(e.target.value))} />
              </Field>
              <Field label="정렬 기준" hint="여러 롤링 구간 결과를 어떤 지표로 줄 세울지예요. 승률 기준이 과최적화에 가장 덜 취약해요.">
                <select value={robustMetric} onChange={(e) => setRobustMetric(e.target.value)}>
                  <option value="win_rate_pct">승률</option>
                  <option value="mean_return_pct">평균 수익률</option>
                  <option value="worst_return_pct">최악 구간 수익률</option>
                </select>
              </Field>
            </>
          )}

          {mode === "walkforward" && (
            <>
              <Field label="학습 구간 비율" hint="전체 기간 중 앞부분을 파라미터 고르는 데 쓸 비율이에요 (예: 0.7=앞 70%로 학습, 뒤 30%로 검증).">
                <input
                  type="number" step="0.05" min={0.1} max={0.9}
                  value={trainRatio} onChange={(e) => setTrainRatio(Number(e.target.value))}
                />
              </Field>
              <Field label="학습구간 선정 기준" hint="학습 구간에서 최적 (단기,장기) 조합을 고를 때 쓸 지표예요.">
                <select value={metric} onChange={(e) => setMetric(e.target.value)}>
                  <option value="total_return_pct">총수익률</option>
                  <option value="sharpe_ratio">샤프비율</option>
                  <option value="cagr_pct">CAGR</option>
                </select>
              </Field>
            </>
          )}
        </div>

        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" onClick={handleRun} disabled={call.loading || !symbol}>
            {call.loading ? <span className="spinner" /> : "탐색 실행"}
          </button>
          {call.error && <span className="error-box">{call.error}</span>}
        </div>
      </div>

      {mode === "plain" && plainCall.data && (
        <div className="card">
          <div className="card-title">
            <span>{plainCall.data.symbol} 상위 조합 (기준: {plainCall.data.metric})</span>
            <span className="hint">캔들 {plainCall.data.candle_count}개</span>
          </div>
          {plainCall.data.ranked.length === 0 ? (
            <div className="error-box">
              유효한 (단기,장기) 조합이 없어요 — 단기 범위가 장기 범위보다 전부 크거나 같아요.
              단기 MA 범위를 장기 MA 범위보다 작게 조정해보세요.
            </div>
          ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>순위</th>
                  <th>단기</th>
                  <th>장기</th>
                  <th>총수익률</th>
                  <th>MDD</th>
                  <th>샤프</th>
                  <th>거래수</th>
                </tr>
              </thead>
              <tbody>
                {plainCall.data.ranked.map((r, i) => (
                  <tr key={i}>
                    <td className="mono">{i + 1}</td>
                    <td className="mono">{r.short_window}</td>
                    <td className="mono">{r.long_window}</td>
                    <td>
                      <PctTick value={r.result.metrics.total_return_pct} />
                    </td>
                    <td className="fall">-{r.result.metrics.max_drawdown_pct.toFixed(2)}%</td>
                    <td>
                      <Num value={r.result.metrics.sharpe_ratio} />
                    </td>
                    <td className="mono">{r.result.metrics.trade_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          )}
          <hr className="divider" />
          <div className="hint">
            ⚠️ 같은 데이터로 고른 최적 파라미터는 과최적화 위험이 있어요 — 롤링 구간 모드나
            신호 확인 페이지의 다른 종목으로 교차 검증하세요.
          </div>
        </div>
      )}

      {mode === "robust" && robustCall.data && (
        <div className="card">
          <div className="card-title">
            <span>
              {robustCall.data.symbol} 상위 조합 — 롤링 구간 일관성 (기준: {robustCall.data.metric})
            </span>
            <span className="hint">캔들 {robustCall.data.candle_count}개</span>
          </div>
          {robustCall.data.ranked.length === 0 ? (
            <div className="error-box">
              유효한 (단기,장기) 조합이 없어요 — 단기 범위가 장기 범위보다 전부 크거나 같아요.
              단기 MA 범위를 장기 MA 범위보다 작게 조정해보세요.
            </div>
          ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>순위</th>
                  <th>단기</th>
                  <th>장기</th>
                  <th>평균</th>
                  <th>중앙값</th>
                  <th>최악</th>
                  <th>최선</th>
                  <th>승률</th>
                  <th>최악 MDD</th>
                  <th>구간수</th>
                </tr>
              </thead>
              <tbody>
                {robustCall.data.ranked.map((r, i) => (
                  <tr key={i}>
                    <td className="mono">{i + 1}</td>
                    <td className="mono">{r.short_window}</td>
                    <td className="mono">{r.long_window}</td>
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
                    <td className="mono">{r.win_rate_pct.toFixed(1)}%</td>
                    <td className="fall">-{r.worst_mdd_pct.toFixed(2)}%</td>
                    <td className="mono">{r.windows_evaluated}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          )}
          <hr className="divider" />
          <div className="hint">
            💡 전체 기간 단일 수익률이 아니라 겹치는 롤링 구간에서의 승률/평균 기준이라 일반
            모드보다 과최적화에 덜 취약해요. 그래도 같은 종목의 겹치는 과거 구간이라 완전히
            독립적인 검증은 아니에요.
          </div>
        </div>
      )}

      {mode === "walkforward" && walkforwardCall.data && (
        <div className="card">
          <div className="card-title">
            <span>
              {walkforwardCall.data.symbol} 선택된 파라미터: MA({walkforwardCall.data.short_window},
              {walkforwardCall.data.long_window})
            </span>
            <span className="hint">학습 구간 기준 {metric} 최고</span>
          </div>

          <div className="eyebrow" style={{ marginBottom: 8 }}>학습 구간</div>
          <MetricsGrid m={walkforwardCall.data.train_result.metrics} />

          {walkforwardCall.data.test_result ? (
            <>
              <hr className="divider" />
              <div className="eyebrow" style={{ marginBottom: 8 }}>검증 구간 (처음 보는 데이터)</div>
              <MetricsGrid m={walkforwardCall.data.test_result.metrics} />

              {walkforwardCall.data.test_result.metrics.total_return_pct <
                walkforwardCall.data.train_result.metrics.total_return_pct * 0.5 && (
                <div className="error-box" style={{ marginTop: 14 }}>
                  ⚠️ 검증 구간 성과가 학습 구간보다 많이 낮아요 — 과최적화 신호일 수 있어요. 이
                  파라미터를 실전에 그대로 쓰지 마세요.
                </div>
              )}
            </>
          ) : (
            <>
              <hr className="divider" />
              <div className="hint">검증 구간은 캔들 부족으로 계산 못했어요 (캔들 개수를 늘려보세요).</div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
