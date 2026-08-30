import { useState, type CSSProperties, type ReactNode } from "react"

/** 파라미터 입력 필드. 라벨을 클릭하면(노션 토글처럼) 값의 의미·효과 설명이 펼쳐져요. */
export function Field({
  label,
  hint,
  children,
  style,
}: {
  label: string
  hint?: string
  children: ReactNode
  style?: CSSProperties
}) {
  const [open, setOpen] = useState(false)

  return (
    <div className="field" style={style}>
      {hint ? (
        <button type="button" className="field-label-toggle" onClick={() => setOpen((v) => !v)}>
          <span className={`field-caret${open ? " open" : ""}`}>▸</span>
          <span className="field-label-text">{label}</span>
        </button>
      ) : (
        <label>{label}</label>
      )}
      {children}
      {hint && open && <div className="field-hint">{hint}</div>}
    </div>
  )
}
