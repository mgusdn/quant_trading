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

// 파라미터 민감도 히트맵용 — optimize-robust 와 달리 top 으로 잘리지 않은 전체 격자를
// axes(파라미터 축 이름 1~2개)와 함께 내려준다.
export interface OptimizeRobustGridResponse {
  symbol: string
  strategy: string
  candle_count: number
  metric: string
  axes: string[]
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
  // market_value_usd 를 그날의 환율로 원화 환산한 값. 환율 조회 실패 시 null(과거
  // 기록에는 이 필드 자체가 없을 수 있음 — 옵셔널로도 취급).
  market_value_krw_converted?: number | null
  profit_loss_rate: number | null
}

export interface AccountHistoryResponse {
  items: AccountHistoryItem[]
}

/** /api/tax-summary — "미실현" 손익 기준 절세 참고 정보. 완전한 세금 계산이 아니라
 * 참고용이라는 걸 note 로 항상 함께 내려준다. */
export interface TaxHint {
  recommendation: string
  would_be_taxable: boolean
  additional_taxable_krw: number
  status_before: {
    total_realized_krw: number
    deduction_limit_krw: number
    remaining_deduction_krw: number
    taxable_gain_krw: number
  }
  status_after: {
    total_realized_krw: number
    deduction_limit_krw: number
    remaining_deduction_krw: number
    taxable_gain_krw: number
  }
}

export interface TaxSummaryItem {
  symbol: string
  name: string | null
  currency: string
  unrealized_gain_native: number | null
  unrealized_gain_krw: number | null
  tax_hint: TaxHint | null
}

export interface TaxSummaryResponse {
  items: TaxSummaryItem[]
  exchange_rate_usd_krw: number | null
  exchange_rate_error: string | null
  note: string
}

// 실제 계좌 보유 비중 vs 목표 비중 리밸런싱 제안 — 참고용, 주문은 나가지 않는다.
export interface RebalanceSuggestion {
  symbol: string
  current_pct: number
  target_pct: number
  diff_pct: number
  action: "BUY" | "SELL"
  amount: number
}

export interface RebalancePlanResponse {
  total_value: number
  current_weights: Record<string, number>
  target_weights: Record<string, number>
  suggestions: RebalanceSuggestion[]
  excluded_symbols?: string[]
  note?: string
}

export type RiskLevel = "defensive" | "moderate" | "aggressive"
export type AssetClass = "equity" | "bond" | "gold" | "cash"
export type MarketRegime = "risk_on" | "neutral" | "risk_off" | "unavailable"

export interface PortfolioProfile {
  schema_version: number
  age: number
  primary_goal: string
  horizon_years: number
  near_term_funds_separated: boolean
  toss_holdings_scope_confirmed: boolean
  emergency_fund_months: number
  income_stability: "unstable" | "variable" | "stable"
  debt_status: "none" | "manageable" | "high_interest"
  max_loss_tolerance: "up_to_10" | "up_to_25" | "over_25"
  loss_reaction: "sell_all" | "sell_some" | "hold" | "buy_more"
  experience_level: "none" | "under_3y" | "over_3y"
  target_amount_krw: number
  target_amount_basis: "today" | "future_nominal"
  inflation_assumption_pct: number
  monthly_contribution_krw: number
  monthly_contribution_day: number
  investable_assets_krw: number
  total_financial_assets_krw: number
  monthly_essential_expenses_krw: number
  monthly_net_income_krw: number
  monthly_debt_payments_krw: number
  emergency_reserve_krw: number
  near_term_spending_krw: number
  near_term_protected_funds_krw: number
  planned_lump_sum_krw: number
  max_loss_budget_krw: number
  additional_annual_cost_pct: number
  rebalance_cost_bps: number
  confirmed_risk_level: RiskLevel | null
  classification_overrides: Record<string, AssetClass>
  evidence_revision?: number
  last_reviewed_at?: string
  review_history?: PortfolioReviewRecord[]
  updated_at?: string
  profile_record_schema_version?: number
  profile_record_integrity_version?: number
  profile_data_source?: string
  profile_record_sha256?: string
}

export interface PortfolioReviewRecord {
  schema_version?: number
  record_integrity_version?: number
  data_source?: string
  record_sha256?: string
  reviewed_at: string
  no_impulse_trades: boolean
  protected_funds_untouched: boolean
  allocation_based_decisions: boolean
  rules_followed: boolean
  policy_fingerprint?: string
  baseline_only?: boolean
}

export interface PortfolioReviewChecks {
  no_impulse_trades: boolean
  protected_funds_untouched: boolean
  allocation_based_decisions: boolean
}

export interface PortfolioAssessment {
  status: "ready" | "action_required"
  blockers: string[]
  capacity_score: number
  capacity_parts: Record<string, number>
  capacity_level: RiskLevel
  willingness_score: number
  willingness_parts: Record<string, number>
  willingness_level: RiskLevel
  recommended_risk_level: RiskLevel
  confirmed_risk_level: RiskLevel
  reasons: string[]
}

export interface PortfolioProfileFreshness {
  status: "current" | "stale" | "missing" | "invalid"
  updated_at: string | null
  updated_date: string | null
  next_confirmation_date: string | null
  age_days: number | null
  valid_months: number
  is_current: boolean
  message: string
}

export interface PortfolioProfileIntegrity {
  status: "missing" | "match" | "migration_required"
  verified: boolean
  record_schema_version: number
  record_integrity_version: number
  data_source: string
  error: string | null
  message: string
  boundary: string
}

export interface PortfolioInstrumentRegistryGuard {
  status: "current" | "blocked"
  is_current: boolean
  review_months: number
  checked_at: string
  next_review_date: string | null
  reviewed_instruments: Array<{
    symbol: string | null
    name: string | null
    verified_at: string | null
    next_review_date: string | null
    age_days: number | null
    official_url: string | null
    status: "current"
  }>
  issues: Array<{
    symbol: string | null
    name: string | null
    verified_at: string | null
    next_review_date: string | null
    age_days: number | null
    official_url: string | null
    status: "blocked"
    reason: string
  }>
  message: string
  boundary: string
}

