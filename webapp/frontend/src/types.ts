export type Strategy = "ma" | "ibs" | "combo" | "vbo" | "vote" | "portfolio"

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

export interface CompareResponse {
  symbol: string
  candle_count: number
  results: (BacktestResult | { strategy: string; strategy_label: string; error: string })[]
}

export interface OptimizeRanked {
  short_window: number
  long_window: number
  result: BacktestResult
}

export interface OptimizeResponse {
  symbol: string
  candle_count: number
  metric: string
  ranked: OptimizeRanked[]
}

export interface OptimizeRobustRanked {
  short_window: number
  long_window: number
  windows_evaluated: number
  windows_skipped: number
  mean_return_pct: number
  median_return_pct: number
  worst_return_pct: number
  best_return_pct: number
  win_rate_pct: number
  worst_mdd_pct: number
  total_trades: number
}

export interface OptimizeRobustResponse {
  symbol: string
  candle_count: number
  metric: string
  window_days: number
  step_days: number
  ranked: OptimizeRobustRanked[]
}

export interface ValidateResponse {
  symbol: string
  short_window: number
  long_window: number
  train_result: BacktestResult
  test_result: BacktestResult | null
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
  signal: "BUY" | "SELL" | "HOLD"
  short: number
  long: number
  dates: string[]
  closes: number[]
  short_ma: (number | null)[]
  long_ma: (number | null)[]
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
