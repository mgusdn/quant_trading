import { useEffect, useRef, useState } from "react"
import { api } from "../api"
import { MARKET_LABEL, useStockSearch } from "../useStockSearch"
import type { WatchlistItem } from "../types"

type Candidate = { symbol: string; name: string; market: string }

/**
 * 종목 코드 입력 필드. 그냥 타이핑도 되지만(기존 동작 유지), 포커스하면 관심 종목
 * 목록이 뜨고, 회사 이름을 적으면 아래에 검색 후보가 뜬다 — 클릭하면 코드가 채워진다.
 */
export function SymbolPicker({
  value,
  onChange,
  placeholder = "종목명 또는 코드 (예: 삼성전자, AAPL)",
}: {
  value: string
  onChange: (symbol: string) => void
  placeholder?: string
}) {
  const [query, setQuery] = useState(value)
  const [open, setOpen] = useState(false)
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([])
  const { results, searching, searchError } = useStockSearch(query)
  const rootRef = useRef<HTMLDivElement>(null)

  // 부모가 value를 바꾸면(초기값 등) 입력창 텍스트도 맞춘다.
  useEffect(() => {
    setQuery(value)
  }, [value])

  useEffect(() => {
    api.watchlist().then((r) => setWatchlist(r.items)).catch(() => {
      // 관심 종목 못 불러와도 검색으로는 여전히 쓸 수 있으니 조용히 무시
    })
  }, [])

  useEffect(() => {
    function onDocMouseDown(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener("mousedown", onDocMouseDown)
    return () => document.removeEventListener("mousedown", onDocMouseDown)
  }, [])

  const handleSelect = (item: Candidate) => {
    setQuery(item.symbol)
    onChange(item.symbol)
    setOpen(false)
  }

  const showingSearch = query.trim().length > 0
  const list: Candidate[] = showingSearch ? results : watchlist

  return (
    <div className="symbol-picker" ref={rootRef}>
      <input
        value={query}
        onChange={(e) => {
          setQuery(e.target.value)
          onChange(e.target.value)
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        placeholder={placeholder}
      />
      {open && (
        <div className="symbol-picker-dropdown">
          {!showingSearch && watchlist.length === 0 && (
            <div className="symbol-picker-empty">
              관심 종목이 없어요 — 회사 이름을 입력해서 검색해보세요.
            </div>
          )}
          {!showingSearch && watchlist.length > 0 && (
            <div className="symbol-picker-section">관심 종목</div>
          )}
          {showingSearch && searching && (
            <div className="symbol-picker-empty">검색 중…</div>
          )}
          {showingSearch && searchError && (
            <div className="symbol-picker-empty">{searchError}</div>
          )}
          {showingSearch && !searching && !searchError && results.length === 0 && (
            <div className="symbol-picker-empty">검색 결과가 없어요.</div>
          )}
          {list.map((item) => (
            <button
              type="button"
              key={`${item.market}-${item.symbol}`}
              className="symbol-picker-item"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => handleSelect(item)}
            >
              <span className="symbol-picker-name">{item.name}</span>
              <span className="symbol-picker-meta">
                <span className="symbol-picker-code mono">{item.symbol}</span>
                <span className="badge">{MARKET_LABEL[item.market] ?? item.market}</span>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