export interface PortfolioProtectedCapitalGuard {
  status: "needs_inputs" | "cashflow_shortfall" | "insufficient_emergency" | "insufficient_near_term" | "overallocated" | "ready"
  meets_large_allocation_standard: boolean
  total_financial_assets_krw: number
  monthly_essential_expenses_krw: number
  monthly_net_income_krw: number
  monthly_debt_payments_krw: number
  monthly_surplus_before_investing_krw: number
  monthly_contribution_krw: number
  available_monthly_contribution_krw: number
  monthly_cashflow_after_contribution_krw: number
  emergency_reserve_krw: number
  actual_emergency_months: number | null
  required_emergency_months: number
  required_emergency_reserve_krw: number
  near_term_spending_krw: number
  near_term_protected_funds_krw: number
  available_investable_assets_krw: number | null
  declared_investable_assets_krw: number
  unallocated_financial_assets_krw: number | null
  issues: string[]
  message: string
  methodology_note: string
}

export interface PortfolioProfileResponse {
  profile: PortfolioProfile | null
  assessment: PortfolioAssessment | null
  profile_freshness: PortfolioProfileFreshness
  profile_integrity: PortfolioProfileIntegrity
}

export interface AllocationSet {
  strategic: Record<AssetClass, number>
  tilt: Record<AssetClass, number>
  final: Record<AssetClass, number>
}

export interface RegimeEvidence {
  month: string
  close: number
  sma_10m: number
  position: "above" | "below" | "equal"
}

export interface PortfolioMarketRegime {
  regime: MarketRegime
  data_as_of: string | null
  reason: string
  policy_note: string
  evidence: RegimeEvidence[]
  is_stale: boolean
  cache_metadata: {
    schema_version: number
    record_integrity_version: number
    data_source: "toss_market_api"
    symbol: string
    interval: string
    fetched_at: string
    candle_count: number
    candles_sha256: string
    record_sha256: string
  } | null
}

export interface PortfolioInstrument {
  asset_class: AssetClass
  market: "US" | "KR"
  symbol: string
  name: string
  primary: boolean
  verified_at: string
  url: string
  note: string
}

export interface PortfolioSuggestion {
  asset_class: AssetClass
  current_pct: number
  target_pct: number
  diff_pct: number
  action: "INCREASE" | "REDUCE" | "DEPLOY" | "DEPLOY_OR_REDUCE"
  amount_krw: number
  cash_first_amount_krw: number
  after_cash_amount_krw: number
  threshold_triggered: boolean
  preferred_symbol: string | null
  reason: string
}

export interface UnclassifiedHolding {
  symbol: string
  name?: string | null
  value_krw?: number
  security_type?: string | null
  reason: string
}

export interface ConcentratedPosition {
  symbol: string
  name?: string | null
  value_krw: number
  portfolio_pct: number
  limit_pct: number
}

