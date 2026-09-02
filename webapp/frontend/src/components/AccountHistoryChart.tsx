import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { CHART_TOOLTIP_LABEL_STYLE, CHART_TOOLTIP_STYLE } from "./chartStyle"
import type { AccountHistoryItem } from "../types"

/** 계좌 화면을 열 때마다 기록되는 스냅샷(/api/account-history/snapshot)을 시간순으로
 *  이어 그려서 평가손익률 추이를 보여준다. 기록이 2개 미만이면 아직 추이를 그릴 수 없으니
 *  안내 문구만 보여준다. */
export function AccountHistoryChart({ items }: { items: AccountHistoryItem[] }) {
  if (items.length < 2) {
    return (
      <div className="hint">아직 기록된 손익 추이가 없어요. 이 화면을 열 때마다 자동으로 기록돼요.</div>
    )
  }

  const data = items.map((it) => ({
    date: it.timestamp.slice(5, 10),
    rate: it.profit_loss_rate !== null ? it.profit_loss_rate * 100 : null,
  }))

  return (
    <ResponsiveContainer width="100%" height={220}>
      <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="var(--border-soft)" vertical={false} />
        <XAxis
          dataKey="date"
          tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          minTickGap={30}
        />
        <YAxis
          tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
          axisLine={false}
          tickLine={false}
          tickFormatter={(v) => `${v > 0 ? "+" : ""}${v}%`}
          width={48}
        />
        <ReferenceLine y={0} stroke="var(--border)" />
        <Tooltip
          formatter={(value) => {
            const v = Number(value)
            return [`${v >= 0 ? "+" : ""}${v.toFixed(2)}%`, "평가손익률"]
          }}
          contentStyle={CHART_TOOLTIP_STYLE}
          labelStyle={CHART_TOOLTIP_LABEL_STYLE}
        />
        <Line
          type="monotone"
          dataKey="rate"
          name="평가손익률"
          stroke="var(--accent)"
          dot={false}
          strokeWidth={2}
          connectNulls
          isAnimationActive={false}
        />
      </LineChart>
    </ResponsiveContainer>
  )
}
