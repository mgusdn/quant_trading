import { useEffect, useState } from "react"
import { api } from "../../api"
import { Field } from "../../components/Field"
import { Num } from "../../components/PctTick"
import { PriceChart } from "../../components/PriceChart"
import { useAsync } from "../../useAsync"
import { DEFAULT_COUNT, ROBUST_COUNT, describeRobustParams, mapRobustParamsToApiParams } from "../../strategyMeta"
import type { SignalResponse, Strategy } from "../../types"

const ACTION_LABEL: Record<string, string> = {
  BUY: "매수 신호", SELL: "매도 신호", HOLD: "관망", MIXED: "전략별로 다름",
}

function badgeClassFor(action: string | undefined): string {
  if (action === "BUY") return "rise"
  if (action === "SELL") return "fall"
  return "accent"
}

// signal.detail은 백엔드가 만든 원시 지표 문자열("MA13=..., MA20=...")이라 그대로 보여주면
// 해석이 필요하다. action/strategy만으로 만들 수 있는 자연어 한 줄을 앞에 덧붙여서 보완한다.
function interpretAction(action: string | undefined): string {
  switch (action) {
    case "BUY":
      return "오늘은 매수 신호가 떴어요. 다만 이미 오른 뒤라면 따라 사기 전에 한 번 더 확인하는 게 좋아요."
    case "SELL":
      return "오늘은 매도 신호가 떴어요. 보유 중이라면 청산을 검토해볼 시점이에요."
    case "MIXED":
      return "전략마다 신호가 갈렸어요. 아래 항목별 결과를 확인해보세요."
    default:
      return "오늘은 관망입니다. 지금 새로 매수 신호가 생긴 상태는 아니에요."
  }
}

const HOLD_NEXT_CHECK: Partial<Record<Strategy, string>> = {
  ma: "짧은 평균선이 다시 꺾이는지, 새로운 매수 신호가 뜨는지 다음에 다시 확인해보세요.",
  ibs: "종가가 저가권으로 눌리며 IBS가 매수 임계값 아래로 내려가는지 다음에 다시 확인해보세요.",
  vbo: "오늘 목표가를 종가가 돌파하는지 다음에 다시 확인해보세요.",
  vote: "여러 지표가 동시에 매수 쪽으로 모이는지 다음에 다시 확인해보세요.",
  combo: "매수 조건이 새로 충족되는지 다음에 다시 확인해보세요.",
  portfolio: "배분된 전략 중 매수 신호가 뜨는 항목이 있는지 다음에 다시 확인해보세요.",
}

interface AutoResult {
  description: string
  signal: SignalResponse
}

