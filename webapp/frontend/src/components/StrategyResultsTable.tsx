import { Num, PctTick } from "./PctTick"
import type { BacktestResult } from "../types"

/** 전략별 성과 표. 전략 비교/쉬운 모드에서 공용으로 쓴다. */
export function StrategyResultsTable({ rows }: { rows: BacktestResult[] }) {
  return (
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
  )
}