export interface PortfolioAccountAnalysis {
  connected: boolean
  error?: string
  actionable: boolean
  holdings_api_scope_confirmed?: boolean
  holdings_api_scope_note?: string
  account_complete?: boolean
  total_value_krw?: number
  buying_power_cash_krw?: number
  cash_equivalent_holdings_krw?: number
  values_krw?: Record<AssetClass, number>
  current_weights?: Record<AssetClass, number>
  target_weights?: Record<AssetClass, number>
  suggestions?: PortfolioSuggestion[]
  rebalance_sequence?: {
    status: "blocked" | "within_band" | "review"
    threshold_pct: number
    triggered_assets: AssetClass[]
    full_target_rebalance_after_trigger: boolean
    target_cash_reserve_krw: number
    excess_cash_krw: number
    cash_deployment_krw: number
    cash_equivalent_reduction_review_krw: number
    noncash_reduction_review_krw: number
    message: string
  }
  unclassified?: UnclassifiedHolding[]
  ignored_classification_overrides?: Array<{
    symbol: string
    requested_asset_class: AssetClass
    effective_asset_class: AssetClass
    reason: "registered_instrument" | "known_stock"
  }>
  excluded_symbols?: string[]
  valuation_incomplete_symbols?: string[]
  valuation_reconciliation?: {
    status: "matched" | "mismatch" | "missing" | "invalid" | "not_required"
    required: boolean
    tolerance_pct: number
    item_totals: { krw: number; usd: number }
    reported_totals: { krw: number; usd: number } | null
    differences: { krw: number; usd: number } | null
    within_tolerance: boolean
    message: string
  }
  currency_missing_symbols?: string[]
  unsupported_currency_symbols?: string[]
  concentration_guard?: {
    status: "within_limit" | "over_limit" | "incomplete" | "unavailable"
    within_limit: boolean
    limit_pct: number
    positions: ConcentratedPosition[]
    message: string
  }
  instrument_eligibility_guard?: {
    status: "within_limit" | "blocked" | "not_required"
    within_limit: boolean
    satellite_total_pct: number
    satellite_limit_pct: number
    satellite_positions: Array<{
      symbol: string
      name?: string | null
      security_type?: string | null
      value_krw: number
      portfolio_pct: number
    }>
    restricted_holdings: Array<{
      symbol: string
      name?: string | null
      security_type?: string | null
      status?: string | null
      market?: string | null
      leverage_factor?: number | null
      active_warning_types?: string[]
      portfolio_pct?: number
      reason: string
    }>
    message: string
  }
  current_loss_guard?: {
    status: "within_limits" | "over_limits" | "needs_inputs" | "incomplete"
    within_limit: boolean
    loss_budget_krw: number
    net_unrealized_profit_loss_krw: number
    current_unrealized_loss_krw: number
    valued_positions: number
    position_results: Array<{
      symbol: string
      profit_loss_krw: number
    }>
    missing_symbols: string[]
    excluded_symbols: string[]
    coverage_complete: boolean
    profit_loss_source: "toss_profit_loss_amount_after_cost" | "quantity_price_average_fallback" | "mixed" | "unavailable"
    profit_loss_reconciliation: {
      status: "matched" | "mismatch" | "missing" | "invalid" | "not_required"
      required: boolean
      tolerance_pct: number
      item_totals: { krw: number; usd: number }
      reported_totals: { krw: number; usd: number } | null
      differences: { krw: number; usd: number } | null
      within_tolerance: boolean
      message: string
    }
    message: string
    method_boundary: string
  }
  warnings?: string[]
  note?: string
  scope_guard?: {
    status: "incomplete" | "needs_input" | "empty" | "below_declared" | "above_declared" | "aligned"
    can_use_account_amounts: boolean
    declared_investable_assets_krw: number
    account_total_value_krw: number
    difference_krw: number
    tolerance_pct: number
    allowed_min_krw: number
    allowed_max_krw: number
    message: string
  }
  loss_guard?: PortfolioCapitalGuard
  reference_loss_guard?: {
    status: "within_limits" | "over_limits" | "needs_evidence"
    within_limit: boolean
    account_total_value_krw: number
    loss_budget_krw: number
    reference_inputs: Array<{
      id: "fixed_shock" | "observed_drawdown" | "resampled_p90"
      label: string
      loss_pct: number
    }>
    reference_inputs_complete: boolean
    reference_loss_source: string | null
    reference_loss_pct: number | null
    reference_loss_amount_krw: number | null
    message: string
    method_boundary: string
  }
  cash_continuity_guard?: {
    status: "pending" | "incomplete" | "within_limit" | "over_limit"
    within_limit: boolean
    blocks_amounts: boolean
    maximum_increase_pct: number
    latest_total_value_krw: number | null
    latest_cash_value_krw: number | null
    current_cash_value_krw: number | null
    unobserved_cash_increase_krw: number | null
    unobserved_cash_increase_pct: number | null
    maximum_continuity_preserving_increase_krw: number | null
    message: string
  }
  scale_continuity_guard?: {
    status: "pending" | "incomplete" | "within_limit" | "over_limit"
    within_limit: boolean
    blocks_amounts: boolean
    maximum_increase_pct: number
    latest_total_value_krw: number | null
    current_total_value_krw: number | null
    unobserved_total_increase_krw: number | null
    unobserved_total_increase_pct: number | null
    maximum_continuity_preserving_total_increase_krw: number | null
    message: string
  }
  interim_loss_guard?: {
    status: "pending" | "incomplete" | "within_limits" | "over_limits"
    within_limit: boolean
    blocks_amounts: boolean
    latest_total_value_krw: number | null
    current_total_value_krw: number | null
    interim_decrease_krw: number | null
    interim_decrease_pct: number | null
    current_effective_loss_ceiling_pct: number | null
    latest_recorded_loss_ceiling_pct: number | null
    applied_loss_ceiling_pct: number | null
    loss_budget_krw: number | null
    percentage_limit_exceeded: boolean
    krw_budget_exceeded: boolean
    message: string
  }
  account_pilot_loss_guard?: {
    status: "pending" | "within_limits" | "over_limits" | "amendment_recheck_required" | "record_integrity_failed"
    within_limit: boolean
    blocks_amounts: boolean
    active_policy_status: PortfolioAccountPilot["status"] | null
    current_policy_loss_breach: boolean
    loss_breach_drawdown_pct: number | null
    loss_breach_ceiling_pct: number | null
    prior_policy_loss_breach: boolean
    current_policy_loss_amendment_recheck_required: boolean
    current_policy_loss_amendment_integrity_blocked: boolean
    current_policy_latest_superseded_breach_amended_at: string | null
    current_policy_post_amendment_observation_at: string | null
    record_integrity_blocked: boolean
    record_integrity_error_records: number
    cash_flow_valuation_integrity_error_records: number
    message: string
  }
}

export interface PortfolioAccountCashFlow {
  occurred_on: string
  amount_krw: number
  valuation_id?: string
  valuation_recorded_at?: string
  valuation_before_krw?: number
  valuation_expected_amount_krw?: number
  valuation_policy_fingerprint?: string
  valuation_source?: "toss_account_query"
  valuation_record_sha256?: string
}

export interface PortfolioPendingCashFlowValuation {
  valuation_id: string
  recorded_at: string
  expected_occurrence_on: string
  expected_amount_krw: number
  total_value_krw: number
}

export interface PortfolioAccountObservationAmendment {
  amended_at: string
  reason: string
  previous_external_cash_flows: PortfolioAccountCashFlow[]
  replacement_external_cash_flows: PortfolioAccountCashFlow[]
}

export interface PortfolioAccountObservation {
  schema_version: number
  record_integrity_version?: number
  record_sha256?: string
  recorded_at: string
  policy_fingerprint: string
  total_value_krw: number
  values_krw: Record<AssetClass, number>
  weights_pct: Record<AssetClass, number>
  target_weights_pct: Record<AssetClass, number>
  max_deviation_pct: number
  instrument_eligibility_within_limit?: boolean
  restricted_instruments?: Array<{
    symbol: string
    reason: string
    security_type?: string | null
    status?: string | null
    market?: string | null
    leverage_factor?: number | null
    active_warning_types?: string[]
  }>
  declared_loss_ceiling_pct?: number | null
  loss_budget_ceiling_pct?: number | null
  effective_loss_ceiling_pct?: number | null
  cash_flows_confirmed: true
  external_cash_flows: PortfolioAccountCashFlow[]
  note: string
  data_source: "toss_account_query"
  observation_role?: "initial_baseline" | "monthly_observation" | "restart_baseline" | "loss_checkpoint"
  amendment_history?: PortfolioAccountObservationAmendment[]
}

