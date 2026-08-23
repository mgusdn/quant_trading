/** 국내 시세 관례: 상승/이익은 빨강(▲), 하락/손실은 파랑(▼). 0은 중립. */
export function PctTick({ value, digits = 2, suffix = "%" }: { value: number | null | undefined; digits?: number; suffix?: string }) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return <span className="mono neutral">—</span>
  }
  const cls = value > 0 ? "rise" : value < 0 ? "fall" : "neutral"
  const arrow = value > 0 ? "▲" : value < 0 ? "▼" : "•"
  return (
    <span className={`tick num ${cls}`}>
      <span aria-hidden="true">{arrow}</span>
      {value >= 0 ? "+" : ""}
      {value.toFixed(digits)}
      {suffix}
    </span>
  )
}

export function Num({ value, digits = 2, prefix = "" }: { value: number | null | undefined; digits?: number; prefix?: string }) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return <span className="mono neutral">—</span>
  }
  return (
    <span className="num">
      {prefix}
      {value.toLocaleString("ko-KR", { minimumFractionDigits: digits, maximumFractionDigits: digits })}
    </span>
  )
}
