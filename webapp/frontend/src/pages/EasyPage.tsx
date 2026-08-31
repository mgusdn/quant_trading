import { useState } from "react"
import { api } from "../api"
import { Field } from "../components/Field"
import { PctTick } from "../components/PctTick"
import { StrategyResultsTable } from "../components/StrategyResultsTable"
import { StrategyReturnChart } from "../components/StrategyReturnChart"
import { SymbolPicker } from "../components/SymbolPicker"
import { useAsync } from "../useAsync"
import type { BacktestResult } from "../types"

// combo/vote/portfolio가 200일선을 쓰므로 최소 400개는 있어야 전부 계산된다.
const EASY_CANDLE_COUNT = 400

function isResult(r: unknown): r is BacktestResult {
  return typeof r === "object" && r !== null && "metrics" in r
}

export function EasyPage() {
  const [symbol, setSymbol] = useState("")
  const { data, error, loading, run } = useAsync(api.compare)

  // 총수익률 내림차순 — 1등이 곧 "추천 전략".
  const rows = (data?.results.filter(isResult) ?? [])
    .sort((a, b) => b.metrics.total_return_pct - a.metrics.total_return_pct)
  const skipped = (data?.results ?? []).filter(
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

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>쉬운 모드</h1>
          <div className="page-sub">
            종목만 입력하면 여러 전략을 자동으로 돌려서 과거에 뭐가 제일 좋았는지 알려드려요. 세부 설정은 신경 안 써도 돼요.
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
          <button className="btn" onClick={() => run(symbol, EASY_CANDLE_COUNT)} disabled={loading || !symbol}>
            {loading ? <span className="spinner" /> : "결과 보기"}
          </button>
          {error && <span className="error-box">{error}</span>}
        </div>
      </div>

      {best && (
        <div className="card">
          <div className="card-title">
            <span>{data?.symbol} 결과</span>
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
    </div>
  )
}
