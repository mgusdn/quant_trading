import { useEffect, useState } from "react"
import { api } from "../api"
import { MARKET_LABEL, errMsg, useStockSearch } from "../useStockSearch"
import type { StockSearchItem, Strategy, StudyHandoff, WatchlistItem } from "../types"

export function WatchlistPage({ onOpenEasy, onStudy }: {
  onOpenEasy: (symbol: string) => void
  onStudy: (target: Strategy, handoff: StudyHandoff) => void
}) {
  const [query, setQuery] = useState("")
  const { results, searching, searchError } = useStockSearch(query)

  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([])
  const [watchlistLoading, setWatchlistLoading] = useState(true)
  const [watchlistError, setWatchlistError] = useState<string | null>(null)

  const [busySymbol, setBusySymbol] = useState<string | null>(null)

  // 보유 종목 심볼 — 관심 종목 중 실제로 계좌에 있는 것에 "보유 중" 배지를 붙이기 위함.
  // 실패해도 화면을 막지 않고 조용히 무시(배지 없이 표시).
  const [heldSymbols, setHeldSymbols] = useState<Set<string>>(new Set())

  useEffect(() => {
    api.watchlist()
      .then((r) => setWatchlist(r.items))
      .catch((e) => setWatchlistError(errMsg(e)))
      .finally(() => setWatchlistLoading(false))

    api.holdings(undefined)
      .then((r) => setHeldSymbols(new Set(r.items.map((h) => h.symbol))))
      .catch(() => {})
  }, [])

  const watchedSymbols = new Set(watchlist.map((w) => w.symbol))
  const hasHeldWatch = watchlist.some((w) => heldSymbols.has(w.symbol))

  const handleAdd = (item: StockSearchItem) => {
    setBusySymbol(item.symbol)
    api.addToWatchlist(item)
      .then((r) => setWatchlist(r.items))
      .catch((e) => setWatchlistError(errMsg(e)))
      .finally(() => setBusySymbol(null))
  }

  const handleRemove = (symbol: string) => {
    setBusySymbol(symbol)
    api.removeFromWatchlist(symbol)
      .then((r) => setWatchlist(r.items))
      .catch((e) => setWatchlistError(errMsg(e)))
      .finally(() => setBusySymbol(null))
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">종목 분석</span>
          <h1>관심 종목</h1>
          <div className="page-sub">
            회사 이름이나 티커로 검색해서 관심 목록에 담아두면, 다른 탭에서 종목 코드를 외우지 않아도 돼요.
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">종목 검색</div>
        <div className="run-card">
          <div className="field" style={{ minWidth: 260 }}>
            <label>회사 이름 또는 티커</label>
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="예: 삼성전자, AAPL"
            />
          </div>
          <div className="surface-note">
            <span className="surface-note-dot" />
            <span>관심 목록은 스크리닝과 전략 비교에서 다시 쓸 후보군입니다.</span>
          </div>
        </div>

        {searching && <div className="hint" style={{ marginTop: 12 }}>검색 중…</div>}
        {searchError && <div className="error-box" style={{ marginTop: 12 }}>{searchError}</div>}
        {!searching && query.trim() && results.length === 0 && !searchError && (
          <div className="hint" style={{ marginTop: 12 }}>검색 결과가 없어요.</div>
        )}

        {results.length > 0 && (
          <div className="table-wrap mobile-cards" style={{ marginTop: 12 }}>
            <table>
              <thead>
                <tr>
                  <th>종목명</th>
                  <th>심볼</th>
                  <th>시장</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {results.map((r) => (
                  <tr key={`${r.market}-${r.symbol}`}>
                    <td data-label="종목명">{r.name}</td>
                    <td className="mono" data-label="심볼">{r.symbol}</td>
                    <td data-label="시장">
                      <span className="badge">{MARKET_LABEL[r.market] ?? r.market}</span>
                    </td>
                    <td data-label="액션">
                      <button
                        className="btn btn-secondary"
                        disabled={watchedSymbols.has(r.symbol) || busySymbol === r.symbol}
                        onClick={() => handleAdd(r)}
                      >
                        {watchedSymbols.has(r.symbol) ? "추가됨" : "추가"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title">
          <span>내 관심 종목</span>
          {!watchlistLoading && <span className="hint">{watchlist.length}개</span>}
        </div>
        {watchlistLoading && <div className="hint">불러오는 중…</div>}
        {watchlistError && <div className="error-box">{watchlistError}</div>}
        {!watchlistLoading && watchlist.length === 0 && !watchlistError && (
          <div className="empty">아직 담은 종목이 없어요.</div>
        )}

        {watchlist.length > 0 && hasHeldWatch && (
          <div className="surface-note" style={{ marginBottom: 12 }}>
            <span className="surface-note-dot" />
            <span>오늘 먼저 볼 종목: 보유 중인 종목부터 먼저 확인해보세요.</span>
          </div>
        )}

        {watchlist.length > 0 && (
          <div className="table-wrap mobile-cards">
            <table>
              <thead>
                <tr>
                  <th>종목명</th>
                  <th>심볼</th>
                  <th>시장</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {watchlist.map((w) => (
                  <tr key={w.symbol}>
                    <td data-label="종목명">
                      {w.name}
                      {heldSymbols.has(w.symbol) && (
                        <span className="badge accent" style={{ marginLeft: 6 }}>보유 중</span>
                      )}
                    </td>
                    <td className="mono" data-label="심볼">{w.symbol}</td>
                    <td data-label="시장">
                      <span className="badge">{MARKET_LABEL[w.market] ?? w.market}</span>
                    </td>
                    <td data-label="액션">
                      <div className="btn-row">
                        <button className="btn btn-secondary" onClick={() => onOpenEasy(w.symbol)}>
                          분석
                        </button>
                        <button
                          className="btn btn-secondary"
                          onClick={() => onStudy("ma", { symbol: w.symbol, section: "signal" })}
                        >
                          신호
                        </button>
                        <button
                          className="btn btn-secondary"
                          disabled={busySymbol === w.symbol}
                          onClick={() => handleRemove(w.symbol)}
                        >
                          삭제
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
