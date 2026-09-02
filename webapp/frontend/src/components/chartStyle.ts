import type { CSSProperties } from "react"

/** recharts Tooltip 의 contentStyle/labelStyle 공통값 — Equity/Price 차트가 함께 쓴다. */
export const CHART_TOOLTIP_STYLE: CSSProperties = {
  background: "var(--surface-2)",
  border: "1px solid var(--border)",
  borderRadius: 8,
  fontSize: 12,
  fontFamily: "var(--font-mono)",
}

export const CHART_TOOLTIP_LABEL_STYLE: CSSProperties = {
  color: "var(--text-dim)",
}
