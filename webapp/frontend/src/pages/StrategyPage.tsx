import { useEffect, useState } from "react"
import { api } from "../api"
import { Field } from "../components/Field"
import { Num, PctTick } from "../components/PctTick"
import { SymbolPicker } from "../components/SymbolPicker"
import { STRATEGY_HELP, STRATEGY_LABEL } from "../strategyMeta"
import { useAsync } from "../useAsync"
import { BacktestSection } from "./strategy-sections/BacktestSection"
import { SignalSection } from "./strategy-sections/SignalSection"
import type { Strategy, StrategySection, StudyHandoff } from "../types"

const SECTIONS: { id: StrategySection; label: string }[] = [
  { id: "backtest", label: "백테스트" },
  { id: "signal", label: "신호 확인" },
]

/** 전략 하나를 다루는 페이지. 종목 코드 하나를 공유하며 백테스트/신호 확인을 오간다.
 *
 * 파라미터는 기본적으로 직접 입력하지 않는다 — "백테스트"/"신호 확인" 탭을 누르는 순간
 * (=그 섹션 컴포넌트가 마운트되는 순간) 롤링 구간 검증(1년 구간, 반년씩 밀어가며 승률
 * 기준)을 자동으로 돌려 가장 안정적이었던 조합을 찾고 그 값으로 바로 실행한다 — 탭을 누르는
 * 것과 별개로 "실행" 버튼을 한 번 더 누를 필요가 없다("예전 파라미터 최적화/스트레스 테스트
 * 탭 두 개가 이 자동 실행 안으로 흡수됨"). 숫자를 직접 만지고 싶으면 각 섹션의
 * "직접 설정(고급)" 토글을 연다. */
export function StrategyPage({
  strategy,
  initial,
  onConsumed,
}: {
  strategy: Strategy
  initial?: StudyHandoff
  onConsumed?: () => void
}) {
  const [symbol, setSymbol] = useState(initial?.symbol ?? "005930")
  const [section, setSection] = useState<StrategySection>(initial?.section ?? "backtest")

  // "쉬운 모드"에서 넘어온 handoff(심볼+섹션)는 이 페이지가 뜨는 순간 이미 seed 값으로
  // 다 반영됐으니, 그 즉시 소비 처리한다 — 안 그러면 나중에 사이드바로 다른 전략에 들어갈 때
  // 옛 handoff 가 남아 엉뚱한 심볼을 다시 채워 넣는다.
  useEffect(() => {
    onConsumed?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">전략 실험</span>
          <h1>{STRATEGY_LABEL[strategy]}</h1>
          <div className="page-sub">{STRATEGY_HELP[strategy]}</div>
        </div>
      </div>

      <div className="card">
        <div className="run-card">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
          <div className="surface-note">
            <span className="surface-note-dot" />
            <span>이 화면은 분석과 주문 미리보기까지만 제공합니다.</span>
          </div>
        </div>
      </div>

      <div className="section-tabs" role="tablist" aria-label={`${STRATEGY_LABEL[strategy]} 보기`}>
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            className={`section-tab ${section === s.id ? "active" : ""}`}
            onClick={() => setSection(s.id)}
            role="tab"
            aria-selected={section === s.id}
          >
            {s.label}
          </button>
        ))}
      </div>

      {section === "backtest" && <BacktestSection strategy={strategy} symbol={symbol} />}
      {section === "signal" && <SignalSection strategy={strategy} symbol={symbol} />}

      {strategy === "portfolio" && <RebalanceCard />}
    </div>
  )
}

/** "종목:비중,종목:비중" 형식 문자열을 파싱한다 — main.py --target / --allocations 와 같은 형식. */
function parseTargetWeights(raw: string): Record<string, number> {
  const target: Record<string, number> = {}
  for (const part of raw.split(",")) {
    const trimmed = part.trim()
    if (!trimmed) continue
    const [symbol, weight] = trimmed.split(":")
    if (!symbol || weight === undefined) continue
    target[symbol.trim()] = Number(weight.trim())
  }
  return target
}

