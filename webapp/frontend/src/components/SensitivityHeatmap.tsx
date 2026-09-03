import { PARAM_LABEL } from "../strategyMeta"

interface SensitivityHeatmapProps {
  /** 히트맵 x/y축(2개) 또는 막대 축(1개)으로 쓸 파라미터명. STRATEGY_PARAM_GRIDS 순서 그대로. */
  axes: string[]
  /** /api/optimize-robust-grid 의 ranked 배열 그대로(잘리지 않은 전체 격자). */
  rows: Record<string, unknown>[]
  /** 셀 색칠 기준이 되는 필드명(예: win_rate_pct). */
  metric: string
}

// var(--rise) 를 기준으로 값이 높을수록 진하게 — 국내 시세 관례상 상승=빨강과 같은 색이라
// "수치가 좋을수록 진하다"는 느낌을 그대로 이어간다.
const RISE_RGB: [number, number, number] = [240, 68, 82]
const BASE_RGB: [number, number, number] = [237, 239, 242] // var(--border-soft) 근사치

function toNum(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null
}

function ratio(value: number, min: number, max: number): number {
  if (max <= min) return 1
  return (value - min) / (max - min)
}

function cellBackground(value: number | null, min: number, max: number): string {
  if (value === null) return "var(--surface-2)"
  const t = ratio(value, min, max)
  const [r, g, b] = RISE_RGB.map((c, i) => Math.round(BASE_RGB[i] + (c - BASE_RGB[i]) * t))
  return `rgb(${r}, ${g}, ${b})`
}

function cellTextColor(value: number | null, min: number, max: number): string {
  if (value === null) return "var(--text-faint)"
  return ratio(value, min, max) > 0.55 ? "#ffffff" : "var(--text)"
}

function paramLabel(name: string): string {
  return PARAM_LABEL[name] ?? name
}

function formatParamValue(v: unknown): string {
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2)
  return String(v)
}

function formatMetric(v: number | null): string {
  return v !== null ? v.toFixed(1) : "—"
}

function sortedAxisValues(rows: Record<string, unknown>[], axis: string): unknown[] {
  const seen = new Map<string, unknown>()
  for (const row of rows) {
    const v = row[axis]
    seen.set(String(v), v)
  }
  return [...seen.values()].sort((a, b) => Number(a) - Number(b))
}

/** 파라미터 민감도 히트맵. axes 가 2개면 2차원 격자(표), 1개면 1차원 막대 형태로 대체한다.
 * recharts 에 히트맵 전용 컴포넌트가 없어서(ScatterChart+Cell 로 흉내내면 억지스러움)
 * 프로젝트에 이미 있는 table/stat-grid 스타일을 그대로 쓰는 순수 HTML 표로 구현했다. */
export function SensitivityHeatmap({ axes, rows, metric }: SensitivityHeatmapProps) {
  if (rows.length === 0) {
    return <div className="hint">표시할 격자 데이터가 없어요 — 캔들이 부족하거나 모든 조합이 스킵됐을 수 있어요.</div>
  }

  const values = rows.map((r) => toNum(r[metric])).filter((v): v is number => v !== null)
  const min = values.length ? Math.min(...values) : 0
  const max = values.length ? Math.max(...values) : 0

  // 1차원(vbo 의 k, vote 의 min_votes) — 막대 대신 값 하나짜리 색칠 표로 자연스럽게 대체.
  if (axes.length <= 1) {
    const axis = axes[0]
    const sorted = [...rows].sort((a, b) => Number(a[axis]) - Number(b[axis]))
    return (
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{paramLabel(axis)}</th>
              <th>{metric}</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((row, i) => {
              const value = toNum(row[metric])
              return (
                <tr key={i}>
                  <td className="mono">{formatParamValue(row[axis])}</td>
                  <td>
                    <div
                      style={{
                        background: cellBackground(value, min, max),
                        color: cellTextColor(value, min, max),
                        borderRadius: 6,
                        padding: "4px 12px",
                        display: "inline-block",
                        minWidth: 64,
                        textAlign: "center",
                        fontVariantNumeric: "tabular-nums",
                        fontWeight: 700,
                      }}
                    >
                      {formatMetric(value)}
                    </div>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    )
  }

  // 2차원 — (x, y) 조합을 표 셀로 나열. 데이터 없는 조합(예: short>=long 은 애초에 무효라
  // 격자에서 스킵됨)은 회색 빈 칸으로 보여준다.
  const [xAxis, yAxis] = axes
  const xValues = sortedAxisValues(rows, xAxis)
  const yValues = sortedAxisValues(rows, yAxis)

  const lookup = new Map<string, Record<string, unknown>>()
  for (const row of rows) {
    lookup.set(`${String(row[xAxis])}|${String(row[yAxis])}`, row)
  }

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>
              {paramLabel(yAxis)} ＼ {paramLabel(xAxis)}
            </th>
            {xValues.map((x) => (
              <th key={String(x)} className="mono" style={{ textAlign: "center" }}>
                {formatParamValue(x)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {yValues.map((y) => (
            <tr key={String(y)}>
              <th className="mono" style={{ textAlign: "left" }}>
                {formatParamValue(y)}
              </th>
              {xValues.map((x) => {
                const row = lookup.get(`${String(x)}|${String(y)}`)
                const value = row ? toNum(row[metric]) : null
                const title = row
                  ? `${paramLabel(xAxis)}=${formatParamValue(x)}, ${paramLabel(yAxis)}=${formatParamValue(y)}, ${metric}=${formatMetric(value)}`
                  : "무효 조합(데이터 없음)"
                return (
                  <td
                    key={String(x)}
                    title={title}
                    style={{
                      background: cellBackground(value, min, max),
                      color: cellTextColor(value, min, max),
                      textAlign: "center",
                      fontVariantNumeric: "tabular-nums",
                      fontWeight: 700,
                    }}
                  >
                    {formatMetric(value)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