export interface PortfolioAccountPilotInterval {
  period_from: string
  period_to: string
  duration_days: number
  status: "valid" | "invalid" | "gap_restart" | "loss_checkpoint"
  return_pct: number | null
  loss_surveillance_return_pct: number | null
  loss_surveillance_qualified: boolean
  loss_surveillance_return_method: "modified_dietz_estimate" | "cash_flow_time_twr" | null
  beginning_value_krw: number
  ending_value_krw: number
  external_cash_flow_krw: number
  gross_external_cash_flow_krw: number
  gross_cash_flow_pct: number | null
  large_cash_flow_detected: boolean
  large_cash_flow_requires_revaluation: boolean
  cash_flow_time_valued: boolean
  cash_flow_valuation_count: number
  return_method: "modified_dietz_estimate" | "cash_flow_time_twr" | "not_calculated"
  revaluation_error: string | null
  error: string | null
  measurement_break_reason: string | null
  policy_adherent: boolean
  start_max_deviation_pct: number | null
  end_max_deviation_pct: number | null
  start_instrument_eligibility_within_policy: boolean
  end_instrument_eligibility_within_policy: boolean
  start_restricted_instruments: Array<{ symbol: string, reason: string }>
  end_restricted_instruments: Array<{ symbol: string, reason: string }>
  adherence_error: string | null
  recorded_loss_ceiling_pct_start: number | null
  recorded_loss_ceiling_pct_end: number | null
  applied_loss_ceiling_pct: number | null
}

export interface PortfolioObservationStoreIntegrity {
  status: "missing" | "legacy_audit_only" | "sealed"
  schema_version: number | null
  record_integrity_version: number | null
  data_source: "portfolio_observation_store" | null
  record_count: number
  observations_sha256: string | null
  record_sha256: string | null
}

export interface PortfolioCashFlowValuationStoreIntegrity {
  status: "missing" | "legacy_audit_only" | "sealed"
  schema_version: number | null
  record_integrity_version: number | null
  data_source: "portfolio_cash_flow_valuation_store" | null
  record_count: number
  valuations_sha256: string | null
  record_sha256: string | null
}

export interface PortfolioAccountPilot {
  status: "baseline_needed" | "observing" | "sufficient" | "stale" | "invalid" | "allocation_deviation" | "instrument_ineligible" | "large_cash_flow_unvalued" | "loss_limit_exceeded"
  policy_fingerprint: string
  meets_large_allocation_standard: boolean
  required_intervals: number
  required_observations: number
  minimum_interval_days: number
  maximum_interval_days: number
  maximum_target_deviation_pct: number
  large_cash_flow_pct: number
  instrument_eligibility_snapshot_required: boolean
  record_integrity_required: boolean
  record_integrity_version: number
  observation_schema_version: number
  record_integrity_checked_records: number
  record_integrity_verified_records: number
  record_integrity_error_records: number
  record_integrity_boundary: string
  observation_store_integrity: PortfolioObservationStoreIntegrity
  cash_flow_valuation_store_integrity: PortfolioCashFlowValuationStoreIntegrity
  stored_observations: number
  current_policy_observations: number
  excluded_policy_observations: number
  invalid_records: number
  valid_intervals: number
  allocation_adherent_intervals: number
  measurement_qualified_intervals: number
  loss_surveillance_intervals: number
  current_interval_streak: number
  latest_recorded_at: string | null
  latest_total_value_krw: number | null
  latest_cash_value_krw: number | null
  latest_recorded_effective_loss_ceiling_pct: number | null
  earliest_next_observation_date: string | null
  observation_due_date: string | null
  is_stale: boolean
  cumulative_return_pct: number | null
  max_drawdown_pct: number | null
  current_streak_max_drawdown_pct: number | null
  qualified_policy_segments: number
  loss_surveillance_segments: number
  current_policy_loss_breach: boolean
  loss_breach_drawdown_pct: number | null
  loss_breach_ceiling_pct: number | null
  loss_breach_period_from: string | null
  loss_breach_period_to: string | null
  prior_policy_observations: number
  prior_policy_groups: number
  prior_policy_assessable_groups: number
  prior_policy_unassessable_observations: number
  prior_policy_loss_breach: boolean
  prior_policy_loss_breach_count: number
  prior_policy_worst_breach_drawdown_pct: number | null
  prior_policy_worst_breach_ceiling_pct: number | null
  prior_policy_worst_breach_period_from: string | null
  prior_policy_worst_breach_period_to: string | null
  prior_policy_worst_breach_fingerprint: string | null
  prior_policy_worst_breach_recorded_at: string | null
  prior_policy_worst_breach_external_cash_flows: PortfolioAccountCashFlow[]
  prior_policy_worst_breach_amendment_count: number
  prior_policy_returns_linked: false
  prior_policy_loss_experience_effect: "warning_only_not_current_policy_performance"
  prior_policy_loss_experience_note: string
  loss_breach_amendment_records: number
  invalid_loss_breach_amendment_records: number
  current_policy_invalid_loss_breach_amendment_records: number
  superseded_loss_breach: boolean
  superseded_loss_breach_count: number
  current_policy_superseded_loss_breach: boolean
  current_policy_superseded_loss_breach_count: number
  current_policy_loss_amendment_recheck_required: boolean
  current_policy_loss_amendment_integrity_blocked: boolean
  current_policy_latest_superseded_breach_amended_at: string | null
  current_policy_post_amendment_observation_at: string | null
  current_policy_loss_amendment_note: string
  superseded_worst_breach_drawdown_pct: number | null
  superseded_worst_breach_ceiling_pct: number | null
  superseded_worst_breach_period_from: string | null
  superseded_worst_breach_period_to: string | null
  superseded_worst_breach_policy_fingerprint: string | null
  superseded_worst_breach_target_recorded_at: string | null
  superseded_worst_breach_amended_at: string | null
  superseded_worst_breach_reason: string | null
  superseded_loss_breach_effect: "audit_notice_only_not_active_breach"
  superseded_loss_breach_note: string
  max_drawdown_period_from: string | null
  max_drawdown_period_to: string | null
  declared_loss_ceiling_pct: number | null
  loss_budget_ceiling_pct: number | null
  effective_loss_ceiling_pct: number | null
  latest_max_deviation_pct: number | null
  latest_allocation_within_policy: boolean | null
  latest_instrument_eligibility_within_policy: boolean | null
  latest_restricted_instruments: Array<{ symbol: string, reason: string }>
  latest_external_cash_flows: PortfolioAccountCashFlow[]
  latest_amendment_count: number
  latest_gross_cash_flow_pct: number | null
  latest_large_cash_flow_requires_revaluation: boolean
  latest_cash_flow_time_valued: boolean
  latest_cash_flow_valuation_count: number
  stored_cash_flow_valuations: number
  cash_flow_valuation_records: number
  superseded_cash_flow_valuation_records: number
  excluded_cash_flow_valuation_records: number
  cash_flow_valuation_integrity_required: boolean
  cash_flow_valuation_integrity_version: number
  cash_flow_valuation_schema_version: number
  cash_flow_valuation_integrity_checked_records: number
  cash_flow_valuation_integrity_verified_records: number
  cash_flow_valuation_integrity_error_records: number
  cash_flow_valuation_duplicate_records: number
  cash_flow_valuation_missing_linked_records: number
  cash_flow_valuation_mismatched_linked_records: number
  cash_flow_valuation_integrity_boundary: string
  pending_cash_flow_valuations: PortfolioPendingCashFlowValuation[]
  intervals: PortfolioAccountPilotInterval[]
  latest_interval_status: "baseline_needed" | "baseline" | "valid" | "invalid" | "gap_restart" | "loss_checkpoint"
  return_method: "modified_dietz_or_cash_flow_time_twr"
  drawdown_observation_boundary: "recorded_endpoints_only"
  intraperiod_troughs_captured: false
  research_url: string
  message: string
  methodology_note: string
  guarantee_boundary: string
}