/** run_portfolio(자본 분할 백테스트)와는 별개 개념 — 이건 "실제 계좌"의 보유 종목 비중이
 * 목표 비중에서 얼마나 벗어났는지 계산해 안내만 한다(Hummingbot Inventory Skew 아이디어
 * 참고). 실제 매수/매도는 이 화면에서 절대 실행되지 않는다. */
function RebalanceCard() {
  const [targetInput, setTargetInput] = useState("005930:0.4,069500:0.6")
  const [threshold, setThreshold] = useState(5)
  const plan = useAsync(api.rebalancePlan)

  const check = () => {
    plan.run(parseTargetWeights(targetInput), threshold)
  }

  const symbols = plan.data ? Object.keys(plan.data.current_weights).sort() : []
  const suggestionBySymbol = new Map((plan.data?.suggestions ?? []).map((s) => [s.symbol, s]))

  return (
    <div className="card">
      <div className="card-title">
        <span>리밸런싱 확인</span>
        <span className="hint">실제 계좌 보유 비중 vs 목표 비중 · 참고용, 주문은 나가지 않아요</span>
      </div>

      <div className="run-card">
        <Field
          label="목표 비중 (종목:비중,...)"
          hint="종목코드:비중 쌍을 콤마로 나열, 비중 합은 반드시 1.0이어야 해요 (예: 005930:0.4,069500:0.6)."
          style={{ minWidth: 260 }}
        >
          <input value={targetInput} onChange={(e) => setTargetInput(e.target.value)} />
        </Field>
        <Field
          label="허용 오차(%p)"
          hint="현재 비중과 목표 비중 차이가 이 값 이내면 사소한 차이로 보고 제안에서 제외해요."
        >
          <input
            type="number"
            min={0}
            step={0.5}
            value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))}
          />
        </Field>
      </div>

      <div className="btn-row" style={{ marginTop: 16 }}>
        <button className="btn btn-secondary" onClick={check} disabled={plan.loading}>
          {plan.loading ? <span className="spinner" /> : "리밸런싱 확인"}
        </button>
      </div>

      {plan.error && <div className="error-box">{plan.error}</div>}

      {plan.data && (
        <>
          <div className="surface-note" style={{ marginTop: 16 }}>
            <span className="surface-note-dot" />
            <span>
              전체 평가금액(원화 환산) 약 <Num value={plan.data.total_value} digits={0} />원 —
              실제 매매는 직접 확인하고 판단해서 실행하세요.
            </span>
          </div>
          {plan.data.note && (
            <div className="hint" style={{ marginTop: 8 }}>⚠️ {plan.data.note}</div>
          )}

          <div className="table-wrap mobile-cards" style={{ marginTop: 12 }}>
            <table>
              <thead>
                <tr>
                  <th>종목</th>
                  <th>현재 비중</th>
                  <th>목표 비중</th>
                  <th>차이</th>
                  <th>제안</th>
                </tr>
              </thead>
              <tbody>
                {symbols.map((symbol) => {
                  const current = plan.data!.current_weights[symbol]
                  const target = plan.data!.target_weights[symbol]
                  const suggestion = suggestionBySymbol.get(symbol)
                  return (
                    <tr key={symbol}>
                      <td className="mono" data-label="종목">{symbol}</td>
                      <td className="num" data-label="현재 비중">{current.toFixed(2)}%</td>
                      <td className="num" data-label="목표 비중">{target.toFixed(2)}%</td>
                      <td data-label="차이"><PctTick value={current - target} suffix="%p" /></td>
                      <td data-label="제안">
                        {suggestion ? (
                          <>
                            {suggestion.action === "BUY" ? "매수" : "매도"} 약{" "}
                            <Num value={suggestion.amount} digits={0} />원
                          </>
                        ) : (
                          <span className="hint">이내</span>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {plan.data.suggestions.length === 0 && (
            <div className="empty">모든 종목이 목표 비중과 허용 오차 이내로 맞춰져 있어요 — 제안 없음.</div>
          )}
        </>
      )}
    </div>
  )
}
