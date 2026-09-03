import { useEffect, useState, type ReactElement } from "react"
import "./App.css"
import { BriefPage } from "./pages/BriefPage"
import { PortfolioPage } from "./pages/PortfolioPage"
import {
  IconAccount,
  IconClose,
  IconEasy,
  IconMenu,
} from "./components/NavIcons"
import type { Strategy } from "./types"

type Tab = "brief" | "portfolio"

// 삭제 전 레거시 EasyPage가 참조하는 타입. 기존 파일 정리 태스크가 끝날 때 함께 제거한다.
export type StudyTarget = Strategy

const TABS: { id: Tab; label: string; Icon: (props: { className?: string }) => ReactElement }[] = [
  { id: "brief", label: "오늘 브리핑", Icon: IconEasy },
  { id: "portfolio", label: "내 포트폴리오", Icon: IconAccount },
]

function App() {
  const [tab, setTab] = useState<Tab>("brief")
  const [navOpen, setNavOpen] = useState(false)
  const activeTab = TABS.find((t) => t.id === tab)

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
            <span>읽기 전용 분석 도구</span>
          </div>
        </div>
        <div className="topbar-spacer" />
        <div className="topbar-context">
          {activeTab && <span className="status-pill">{activeTab.label}</span>}
          <span className="status-pill safe">읽기 전용</span>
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
          웹 콘솔은 읽기 전용
          <br />
          실제 주문 기능 없음
        </div>
      </aside>

      <main className="main">
        {tab === "brief" && <BriefPage />}
        {tab === "portfolio" && <PortfolioPage />}
      </main>
    </div>
  )
}

export default App
