import { useState } from "react"
import "./App.css"
import { BacktestPage } from "./pages/BacktestPage"
import { ComparePage } from "./pages/ComparePage"
import { OptimizePage } from "./pages/OptimizePage"
import { StressTestPage } from "./pages/StressTestPage"
import { SignalPage } from "./pages/SignalPage"
import { AccountPage } from "./pages/AccountPage"

type Tab = "backtest" | "compare" | "optimize" | "stresstest" | "signal" | "account"

const TABS: { id: Tab; label: string; glyph: string }[] = [
  { id: "backtest", label: "백테스트", glyph: "▤" },
  { id: "compare", label: "전략 비교", glyph: "▥" },
  { id: "optimize", label: "파라미터 최적화", glyph: "◇" },
  { id: "stresstest", label: "스트레스 테스트", glyph: "◪" },
  { id: "signal", label: "신호 확인", glyph: "◈" },
  { id: "account", label: "계좌 현황", glyph: "◎" },
]

function App() {
  const [tab, setTab] = useState<Tab>("backtest")

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <svg viewBox="0 0 32 32" fill="none">
              <path
                d="M7 21L13 13L18 17L25 8"
                stroke="var(--accent)"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx="25" cy="8" r="2.2" fill="var(--rise)" />
            </svg>
          </div>
          <div className="brand-text">
            <strong>toss_bot</strong>
            <span>STRATEGY CONSOLE</span>
          </div>
        </div>

        <nav className="nav">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`nav-item ${tab === t.id ? "active" : ""}`}
              onClick={() => setTab(t.id)}
            >
              <span className="nav-glyph">{t.glyph}</span>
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
        {tab === "backtest" && <BacktestPage />}
        {tab === "compare" && <ComparePage />}
        {tab === "optimize" && <OptimizePage />}
        {tab === "stresstest" && <StressTestPage />}
        {tab === "signal" && <SignalPage />}
        {tab === "account" && <AccountPage />}
      </main>
    </div>
  )
}

export default App
