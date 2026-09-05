import type {
  AccountHistoryResponse,
  AccountItem,
  AssetClass,
  BacktestResponse,
  BriefFetchResponse,
  BriefResponse,
  CompareAllResponse,
  HoldingsResponse,
  OptimizeRobustGridResponse,
  OptimizeRobustResponse,
  PreviewOrder,
  PortfolioAccountCashFlow,
  PortfolioAccountObservation,
  PortfolioAccountPilot,
  PortfolioCashFlowValuationStoreIntegrity,
  PortfolioObservationStoreIntegrity,
  PortfolioPlanResponse,
  PortfolioHistoricalEvidence,
  PortfolioMarketSignalRow,
  PortfolioProfile,
  PortfolioProfileResponse,
  PortfolioReviewChecks,
  PortfolioTotalReturnRow,
  RebalancePlanResponse,
  SignalResponse,
  Strategy,
  StockSearchResponse,
  StressTestResponse,
  TaxSummaryResponse,
  WatchlistResponse,
} from "./types"

const COMPARE_STRATEGIES: Strategy[] = ["ma", "ibs", "combo", "vbo", "vote", "portfolio"]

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

async function handleBlobResponse(res: Response): Promise<Blob> {
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail ?? JSON.stringify(body)
    } catch {
      // JSON이 아닌 오류 응답이면 statusText를 사용한다.
    }
    throw new ApiError(res.status, detail)
  }
  return res.blob()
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

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
  return handleResponse<T>(res)
}

