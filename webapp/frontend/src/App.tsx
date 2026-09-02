import { useEffect, useState, type ReactElement } from "react"
import "./App.css"
import { EasyPage } from "./pages/EasyPage"
import { StrategyPage } from "./pages/StrategyPage"
import { AccountPage } from "./pages/AccountPage"
import { WatchlistPage } from "./pages/WatchlistPage"
import { GuidePage } from "./pages/GuidePage"
import {
  IconAccount,
  IconBacktest,
  IconClose,
  IconEasy,
  IconGuide,
  IconMenu,
  IconWatchlist,
} from "./components/NavIcons"
import { STRATEGY_LABEL, STRATEGY_ORDER } from "./strategyMeta"
import type { Strategy, StudyHandoff } from "./types"

type Tab = "easy" | Strategy | "account" | "watchlist" | "guide"

// "쉬운 모드"의 "직접 조정해보기"가 이동할 수 있는 탭 — 전략 페이지로 심볼(+서브탭)을 미리 채워서 보낸다.
export type StudyTarget = Strategy

const TABS: { id: Tab; label: string; Icon: (props: { className?: string }) => ReactElement }[] = [
  { id: "easy", label: "쉬운 모드", Icon: IconEasy },
  ...STRATEGY_ORDER.map((s) => ({ id: s as Tab, label: STRATEGY_LABEL[s], Icon: IconBacktest })),
  { id: "account", label: "계좌 현황", Icon: IconAccount },
  { id: "watchlist", label: "관심 종목", Icon: IconWatchlist },
  { id: "guide", label: "사용법", Icon: IconGuide },
]

function App() {
  const [tab, setTab] = useState<Tab>("easy")
  const [navOpen, setNavOpen] = useState(false)
  const [handoff, setHandoff] = useState<StudyHandoff | null>(null)

  const openStudy = (target: StudyTarget, next: StudyHandoff) => {
    setHandoff(next)
    setTab(target)
  }
  const clearHandoff = () => setHandoff(null)

  useEffect(() => {
    if (!navOpen) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setNavOpen(false)
    }
    document.addEventListener("keydown", onKeyDown)
    return () => document.removeEventListener("keydown", onKeyDown)
  }, [navOpen])

  return (
    <div className="app-shell">
      <header className="topbar">
        <button
          className="nav-toggle"
          onClick={() => setNavOpen(true)}
          aria-label="메뉴 열기"
          aria-expanded={navOpen}
        >
          <IconMenu />
        </button>
        <div className="brand">
          <div className="brand-mark">
            <svg viewBox="0 0 32 32" fill="none">
              <path
                d="M7 21L13 13L18 17L25 8"
                stroke="#ffffff"
                strokeWidth="2.6"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx="25" cy="8" r="2.4" fill="var(--rise)" />
            </svg>
          </div>
          <div className="brand-text">
            <strong>toss_bot</strong>
            <span>STRATEGY CONSOLE</span>
          </div>
        </div>
      </header>

      {navOpen && <div className="nav-backdrop" onClick={() => setNavOpen(false)} />}

      <aside className={`sidebar ${navOpen ? "nav-open" : ""}`}>
        <div className="sidebar-head">
          <span className="sidebar-head-label">메뉴</span>
          <button className="nav-close" onClick={() => setNavOpen(false)} aria-label="메뉴 닫기">
            <IconClose />
          </button>
        </div>

        <nav className="nav">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`nav-item ${tab === t.id ? "active" : ""}`}
              onClick={() => {
                setTab(t.id)
                setNavOpen(false)
              }}
            >
              <span className="nav-glyph">
                <t.Icon />
              </span>
              {t.label}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          READ-ONLY 콘솔
          <br />
          실주문은 CLI에서만
        </div>
      </aside>

      <main className="main">
        {tab === "easy" && <EasyPage onStudy={openStudy} />}
        {STRATEGY_ORDER.includes(tab as Strategy) && (
          <StrategyPage
            key={tab}
            strategy={tab as Strategy}
            initial={handoff ?? undefined}
            onConsumed={clearHandoff}
          />
        )}
        {tab === "account" && <AccountPage />}
        {tab === "watchlist" && <WatchlistPage />}
        {tab === "guide" && <GuidePage />}
      </main>
    </div>
  )
}

export default App
