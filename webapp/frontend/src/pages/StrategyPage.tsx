import { useEffect, useState } from "react"
import { Field } from "../components/Field"
import { SymbolPicker } from "../components/SymbolPicker"
import { STRATEGY_HELP, STRATEGY_LABEL } from "../strategyMeta"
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
          <span className="eyebrow">Strategy Lab</span>
          <h1>{STRATEGY_LABEL[strategy]}</h1>
          <div className="page-sub">{STRATEGY_HELP[strategy]}</div>
        </div>
      </div>

      <div className="card">
        <div className="field-grid">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
        </div>
      </div>

      <div className="btn-row" style={{ marginTop: 20, marginBottom: 6 }}>
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            className={section === s.id ? "btn" : "btn btn-secondary"}
            onClick={() => setSection(s.id)}
          >
            {s.label}
          </button>
        ))}
      </div>

      {section === "backtest" && <BacktestSection strategy={strategy} symbol={symbol} />}
      {section === "signal" && <SignalSection strategy={strategy} symbol={symbol} />}
    </div>
  )
}