export function SignalSection({
  strategy,
  symbol,
}: {
  strategy: Strategy
  symbol: string
}) {
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [mode, setMode] = useState<"auto" | "manual" | null>(null)

  // "직접 설정(고급)" 전용.
  const [count, setCount] = useState(300)
  const [short, setShort] = useState(5)
  const [long, setLong] = useState(20)
  const [guardMaxLosses, setGuardMaxLosses] = useState("")
  const [guardMaxDrawdown, setGuardMaxDrawdown] = useState("")
  const [ibsBuy, setIbsBuy] = useState(0.2)
  const [ibsSell, setIbsSell] = useState(0.8)
  const [k, setK] = useState(0.5)
  const [minVotes, setMinVotes] = useState(2)
  const [allocations, setAllocations] = useState("combo:0.5,vote:0.5")

  const autoCall = useAsync(async (): Promise<AutoResult> => {
    const robustRes = await api.optimizeRobust({
      symbol, strategy, count: ROBUST_COUNT, top: 1,
      window_days: 252, step_days: 126, metric: "win_rate_pct",
      fee_bps: 0, slippage_bps: 0,
    })
    const best = robustRes.ranked[0]
    if (!best) {
      throw new Error(
        "이 종목·구간에서는 여러 구간에 걸쳐 안정적인 조합을 찾지 못했어요 — " +
        "\"직접 설정(고급)\"에서 캔들 개수를 늘려 다시 시도해보세요.",
      )
    }
    const mapped = mapRobustParamsToApiParams(strategy, best)
    const sig = await api.signal({ symbol, strategy, count: DEFAULT_COUNT, ...mapped })
    return { description: describeRobustParams(strategy, best), signal: sig }
  })

  const manualCall = useAsync(api.signal)
  const previewCall = useAsync(api.previewOrder)

  const runAuto = () => {
    setMode("auto")
    autoCall.run()
  }
  const runManual = () => {
    setMode("manual")
    manualCall.run({
      symbol, strategy, count, short, long,
      guard_max_losses: guardMaxLosses || undefined, guard_max_drawdown: guardMaxDrawdown || undefined,
      ibs_buy: ibsBuy, ibs_sell: ibsSell, k, min_votes: minVotes, allocations,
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
  const signal = mode === "auto" ? autoCall.data?.signal : manualCall.data
  const description = mode === "auto" ? autoCall.data?.description : undefined

  const action = signal?.action
  const canPreview = action === "BUY" || action === "SELL"
  const portfolioSub = strategy === "portfolio" && signal?.indicators
    ? (signal.indicators as Record<string, { action: string; detail: string }>)
    : null

  return (
    <>
      <div className="card">
        <div className="toolbar-row">
          <button className="btn" onClick={runAuto} disabled={loading || !symbol}>
            {loading && mode === "auto" ? <span className="spinner" /> : "신호 확인"}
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
              <Field label="캔들 개수" hint="신호 계산에 쓸 과거 봉 개수예요. 워밍업 기간이 긴 전략(콤보/투표/포트폴리오)은 자동으로 더 넉넉히 가져와요.">
                <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
              </Field>

              {strategy === "ma" && (
                <>
                  <Field label="단기 MA" hint="짧은 이동평균 기간(기본 5).">
                    <input type="number" value={short} onChange={(e) => setShort(Number(e.target.value))} />
                  </Field>
                  <Field label="장기 MA" hint="긴 이동평균 기간(기본 20).">
                    <input type="number" value={long} onChange={(e) => setLong(Number(e.target.value))} />
                  </Field>
                  <Field label="가드: 최대 연속손절(선택)" hint="최근 청산 거래가 연속으로 이 횟수만큼 손실이면 BUY 신호를 HOLD로 강제해요. 비워두면 미사용.">
                    <input value={guardMaxLosses} onChange={(e) => setGuardMaxLosses(e.target.value)} placeholder="예: 3" />
                  </Field>
                  <Field label="가드: 최대 낙폭 %(선택)" hint="현재 낙폭(MDD)이 이 비율 이상이면 BUY 신호를 HOLD로 강제해요. 비워두면 미사용.">
                    <input value={guardMaxDrawdown} onChange={(e) => setGuardMaxDrawdown(e.target.value)} placeholder="예: 20" />
                  </Field>
                </>
              )}

              {strategy === "ibs" && (
                <>
                  <Field label="매수 임계값" hint="IBS가 이 값보다 낮으면 매수 신호(기본 0.2).">
                    <input type="number" step="0.05" value={ibsBuy} onChange={(e) => setIbsBuy(Number(e.target.value))} />
                  </Field>
                  <Field label="매도 임계값" hint="IBS가 이 값보다 높으면 매도 신호(기본 0.8).">
                    <input type="number" step="0.05" value={ibsSell} onChange={(e) => setIbsSell(Number(e.target.value))} />
                  </Field>
                </>
              )}

              {strategy === "vbo" && (
                <Field label="돌파 계수 k" hint="전일 변동폭에 곱해 오늘 목표가를 정해요(기본 0.5).">
                  <input type="number" step="0.1" value={k} onChange={(e) => setK(Number(e.target.value))} />
                </Field>
              )}

              {strategy === "vote" && (
                <Field label="필요 투표 수" hint="MA·MACD·돈치안 중 몇 개가 동의해야 신호가 뜰지예요(기본 2).">
                  <input type="number" min={1} max={3} value={minVotes} onChange={(e) => setMinVotes(Number(e.target.value))} />
                </Field>
              )}

              {strategy === "portfolio" && (
                <Field label="배분 (전략:비중,...)" hint="예: combo:0.5,vote:0.5. 배분된 전략마다 신호를 따로 보여줘요." style={{ minWidth: 220 }}>
                  <input value={allocations} onChange={(e) => setAllocations(e.target.value)} />
                </Field>
              )}
            </div>
            <div className="btn-row" style={{ marginTop: 16 }}>
              <button className="btn btn-secondary" onClick={runManual} disabled={manualCall.loading || !symbol}>
                {manualCall.loading ? <span className="spinner" /> : "직접 파라미터로 확인"}
              </button>
            </div>
          </>
        )}
      </div>

      {signal && (
        <div className="card">
          <div className="card-title">
            <span>{signal.symbol} · 캔들 {signal.candle_count}개{mode === "manual" && " · 직접 설정"}</span>
          </div>

          {description && (
            <div className="surface-note" style={{ marginBottom: 14 }}>
              <span className="surface-note-dot" />
              <span>자동 파라미터: <strong>{description}</strong>. 최근 여러 구간에서 승률이 높았던 조합입니다.</span>
            </div>
          )}

          <div className="result-hero">
            <div>
              <div className="result-title" style={{ display: "flex", alignItems: "center", gap: 10 }}>
                {ACTION_LABEL[action ?? "HOLD"]}
                {canPreview && <span className={`badge ${badgeClassFor(action)}`}>{action}</span>}
              </div>
              <div className="hint">{interpretAction(action)}</div>
              <div className="hint" style={{ marginTop: 4, opacity: 0.75 }}>근거: {signal.detail}</div>
            </div>
            {canPreview && (
              <button
                className="btn"
                onClick={() => previewCall.run(symbol, action as "BUY" | "SELL")}
                disabled={previewCall.loading}
              >
                {previewCall.loading ? <span className="spinner" /> : `${action === "BUY" ? "매수" : "매도"} 미리보기`}
              </button>
            )}
          </div>

          {action === "HOLD" && (
            <div className="surface-note" style={{ marginTop: 12 }}>
              <span className="surface-note-dot" />
              <span>{HOLD_NEXT_CHECK[strategy] ?? "새로운 매수 신호가 뜨는지 다음에 다시 확인해보세요."}</span>
            </div>
          )}

          {signal.note && (
            <div className="hint" style={{ marginTop: 8 }}>{signal.note}</div>
          )}

          {portfolioSub && (
            <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              {Object.entries(portfolioSub).map(([key, sub]) => (
                <div key={key} style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span className={`badge ${badgeClassFor(sub.action)}`}>{key}: {ACTION_LABEL[sub.action] ?? sub.action}</span>
                  <span className="hint">{sub.detail}</span>
                </div>
              ))}
            </div>
          )}

          <hr className="divider" />
          <PriceChart
            dates={signal.dates}
            closes={signal.closes}
            shortMa={signal.short_ma}
            longMa={signal.long_ma}
            shortLabel={signal.short_label}
            longLabel={signal.long_label}
          />

          {previewCall.error && (
            <div className="error-box" style={{ marginTop: 14 }}>{previewCall.error}</div>
          )}

          {previewCall.data && (
            <div className="stat-grid" style={{ marginTop: 16 }}>
              <div className="stat">
                <div className="stat-label">주문 유형</div>
                <div className="stat-value" style={{ fontSize: 14 }}>{previewCall.data.note}</div>
              </div>
              {previewCall.data.quantity !== null && (
                <div className="stat">
                  <div className="stat-label">수량</div>
                  <div className="stat-value"><Num value={previewCall.data.quantity} digits={0} />주</div>
                </div>
              )}
              {previewCall.data.buying_power !== null && (
                <div className="stat">
                  <div className="stat-label">매수가능금액</div>
                  <div className="stat-value">
                    <Num value={previewCall.data.buying_power} digits={0} /> {previewCall.data.buying_power_currency}
                  </div>
                </div>
              )}
              {previewCall.data.estimated_cost !== null && (
                <div className="stat">
                  <div className="stat-label">예상 금액</div>
                  <div className="stat-value"><Num value={previewCall.data.estimated_cost} digits={0} /></div>
                </div>
              )}
            </div>
          )}

          <hr className="divider" />
          <div className="surface-note">
            <span className="surface-note-dot" />
            <span>
              이 화면은 미리보기까지만 지원합니다. 실제 주문은 터미널에서{" "}
              <code>python main.py trade {symbol} {action === "SELL" ? "sell" : "buy"} --live</code> 실행 후 확인해야 합니다.
            </span>
          </div>
        </div>
      )}
    </>
  )
}
