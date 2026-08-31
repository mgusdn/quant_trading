import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

export interface StrategyReturnChartDatum {
  name: string
  label: string
  value: number
}

/** 전략별 총수익률 막대그래프. 전략 비교/쉬운 모드에서 공용으로 쓴다. */
export function StrategyReturnChart({ data }: { data: StrategyReturnChartDatum[] }) {
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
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
          {data.map((d, i) => (
            <Cell key={i} fill={d.value >= 0 ? "var(--rise)" : "var(--fall)"} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}
