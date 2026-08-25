import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

interface Props {
  dates: string[]
  closes: number[]
  shortMa: (number | null)[]
  longMa: (number | null)[]
  shortLabel: string
  longLabel: string
}

/** 종가 + 단기/장기 이평선을 겹쳐 그린다 — 신호가 왜 나왔는지 눈으로 보여준다.
 *  최근 120개 봉만 그려서 크로스 지점 근처를 알아보기 쉽게 한다. */
export function PriceChart({ dates, closes, shortMa, longMa, shortLabel, longLabel }: Props) {
  const n = Math.min(120, dates.length)
  const data = dates.slice(-n).map((d, idx) => {
    const i = dates.length - n + idx
    return { date: d.slice(5, 10), close: closes[i], short: shortMa[i], long: longMa[i] }
  })

  return (
    <ResponsiveContainer width="100%" height={260}>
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
          domain={["auto", "auto"]}
          tick={{ fill: "var(--text-faint)", fontSize: 10, fontFamily: "var(--font-mono)" }}
          axisLine={false}
          tickLine={false}
          width={56}
        />
        <Tooltip
          formatter={(value, name) => [Number(value).toLocaleString("ko-KR", { maximumFractionDigits: 2 }), String(name)]}
          contentStyle={{
            background: "var(--surface-2)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            fontSize: 12,
            fontFamily: "var(--font-mono)",
          }}
          labelStyle={{ color: "var(--text-dim)" }}
        />
        <Line type="monotone" dataKey="close" name="종가" stroke="var(--text-dim)" dot={false} strokeWidth={1.5} isAnimationActive={false} />
        <Line type="monotone" dataKey="short" name={shortLabel} stroke="var(--accent)" dot={false} strokeWidth={2} connectNulls isAnimationActive={false} />
        <Line type="monotone" dataKey="long" name={longLabel} stroke="var(--fall)" dot={false} strokeWidth={2} connectNulls isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  )
}