export interface PortfolioContributionPlan {
  status: "ready" | "setup_needed" | "blocked"
  monthly_amount_krw: number
  contribution_day: number
  allocations_krw: Record<AssetClass, number>
  method: "target_split" | "underweight_first" | "none"
  reason: string
}

export interface PortfolioOperatingRule {
  id: string
  title: string
  when: string
  action: string
}

export interface PortfolioOperatingPolicy {
  policy_version: number
  policy_fingerprint: string
  account_pilot_policy_fingerprint: string
  methodology_fingerprint: string
  core_methodology_fingerprint: string
  account_pilot_methodology_fingerprint: string
  title: string
  investable_asset_boundary: string
  guarantee_boundary: string
  loss_contract: {
    declared_tolerance: string
    within_tolerance: string
    beyond_tolerance: string
  }
  rules: PortfolioOperatingRule[]
  ignore_signals: string[]
  confidence_note: string
}

export interface PortfolioAdherence {
  completed_reviews: number
  followed_reviews: number
  current_streak: number
  quarterly_streak: number
  latest_reviewed_at: string | null
  policy_records: number
  baseline_recorded_at: string | null
  stored_reviews: number
  usable_reviews: number
  excluded_policy_reviews: number
  record_integrity_required: boolean
  record_integrity_version: number
  record_schema_version: number
  record_integrity_checked_records: number
  record_integrity_verified_records: number
  record_integrity_error_records: number
  record_integrity_boundary: string
  policy_fingerprint: string | null
  message: string
}

export interface PortfolioLargeAllocationReadiness {
  status: "blocked" | "evidence_needed" | "practice_period" | "eligible_for_review"
  can_consider_large_allocation: boolean
  headline: string
  checks_passed: number
  checks_total: number
  required_review_streak: number
  current_review_streak: number
  criteria: Array<{
    id: "protected_capital" | "profile_freshness" | "instrument_registry" | "fixed_shock" | "history_quality" | "current_market_data" | "evidence_integrity" | "history_stress_coverage" | "historical_loss" | "market_overlay_history" | "forward_observation" | "path_uncertainty" | "goal_paths" | "behavior_record" | "account_connection" | "account_product_scope" | "account_scope" | "account_cash_continuity" | "account_scale_continuity" | "account_interim_loss" | "account_loss" | "account_reference_loss" | "account_current_loss" | "account_classification" | "account_instrument_eligibility" | "account_concentration" | "account_pilot"
    label: string
    status: "passed" | "pending" | "blocked"
    detail: string
  }>
  next_action: string
  guarantee_boundary: string
}

export interface PortfolioEntryPlanComparison {
  status: "locked" | "review_options"
  portfolio_scope_amount_krw: number
  total_amount_krw: number
  account_cash_krw: number | null
  account_buying_power_krw: number | null
  required_cash_reserve_krw: number | null
  cash_class_excess_krw: number | null
  available_excess_cash_krw: number | null
  cash_check_status: "not_checked" | "setup_needed" | "account_check_required" | "within_available_excess" | "over_available_excess"
  pilot_scale_reference_value_krw: number | null
  pilot_scale_step_pct: number
  maximum_continuity_preserving_inflow_krw: number | null
  pilot_scale_check_status: "not_checked" | "reference_required" | "within_step" | "over_step"
  reference_loss_pct: number | null
  reference_inputs: Array<{
    id: "fixed_shock" | "observed_drawdown" | "resampled_p90"
    label: string
    loss_pct: number
  }>
  full_account_reference_loss_amount_krw: number | null
  full_account_loss_budget_krw: number | null
  full_account_reference_loss_source: string | null
  step_recheck_required: boolean
  step_recheck_items: string[]
  schedule_as_of: string
  schedule_kind: "rolling_example"
  schedule_boundary: string
  research_url: string
  options: Array<{
    id: "immediate" | "three_month_cost_averaging"
    label: string
    installment_count: number
    steps: Array<{
      step: number
      review_date: string
      review_offset_months: number
      amount_krw: number
      cumulative_amount_krw: number
      cumulative_pct: number
      incremental_reference_loss_amount_krw: number | null
      reference_loss_amount_krw: number | null
      requires_live_recheck: boolean
      automatic: boolean
    }>
    tradeoff: string
  }>
  message: string
  guarantee_boundary: string
}

