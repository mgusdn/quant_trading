import { Num, PctTick } from "./PctTick"
import type { BacktestResult } from "../types"

/** 전략별 성과 표. 전략 비교/쉬운 모드에서 공용으로 쓴다. */
export function StrategyResultsTable({ rows }: { rows: BacktestResult[] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th title="비교에 사용한 매매 전략">전략</th>
            <th title="투자 기간 전체 동안의 누적 수익률">총수익률</th>
            <th title="CAGR: 연평균 성장률 — 수익률을 1년 기준으로 환산한 값">CAGR</th>
            <th title="MDD: 최대낙폭 — 고점 대비 가장 크게 떨어졌던 비율. 클수록 위험함">MDD</th>
            <th title="샤프비율: 위험(변동성) 대비 수익의 효율성. 높을수록 안정적으로 수익을 냄">샤프</th>
            <th title="이 기간 동안 실제로 발생한 매수·매도 횟수">거래수</th>
            <th title="전체 거래 중 이익으로 끝난 거래의 비율">승률</th>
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
      <div className="term-note">
        CAGR = 연평균 성장률 · MDD = 최대낙폭(고점 대비 최대 하락폭) · 샤프 = 위험 대비 수익 효율(높을수록
        좋음). 항목명에 마우스를 올리면 설명이 더 보여요.
      </div>
    </div>
  )
}
