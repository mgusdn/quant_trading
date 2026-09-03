import { STRATEGY_LABEL } from "../strategyMeta"
import type { Strategy, Trade } from "../types"
import { Num, PctTick } from "./PctTick"

function fmtTime(t: string | null) {
  if (!t) return "—"
  return t.replace("T", " ").slice(0, 16)
}

// toss/backtest.py 의 exit_reason 코드 → 한국어. 백엔드 내부 구현명을 그대로 노출하지
// 않기 위한 번역 테이블(리뷰 지적 대응). 새 코드가 추가되면 여기도 함께 갱신해야 한다.
const EXIT_REASON_LABEL: Record<string, string> = {
  cross: "평균선 교차",
  stop_loss: "손절",
  take_profit: "익절",
  trailing_stop: "트레일링 스탑",
  trailing_take_profit: "트레일링 테이크프로핏",
  signal: "신호 청산",
  max_hold: "보유기간 만료",
  next_open: "다음날 시가 청산",
  end_of_data: "종료 시점 청산",
}

/** "stop_loss(DCA 2회 추가매수)" 처럼 코드 뒤에 이미 한국어 부연설명이 괄호로 붙는 경우가
 * 있어서, 괄호 앞부분(코드)만 번역하고 뒤는 그대로 둔다. */
function translateBase(code: string): string {
  const parenIdx = code.indexOf("(")
  if (parenIdx === -1) return EXIT_REASON_LABEL[code] ?? code
  const key = code.slice(0, parenIdx)
  const rest = code.slice(parenIdx)
  return (EXIT_REASON_LABEL[key] ?? key) + rest
}

/** 포트폴리오 전략은 "ma:cross" 처럼 "구성전략:사유"를 콜론으로 합쳐 내려온다. */
function translateExitReason(reason: string | null): string {
  if (!reason) return "—"
  const colonIdx = reason.indexOf(":")
  if (colonIdx !== -1) {
    const stratKey = reason.slice(0, colonIdx)
    const rest = reason.slice(colonIdx + 1)
    const stratLabel = STRATEGY_LABEL[stratKey as Strategy] ?? stratKey
    return `${stratLabel}: ${translateBase(rest)}`
  }
  return translateBase(reason)
}

export function TradesTable({ trades }: { trades: Trade[] }) {
  if (trades.length === 0) {
    return <div className="empty">체결된 거래가 없어요.</div>
  }
  const rows = [...trades].reverse().slice(0, 30)
  return (
    <div className="table-wrap mobile-cards">
      <table>
        <thead>
          <tr>
            <th>진입시각</th>
            <th>진입가</th>
            <th>청산시각</th>
            <th>청산가</th>
            <th>수익률</th>
            <th>사유</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t, i) => (
            <tr key={i}>
              <td className="mono" data-label="진입시각">{fmtTime(t.entry_time)}</td>
              <td data-label="진입가">
                <Num value={t.entry_price} />
              </td>
              <td className="mono" data-label="청산시각">{fmtTime(t.exit_time)}</td>
              <td data-label="청산가">{t.exit_price !== null ? <Num value={t.exit_price} /> : <span className="badge accent">보유중</span>}</td>
              <td data-label="수익률">
                <PctTick value={t.return_pct} />
              </td>
              <td className="mono neutral" data-label="사유">{translateExitReason(t.exit_reason)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {trades.length > 30 && <div className="hint" style={{ marginTop: 8 }}>최근 30건만 표시 (전체 {trades.length}건)</div>}
    </div>
  )
}
