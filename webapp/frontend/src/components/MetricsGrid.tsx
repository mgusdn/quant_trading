import type { Metrics } from "../types"
import { Num, PctTick } from "./PctTick"

export function MetricsGrid({ m }: { m: Metrics }) {
  return (
    <div className="stat-grid">
      <div className="stat">
        <div className="stat-label">총수익률</div>
        <div className="stat-value">
          <PctTick value={m.total_return_pct} />
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">CAGR</div>
        <div className="stat-value">
          <PctTick value={m.cagr_pct} />
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">최대낙폭(MDD)</div>
        <div className="stat-value fall">
          -{m.max_drawdown_pct.toFixed(2)}%
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">샤프비율</div>
        <div className="stat-value">
          <Num value={m.sharpe_ratio} digits={2} />
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">승률</div>
        <div className="stat-value">
          {m.win_rate_pct !== null ? `${m.win_rate_pct.toFixed(1)}%` : "—"}
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">손익비(PF)</div>
        <div className="stat-value">
          <Num value={m.profit_factor} digits={2} />
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">거래수</div>
        <div className="stat-value">
          {m.trade_count}
          {m.open_trade_count > 0 && <span className="neutral"> (+{m.open_trade_count} 미청산)</span>}
        </div>
      </div>
      <div className="stat">
        <div className="stat-label">평균 수익/손실</div>
        <div className="stat-value" style={{ fontSize: 14 }}>
          <PctTick value={m.avg_win_pct} digits={1} /> / <PctTick value={m.avg_loss_pct} digits={1} />
        </div>
      </div>
    </div>
  )
}