export interface PortfolioGoalFunding {
  status: "setup_needed" | "no_return_needed" | "funding_source_needed" | "return_required" | "outside_model"
  input_target_amount_krw: number
  target_amount_basis: "today" | "future_nominal"
  inflation_assumption_pct: number
  effective_target_amount_krw: number
  inflation_adjustment_amount_krw: number
  target_amount_krw: number
  horizon_years: number
  horizon_months: number
  starting_amount_krw: number
  monthly_contribution_krw: number
  zero_return_amount_krw: number
  zero_return_gap_krw: number
  required_monthly_at_zero_return_krw: number
  additional_monthly_at_zero_return_krw: number
  required_annual_return_pct: number | null
  headline: string
  action: string
  method_note: string
}

export interface PortfolioStressScenario {
  id: string
  name: string
  description: string
  shocks_pct: Record<AssetClass, number>
  portfolio_return_pct: number
  loss_amount_krw: number | null
  remaining_amount_krw: number | null
}

export interface PortfolioCapitalGuard {
  status: "blocked" | "needs_inputs" | "within_limits" | "over_limits"
  loss_budget_krw: number
  worst_loss_pct: number
  worst_loss_amount_krw: number | null
  declared_tolerance_ceiling_pct: number | null
  full_amount_within_declared_tolerance: boolean | null
  full_amount_within_fixed_shock_budget: boolean | null
  fixed_shock_reference_principal_krw: number | null
  principal_over_reference_krw: number | null
  message: string
}

export interface PortfolioStressTest {
  investable_assets_krw: number
  scenarios: PortfolioStressScenario[]
  worst_scenario_id: string
  capital_guard: PortfolioCapitalGuard
  decision_prompt: string
  method_note: string
}

export interface PortfolioTotalReturnRow {
  month: string
  equity: number
  bond: number
  gold: number
  cash: number
}

export interface PortfolioMarketSignalRow {
  month: string
  close: number
}

export interface PortfolioHistoricalGoalPaths {
  status: "unavailable" | "setup_needed" | "currency_mismatch" | "insufficient_horizon" | "few_windows" | "evaluated"
  goal_target_krw: number
  starting_amount_krw: number
  monthly_contribution_krw: number
  goal_horizon_months: number
  available_months: number
  minimum_windows: number
  window_count: number
  target_hit_windows: number
  missed_windows: number
  target_hit_windows_pct: number | null
  all_observed_paths_hit: boolean
  cost_stress_annual_pct: number
  cost_stress_target_hit_windows: number
  cost_stress_missed_windows: number
  cost_stress_worst_final_amount_krw: number | null
  max_annual_cost_drag_pct: number | null
  cost_headroom_capped: boolean
  cost_headroom_passed: boolean
  worst_final_amount_krw: number | null
  p10_final_amount_krw: number | null
  median_final_amount_krw: number | null
  best_final_amount_krw: number | null
  worst_shortfall_krw: number | null
  first_window_from: string | null
  first_window_to: string | null
  last_window_from: string | null
  last_window_to: string | null
  message: string
  methodology_note: string
}

