import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { CHART_TOOLTIP_LABEL_STYLE, CHART_TOOLTIP_STYLE } from "./chartStyle"
import type { AccountHistoryItem } from "../types"

/** 계좌 화면을 열 때마다 기록되는 스냅샷(/api/account-history/snapshot)을 시간순으로
 *  이어 그려서 평가손익률 추이를 보여준다. 기록이 2개 미만이면 아직 추이를 그릴 수 없으니
 *  안내 문구만 보여준다.
 *
 *  보조 정보로 원화환산 총자산(KRW 평가금액 + USD 평가금액을 그날 환율로 환산한 값)을
 *  오른쪽 보조축에 점선으로 함께 그린다 — 환율 조회가 안 됐던 날은 그 지점만 끊긴다. */
export function AccountHistoryChart({ items }: { items: AccountHistoryItem[] }) {
  if (items.length < 2) {
    return (
      <div className="hint">아직 기록된 손익 추이가 없어요. 이 화면을 열 때마다 자동으로 기록돼요.</div>
    )
  }

  const data = items.map((it) => {
    // 원화환산 총자산 = KRW 평가금액 + (USD 평가금액을 그날 환율로 환산한 값). 둘 다
    // null 이면(기록 자체가 없거나 환율 조회 실패) 이 항목은 null 로 두고 선을 끊는다.
    const krwConverted = it.market_value_krw_converted ?? null
    const hasTotal = it.market_value_krw !== null || krwConverted !== null
    return {
      date: it.timestamp.slice(5, 10),
      rate: it.profit_loss_rate !== null ? it.profit_loss_rate * 100 : null,
      totalKrw: hasTotal ? (it.market_value_krw ?? 0) + (krwConverted ?? 0) : null,
    }
  })
  const hasTotalKrw = data.some((d) => d.totalKrw !== null)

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
          yAxisId="left"
          tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
          axisLine={false}
          tickLine={false}
          tickFormatter={(v) => `${v > 0 ? "+" : ""}${v}%`}
          width={48}
        />
        {hasTotalKrw && (
          <YAxis
            yAxisId="right"
            orientation="right"
            tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
            axisLine={false}
            tickLine={false}
            tickFormatter={(v) => `${(v / 10000).toLocaleString("ko-KR", { maximumFractionDigits: 0 })}만`}
            width={54}
          />
        )}
        <ReferenceLine yAxisId="left" y={0} stroke="var(--border)" />
        <Tooltip
          formatter={(value, name) => {
            const v = Number(value)
            if (name === "원화환산 총자산") {
              return [`${v.toLocaleString("ko-KR", { maximumFractionDigits: 0 })}원`, name]
            }
            return [`${v >= 0 ? "+" : ""}${v.toFixed(2)}%`, "평가손익률"]
          }}
          contentStyle={CHART_TOOLTIP_STYLE}
          labelStyle={CHART_TOOLTIP_LABEL_STYLE}
        />
        <Line
          yAxisId="left"
          type="monotone"
          dataKey="rate"
          name="평가손익률"
          stroke="var(--accent)"
          dot={false}
          strokeWidth={2}
          connectNulls
          isAnimationActive={false}
        />
        {hasTotalKrw && (
          <Line
            yAxisId="right"
            type="monotone"
            dataKey="totalKrw"
            name="원화환산 총자산"
            stroke="var(--text-dim)"
            dot={false}
            strokeWidth={1.5}
            strokeDasharray="4 3"
            connectNulls
            isAnimationActive={false}
          />
        )}
      </LineChart>
    </ResponsiveContainer>
  )
}