async function putJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "PUT",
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
  telegramStatus: () => getJson<{ configured: boolean }>("/api/telegram-status"),

  accounts: () => getJson<{ accounts: AccountItem[] }>("/api/accounts"),
  holdings: (symbol?: string) => getJson<HoldingsResponse>("/api/holdings", { symbol }),
  buyingPower: () => getJson<{ KRW: number; USD: number }>("/api/buying-power"),
  accountHistory: () => getJson<AccountHistoryResponse>("/api/account-history"),
  recordAccountSnapshot: () => postJson<AccountHistoryResponse>("/api/account-history/snapshot", {}),
  taxSummary: () => getJson<TaxSummaryResponse>("/api/tax-summary"),
  portfolioProfile: () => getJson<PortfolioProfileResponse>("/api/portfolio-profile"),
  savePortfolioProfile: (profile: PortfolioProfile) =>
    putJson<PortfolioProfileResponse>("/api/portfolio-profile", profile),
  portfolioPlan: (includeAccount = true) =>
    getJson<PortfolioPlanResponse>("/api/portfolio-plan", { include_account: includeAccount }),
  recordPortfolioCashFlowValuation: (expectedAmountKrw: number) =>
    postJson<{
      valuation: {
        valuation_id: string
        recorded_at: string
        expected_occurrence_on: string
        expected_amount_krw: number
        total_value_krw: number
        data_source: "toss_account_query"
      }
      store_integrity: PortfolioCashFlowValuationStoreIntegrity
      boundary: string
    }>("/api/portfolio-account-cash-flow-valuation", {
      expected_amount_krw: expectedAmountKrw,
      confirmation: true,
    }),
  recordPortfolioAccountObservation: (value: {
    cash_flows_confirmed: true
    observation_kind: "scheduled" | "loss_checkpoint"
    external_cash_flows: PortfolioAccountCashFlow[]
    note: string
  }) => postJson<{
    observation: PortfolioAccountObservation
    items: PortfolioAccountObservation[]
    store_integrity: PortfolioObservationStoreIntegrity
    account_pilot: PortfolioAccountPilot
  }>("/api/portfolio-account-observation", value),
  correctPortfolioAccountObservation: (value: {
    recorded_at: string
    cash_flows_confirmed: true
    external_cash_flows: PortfolioAccountCashFlow[]
    reason: string
  }) => postJson<{
    observation: PortfolioAccountObservation
    items: PortfolioAccountObservation[]
    store_integrity: PortfolioObservationStoreIntegrity
    account_pilot: PortfolioAccountPilot
  }>("/api/portfolio-account-observation-correction", value),
  exportPortfolioAccountObservations: () =>
    fetch("/api/portfolio-account-observations/export").then(handleBlobResponse),
  refreshPortfolioMarket: () =>
    postJson<{
      symbol: string
      candle_count: number
      market_regime: PortfolioPlanResponse["market_regime"]
      cache_update: {
        mode: "initial" | "advanced" | "same_completed_month"
        previous_data_as_of: string | null
        current_data_as_of: string
        completed_month_rollback_blocked: true
      }
    }>(
      "/api/portfolio-market/refresh", {},
    ),
  savePortfolioEvidence: (value: {
    source_name: string
    source_url: string
    evidence_kind: "observed" | "hypothetical"
    asset_sources: Partial<Record<AssetClass, {
      series_name: string
      source_url: string
      rows: Array<{ month: string; total_return: number }>
    }>>
    market_signal_source: {
      symbol: "VT"
      series_name: string
      source_url: string
      rows: PortfolioMarketSignalRow[]
    } | null
    return_currency: "KRW" | "USD"
    includes_distributions: true
    rows: PortfolioTotalReturnRow[]
  }) => putJson<{ evidence: PortfolioHistoricalEvidence }>("/api/portfolio-evidence", value),
  exportPortfolioEvidence: () =>
    fetch("/api/portfolio-evidence/export").then(handleBlobResponse),
  clearPortfolioEvidence: () =>
    deleteJson<{
      evidence: PortfolioHistoricalEvidence
      policy_reset: boolean
      evidence_revision: number | null
    }>("/api/portfolio-evidence"),
  completePortfolioReview: (checks: PortfolioReviewChecks) =>
    postJson<{
      profile: PortfolioProfile
      review: PortfolioPlanResponse["review"]
      adherence: PortfolioPlanResponse["adherence"]
    }>(
      "/api/portfolio-review-completed", checks,
    ),
  // 실제 계좌 보유 비중 vs 목표 비중 리밸런싱 제안(참고용) — 서버가 직접 holdings 를 조회한다.
  rebalancePlan: (targetWeights: Record<string, number>, thresholdPct?: number) =>
    postJson<RebalancePlanResponse>("/api/rebalance-plan", {
      target_weights: targetWeights,
      ...(thresholdPct !== undefined ? { threshold_pct: thresholdPct } : {}),
    }),

  signal: (params: Record<string, unknown>) =>
    getJson<SignalResponse>("/api/signal", params),
  previewOrder: (symbol: string, side: "BUY" | "SELL") =>
    getJson<PreviewOrder>("/api/preview-order", { symbol, side }),

  backtest: (params: Record<string, unknown>) =>
    getJson<BacktestResponse>("/api/backtest", params),
  // 롤링 구간 검증(1년 구간, 반년씩 밀어가며 승률 기준)으로 "지금 이 종목에서 꾸준히 통한"
  // 파라미터를 찾는다 — 전략 페이지의 자동 프리셋(직접 파라미터를 안 만지는 기본 흐름)이
  // 이 결과를 그대로 backtest/signal 에 넘겨서 쓴다.
  optimizeRobust: (params: Record<string, unknown>) =>
    getJson<OptimizeRobustResponse>("/api/optimize-robust", params),
  // optimize-robust 와 같은 롤링 구간 검증이지만 top 으로 자르지 않은 전체 격자를 axes 와
  // 함께 반환한다 — "파라미터 민감도(히트맵)" 화면 전용. 무거운 계산이라 자동 실행에는
  // 끼워넣지 않고 버튼을 눌렀을 때만 호출한다.
  optimizeRobustGrid: (params: Record<string, unknown>) =>
    getJson<OptimizeRobustGridResponse>("/api/optimize-robust-grid", params),
  stresstest: (params: Record<string, unknown>) =>
    getJson<StressTestResponse>("/api/stresstest", params),

  // /api/compare 는 없어졌다(전략별 페이지로 대체) — "쉬운 모드"용으로 /api/backtest 를
  // 6개 전략 병렬 호출해 예전 /api/compare 와 같은 모양으로 합쳐준다.
  compareAll: async (symbol: string, count: number): Promise<CompareAllResponse> => {
    type Settled =
      | { strategy: Strategy; response: BacktestResponse; error?: undefined }
      | { strategy: Strategy; response?: undefined; error: string }

    const settled: Settled[] = await Promise.all(
      COMPARE_STRATEGIES.map(async (strategy): Promise<Settled> => {
        try {
          const response = await getJson<BacktestResponse>("/api/backtest", { symbol, strategy, count })
          return { strategy, response }
        } catch (e) {
          const message = e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e)
          return { strategy, error: message }
        }
      }),
    )
    const firstOk = settled.find((s): s is Settled & { response: BacktestResponse } => s.response !== undefined)
    const results: CompareAllResponse["results"] = []
    if (firstOk?.response.benchmark) results.push(firstOk.response.benchmark)
    for (const s of settled) {
      if (s.response) results.push(s.response.result)
      else results.push({ strategy: s.strategy, strategy_label: s.strategy, error: s.error ?? "알 수 없는 오류" })
    }
    return { symbol, candle_count: firstOk?.response.candle_count ?? 0, results }
  },

  searchStocks: (q: string, signal?: AbortSignal) =>
    getJson<StockSearchResponse>("/api/stocks/search", { q }, signal),
  watchlist: () => getJson<WatchlistResponse>("/api/watchlist"),
  addToWatchlist: (item: { symbol: string; name: string; market: string }) =>
    postJson<WatchlistResponse>("/api/watchlist", item),
  removeFromWatchlist: (symbol: string) =>
    deleteJson<WatchlistResponse>(`/api/watchlist/${encodeURIComponent(symbol)}`),

  brief: (): Promise<BriefResponse> => getJson<BriefResponse>("/api/brief"),

  briefFetch: (symbols: string[]): Promise<BriefFetchResponse> =>
    postJson<BriefFetchResponse>("/api/brief/fetch", { symbols }),
}
