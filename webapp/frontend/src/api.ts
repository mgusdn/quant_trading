import type {
  AccountItem,
  BacktestResponse,
  CompareResponse,
  HoldingsResponse,
  OptimizeResponse,
  OptimizeRobustResponse,
  PreviewOrder,
  SignalResponse,
  StockSearchResponse,
  StressTestResponse,
  ValidateResponse,
  WatchlistResponse,
} from "./types"

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail ?? JSON.stringify(body)
    } catch {
      // 응답 본문이 JSON이 아닐 수 있음 — statusText 그대로 사용
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

async function getJson<T>(
  path: string,
  params: Record<string, unknown> = {},
  signal?: AbortSignal,
): Promise<T> {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v))
  }
  const url = qs.toString() ? `${path}?${qs}` : path
  return handleResponse<T>(await fetch(url, { signal }))
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
  return handleResponse<T>(res)
}

async function deleteJson<T>(path: string): Promise<T> {
  return handleResponse<T>(await fetch(path, { method: "DELETE" }))
}

export const api = {
  health: () => getJson<{ ok: boolean }>("/api/health"),

  accounts: () => getJson<{ accounts: AccountItem[] }>("/api/accounts"),
  holdings: (symbol?: string) => getJson<HoldingsResponse>("/api/holdings", { symbol }),
  buyingPower: () => getJson<{ KRW: number; USD: number }>("/api/buying-power"),

  signal: (symbol: string, short: number, long: number) =>
    getJson<SignalResponse>("/api/signal", { symbol, short, long }),
  previewOrder: (symbol: string, side: "BUY" | "SELL") =>
    getJson<PreviewOrder>("/api/preview-order", { symbol, side }),

  backtest: (params: Record<string, unknown>) =>
    getJson<BacktestResponse>("/api/backtest", params),
  compare: (symbol: string, count: number) =>
    getJson<CompareResponse>("/api/compare", { symbol, count }),
  optimize: (params: Record<string, unknown>) =>
    getJson<OptimizeResponse>("/api/optimize", params),
  optimizeRobust: (params: Record<string, unknown>) =>
    getJson<OptimizeRobustResponse>("/api/optimize-robust", params),
  validate: (params: Record<string, unknown>) =>
    getJson<ValidateResponse>("/api/validate", params),
  stresstest: (params: Record<string, unknown>) =>
    getJson<StressTestResponse>("/api/stresstest", params),

  searchStocks: (q: string, signal?: AbortSignal) =>
    getJson<StockSearchResponse>("/api/stocks/search", { q }, signal),
  watchlist: () => getJson<WatchlistResponse>("/api/watchlist"),
  addToWatchlist: (item: { symbol: string; name: string; market: string }) =>
    postJson<WatchlistResponse>("/api/watchlist", item),
  removeFromWatchlist: (symbol: string) =>
    deleteJson<WatchlistResponse>(`/api/watchlist/${encodeURIComponent(symbol)}`),
}
