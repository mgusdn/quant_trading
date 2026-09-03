import type { Metrics } from "../types"
import { Num, PctTick } from "./PctTick"

// 초보자가 지표를 스스로 판단할 수 있도록 정한 상식적인 기준선 — 문헌 표준이 아니라
// "이 정도면 주의가 필요하다" 수준의 참고용 임계값이다(과최적화 방지 원칙과 무관, UI 표시만).
const SHARPE_WARN = 1
const MDD_WARN_PCT = 35
const PF_WARN = 1
const LOW_TRADE_COUNT = 5

export function MetricsGrid({ m }: { m: Metrics }) {
  return (
    <div className="stat-grid">
      <div className="stat">
        <div className="stat-label">총수익률</div>
        <div className="stat-value">
          <PctTick value={m.total_return_pct} />
        </div>
        <div className="term-note">시작부터 지금까지 전체 누적 수익률이에요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">CAGR</div>
        <div className="stat-value">
          <PctTick value={m.cagr_pct} />
        </div>
        <div className="term-note">1년 기준으로 환산한 평균 수익률이에요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">
          최대낙폭(MDD)
          {m.max_drawdown_pct >= MDD_WARN_PCT && <span className="badge fall" style={{ marginLeft: 6 }}>낙폭 큼</span>}
        </div>
        <div className="stat-value fall">
          -{m.max_drawdown_pct.toFixed(2)}%
        </div>
        <div className="term-note">중간에 계좌가 가장 많이 줄었던 폭이에요. 클수록 견디기 힘들어요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">
          샤프비율
          {m.sharpe_ratio !== null && m.sharpe_ratio < SHARPE_WARN && (
            <span className="badge warning" style={{ marginLeft: 6 }}>주의</span>
          )}
        </div>
        <div className="stat-value">
          <Num value={m.sharpe_ratio} digits={2} />
        </div>
        <div className="term-note">수익 대비 얼마나 흔들렸는지 점수예요. 높을수록 안정적이에요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">승률</div>
        <div className="stat-value">
          {m.win_rate_pct !== null ? `${m.win_rate_pct.toFixed(1)}%` : "—"}
        </div>
        <div className="term-note">청산한 거래 중 이익으로 끝난 비율이에요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">
          손익비(PF)
          {m.profit_factor !== null && m.profit_factor < PF_WARN && (
            <span className="badge warning" style={{ marginLeft: 6 }}>주의</span>
          )}
        </div>
        <div className="stat-value">
          <Num value={m.profit_factor} digits={2} />
        </div>
        <div className="term-note">이길 때 번 돈과 질 때 잃은 돈의 비율이에요. 1보다 커야 장기적으로 유리해요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">
          거래수
          {m.trade_count < LOW_TRADE_COUNT && <span className="badge neutral" style={{ marginLeft: 6 }}>거래 적음</span>}
        </div>
        <div className="stat-value">
          {m.trade_count}
          {m.open_trade_count > 0 && <span className="neutral"> (+{m.open_trade_count} 미청산)</span>}
        </div>
        <div className="term-note">거래 수가 적으면 결과의 신뢰도가 낮아요.</div>
      </div>
      <div className="stat">
        <div className="stat-label">평균 수익/손실</div>
        <div className="stat-value" style={{ fontSize: 14 }}>
          <PctTick value={m.avg_win_pct} digits={1} /> / <PctTick value={m.avg_loss_pct} digits={1} />
        </div>
        <div className="term-note">이긴 거래·진 거래 각각의 평균 수익률이에요.</div>
      </div>
    </div>
  )
}
