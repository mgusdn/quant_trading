import { useEffect, useState, type ReactElement } from "react"
import "./App.css"
import { EasyPage } from "./pages/EasyPage"
import { BacktestPage } from "./pages/BacktestPage"
import { ComparePage } from "./pages/ComparePage"
import { OptimizePage } from "./pages/OptimizePage"
import { StressTestPage } from "./pages/StressTestPage"
import { SignalPage } from "./pages/SignalPage"
import { AccountPage } from "./pages/AccountPage"
import { WatchlistPage } from "./pages/WatchlistPage"
import { GuidePage } from "./pages/GuidePage"
import {
  IconAccount,
  IconBacktest,
  IconClose,
  IconCompare,
  IconEasy,
  IconGuide,
  IconMenu,
  IconOptimize,
  IconSignal,
  IconStressTest,
  IconWatchlist,
} from "./components/NavIcons"

type Tab =
  | "easy" | "backtest" | "compare" | "optimize" | "stresstest" | "signal" | "account"
  | "watchlist" | "guide"

const TABS: { id: Tab; label: string; Icon: (props: { className?: string }) => ReactElement }[] = [
  { id: "easy", label: "쉬운 모드", Icon: IconEasy },
  { id: "backtest", label: "백테스트", Icon: IconBacktest },
  { id: "compare", label: "전략 비교", Icon: IconCompare },
  { id: "optimize", label: "파라미터 최적화", Icon: IconOptimize },
  { id: "stresstest", label: "스트레스 테스트", Icon: IconStressTest },
  { id: "signal", label: "신호 확인", Icon: IconSignal },
  { id: "account", label: "계좌 현황", Icon: IconAccount },
  { id: "watchlist", label: "관심 종목", Icon: IconWatchlist },
  { id: "guide", label: "사용법", Icon: IconGuide },
]

function App() {
  const [tab, setTab] = useState<Tab>("easy")
  const [navOpen, setNavOpen] = useState(false)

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
        {tab === "easy" && <EasyPage />}
        {tab === "backtest" && <BacktestPage />}
        {tab === "compare" && <ComparePage />}
        {tab === "optimize" && <OptimizePage />}
        {tab === "stresstest" && <StressTestPage />}
        {tab === "signal" && <SignalPage />}
        {tab === "account" && <AccountPage />}
        {tab === "watchlist" && <WatchlistPage />}
        {tab === "guide" && <GuidePage />}
      </main>
    </div>
  )
}

export default App
