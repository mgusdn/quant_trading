import { useEffect, useState } from "react"
import { api } from "./api"
import type { StockSearchItem } from "./types"

export const MARKET_LABEL: Record<string, string> = {
  KOSPI: "코스피", KOSDAQ: "코스닥", NYSE: "뉴욕", NASDAQ: "나스닥", AMEX: "아멕스",
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

/** 종목명/코드 검색을 300ms 디바운스한다. 느린 응답이 최신 검색어 결과를 덮어쓰지 않도록
 * AbortController로 취소한다 — WatchlistPage(직접 검색)와 SymbolPicker(입력창 자동완성)가
 * 공유한다. */
export function useStockSearch(query: string) {
  const [results, setResults] = useState<StockSearchItem[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)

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

  return { results, searching, searchError }
}