export interface PortfolioHistoricalEvidence {
  status: "missing" | "invalid" | "limited" | "analyzed"
  data_quality: "missing" | "invalid" | "limited" | "sufficient"
  source_name: string | null
  source_url: string | null
  asset_sources: Partial<Record<AssetClass, {
    series_name: string
    source_url: string
    source_snapshot?: {
      observation_months: number
      period_from: string | null
      period_to: string | null
      snapshot_sha256: string | null
      matches_dataset: boolean
      mismatch_count: number | null
    }
  }>>
  market_signal_source: {
    symbol: string
    series_name: string
    source_url: string
    observation_months: number
    period_from: string | null
    period_to: string | null
    snapshot_sha256: string | null
    matches_return_months: boolean
  } | null
  dataset_sha256: string | null
  stored_dataset_sha256: string | null
  provenance_manifest: {
    schema_version: number
    dataset_sha256: string
    asset_snapshot_sha256: Record<AssetClass, string | null>
    market_signal_snapshot_sha256: string | null
    manifest_sha256: string
  } | null
  evidence_kind: "unverified" | "observed" | "hypothetical"
  evaluation_basis: "unavailable" | "provided_target" | "strategic" | "final_target"
  evaluated_weights: Record<AssetClass, number> | null
  saved_at: string | null
  record_integrity_status: "missing" | "match" | "mismatch"
  record_integrity_error: string | null
  record_schema_version: number
  record_integrity_version: number
  record_integrity_boundary: string
  profile_binding_status: "missing" | "invalid" | "match" | "mismatch"
  profile_evidence_revision: number | null
  stored_evidence_revision: number | null
  return_currency: "KRW" | "USD" | null
  includes_distributions: boolean | null
  period_from: string | null
  period_to: string | null
  latest_completed_month: string | null
  data_lag_months: number | null
  maximum_data_lag_months: number
  is_stale: boolean
  observation_months: number
  minimum_months: number
  quality_issues: string[]
  evidence_integrity: {
    status: "missing" | "unverified" | "hypothetical" | "suspicious" | "profile_revision_mismatch" | "record_integrity_mismatch" | "traceable_observed" | "unsealed_observed" | "fingerprint_mismatch" | "source_snapshot_missing" | "source_snapshot_mismatch" | "market_signal_missing" | "market_signal_mismatch" | "provenance_manifest_missing" | "provenance_manifest_mismatch" | "documented_observed" | "source_matched_observed"
    meets_large_allocation_standard: boolean
    source_url_valid: boolean
    asset_sources_complete: boolean
    asset_source_issues: string[]
    source_snapshots_complete: boolean
    source_values_match: boolean
    source_snapshot_issues: string[]
    market_signal_complete: boolean
    market_signal_issues: string[]
    fingerprint_status: "missing" | "not_required" | "match" | "mismatch"
    provenance_manifest_status: "missing" | "not_required" | "match" | "mismatch"
    provenance_manifest_sha256: string | null
    stored_provenance_manifest_sha256: string | null
    provenance_schema_version: number
    unique_return_counts: Record<AssetClass, number>
    all_asset_series_identical: boolean
    message: string
  }
  metrics: {
    total_return_pct: number
    cagr_pct: number
    annualized_volatility_pct: number
    max_drawdown_pct: number
    max_drawdown_peak_month: string | null
    max_drawdown_trough_month: string | null
    worst_month_pct: number
    worst_12m_pct: number
    worst_12m_from: string
    worst_12m_to: string
    negative_12m_windows: number
    rolling_12m_windows: number
    negative_12m_windows_pct: number
    longest_underwater_months: number
    current_underwater_months: number
    rebalance_events: number
    rolling_horizons: Array<{
      years: number
      months: number
      window_count: number
      worst_annualized_return_pct: number | null
      p10_annualized_return_pct: number | null
      median_annualized_return_pct: number | null
      p90_annualized_return_pct: number | null
      best_annualized_return_pct: number | null
      negative_windows: number
      negative_windows_pct: number | null
      sample_quality: "unavailable" | "few_windows" | "repeated"
    }>
  } | null
  historical_guard: {
    status: "unavailable" | "insufficient_evidence" | "needs_inputs" | "within_observed_history" | "over_observed_limits"
    observed_loss_amount_krw: number | null
    message: string
  }
  stress_coverage: {
    status: "unavailable" | "insufficient_data" | "insufficient_stress" | "sufficient"
    meets_large_allocation_standard: boolean
    equity_max_drawdown_pct: number | null
    equity_worst_month_pct: number | null
    bond_worst_12m_pct: number | null
    joint_equity_bond_down_months: number
    criteria: Array<{
      id: "material_equity_drawdown" | "bond_loss_window" | "joint_equity_bond_decline"
      label: string
      passed: boolean
      observed: string
      required: string
    }>
    message: string
    methodology_note: string
  }
  market_overlay_history: {
    status: "unavailable" | "limited" | "evaluated"
    observation_months: number
    signal_observation_months: number
    data_from: string | null
    data_to: string | null
    signal_basis: "unavailable" | "vt_month_end_price" | "equity_total_return_fallback"
    strategic: {
      total_return_pct: number
      cagr_pct: number
      annualized_volatility_pct: number
      max_drawdown_pct: number
      worst_12m_pct: number | null
      turnover_pct: number
      rebalance_events: number
    } | null
    dynamic_overlay: {
      total_return_pct: number
      cagr_pct: number
      annualized_volatility_pct: number
      max_drawdown_pct: number
      worst_12m_pct: number | null
      turnover_pct: number
      rebalance_events: number
    } | null
    difference: {
      cagr_pct: number
      max_drawdown_pct: number
      annualized_volatility_pct: number
      turnover_pct: number
    } | null
    cost_assumptions: {
      additional_annual_cost_pct: number | null
      rebalance_cost_bps: number | null
      initial_allocation_cost_included: boolean
    }
    cost_stressed: {
      strategic: {
        total_return_pct: number
        cagr_pct: number
        annualized_volatility_pct: number
        max_drawdown_pct: number
        worst_12m_pct: number | null
        turnover_pct: number
        rebalance_events: number
      } | null
      dynamic_overlay: {
        total_return_pct: number
        cagr_pct: number
        annualized_volatility_pct: number
        max_drawdown_pct: number
        worst_12m_pct: number | null
        turnover_pct: number
        rebalance_events: number
      } | null
      difference: {
        cagr_pct: number
        max_drawdown_pct: number
        annualized_volatility_pct: number
        turnover_pct: number
      } | null
    }
    cost_impact: {
      strategic_cagr_drag_pct: number | null
      dynamic_cagr_drag_pct: number | null
      dynamic_ending_value_reduction_pct: number | null
    }
    regime_months: Record<"risk_on" | "neutral" | "risk_off", number>
    quarterly_decisions: Array<{
      applied_month: string
      signal_cutoff_month: string
      signal_status: "evaluated" | "warmup_neutral"
      signal_evidence: Array<{
        month: string
        close: number
        sma_10m: number
        position: "above" | "below" | "equal"
      }>
      regime: "risk_on" | "neutral" | "risk_off"
      current_weights_before: Record<AssetClass, number>
      target_weights: Record<AssetClass, number>
      max_deviation_pct: number
      threshold_pct: number
      threshold_triggered: boolean
      rebalanced: boolean
      turnover_pct: number
    }>
    policy_guard: {
      status: "unavailable" | "insufficient_evidence" | "needs_inputs" | "within_observed_history" | "over_observed_limits"
      observed_loss_amount_krw: number | null
      message: string
    }
    relative_policy_guard: {
      status: "unavailable" | "insufficient_evidence" | "tradeoff_or_better" | "dominated_by_strategic"
      dominated_by_strategic: boolean | null
      cost_stressed_cagr_difference_pct: number | null
      cost_stressed_max_drawdown_difference_pct: number | null
      message: string
    }
    methodology_note: string
  }
  forward_observation: {
    status: "baseline_needed" | "insufficient_evidence" | "collecting" | "stale" | "evaluated"
    required_for_large_allocation: boolean
    meets_large_allocation_standard: boolean
    baseline_recorded_at: string | null
    latest_completed_month: string | null
    data_lag_months: number | null
    period_from: string | null
    period_to: string | null
    observation_months: number
    minimum_months: number
    signal_basis: "unavailable" | "vt_month_end_price"
    strategic: {
      total_return_pct: number
      cagr_pct: number
      annualized_volatility_pct: number
      max_drawdown_pct: number
      worst_12m_pct: number | null
      turnover_pct: number
      rebalance_events: number
    } | null
    dynamic_overlay: {
      total_return_pct: number
      cagr_pct: number
      annualized_volatility_pct: number
      max_drawdown_pct: number
      worst_12m_pct: number | null
      turnover_pct: number
      rebalance_events: number
    } | null
    difference: {
      total_return_pct: number
      max_drawdown_pct: number
    } | null
    policy_guard: {
      status: "baseline_needed" | "insufficient_evidence" | "collecting" | "stale_forward_data" | "over_forward_limits" | "dominated_by_strategic" | "within_forward_limits"
      observed_loss_amount_krw: number | null
      dominated_by_strategic: boolean | null
      message: string
    }
    methodology_note: string
  }
  path_uncertainty: {
    status: "unavailable" | "insufficient_evidence" | "evaluated"
    path_count: number
    block_months: number
    horizon_months: number
    seed: number
    signal_basis: "unavailable" | "vt_month_end_price" | "equity_total_return_fallback"
    dynamic_cost_stressed: {
      cagr_pct: { p10: number; median: number; p90: number }
      max_drawdown_pct: { median: number; p90: number; worst: number }
      worst_12m_pct: { p10: number; median: number }
      negative_cagr_paths: number
      negative_cagr_paths_pct: number
      combined_limit_breach_paths: number
      combined_limit_breach_paths_pct: number
    } | null
    comparison: {
      dynamic_underperformed_strategic_paths: number
      dynamic_underperformed_strategic_paths_pct: number
      dynamic_worse_drawdown_paths: number
      dynamic_worse_drawdown_paths_pct: number
      dynamic_dominated_paths: number
      dynamic_dominated_paths_pct: number
      median_cagr_difference_pct: number
      p90_max_drawdown_difference_pct: number
    } | null
    policy_guard: {
      status: "unavailable" | "insufficient_evidence" | "needs_inputs" | "within_resampled_range" | "over_resampled_limits"
      p90_observed_loss_amount_krw: number | null
      message: string
    }
    relative_policy_guard: {
      status: "unavailable" | "insufficient_evidence" | "not_dominated_across_resamples" | "dominated_across_resamples"
      dominance_limit_pct: number
      message: string
    }
    goal_guard: {
      status: "unavailable" | "insufficient_evidence" | "setup_needed" | "insufficient_horizon" | "within_resampled_goal" | "below_resampled_goal"
      target_amount_krw: number
      starting_amount_krw: number
      monthly_contribution_krw: number
      goal_horizon_months: number
      threshold_percentile: number
      target_hit_paths: number
      target_hit_paths_pct: number | null
      p10_final_amount_krw: number | null
      median_final_amount_krw: number | null
      worst_final_amount_krw: number | null
      worst_shortfall_krw: number | null
      message: string
    }
    methodology_note: string
  }
  goal_history: PortfolioHistoricalGoalPaths
  allocation_comparison: Array<{
    risk_level: RiskLevel
    selected: boolean
    strategic_weights: Record<AssetClass, number>
    cagr_pct: number
    annualized_volatility_pct: number
    max_drawdown_pct: number
    worst_5y_annualized_return_pct: number | null
    negative_5y_windows_pct: number | null
    historical_guard_status: "insufficient_evidence" | "needs_inputs" | "within_observed_history" | "over_observed_limits"
  }>
  comparison_note: string
  methodology_note: string
  evidence_update?: {
    mode: "pre_baseline" | "initial" | "unchanged" | "append_only" | "replacement"
    requires_policy_reset: boolean
    reason: string
    evidence_revision: number
  }
}

