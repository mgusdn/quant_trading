import { useState } from "react"
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { api } from "../api"
import { Field } from "../components/Field"
import { PctTick, Num } from "../components/PctTick"
import { SymbolPicker } from "../components/SymbolPicker"
import { useAsync } from "../useAsync"
import type { BacktestResult } from "../types"

function isResult(r: unknown): r is BacktestResult {
  return typeof r === "object" && r !== null && "metrics" in r
}

export function ComparePage() {
  const [symbol, setSymbol] = useState("005930")
  const [count, setCount] = useState(400)
  const { data, error, loading, run } = useAsync(api.compare)

  // 총수익률 내림차순 — 그래프와 표가 같은 순서로 보이도록 여기서 한 번만 정렬한다.
  const rows = (data?.results.filter(isResult) ?? [])
    .sort((a, b) => b.metrics.total_return_pct - a.metrics.total_return_pct)
  const chartData = rows.map((r) => ({
    name: r.strategy,
    label: r.strategy_label,
    value: r.metrics.total_return_pct,
  }))

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>전략 비교</h1>
          <div className="page-sub">ma/ibs/combo/vbo/vote/portfolio 를 기본 파라미터로 한 번에 돌려 비교해요.</div>
        </div>
      </div>

      <div className="card">
        <div className="field-grid">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
          <Field label="캔들 개수" hint="이 개수만큼 과거 봉을 가져와요. 200일선을 쓰는 콤보/투표/포트폴리오까지 포함하려면 최소 300개 이상 필요해요.">
            <input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
          </Field>
        </div>
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" onClick={() => run(symbol, count)} disabled={loading || !symbol}>
            {loading ? <span className="spinner" /> : "비교 실행"}
          </button>
          {error && <span className="error-box">{error}</span>}
        </div>
      </div>

      {rows.length > 0 && (
        <div className="card">
          <div className="card-title">
            <span>{data?.symbol} 총수익률 비교</span>
            <span className="hint">캔들 {data?.candle_count}개</span>
          </div>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={chartData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
              <XAxis
                dataKey="name"
                tick={{ fill: "var(--text-dim)", fontSize: 11, fontFamily: "var(--font-mono)" }}
                axisLine={{ stroke: "var(--border)" }}
                tickLine={false}
              />
              <YAxis
                tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
                tickFormatter={(v) => `${v}%`}
                axisLine={false}
                tickLine={false}
                width={44}
              />
              <Tooltip
                formatter={(v, _n, item) => {
                  const n = Number(v)
                  const label = (item?.payload as { label?: string } | undefined)?.label ?? "총수익률"
                  return [`${n >= 0 ? "+" : ""}${n.toFixed(2)}%`, label]
                }}
                contentStyle={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                  fontSize: 12,
                }}
              />
              <Bar dataKey="value" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                {chartData.map((d, i) => (
                  <Cell key={i} fill={d.value >= 0 ? "var(--rise)" : "var(--fall)"} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>

          <hr className="divider" />
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>전략</th>
                  <th>총수익률</th>
                  <th>CAGR</th>
                  <th>MDD</th>
                  <th>샤프</th>
                  <th>거래수</th>
                  <th>승률</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                    <tr key={r.strategy}>
                      <td>{r.strategy_label}</td>
                      <td>
                        <PctTick value={r.metrics.total_return_pct} />
                      </td>
                      <td>
                        <PctTick value={r.metrics.cagr_pct} />
                      </td>
                      <td className="fall">-{r.metrics.max_drawdown_pct.toFixed(2)}%</td>
                      <td>
                        <Num value={r.metrics.sharpe_ratio} />
                      </td>
                      <td className="mono">{r.metrics.trade_count}</td>
                      <td className="mono">
                        {r.metrics.win_rate_pct !== null ? `${r.metrics.win_rate_pct.toFixed(1)}%` : "—"}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
