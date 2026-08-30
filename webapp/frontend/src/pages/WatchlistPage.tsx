import { useEffect, useState } from "react"
import { api } from "../api"
import type { StockSearchItem, WatchlistItem } from "../types"

const MARKET_LABEL: Record<string, string> = {
  KOSPI: "코스피", KOSDAQ: "코스닥", NYSE: "뉴욕", NASDAQ: "나스닥", AMEX: "아멕스",
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

export function WatchlistPage() {
  const [query, setQuery] = useState("")
  const [results, setResults] = useState<StockSearchItem[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)

  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([])
  const [watchlistLoading, setWatchlistLoading] = useState(true)
  const [watchlistError, setWatchlistError] = useState<string | null>(null)

  const [busySymbol, setBusySymbol] = useState<string | null>(null)

  useEffect(() => {
    api.watchlist()
      .then((r) => setWatchlist(r.items))
      .catch((e) => setWatchlistError(errMsg(e)))
      .finally(() => setWatchlistLoading(false))
  }, [])

  // 검색어 입력 300ms 디바운스 — 타이핑마다 매번 검색 API를 부르지 않도록.
  // 느린 요청이 나중에 도착해 최신 검색어 결과를 덮어쓰지 않도록 AbortController로 취소한다.
  useEffect(() => {
    const q = query.trim()
    if (!q) {
      setResults([])
      setSearchError(null)
      setSearching(false)
      return
    }
    setSearching(true)
    const controller = new AbortController()
    const timer = setTimeout(() => {
      api.searchStocks(q, controller.signal)
        .then((r) => {
          setResults(r.results)
          setSearchError(null)
        })
        .catch((e) => {
          if (e instanceof DOMException && e.name === "AbortError") return
          setSearchError(errMsg(e))
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false)
        })
    }, 300)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query])

  const watchedSymbols = new Set(watchlist.map((w) => w.symbol))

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
          <span className="eyebrow">Strategy Lab</span>
          <h1>관심 종목</h1>
          <div className="page-sub">
            회사 이름이나 티커로 검색해서 관심 목록에 담아두면, 다른 탭에서 종목 코드를 외우지 않아도 돼요.
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">종목 검색</div>
        <div className="field-grid">
          <div className="field" style={{ minWidth: 260 }}>
            <label>회사 이름 또는 티커</label>
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="예: 삼성전자, AAPL"
            />
          </div>
        </div>

        {searching && <div className="hint" style={{ marginTop: 12 }}>검색 중…</div>}
        {searchError && <div className="error-box" style={{ marginTop: 12 }}>{searchError}</div>}
        {!searching && query.trim() && results.length === 0 && !searchError && (
          <div className="hint" style={{ marginTop: 12 }}>검색 결과가 없어요.</div>
        )}

        {results.length > 0 && (
          <div className="table-wrap" style={{ marginTop: 12 }}>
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
                    <td>{r.name}</td>
                    <td className="mono">{r.symbol}</td>
                    <td>
                      <span className="badge">{MARKET_LABEL[r.market] ?? r.market}</span>
                    </td>
                    <td>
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
          <div className="hint">아직 담은 종목이 없어요. 위에서 검색해서 추가해보세요.</div>
        )}

        {watchlist.length > 0 && (
          <div className="table-wrap">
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
                    <td>{w.name}</td>
                    <td className="mono">{w.symbol}</td>
                    <td>
                      <span className="badge">{MARKET_LABEL[w.market] ?? w.market}</span>
                    </td>
                    <td>
                      <button
                        className="btn btn-secondary"
                        disabled={busySymbol === w.symbol}
                        onClick={() => handleRemove(w.symbol)}
                      >
                        삭제
                      </button>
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
