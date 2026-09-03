import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { CHART_TOOLTIP_LABEL_STYLE, CHART_TOOLTIP_STYLE } from "./chartStyle"

interface Props {
  dates: string[]
  closes: number[]
  shortMa?: (number | null)[]
  longMa?: (number | null)[]
  shortLabel?: string
  longLabel?: string
}

/** 종가(+있으면 단기/장기 이평선)를 겹쳐 그린다 — 신호가 왜 나왔는지 눈으로 보여준다.
 *  최근 120개 봉만 그려서 크로스 지점 근처를 알아보기 쉽게 한다. IBS/변동성돌파처럼
 *  이평선 개념이 없는 전략은 shortMa/longMa 를 생략하면 종가 라인만 그려진다. */
export function PriceChart({ dates, closes, shortMa, longMa, shortLabel, longLabel }: Props) {
  const n = Math.min(120, dates.length)
  const data = dates.slice(-n).map((d, idx) => {
    const i = dates.length - n + idx
    return { date: d.slice(5, 10), close: closes[i], short: shortMa?.[i], long: longMa?.[i] }
  })

  return (
    <div>
      {/* hover 없이도 어떤 선이 무엇인지 바로 보이도록 상시 범례를 둔다. shortMa/longMa가
       *  없는 전략(IBS/변동성돌파)은 해당 항목을 숨긴다. */}
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 6, fontSize: 12, color: "var(--text-dim)" }}>
        <LegendItem color="var(--text-dim)" label="종가" />
        {shortMa && <LegendItem color="var(--accent)" label={shortLabel ?? "단기"} />}
        {longMa && <LegendItem color="var(--text)" label={longLabel ?? "장기"} />}
      </div>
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
            contentStyle={CHART_TOOLTIP_STYLE}
            labelStyle={CHART_TOOLTIP_LABEL_STYLE}
          />
          <Line type="monotone" dataKey="close" name="종가" stroke="var(--text-dim)" dot={false} strokeWidth={1.5} isAnimationActive={false} />
          {shortMa && (
            <Line type="monotone" dataKey="short" name={shortLabel} stroke="var(--accent)" dot={false} strokeWidth={2.5} connectNulls isAnimationActive={false} />
          )}
          {longMa && (
            <Line type="monotone" dataKey="long" name={longLabel} stroke="var(--text)" dot={false} strokeWidth={2} connectNulls isAnimationActive={false} />
          )}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

function LegendItem({ color, label }: { color: string; label: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <span style={{ width: 8, height: 8, borderRadius: "50%", background: color, display: "inline-block" }} />
      {label}
    </span>
  )
}
