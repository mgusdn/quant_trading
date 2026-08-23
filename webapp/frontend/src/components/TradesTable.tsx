import type { Trade } from "../types"
import { Num, PctTick } from "./PctTick"

function fmtTime(t: string | null) {
  if (!t) return "—"
  return t.replace("T", " ").slice(0, 16)
}

export function TradesTable({ trades }: { trades: Trade[] }) {
  if (trades.length === 0) {
    return <div className="empty">체결된 거래가 없어요.</div>
  }
  const rows = [...trades].reverse().slice(0, 30)
  return (
    <div className="table-wrap">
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
              <td className="mono">{fmtTime(t.entry_time)}</td>
              <td>
                <Num value={t.entry_price} />
              </td>
              <td className="mono">{fmtTime(t.exit_time)}</td>
              <td>{t.exit_price !== null ? <Num value={t.exit_price} /> : <span className="badge accent">보유중</span>}</td>
              <td>
                <PctTick value={t.return_pct} />
              </td>
              <td className="mono neutral">{t.exit_reason ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {trades.length > 30 && <div className="hint" style={{ marginTop: 8 }}>최근 30건만 표시 (전체 {trades.length}건)</div>}
    </div>
  )
}
