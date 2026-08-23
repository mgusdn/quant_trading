import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

interface Series {
  name: string
  color: string
  curve: number[]
}

/** 여러 전략의 equity_curve(시작=1.0 기준)를 겹쳐 그린다. 실제 날짜 대신 거래일 인덱스를 x축으로 쓴다
 *  (전략마다 워밍업 길이가 달라 curve 길이가 다를 수 있어, 인덱스 정렬이 더 정직함). */
export function EquityChart({ series }: { series: Series[] }) {
  const maxLen = Math.max(0, ...series.map((s) => s.curve.length))
  const data = Array.from({ length: maxLen }, (_, i) => {
    const row: Record<string, number | null> = { i }
    for (const s of series) {
      row[s.name] = i < s.curve.length ? (s.curve[i] - 1) * 100 : null
    }
    return row
  })

  return (
    <ResponsiveContainer width="100%" height={280}>
      <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="var(--border-soft)" vertical={false} />
        <XAxis
          dataKey="i"
          tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          label={{ value: "거래일", position: "insideBottomRight", offset: -4, fill: "var(--text-faint)", fontSize: 10 }}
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
          formatter={(value, name) => {
            const v = Number(value)
            return [`${v >= 0 ? "+" : ""}${v.toFixed(2)}%`, String(name)]
          }}
          labelFormatter={(i) => `거래일 #${i}`}
          contentStyle={{
            background: "var(--surface-2)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            fontSize: 12,
            fontFamily: "var(--font-mono)",
          }}
          labelStyle={{ color: "var(--text-dim)" }}
        />
        {series.map((s) => (
          <Line
            key={s.name}
            type="monotone"
            dataKey={s.name}
            stroke={s.color}
            dot={false}
            strokeWidth={2}
            connectNulls
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  )
}
