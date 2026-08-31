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

export function IconEasy({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="12" cy="12" r="9" />
      <path d="M8 12.5l2.5 2.5 5.5-6" />
    </svg>
  )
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

export function IconWatchlist({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M12 3.5l2.6 5.4 5.9.85-4.25 4.2 1 5.9-5.25-2.8-5.25 2.8 1-5.9-4.25-4.2 5.9-.85z" />
    </svg>
  )
}

export function IconMenu({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <line x1="4" y1="7" x2="20" y2="7" />
      <line x1="4" y1="12" x2="20" y2="12" />
      <line x1="4" y1="17" x2="20" y2="17" />
    </svg>
  )
}

export function IconClose({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <line x1="5" y1="5" x2="19" y2="19" />
      <line x1="19" y1="5" x2="5" y2="19" />
    </svg>
  )
}

export function IconGuide({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.6 9.4a2.4 2.4 0 1 1 3.5 2.1c-.9.5-1.3 1-1.3 2" />
      <circle cx="12" cy="16.4" r="0.15" fill="currentColor" stroke="currentColor" strokeWidth="1.6" />
    </svg>
  )
}
