export type Strategy = "ma" | "ibs" | "combo" | "vbo" | "vote" | "portfolio"

/** 전략 페이지 내부의 서브탭. 파라미터는 항상 롤링 구간 검증을 통과한 값으로 자동 실행되고
 * (숫자를 직접 만지는 화면은 "직접 설정(고급)" 토글 안에만 있음), 예전에 있던 "파라미터
 * 최적화"/"스트레스 테스트" 탭은 이 자동 실행 안에 흡수돼 별도 탭으로 없다. */
export type StrategySection = "backtest" | "signal"

/** "쉬운 모드"에서 전략 페이지로 "직접 조정해보기" 이동할 때 넘기는 시작값. */
export interface StudyHandoff {
  symbol: string
  section?: StrategySection
}

export interface Trade {
  entry_time: string
  entry_price: number
  exit_time: string | null
  exit_price: number | null
  exit_reason: string | null
  return_pct: number | null
}

export interface Metrics {
  total_return_pct: number
  cagr_pct: number | null
  max_drawdown_pct: number
  sharpe_ratio: number | null
  win_rate_pct: number | null
  profit_factor: number | null
  avg_win_pct: number | null
  avg_loss_pct: number | null
  trade_count: number
  open_trade_count: number
}

export interface BacktestResult {
  symbol: string
  strategy: string
  strategy_label: string
  short_window: number
  long_window: number
  start_capital: number
  equity_curve: number[]
  trades: Trade[]
  metrics: Metrics
  correlations: Record<string, number> | null
}

export interface RegimeCoverage {
  index: string
  total_days: number
  covered_days: number
  coverage_pct: number
}

export interface BacktestResponse {
  result: BacktestResult
  candle_count: number
  requested_count: number
  benchmark?: BacktestResult
  regime_coverage?: RegimeCoverage
}

/** /api/compare 는 없어졌지만(전략별 페이지로 대체), "쉬운 모드"는 여전히 6개 전략을 한 번에
 * 비교해 추천해야 해서 api.compareAll() 이 /api/backtest 를 전략별로 병렬 호출해 같은 모양으로
 * 합쳐준다. */
export interface CompareAllResponse {
  symbol: string
  candle_count: number
  results: (BacktestResult | { strategy: string; strategy_label: string; error: string })[]
}

// 전략마다 롤링 최적화 파라미터명이 다르므로(ma=short_window/long_window, ibs=buy_threshold/...,
// portfolio=combo_weight/vote_weight 등) 집계 필드 외 나머지는 인덱스 시그니처로 열어두고,
// 화면에서는 전략별 매핑 함수(strategyMeta.ts)로 백테스트/신호 API 파라미터명으로 변환한다.

export interface OptimizeRobustRanked {
  windows_evaluated: number
  windows_skipped: number
  mean_return_pct: number
  median_return_pct: number
  worst_return_pct: number
  best_return_pct: number
  win_rate_pct: number
  worst_mdd_pct: number
  total_trades: number
  [param: string]: unknown
}

export interface OptimizeRobustResponse {
  symbol: string
  strategy: string
  candle_count: number
  metric: string
  window_days: number
  step_days: number
  ranked: OptimizeRobustRanked[]
}

export interface StressTestWindowResult {
  windows_evaluated?: number
  windows_skipped?: number
  mean_return_pct?: number
  median_return_pct?: number
  worst_return_pct?: number
  best_return_pct?: number
  win_rate_pct?: number
  worst_mdd_pct?: number
  total_trades?: number
  strategy_label: string
  error?: string
  skipped?: number
}

export interface StressTestResponse {
  symbol: string
  window_days: number
  step_days: number
  windows_used: number
  candle_count: number
  fee_bps: number
  slippage_bps: number
  results: Record<string, StressTestWindowResult>
}

export interface SignalResponse {
  symbol: string
  strategy: string
  candle_count: number
  action: "BUY" | "SELL" | "HOLD" | "MIXED"
  detail: string
  indicators: Record<string, unknown> | null
  note: string | null
  dates: string[]
  closes: number[]
  short_ma?: (number | null)[]
  long_ma?: (number | null)[]
  short_label?: string
  long_label?: string
}

export interface PreviewOrder {
  symbol: string
  side: "BUY" | "SELL"
  quantity: number | null
  order_amount: number | null
  buying_power: number | null
  buying_power_currency: string | null
  estimated_cost: number | null
  price: number | null
  note: string
}

// 토스 API는 숫자를 문자열로 내려준다("4", "-0.0412" 등) — 렌더링 전에 Number()로 변환해야 함.
export interface CurrencyAmount {
  krw?: string
  usd?: string
}

export interface HoldingItem {
  symbol: string
  name?: string
  currency?: string
  quantity: string
  lastPrice?: string
  averagePurchasePrice?: string
  profitLoss?: { rate?: string }
}

export interface HoldingsResponse {
  items: HoldingItem[]
  marketValue?: { amount?: CurrencyAmount }
  profitLoss?: { amount?: CurrencyAmount; rate?: string }
}

export interface AccountItem {
  accountNo: string
  accountSeq: number
  accountType: string
}

export interface StockSearchItem {
  symbol: string
  name: string
  market: string
}

export interface StockSearchResponse {
  query: string
  results: StockSearchItem[]
}

export interface WatchlistItem {
  symbol: string
  name: string
  market: string
  added_at: string
}

export interface WatchlistResponse {
  items: WatchlistItem[]
}

export interface AccountHistoryItem {
  timestamp: string
  market_value_krw: number | null
  market_value_usd: number | null
  profit_loss_rate: number | null
}

export interface AccountHistoryResponse {
  items: AccountHistoryItem[]
}
