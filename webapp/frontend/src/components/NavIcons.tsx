/** 사이드바 내비게이션 아이콘 — 토스 스타일 라운드 스트로크 라인 아이콘. */
type IconProps = { className?: string }

const base = {
  width: 18,
  height: 18,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
}

export function IconBacktest({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="4" y="12" width="3.4" height="8" rx="1" />
      <rect x="10.3" y="7" width="3.4" height="13" rx="1" />
      <rect x="16.6" y="4" width="3.4" height="16" rx="1" />
    </svg>
  )
}

export function IconCompare({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="3" y="6" width="12" height="12" rx="3.5" opacity="0.5" />
      <rect x="9" y="6" width="12" height="12" rx="3.5" />
    </svg>
  )
}

export function IconOptimize({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <line x1="4" y1="6" x2="20" y2="6" />
      <circle cx="9" cy="6" r="2.1" fill="currentColor" stroke="none" />
      <line x1="4" y1="12" x2="20" y2="12" />
      <circle cx="15.5" cy="12" r="2.1" fill="currentColor" stroke="none" />
      <line x1="4" y1="18" x2="20" y2="18" />
      <circle cx="11" cy="18" r="2.1" fill="currentColor" stroke="none" />
    </svg>
  )
}

export function IconStressTest({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M3 13h3.4l1.8-6 3 11 2-9 1.6 4H21" />
    </svg>
  )
}

export function IconSignal({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="12" cy="12" r="1.8" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="5.5" opacity="0.55" />
      <circle cx="12" cy="12" r="9.5" opacity="0.28" />
    </svg>
  )
}

export function IconAccount({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="3" y="6" width="18" height="13" rx="3" />
      <path d="M3 10.2h18" />
      <circle cx="16.6" cy="14.6" r="1.15" fill="currentColor" stroke="none" />
    </svg>
  )
}
