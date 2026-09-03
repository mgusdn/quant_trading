import { useEffect, useState } from "react"
import { api } from "../api"
import { PctTick } from "../components/PctTick"
import { SymbolDetail } from "../components/SymbolDetail"
import { useAsync } from "../useAsync"
import { MARKET_LABEL, useStockSearch } from "../useStockSearch"
import type { BriefRow, StockSearchItem } from "../types"


const VERDICT_LABEL: Record<BriefRow["verdict"], string> = {
  buy: "매수 후보", sell: "매도 검토", risk: "위험 높음", watch: "관망", unknown: "데이터 없음",
}
const VERDICT_TONE: Record<BriefRow["verdict"], string> = {
  buy: "badge rise", sell: "badge fall", risk: "badge warning", watch: "badge", unknown: "badge neutral",
}

export function BriefPage() {
  const briefCall = useAsync(api.brief)
  const [query, setQuery] = useState("")
  const { results, searching, searchError } = useStockSearch(query)
  const [openSymbol, setOpenSymbol] = useState<string | null>(null)
  const [fetching, setFetching] = useState(false)
  const [busySymbol, setBusySymbol] = useState<string | null>(null)

  useEffect(() => {
    briefCall.run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const rows = briefCall.data?.rows ?? []
  const missing = briefCall.data?.missing_symbols ?? []

  const add = async (item: StockSearchItem) => {
    setBusySymbol(item.symbol)
    try {
      await api.addToWatchlist(item)
      setQuery("")
      await briefCall.run()
    } finally {
      setBusySymbol(null)
    }
  }

  const remove = async (symbol: string) => {
    setBusySymbol(symbol)
    try {
      await api.removeFromWatchlist(symbol)
      if (openSymbol === symbol) setOpenSymbol(null)
      await briefCall.run()
    } finally {
      setBusySymbol(null)
    }
  }

  const fetchMissing = async () => {
    setFetching(true)
    try {
      await api.briefFetch(missing)
      await briefCall.run()
    } finally {
      setFetching(false)
    }
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">오늘 브리핑</span>
          <h1>오늘 뭘 볼까요</h1>
          <div className="page-sub">보유 종목과 관심 종목을 모아 먼저 확인할 판단부터 보여드려요.</div>
        </div>
        <button className="btn btn-secondary" onClick={() => briefCall.run()} disabled={briefCall.loading}>
          {briefCall.loading ? <span className="spinner" /> : "새로고침"}
        </button>
      </div>

      <div className="card">
        <div className="card-title"><span>관심 종목 추가</span><span className="hint">회사 이름이나 티커로 검색</span></div>
        <div className="field" style={{ maxWidth: 520 }}>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="예: 삼성전자, AAPL" />
        </div>
        {searching && <div className="hint" style={{ marginTop: 10 }}>검색 중…</div>}
        {searchError && <div className="error-box" style={{ marginTop: 10 }}>{searchError}</div>}
        {results.length > 0 && (
          <div className="brief-search-results">
            {results.slice(0, 8).map((item) => (
              <button key={`${item.market}-${item.symbol}`} onClick={() => add(item)}
                disabled={busySymbol === item.symbol}>
                <span><strong>{item.name}</strong> <small>{item.symbol}</small></span>
                <span className="badge">{MARKET_LABEL[item.market] ?? item.market}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {briefCall.error && <div className="error-box" style={{ marginTop: 16 }}>{briefCall.error}</div>}
      {briefCall.data?.account_error && (
        <div className="surface-note" style={{ marginTop: 16 }}>
          <span className="surface-note-dot" />
          <span>계좌를 불러오지 못해 관심 종목만 표시해요 — {briefCall.data.account_error}</span>
        </div>
      )}
      {missing.length > 0 && (
        <div className="surface-note brief-fetch-note" style={{ marginTop: 16 }}>
          <span className="surface-note-dot" />
          <span>{missing.length}개 종목은 아직 시세가 없어 판단할 수 없어요.</span>
          <button className="btn btn-secondary" onClick={fetchMissing} disabled={fetching}>
            {fetching ? <span className="spinner" /> : "지금 받기"}
          </button>
        </div>
      )}

      <div className="card">
        <div className="card-title"><span>내 종목 {rows.length}개</span><span className="hint">행을 눌러 근거 확인</span></div>
        {briefCall.loading && rows.length === 0 && <div className="empty">불러오는 중…</div>}
        {!briefCall.loading && rows.length === 0 && <div className="empty">위 검색창에서 관심 종목을 먼저 담아보세요.</div>}
        {rows.length > 0 && (
          <div className="table-wrap mobile-cards">
            <table>
              <thead><tr><th>종목</th><th>손익</th><th>오늘</th><th>위험</th><th>관리</th></tr></thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.symbol}>
                    <td data-label="종목">
                      <button className="study-link" onClick={() => setOpenSymbol(openSymbol === row.symbol ? null : row.symbol)}>
                        {row.name ?? row.symbol}
                      </button>{" "}
                      <span className="mono hint">{row.symbol}</span>
                      {row.held && <span className="badge accent" style={{ marginLeft: 6 }}>보유</span>}
                    </td>
                    <td data-label="손익">
                      {row.profit_loss_rate !== null ? <PctTick value={row.profit_loss_rate * 100} /> : <span className="hint">—</span>}
                    </td>
                    <td data-label="오늘"><span className={VERDICT_TONE[row.verdict]} title={row.error ?? ""}>{VERDICT_LABEL[row.verdict]}</span></td>
                    <td data-label="위험">{row.risk_label ? `${row.risk_label} (${row.max_drawdown_pct}%)` : <span className="hint">—</span>}</td>
                    <td data-label="관리">
                      {!row.held && <button className="btn btn-secondary" disabled={busySymbol === row.symbol} onClick={() => remove(row.symbol)}>빼기</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {openSymbol && (
        <div className="card">
          <div className="card-title"><span>{openSymbol} 자세히</span><button className="study-link" onClick={() => setOpenSymbol(null)}>닫기 ✕</button></div>
          <SymbolDetail symbol={openSymbol} />
        </div>
      )}
    </div>
  )
}