export interface PortfolioPlanResponse {
  generated_at: string
  assessment: PortfolioAssessment
  profile_freshness: PortfolioProfileFreshness
  profile_integrity: PortfolioProfileIntegrity
  instrument_registry_guard: PortfolioInstrumentRegistryGuard
  protected_capital_guard: PortfolioProtectedCapitalGuard
  allocation: AllocationSet
  market_regime: PortfolioMarketRegime
  review: {
    last_reviewed_at: string | null
    next_review_date: string
    is_due: boolean
  }
  adherence: PortfolioAdherence
  account_pilot: PortfolioAccountPilot
  account_pilot_loss_guard: NonNullable<PortfolioAccountAnalysis["account_pilot_loss_guard"]>
  large_allocation_readiness: PortfolioLargeAllocationReadiness
  entry_plan_comparison: PortfolioEntryPlanComparison
  operating_policy: PortfolioOperatingPolicy
  goal_funding: PortfolioGoalFunding
  contribution_plan: PortfolioContributionPlan
  stress_test: PortfolioStressTest
  historical_evidence: PortfolioHistoricalEvidence
  instruments: PortfolioInstrument[]
  account: PortfolioAccountAnalysis | null
  warnings: string[]
  disclaimer: string
}

/** 오늘 브리핑 표의 행 하나 — /api/brief 응답. */
export interface BriefRow {
  symbol: string
  name: string | null
  held: boolean
  quantity: string | null
  profit_loss_rate: number | null
  action: "BUY" | "SELL" | "HOLD" | "MIXED" | null
  verdict: "buy" | "sell" | "watch" | "risk" | "unknown"
  risk_label: string | null
  max_drawdown_pct: number | null
  error: string | null
}

export interface BriefResponse {
  generated_at: string
  rows: BriefRow[]
  missing_symbols: string[]
  account_error: string | null
}

export interface BriefFetchResponse {
  fetched: Record<string, number>
  failed: string[]
}
