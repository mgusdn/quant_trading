import { useEffect, useRef, useState } from "react"
import { ApiError, api } from "../api"
import type {
  AssetClass,
  PortfolioMarketSignalRow,
  PortfolioPlanResponse,
  PortfolioProfile,
  PortfolioProfileResponse,
  PortfolioReviewChecks,
  PortfolioSuggestion,
  PortfolioTotalReturnRow,
  RiskLevel,
} from "../types"


const ASSET_ORDER: AssetClass[] = ["equity", "bond", "gold", "cash"]
const ASSET_LABEL: Record<AssetClass, string> = {
  equity: "주식", bond: "채권", gold: "금", cash: "현금",
}
const RISK_LABEL: Record<RiskLevel, string> = {
  defensive: "방어형", moderate: "중간형", aggressive: "공격형",
}
const REGIME_LABEL = {
  risk_on: "위험선호", neutral: "중립", risk_off: "위험회피", unavailable: "데이터 확인 필요",
}
const TREND_POSITION_LABEL = {
  above: "위", below: "아래", equal: "동일",
}
const LARGE_ALLOCATION_LABEL = {
  blocked: "현재 보류",
  evidence_needed: "증거 보완 필요",
  practice_period: "규칙 연습 중",
  eligible_for_review: "별도 검토 가능",
}
const READINESS_CRITERION_LABEL = {
  passed: "통과", pending: "필요", blocked: "보류",
}
const ACCOUNT_PILOT_LABEL = {
  baseline_needed: "기준점 필요",
  observing: "월별 관찰 중",
  sufficient: "12개월 관찰 완료",
  stale: "관찰 지연",
  invalid: "기록 재확인",
  allocation_deviation: "목표비중 이탈",
  instrument_ineligible: "보유상품 부적격",
  large_cash_flow_unvalued: "큰 입·출금 재평가 필요",
  loss_limit_exceeded: "손실 기준 초과",
}
const HISTORY_GUARD_LABEL = {
  insufficient_evidence: "근거 부족",
  needs_inputs: "입력 필요",
  within_observed_history: "관측 기준 안",
  over_observed_limits: "관측 기준 초과",
}
const GOAL_FUNDING_LABEL = {
  setup_needed: "목표금액 필요",
  no_return_needed: "적립 경로 안",
  funding_source_needed: "적립금 필요",
  return_required: "시장수익 의존",
  outside_model: "계획 재설정",
}
const GOAL_HISTORY_LABEL = {
  unavailable: "자료 필요",
  setup_needed: "목표 설정 필요",
  currency_mismatch: "원화 자료 필요",
  insufficient_horizon: "기간 부족",
  few_windows: "시작월 부족",
  evaluated: "목표 경로 검사됨",
}
const EVIDENCE_INTEGRITY_LABEL = {
  missing: "자료 없음",
  unverified: "출처 확인 필요",
  hypothetical: "합성자료 · 연습 전용",
  suspicious: "자료 형태 재확인",
  profile_revision_mismatch: "프로필 개정 연결 불일치",
  record_integrity_mismatch: "증거 파일 전체 지문 불일치",
  traceable_observed: "기존 출처 기록 보완 필요",
  unsealed_observed: "저장 지문 재확인 필요",
  fingerprint_mismatch: "데이터 지문 불일치",
  source_snapshot_missing: "원본 스냅샷 필요",
  source_snapshot_mismatch: "원본 값 불일치",
  market_signal_missing: "VT 가격 신호 필요",
  market_signal_mismatch: "VT 가격 신호 불일치",
  provenance_manifest_missing: "출처 묶음 지문 필요",
  provenance_manifest_mismatch: "출처 묶음 지문 불일치",
  documented_observed: "자산군별 출처 기록",
  source_matched_observed: "원본 스냅샷 대조 완료",
}

type EvidenceAssetSources = Record<AssetClass, { series_name: string; source_url: string }>

const EMPTY_EVIDENCE_ASSET_SOURCES: EvidenceAssetSources = {
  equity: { series_name: "", source_url: "" },
  bond: { series_name: "", source_url: "" },
  gold: { series_name: "", source_url: "" },
  cash: { series_name: "", source_url: "" },
}

function evidenceAssetSourcesFromPlan(plan: PortfolioPlanResponse): EvidenceAssetSources {
  return Object.fromEntries(ASSET_ORDER.map((asset) => [
    asset,
    {
      series_name: plan.historical_evidence.asset_sources[asset]?.series_name ?? "",
      source_url: plan.historical_evidence.asset_sources[asset]?.source_url ?? "",
    },
  ])) as EvidenceAssetSources
}

const DEFAULT_PROFILE: PortfolioProfile = {
  schema_version: 1,
  age: 23,
  primary_goal: "장기 자산 형성",
  horizon_years: 20,
  near_term_funds_separated: false,
  toss_holdings_scope_confirmed: false,
  emergency_fund_months: 0,
  income_stability: "variable",
  debt_status: "none",
  max_loss_tolerance: "up_to_10",
  loss_reaction: "sell_some",
  experience_level: "none",
  target_amount_krw: 0,
  target_amount_basis: "today",
  inflation_assumption_pct: 2,
  monthly_contribution_krw: 0,
  monthly_contribution_day: 25,
  investable_assets_krw: 0,
  total_financial_assets_krw: 0,
  monthly_essential_expenses_krw: 0,
  monthly_net_income_krw: 0,
  monthly_debt_payments_krw: 0,
  emergency_reserve_krw: 0,
  near_term_spending_krw: 0,
  near_term_protected_funds_krw: 0,
  planned_lump_sum_krw: 0,
  max_loss_budget_krw: 0,
  additional_annual_cost_pct: 1,
  rebalance_cost_bps: 25,
  confirmed_risk_level: null,
  classification_overrides: {},
}

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error)
}

function formatWon(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${Math.round(value).toLocaleString("ko-KR")}원`
}

function formatReturnPct(value: number | null): string {
  if (value === null) return "—"
  const rounded = Math.abs(value) < 0.05 ? 0 : value
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(1)}%`
}

function formatCostHeadroom(value: number | null, capped: boolean): string {
  if (value === null) return "—"
  return `${capped ? "≥" : ""}${value.toFixed(1)}%/년`
}

function formatPortfolioSuggestion(suggestion: PortfolioSuggestion): string {
  const followThrough = suggestion.threshold_triggered ? "" : " · 임계값 발동 후 목표복귀"
  if (suggestion.action === "DEPLOY") {
    return `1단계 초과 현금 배분 ${formatWon(suggestion.amount_krw)}${followThrough}`
  }
  if (suggestion.action === "DEPLOY_OR_REDUCE") {
    return `매수가능금액 ${formatWon(suggestion.cash_first_amount_krw)} 배분 + 현금성 상품 ${formatWon(suggestion.after_cash_amount_krw)} 축소 검토${followThrough}`
  }
  if (suggestion.action === "REDUCE") {
    return `2단계 축소 검토 ${formatWon(suggestion.amount_krw)}${followThrough}`
  }
  const sources: string[] = []
  if (suggestion.cash_first_amount_krw > 0) {
    sources.push(`1단계 현금 ${formatWon(suggestion.cash_first_amount_krw)}`)
  }
  if (suggestion.after_cash_amount_krw > 0) {
    sources.push(`2단계 축소재원 ${formatWon(suggestion.after_cash_amount_krw)}`)
  }
  return `늘리기 ${formatWon(suggestion.amount_krw)}${sources.length ? ` · ${sources.join(" + ")}` : ""}${suggestion.preferred_symbol ? ` · ${suggestion.preferred_symbol} 예시` : ""}${followThrough}`
}

function localDateIso(): string {
  const now = new Date()
  const offset = now.getTimezoneOffset() * 60_000
  return new Date(now.getTime() - offset).toISOString().slice(0, 10)
}

function parseTotalReturnCsv(text: string): PortfolioTotalReturnRow[] {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/).filter((line) => line.trim())
  if (lines.length < 2) throw new Error("CSV에 헤더와 월별 데이터가 필요해요.")
  const headers = lines[0].split(",").map((value) => value.trim().toLowerCase())
  const required = ["month", "equity", "bond", "gold", "cash"]
  if (headers.length !== required.length || required.some((value, index) => headers[index] !== value)) {
    throw new Error("CSV 첫 줄은 month,equity,bond,gold,cash 순서여야 해요.")
  }
  return lines.slice(1).map((line, index) => {
    const cells = line.split(",").map((value) => value.trim())
    if (cells.length !== required.length) throw new Error(`CSV ${index + 2}번째 줄의 열 개수를 확인하세요.`)
    const values = cells.slice(1).map(Number)
    if (values.some((value) => !Number.isFinite(value))) {
      throw new Error(`CSV ${index + 2}번째 줄의 수익률은 숫자여야 해요.`)
    }
    return {
      month: cells[0], equity: values[0], bond: values[1], gold: values[2], cash: values[3],
    }
  })
}

function parseAssetReturnCsv(text: string, asset: AssetClass): Array<{ month: string; total_return: number }> {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/).filter((line) => line.trim())
  if (lines.length < 2) throw new Error(`${ASSET_LABEL[asset]} 원본 CSV에 헤더와 월별 데이터가 필요해요.`)
  const headers = lines[0].split(",").map((value) => value.trim().toLowerCase())
  if (headers.length !== 2 || headers[0] !== "month" || headers[1] !== "total_return") {
    throw new Error(`${ASSET_LABEL[asset]} 원본 CSV 첫 줄은 month,total_return 순서여야 해요.`)
  }
  return lines.slice(1).map((line, index) => {
    const cells = line.split(",").map((value) => value.trim())
    if (cells.length !== 2) {
      throw new Error(`${ASSET_LABEL[asset]} 원본 CSV ${index + 2}번째 줄의 열 개수를 확인하세요.`)
    }
    const totalReturn = Number(cells[1])
    if (!Number.isFinite(totalReturn)) {
      throw new Error(`${ASSET_LABEL[asset]} 원본 CSV ${index + 2}번째 줄의 수익률은 숫자여야 해요.`)
    }
    return { month: cells[0], total_return: totalReturn }
  })
}

function parseMarketSignalCsv(text: string): PortfolioMarketSignalRow[] {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/).filter((line) => line.trim())
  if (lines.length < 2) throw new Error("VT 월말 가격 CSV에 헤더와 월별 데이터가 필요해요.")
  const headers = lines[0].split(",").map((value) => value.trim().toLowerCase())
  if (headers.length !== 2 || headers[0] !== "month" || headers[1] !== "close") {
    throw new Error("VT 월말 가격 CSV 첫 줄은 month,close 순서여야 해요.")
  }
  return lines.slice(1).map((line, index) => {
    const cells = line.split(",").map((value) => value.trim())
    if (cells.length !== 2) {
      throw new Error(`VT 월말 가격 CSV ${index + 2}번째 줄의 열 개수를 확인하세요.`)
    }
    const close = Number(cells[1])
    if (!Number.isFinite(close) || close <= 0) {
      throw new Error(`VT 월말 가격 CSV ${index + 2}번째 줄의 종가는 0보다 큰 숫자여야 해요.`)
    }
    return { month: cells[0], close }
  })
}

function AllocationTable({ plan }: { plan: PortfolioPlanResponse }) {
  return (
    <div className="allocation-list">
      {ASSET_ORDER.map((asset) => {
        const strategic = plan.allocation.strategic[asset]
        const tilt = plan.allocation.tilt[asset]
        const final = plan.allocation.final[asset]
        return (
          <div className="allocation-row" key={asset}>
            <div className="allocation-row-head">
              <strong>{ASSET_LABEL[asset]}</strong>
              <span>
                기본 {strategic.toFixed(0)}%
                {tilt !== 0 && <em className={tilt > 0 ? "rise" : "fall"}> {tilt > 0 ? "+" : ""}{tilt}%p</em>}
                <b>{final.toFixed(0)}%</b>
              </span>
            </div>
            <div className="allocation-track" aria-label={`${ASSET_LABEL[asset]} 최종 ${final}%`}>
              <span className={`allocation-fill ${asset}`} style={{ width: `${final}%` }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}

function ProfileForm({
  value,
  assessment,
  saving,
  onChange,
  onSave,
  onCancel,
}: {
  value: PortfolioProfile
  assessment: PortfolioProfileResponse["assessment"]
  saving: boolean
  onChange: (next: PortfolioProfile) => void
  onSave: () => void
  onCancel?: () => void
}) {
  const set = <K extends keyof PortfolioProfile>(key: K, next: PortfolioProfile[K]) => {
    const changed = { ...value, [key]: next }
    if (
      key !== "confirmed_risk_level"
      && key !== "classification_overrides"
      && key !== "toss_holdings_scope_confirmed"
    ) {
      changed.confirmed_risk_level = null
    }
    onChange(changed)
  }
  const recommendedIndex = assessment
    ? (["defensive", "moderate", "aggressive"] as RiskLevel[]).indexOf(assessment.recommended_risk_level)
    : 2

  return (
    <div className="card portfolio-form-card">
      <div className="card-title">
        <span>투자 프로필 설문</span>
        <span className="hint">약 2분 · 이 기기에만 저장</span>
      </div>
      <div className="field-grid portfolio-field-grid">
        <div className="field">
          <label htmlFor="portfolio-age">나이</label>
          <input id="portfolio-age" type="number" min={18} max={100} value={value.age}
            onChange={(e) => set("age", Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="portfolio-goal">주요 투자 목표</label>
          <input id="portfolio-goal" value={value.primary_goal}
            onChange={(e) => set("primary_goal", e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="portfolio-horizon">투자 기간</label>
          <select id="portfolio-horizon" value={value.horizon_years}
            onChange={(e) => set("horizon_years", Number(e.target.value))}>
            <option value={2}>3년 미만</option>
            <option value={4}>3–4년</option>
            <option value={7}>5–9년</option>
            <option value={15}>10–19년</option>
            <option value={20}>20년 이상</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-target-basis">목표금액 기준</label>
          <select id="portfolio-target-basis" value={value.target_amount_basis}
            onChange={(e) => set("target_amount_basis", e.target.value as PortfolioProfile["target_amount_basis"])}>
            <option value="today">오늘의 구매력 기준</option>
            <option value="future_nominal">목표 시점 명목금액</option>
          </select>
          <small className="hint">장기 목표의 물가 영향을 빠뜨리지 않도록 기준을 명시합니다.</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-target-amount">
            {value.target_amount_basis === "today" ? "오늘 가치 목표금액" : "목표 시점의 명목금액"}
          </label>
          <input id="portfolio-target-amount" type="number" min={0} step={1000000}
            value={value.target_amount_krw}
            onChange={(e) => set("target_amount_krw", Number(e.target.value))} />
          <small className="hint">
            {value.target_amount_basis === "today"
              ? "지금 이 금액으로 살 수 있는 수준 · 0원이면 나중에 설정"
              : "물가를 이미 고려해 직접 정한 미래 원화금액 · 0원이면 나중에 설정"}
          </small>
        </div>
        {value.target_amount_basis === "today" && (
          <div className="field">
            <label htmlFor="portfolio-inflation">연 물가 가정</label>
            <input id="portfolio-inflation" type="number" min={0} max={20} step={0.1}
              value={value.inflation_assumption_pct}
              onChange={(e) => set("inflation_assumption_pct", Number(e.target.value))} />
            <small className="hint">직접 정한 계획 시나리오 · 물가 예측이나 보장 아님</small>
          </div>
        )}
        <div className="field">
          <label htmlFor="portfolio-emergency">비상금 보유 기간</label>
          <select id="portfolio-emergency" value={value.emergency_fund_months}
            onChange={(e) => set("emergency_fund_months", Number(e.target.value))}>
            <option value={0}>없음</option>
            <option value={2}>3개월 미만</option>
            <option value={4}>3–5개월</option>
            <option value={6}>6개월 이상</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-essential-expenses">월 필수생활비</label>
          <input id="portfolio-essential-expenses" type="number" min={0} step={10000}
            value={value.monthly_essential_expenses_krw}
            onChange={(e) => set("monthly_essential_expenses_krw", Number(e.target.value))} />
          <small className="hint">주거·식비·보험료 등 소득이 끊겨도 나갈 월 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-emergency-reserve">실제 비상금</label>
          <input id="portfolio-emergency-reserve" type="number" min={0} step={100000}
            value={value.emergency_reserve_krw}
            onChange={(e) => set("emergency_reserve_krw", Number(e.target.value))} />
          <small className="hint">투자하지 않고 즉시 쓸 수 있는 전용 보호자금</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-income">소득 안정성</label>
          <select id="portfolio-income" value={value.income_stability}
            onChange={(e) => set("income_stability", e.target.value as PortfolioProfile["income_stability"])}>
            <option value="unstable">불안정</option>
            <option value="variable">변동적</option>
            <option value="stable">안정적</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-net-income">보수적 월 실수령액</label>
          <input id="portfolio-net-income" type="number" min={0} step={10000}
            value={value.monthly_net_income_krw}
            onChange={(e) => set("monthly_net_income_krw", Number(e.target.value))} />
          <small className="hint">세금 후 실제 받는 금액을, 변동 소득이면 낮은 달 기준으로 입력</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-debt">부채 상태</label>
          <select id="portfolio-debt" value={value.debt_status}
            onChange={(e) => set("debt_status", e.target.value as PortfolioProfile["debt_status"])}>
            <option value="none">고금리 부채 없음</option>
            <option value="manageable">관리 가능한 부채 있음</option>
            <option value="high_interest">카드론·리볼빙 등 고금리 부채</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-debt-payments">월 의무부채상환액</label>
          <input id="portfolio-debt-payments" type="number" min={0} step={10000}
            value={value.monthly_debt_payments_krw}
            onChange={(e) => set("monthly_debt_payments_krw", Number(e.target.value))} />
          <small className="hint">대출 원금·이자 등 매달 반드시 나가는 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-loss">감당할 수 있는 최대 손실</label>
          <select id="portfolio-loss" value={value.max_loss_tolerance}
            onChange={(e) => set("max_loss_tolerance", e.target.value as PortfolioProfile["max_loss_tolerance"])}>
            <option value="up_to_10">10% 이하</option>
            <option value="up_to_25">11–25%</option>
            <option value="over_25">25% 초과</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-reaction">20% 하락하면 할 행동</label>
          <select id="portfolio-reaction" value={value.loss_reaction}
            onChange={(e) => set("loss_reaction", e.target.value as PortfolioProfile["loss_reaction"])}>
            <option value="sell_all">전량 매도</option>
            <option value="sell_some">일부 매도</option>
            <option value="hold">그대로 보유</option>
            <option value="buy_more">추가 매수</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-experience">투자 경험</label>
          <select id="portfolio-experience" value={value.experience_level}
            onChange={(e) => set("experience_level", e.target.value as PortfolioProfile["experience_level"])}>
            <option value="none">없음</option>
            <option value="under_3y">3년 미만</option>
            <option value="over_3y">3년 이상</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="portfolio-contribution">매달 지속 가능한 투자금</label>
          <input id="portfolio-contribution" type="number" min={0} step={10000}
            value={value.monthly_contribution_krw}
            onChange={(e) => set("monthly_contribution_krw", Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="portfolio-total-assets">총 금융자산</label>
          <input id="portfolio-total-assets" type="number" min={0} step={100000}
            value={value.total_financial_assets_krw}
            onChange={(e) => set("total_financial_assets_krw", Number(e.target.value))} />
          <small className="hint">부동산은 빼고, 비상금·단기자금·투자자산을 모두 포함한 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-near-term-spending">3년 내 예정지출</label>
          <input id="portfolio-near-term-spending" type="number" min={0} step={100000}
            value={value.near_term_spending_krw}
            onChange={(e) => set("near_term_spending_krw", Number(e.target.value))} />
          <small className="hint">학비·보증금·차량 등 알려진 지출의 합계</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-near-term-protected">3년 내 자금 별도 보호액</label>
          <input id="portfolio-near-term-protected" type="number" min={0} step={100000}
            value={value.near_term_protected_funds_krw}
            onChange={(e) => set("near_term_protected_funds_krw", Number(e.target.value))} />
          <small className="hint">비상금과 중복하지 않게 별도로 분리한 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-investable-assets">투자 가능 자산</label>
          <input id="portfolio-investable-assets" type="number" min={0} step={100000}
            value={value.investable_assets_krw}
            onChange={(e) => set("investable_assets_krw", Number(e.target.value))} />
          <small className="hint">비상금과 3년 내 사용할 돈을 제외한 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-planned-lump-sum">신규 투입 검토액</label>
          <input id="portfolio-planned-lump-sum" type="number" min={0} step={100000}
            max={value.investable_assets_krw}
            value={value.planned_lump_sum_krw}
            onChange={(e) => set("planned_lump_sum_krw", Number(e.target.value))} />
          <small className="hint">이미 투자된 자산은 빼고, 앞으로 새로 투입할 현금만 입력</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-additional-cost">연 추가 지속비용 가정</label>
          <input id="portfolio-additional-cost" type="number" min={0} max={20} step={0.1}
            value={value.additional_annual_cost_pct}
            onChange={(e) => set("additional_annual_cost_pct", Number(e.target.value))} />
          <small className="hint">업로드한 총수익률에 이미 반영된 보수 외의 추가 연간 차감률</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-rebalance-cost">리밸런싱 거래비용</label>
          <input id="portfolio-rebalance-cost" type="number" min={0} max={500} step={1}
            value={value.rebalance_cost_bps}
            onChange={(e) => set("rebalance_cost_bps", Number(e.target.value))} />
          <small className="hint">거래한 명목금액의 bp 단위 · 25bp = 0.25%</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-loss-budget">견딜 수 있는 원화 평가손실</label>
          <input id="portfolio-loss-budget" type="number" min={0} step={100000}
            value={value.max_loss_budget_krw}
            onChange={(e) => set("max_loss_budget_krw", Number(e.target.value))} />
          <small className="hint">이 손실이 나도 생활자금을 쓰거나 계획을 깨지 않을 금액</small>
        </div>
        <div className="field">
          <label htmlFor="portfolio-contribution-day">매월 적립일</label>
          <input id="portfolio-contribution-day" type="number" min={1} max={28}
            value={value.monthly_contribution_day}
            onChange={(e) => set("monthly_contribution_day", Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="portfolio-confirmed">확정 위험등급</label>
          <select id="portfolio-confirmed" value={value.confirmed_risk_level ?? ""}
            onChange={(e) => set("confirmed_risk_level", (e.target.value || null) as RiskLevel | null)}>
            <option value="">추천 결과 그대로</option>
            {(["defensive", "moderate", "aggressive"] as RiskLevel[]).map((risk, index) => (
              <option key={risk} value={risk} disabled={index > recommendedIndex}>{RISK_LABEL[risk]}</option>
            ))}
          </select>
        </div>
      </div>
      <label className="portfolio-check">
        <input type="checkbox" checked={value.near_term_funds_separated}
          onChange={(e) => set("near_term_funds_separated", e.target.checked)} />
        <span>비상금과 3년 안에 사용할 돈을 투자자금에서 분리했습니다.</span>
      </label>
      <label className="portfolio-check">
        <input type="checkbox" checked={value.toss_holdings_scope_confirmed}
          onChange={(e) => set("toss_holdings_scope_confirmed", e.target.checked)} />
        <span>
          토스 연결 계좌에 보유자산 API에서 빠지는 해외 옵션·직접 채권이 없고,
          다른 계좌와 투자 대기자금도 위의 투자 가능 자산에 반영했습니다.
        </span>
      </label>
      <div className="btn-row" style={{ marginTop: 18 }}>
        <button className="btn" onClick={onSave} disabled={saving || !value.primary_goal.trim()}>
          {saving ? <span className="spinner" /> : "분석하고 저장"}
        </button>
        {onCancel && <button className="btn btn-secondary" onClick={onCancel}>취소</button>}
      </div>
    </div>
  )
}

export function PortfolioPage() {
  const [profile, setProfile] = useState<PortfolioProfile>(DEFAULT_PROFILE)
  const [assessment, setAssessment] = useState<PortfolioProfileResponse["assessment"]>(null)
  const [plan, setPlan] = useState<PortfolioPlanResponse | null>(null)
  const [editing, setEditing] = useState(false)
  const [includeAccount, setIncludeAccount] = useState(false)
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [policyNotice, setPolicyNotice] = useState<string | null>(null)
  const [reviewChecks, setReviewChecks] = useState<PortfolioReviewChecks>({
    no_impulse_trades: false,
    protected_funds_untouched: false,
    allocation_based_decisions: false,
  })
  const [evidenceFile, setEvidenceFile] = useState<File | null>(null)
  const [evidenceSource, setEvidenceSource] = useState("")
  const [evidenceSourceUrl, setEvidenceSourceUrl] = useState("")
  const [evidenceKind, setEvidenceKind] = useState<"" | "observed" | "hypothetical">("")
  const [evidenceAssetSources, setEvidenceAssetSources] = useState<EvidenceAssetSources>(
    EMPTY_EVIDENCE_ASSET_SOURCES,
  )
  const [evidenceAssetFiles, setEvidenceAssetFiles] = useState<Partial<Record<AssetClass, File | null>>>({})
  const [evidenceAssetFileVersion, setEvidenceAssetFileVersion] = useState(0)
  const [evidenceMarketSignalName, setEvidenceMarketSignalName] = useState("")
  const [evidenceMarketSignalUrl, setEvidenceMarketSignalUrl] = useState("")
  const [evidenceMarketSignalFile, setEvidenceMarketSignalFile] = useState<File | null>(null)
  const [evidenceCurrency, setEvidenceCurrency] = useState<"KRW" | "USD">("KRW")
  const [evidenceConfirmed, setEvidenceConfirmed] = useState(false)
  const [observationCashFlows, setObservationCashFlows] = useState<Array<{
    occurred_on: string
    amount_krw: string
  }>>([])
  const [observationFlowsConfirmed, setObservationFlowsConfirmed] = useState(false)
  const [observationNote, setObservationNote] = useState("")
  const [cashFlowValuationAmount, setCashFlowValuationAmount] = useState("")
  const [cashFlowValuationConfirmed, setCashFlowValuationConfirmed] = useState(false)
  const [correctionOpen, setCorrectionOpen] = useState(false)
  const [correctionTargetRecordedAt, setCorrectionTargetRecordedAt] = useState<string | null>(null)
  const [correctionTargetLabel, setCorrectionTargetLabel] = useState("관찰")
  const [correctionCashFlows, setCorrectionCashFlows] = useState<Array<{
    occurred_on: string
    amount_krw: string
  }>>([])
  const [correctionReason, setCorrectionReason] = useState("")
  const [correctionConfirmed, setCorrectionConfirmed] = useState(false)
  const evidenceFileInput = useRef<HTMLInputElement>(null)

  const loadPlan = async (account = includeAccount) => {
    const next = await api.portfolioPlan(account)
    setPlan(next)
    setAssessment(next.assessment)
    setEvidenceSource(next.historical_evidence.source_name ?? "")
    setEvidenceSourceUrl(next.historical_evidence.source_url ?? "")
    setEvidenceKind(next.historical_evidence.evidence_kind === "unverified"
      ? "" : next.historical_evidence.evidence_kind)
    setEvidenceAssetSources(evidenceAssetSourcesFromPlan(next))
    setEvidenceMarketSignalName(next.historical_evidence.market_signal_source?.series_name ?? "")
    setEvidenceMarketSignalUrl(next.historical_evidence.market_signal_source?.source_url ?? "")
    setEvidenceCurrency(next.historical_evidence.return_currency ?? "KRW")
  }

  useEffect(() => {
    let active = true
    api.portfolioProfile()
      .then(async (response) => {
        if (!active) return
        if (response.profile) {
          setProfile({
            ...DEFAULT_PROFILE,
            ...response.profile,
            // 기준 필드가 없던 기존 프로필은 당시 의미였던 미래 명목금액으로 유지한다.
            target_amount_basis: response.profile.target_amount_basis ?? "future_nominal",
            inflation_assumption_pct: response.profile.inflation_assumption_pct ?? 0,
            additional_annual_cost_pct: response.profile.additional_annual_cost_pct ?? 1,
            rebalance_cost_bps: response.profile.rebalance_cost_bps ?? 25,
            classification_overrides: response.profile.classification_overrides ?? {},
          })
          setAssessment(response.assessment)
          if (response.profile_integrity.status !== "match") {
            setError(response.profile_integrity.message)
            setEditing(true)
            return
          }
          try {
            const next = await api.portfolioPlan(false)
            if (active) {
              setPlan(next)
              setEvidenceSource(next.historical_evidence.source_name ?? "")
              setEvidenceSourceUrl(next.historical_evidence.source_url ?? "")
              setEvidenceKind(next.historical_evidence.evidence_kind === "unverified"
                ? "" : next.historical_evidence.evidence_kind)
              setEvidenceAssetSources(evidenceAssetSourcesFromPlan(next))
              setEvidenceMarketSignalName(next.historical_evidence.market_signal_source?.series_name ?? "")
              setEvidenceMarketSignalUrl(next.historical_evidence.market_signal_source?.source_url ?? "")
              setEvidenceCurrency(next.historical_evidence.return_currency ?? "KRW")
            }
          } catch (e) {
            if (active) setError(message(e))
          }
        } else {
          setEditing(true)
        }
      })
      .catch((e) => {
        if (active) {
          setError(message(e))
          setEditing(true)
        }
      })
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [])

  const saveProfile = async () => {
    setWorking(true)
    setError(null)
    setPolicyNotice(null)
    try {
      const saved = await api.savePortfolioProfile(profile)
      if (saved.profile) setProfile(saved.profile)
      setAssessment(saved.assessment)
      setEditing(false)
      await loadPlan()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const refreshMarket = async () => {
    setWorking(true)
    setError(null)
    setPolicyNotice(null)
    try {
      const refreshed = await api.refreshPortfolioMarket()
      const update = refreshed.cache_update
      setPolicyNotice(update.mode === "initial"
        ? `VT 시장 캐시를 ${update.current_data_as_of} 기준으로 처음 저장했습니다.`
        : update.mode === "advanced"
          ? `VT 시장 캐시를 ${update.previous_data_as_of}에서 ${update.current_data_as_of} 기준으로 갱신했습니다.`
          : `VT ${update.current_data_as_of} 완료월 자료를 다시 검증해 저장했습니다.`)
      await loadPlan()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const completeReview = async () => {
    setWorking(true)
    setError(null)
    try {
      const response = await api.completePortfolioReview(reviewChecks)
      setProfile(response.profile)
      await loadPlan()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const classify = async (symbol: string, asset: AssetClass) => {
    const next = {
      ...profile,
      classification_overrides: { ...profile.classification_overrides, [symbol]: asset },
    }
    setProfile(next)
    setWorking(true)
    setError(null)
    try {
      const saved = await api.savePortfolioProfile(next)
      if (saved.profile) setProfile(saved.profile)
      await loadPlan(true)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const recordAccountObservation = async (
    observationKind: "scheduled" | "loss_checkpoint",
  ) => {
    if (!observationFlowsConfirmed) {
      setError("이전 관찰 후의 모든 외부 입·출금을 확인했다고 표시하세요.")
      return
    }
    setWorking(true)
    setError(null)
    try {
      const flows = observationCashFlows.map((row) => ({
        occurred_on: row.occurred_on,
        amount_krw: Number(row.amount_krw),
      }))
      if (flows.some((row) => !row.occurred_on || !Number.isFinite(row.amount_krw) || row.amount_krw === 0)) {
        throw new Error("입·출금 날짜와 0이 아닌 금액을 확인하세요.")
      }
      await api.recordPortfolioAccountObservation({
        cash_flows_confirmed: true,
        observation_kind: observationKind,
        external_cash_flows: flows,
        note: observationNote.trim(),
      })
      setObservationCashFlows([])
      setObservationFlowsConfirmed(false)
      setObservationNote("")
      await loadPlan(true)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const recordCashFlowValuation = async () => {
    const amount = Number(cashFlowValuationAmount)
    if (!cashFlowValuationConfirmed || !Number.isFinite(amount) || amount === 0) {
      setError("오늘 실행할 0이 아닌 입·출금 예정액과 직전 평가 동의를 확인하세요.")
      return
    }
    setWorking(true)
    setError(null)
    try {
      await api.recordPortfolioCashFlowValuation(amount)
      setCashFlowValuationAmount("")
      setCashFlowValuationConfirmed(false)
      await loadPlan(true)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const openObservationCorrection = (
    recordedAt: string,
    externalCashFlows: Array<{ occurred_on: string; amount_krw: number }>,
    label: string,
  ) => {
    setCorrectionTargetRecordedAt(recordedAt)
    setCorrectionTargetLabel(label)
    setCorrectionCashFlows(externalCashFlows.map((flow) => ({
      occurred_on: flow.occurred_on,
      amount_krw: String(flow.amount_krw),
    })))
    setCorrectionReason("")
    setCorrectionConfirmed(false)
    setCorrectionOpen(true)
  }

  const openLatestObservationCorrection = () => {
    if (!plan?.account_pilot.latest_recorded_at) return
    openObservationCorrection(
      plan.account_pilot.latest_recorded_at,
      plan.account_pilot.latest_external_cash_flows,
      "현재 정책의 최근 관찰",
    )
  }

  const closeObservationCorrection = () => {
    setCorrectionOpen(false)
    setCorrectionTargetRecordedAt(null)
    setCorrectionTargetLabel("관찰")
    setCorrectionCashFlows([])
    setCorrectionReason("")
    setCorrectionConfirmed(false)
  }

  const correctObservation = async () => {
    if (!correctionTargetRecordedAt || !correctionConfirmed) {
      setError("정정할 입·출금과 평가액이 그대로 유지된다는 점을 확인하세요.")
      return
    }
    if (!correctionReason.trim()) {
      setError("나중에 확인할 수 있도록 정정 사유를 입력하세요.")
      return
    }
    setWorking(true)
    setError(null)
    try {
      const flows = correctionCashFlows.map((row) => ({
        occurred_on: row.occurred_on,
        amount_krw: Number(row.amount_krw),
      }))
      if (flows.some((row) => !row.occurred_on || !Number.isFinite(row.amount_krw) || row.amount_krw === 0)) {
        throw new Error("정정할 입·출금 날짜와 0이 아닌 금액을 확인하세요.")
      }
      await api.correctPortfolioAccountObservation({
        recorded_at: correctionTargetRecordedAt,
        cash_flows_confirmed: true,
        external_cash_flows: flows,
        reason: correctionReason.trim(),
      })
      closeObservationCorrection()
      await loadPlan(true)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const saveEvidence = async () => {
    if (!evidenceFile || !evidenceSource.trim() || !evidenceKind || !evidenceConfirmed) return
    if (evidenceKind === "observed" && ASSET_ORDER.some((asset) => (
      !evidenceAssetSources[asset].series_name.trim()
      || !evidenceAssetSources[asset].source_url.trim()
    ))) {
      setError("실제 관측 자료는 주식·채권·금·현금 각각의 시계열 이름과 공개 HTTPS 출처가 필요해요.")
      return
    }
    if (evidenceKind === "observed" && (
      !evidenceMarketSignalName.trim()
      || !evidenceMarketSignalUrl.trim()
      || !evidenceMarketSignalFile
    )) {
      setError("실제 관측 자료는 실제 운용과 같은 VT 월말 가격 신호의 이름·출처·CSV가 필요해요.")
      return
    }
    setWorking(true)
    setError(null)
    setPolicyNotice(null)
    try {
      const rows = parseTotalReturnCsv(await evidenceFile.text())
      const assetSources: Partial<Record<AssetClass, {
        series_name: string
        source_url: string
        rows: Array<{ month: string; total_return: number }>
      }>> = {}
      if (evidenceKind === "observed") {
        for (const asset of ASSET_ORDER) {
          const sourceFile = evidenceAssetFiles[asset]
          if (!sourceFile) throw new Error(`${ASSET_LABEL[asset]} 원본 스냅샷 CSV가 필요해요.`)
          assetSources[asset] = {
            series_name: evidenceAssetSources[asset].series_name.trim(),
            source_url: evidenceAssetSources[asset].source_url.trim(),
            rows: parseAssetReturnCsv(await sourceFile.text(), asset),
          }
        }
      }
      const marketSignalSource = evidenceKind === "observed" && evidenceMarketSignalFile
        ? {
            symbol: "VT" as const,
            series_name: evidenceMarketSignalName.trim(),
            source_url: evidenceMarketSignalUrl.trim(),
            rows: parseMarketSignalCsv(await evidenceMarketSignalFile.text()),
          }
        : null
      const savedEvidence = await api.savePortfolioEvidence({
        source_name: evidenceSource.trim(),
        source_url: evidenceSourceUrl.trim(),
        evidence_kind: evidenceKind,
        asset_sources: assetSources,
        market_signal_source: marketSignalSource,
        return_currency: evidenceCurrency,
        includes_distributions: true,
        rows,
      })
      const update = savedEvidence.evidence.evidence_update
      if (update) {
        setPolicyNotice(
          update.requires_policy_reset
            ? `${update.reason} 이전 기준점과 분기 기록은 보존되지만 현재 큰 비중 판단에는 포함되지 않습니다. 새 시작 기준점을 기록하세요.`
            : update.reason,
        )
      }
      setEvidenceFile(null)
      setEvidenceAssetFiles({})
      setEvidenceMarketSignalFile(null)
      setEvidenceAssetFileVersion((current) => current + 1)
      setEvidenceConfirmed(false)
      if (evidenceFileInput.current) evidenceFileInput.current.value = ""
      await loadPlan()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const clearEvidence = async () => {
    if (!window.confirm("저장된 총수익 검증 데이터를 지울까요?")) return
    setWorking(true)
    setError(null)
    setPolicyNotice(null)
    try {
      const cleared = await api.clearPortfolioEvidence()
      setPolicyNotice(
        cleared.policy_reset
          ? "검증 자료를 삭제해 현재 정책의 기준점과 분기 기록을 새 판단에 포함하지 않습니다. 새 자료를 저장한 뒤 시작 기준점을 다시 기록하세요."
          : "저장된 검증 자료를 삭제했습니다.",
      )
      setEvidenceFile(null)
      setEvidenceAssetFiles({})
      setEvidenceMarketSignalFile(null)
      setEvidenceAssetFileVersion((current) => current + 1)
      setEvidenceConfirmed(false)
      if (evidenceFileInput.current) evidenceFileInput.current.value = ""
      await loadPlan()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const exportEvidence = async () => {
    setWorking(true)
    setError(null)
    try {
      const blob = await api.exportPortfolioEvidence()
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = "portfolio_evidence_bundle.json"
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  const exportAccountObservations = async () => {
    setWorking(true)
    setError(null)
    try {
      const blob = await api.exportPortfolioAccountObservations()
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = "portfolio_account_observations_bundle.json"
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking(false)
    }
  }

  if (loading) return <div className="empty">포트폴리오 프로필을 불러오는 중...</div>

  const allReviewChecksPassed = Object.values(reviewChecks).every(Boolean)
  const needsPolicyBaseline = (plan?.adherence.policy_records ?? 0) === 0
  const evidenceAssetSourcesComplete = evidenceKind !== "observed" || ASSET_ORDER.every((asset) => (
    Boolean(evidenceAssetSources[asset].series_name.trim())
    && Boolean(evidenceAssetSources[asset].source_url.trim())
    && Boolean(evidenceAssetFiles[asset])
  )) && (
    evidenceKind !== "observed"
    || (
      Boolean(evidenceMarketSignalName.trim())
      && Boolean(evidenceMarketSignalUrl.trim())
      && Boolean(evidenceMarketSignalFile)
    )
  )
  const profileStatusReady = Boolean(
    plan?.assessment.status === "ready"
      && plan.profile_freshness.is_current
      && plan.profile_integrity.verified,
  )

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">내 자산배분</span>
          <h1>내 포트폴리오</h1>
          <div className="page-sub">종목을 고르기 전에 내 상황에 맞는 자산군 비중과 조정 시점을 먼저 정합니다.</div>
        </div>
        {!editing && (
          <div className="btn-row">
            <button className="btn btn-secondary" onClick={() => setEditing(true)}>프로필 다시 평가</button>
            <button className="btn btn-secondary" onClick={refreshMarket} disabled={working}>
              {working ? <span className="spinner" /> : "시장 데이터 업데이트"}
            </button>
          </div>
        )}
      </div>

      {error && <div className="error-box" style={{ marginBottom: 16 }}>{error}</div>}
      {policyNotice && (
        <div className="surface-note warning-note" style={{ marginBottom: 16 }}>
          <span className="surface-note-dot" /><span>{policyNotice}</span>
        </div>
      )}

      {editing && (
        <ProfileForm value={profile} assessment={assessment} saving={working}
          onChange={setProfile} onSave={saveProfile} onCancel={plan ? () => setEditing(false) : undefined} />
      )}

      {!editing && plan && (
        <>
          <div className={`portfolio-status ${profileStatusReady ? "ready" : "blocked"}`}>
            <div>
              <span className="eyebrow">투자 준비 상태</span>
              <h2>{plan.assessment.status !== "ready"
                ? "투자 전에 먼저 준비할 항목이 있어요"
                : plan.profile_freshness.is_current
                  ? "자산배분을 시작할 수 있어요"
                  : "현재 재무상태를 다시 확인해야 해요"}</h2>
              <div className="page-sub">{plan.profile_freshness.message}</div>
              <small>{plan.profile_integrity.message}</small>
            </div>
            <span className={`badge lg ${profileStatusReady ? "accent" : "warning"}`}>
              {RISK_LABEL[plan.assessment.confirmed_risk_level]}
            </span>
          </div>

          {plan.assessment.blockers.length > 0 && (
            <div className="card">
              <div className="card-title"><span>먼저 할 일</span></div>
              <ol className="portfolio-action-list">
                {plan.assessment.blockers.map((item) => <li key={item}>{item}</li>)}
              </ol>
            </div>
          )}

          <div className={`card large-allocation-card ${plan.protected_capital_guard.meets_large_allocation_standard ? "eligible_for_review" : "blocked"}`}>
            <div className="card-title">
              <span>보호자금 금액 대조</span>
              <span className={`badge ${plan.protected_capital_guard.meets_large_allocation_standard ? "accent" : "warning"}`}>
                {plan.protected_capital_guard.meets_large_allocation_standard ? "금액 대조 통과" : "금액 확인 필요"}
              </span>
            </div>
            <p>{plan.protected_capital_guard.message}</p>
            <div className="regime-evidence">
              <span>보수적 실수령액 {formatWon(plan.protected_capital_guard.monthly_net_income_krw)}/월</span>
              <span>필수생활비 {formatWon(plan.protected_capital_guard.monthly_essential_expenses_krw)}/월</span>
              <span>의무부채상환 {formatWon(plan.protected_capital_guard.monthly_debt_payments_krw)}/월</span>
              <span>적립 전 월 여력 {formatWon(plan.protected_capital_guard.monthly_surplus_before_investing_krw)}</span>
              <span>적립 후 월 잔액 {formatWon(plan.protected_capital_guard.monthly_cashflow_after_contribution_krw)}</span>
              <span>비상금 {formatWon(plan.protected_capital_guard.emergency_reserve_krw)}</span>
              <span>필요 비상금 {formatWon(plan.protected_capital_guard.required_emergency_reserve_krw)} · {plan.protected_capital_guard.required_emergency_months}개월</span>
              <span>3년 내 예정지출 {formatWon(plan.protected_capital_guard.near_term_spending_krw)}</span>
              <span>단기 보호자금 {formatWon(plan.protected_capital_guard.near_term_protected_funds_krw)}</span>
              <span>보호자금 차감 후 최대 투자 가능액 {formatWon(plan.protected_capital_guard.available_investable_assets_krw)}</span>
            </div>
            {plan.protected_capital_guard.issues.length > 1 && (
              <ol className="portfolio-action-list" style={{ marginTop: 14 }}>
                {plan.protected_capital_guard.issues.map((item) => <li key={item}>{item}</li>)}
              </ol>
            )}
            <div className="surface-note warning-note" style={{ marginTop: 12 }}>
              <span className="surface-note-dot" />
              <span>{plan.protected_capital_guard.methodology_note}</span>
            </div>
          </div>

          <div className={`card large-allocation-card ${plan.large_allocation_readiness.status}`}>
            <div className="card-title">
              <span>큰 비중 투입 검토 게이트</span>
              <span className={`badge ${plan.large_allocation_readiness.status === "eligible_for_review" ? "accent" : "warning"}`}>
                {LARGE_ALLOCATION_LABEL[plan.large_allocation_readiness.status]}
              </span>
            </div>
            <div className="large-allocation-summary">
              <div>
                <strong>{plan.large_allocation_readiness.headline}</strong>
                <span>{plan.large_allocation_readiness.checks_passed}/{plan.large_allocation_readiness.checks_total} 조건 통과</span>
              </div>
              <div className="readiness-track" role="progressbar"
                aria-label={`큰 비중 검토 조건 ${plan.large_allocation_readiness.checks_passed}개 통과`}
                aria-valuemin={0} aria-valuemax={plan.large_allocation_readiness.checks_total}
                aria-valuenow={plan.large_allocation_readiness.checks_passed}>
                <span style={{ width: `${plan.large_allocation_readiness.checks_passed / plan.large_allocation_readiness.checks_total * 100}%` }} />
              </div>
            </div>
            <div className="readiness-criteria">
              {plan.large_allocation_readiness.criteria.map((criterion) => (
                <div className={`readiness-criterion ${criterion.status}`} key={criterion.id}>
                  <div>
                    <strong>{criterion.label}</strong>
                    <span>{READINESS_CRITERION_LABEL[criterion.status]}</span>
                  </div>
                  <p>{criterion.detail}</p>
                </div>
              ))}
            </div>
            <div className="readiness-next">
              <strong>다음 행동</strong>
              <span>{plan.large_allocation_readiness.next_action}</span>
            </div>
            <div className="surface-note warning-note" style={{ marginTop: 10 }}>
              <span className="surface-note-dot" />
              <span>{plan.large_allocation_readiness.guarantee_boundary}</span>
            </div>
          </div>

          {plan.entry_plan_comparison.status === "locked"
            && plan.large_allocation_readiness.can_consider_large_allocation && (
            <div className="card">
              <div className="card-title">
                <span>신규 투입액 확인</span>
                <span className="badge warning">진입 비교 잠금</span>
              </div>
              <p>{plan.entry_plan_comparison.message}</p>
              <div className="regime-evidence" style={{ marginTop: 10 }}>
                <span>신규 투입 검토액 {formatWon(plan.entry_plan_comparison.total_amount_krw)}</span>
                <span>전체 투자 범위 {formatWon(plan.entry_plan_comparison.portfolio_scope_amount_krw)}</span>
                {plan.entry_plan_comparison.account_cash_krw !== null && (
                  <span>현금 자산군 합계 {formatWon(plan.entry_plan_comparison.account_cash_krw)}</span>
                )}
                {plan.entry_plan_comparison.account_buying_power_krw !== null && (
                  <span>실제 매수가능금액 {formatWon(plan.entry_plan_comparison.account_buying_power_krw)}</span>
                )}
                {plan.entry_plan_comparison.required_cash_reserve_krw !== null && (
                  <span>목표 현금 유지액 {formatWon(plan.entry_plan_comparison.required_cash_reserve_krw)}</span>
                )}
                {plan.entry_plan_comparison.available_excess_cash_krw !== null && (
                  <span>매도 없이 사용 가능 {formatWon(plan.entry_plan_comparison.available_excess_cash_krw)}</span>
                )}
                {plan.entry_plan_comparison.pilot_scale_reference_value_krw !== null && (
                  <span>마지막 파일럿 평가액 {formatWon(plan.entry_plan_comparison.pilot_scale_reference_value_krw)}</span>
                )}
                {plan.entry_plan_comparison.maximum_continuity_preserving_inflow_krw !== null && (
                  <span>
                    준비도 유지 신규자금 한도 {formatWon(plan.entry_plan_comparison.maximum_continuity_preserving_inflow_krw)}
                    {" · "}{plan.entry_plan_comparison.pilot_scale_step_pct.toFixed(0)}% 미만
                  </span>
                )}
              </div>
            </div>
          )}

          {plan.entry_plan_comparison.status === "review_options" && (
            <div className="card">
              <div className="card-title">
                <span>큰 비중 진입 방식 비교</span>
                <span className="badge neutral">순위·자동 선택 없음</span>
              </div>
              <p>{plan.entry_plan_comparison.message}</p>
              <div className="regime-evidence" style={{ marginTop: 10 }}>
                <span>신규 투입 검토액 {formatWon(plan.entry_plan_comparison.total_amount_krw)}</span>
                <span>전체 투자 범위 {formatWon(plan.entry_plan_comparison.portfolio_scope_amount_krw)}</span>
                {plan.entry_plan_comparison.available_excess_cash_krw !== null && (
                  <span>매도 없이 사용 가능 {formatWon(plan.entry_plan_comparison.available_excess_cash_krw)}</span>
                )}
                {plan.entry_plan_comparison.maximum_continuity_preserving_inflow_krw !== null && (
                  <span>
                    이번 단계 한도 {formatWon(plan.entry_plan_comparison.maximum_continuity_preserving_inflow_krw)}
                    {" · 마지막 관찰액의 "}{plan.entry_plan_comparison.pilot_scale_step_pct.toFixed(0)}% 미만
                  </span>
                )}
                {plan.entry_plan_comparison.reference_loss_pct !== null && (
                  <span>비교용 손실비율 {plan.entry_plan_comparison.reference_loss_pct.toFixed(1)}%</span>
                )}
                {plan.entry_plan_comparison.full_account_reference_loss_amount_krw !== null && (
                  <span>
                    전체 연결 계좌 동일비율 환산손실 {formatWon(plan.entry_plan_comparison.full_account_reference_loss_amount_krw)}
                    {plan.entry_plan_comparison.full_account_loss_budget_krw !== null
                      ? ` / 손실예산 ${formatWon(plan.entry_plan_comparison.full_account_loss_budget_krw)}` : ""}
                  </span>
                )}
                {plan.entry_plan_comparison.reference_inputs.map((row) => (
                  <span key={row.label}>{row.label} {row.loss_pct.toFixed(1)}%</span>
                ))}
              </div>
              <div className="surface-note warning-note" style={{ marginTop: 12 }}>
                <span className="surface-note-dot" />
                <span>
                  <strong>각 차수 전 다시 검사</strong>
                  {plan.entry_plan_comparison.step_recheck_items.map((item) => (
                    <small key={item} style={{ display: "block", marginTop: 4 }}>· {item}</small>
                  ))}
                  <small style={{ display: "block", marginTop: 6 }}>{plan.entry_plan_comparison.schedule_boundary}</small>
                </span>
              </div>
              {plan.entry_plan_comparison.options.map((option) => (
                <div className="allocation-comparison-section" key={option.id}>
                  <div className="stability-title">
                    <strong>{option.label}</strong>
                    <span>{option.installment_count}회 검토 · 주문 생성 없음</span>
                  </div>
                  <div className="table-wrap allocation-comparison-table">
                    <table>
                      <thead><tr>
                        <th>차수</th><th>오늘 기준 예시일</th><th>이번 금액</th><th>신규 누적액</th><th>신규 누적분 참고손실</th>
                      </tr></thead>
                      <tbody>
                        {option.steps.map((step) => (
                          <tr key={`${option.id}-${step.step}`}>
                            <td data-label="차수">{step.step}</td>
                            <td data-label="오늘 기준 예시일">
                              {step.review_date}{step.review_offset_months > 0 ? ` · +${step.review_offset_months}개월` : " · 오늘"}
                            </td>
                            <td data-label="이번 금액">{formatWon(step.amount_krw)}</td>
                            <td data-label="신규 누적액">{formatWon(step.cumulative_amount_krw)} · {step.cumulative_pct.toFixed(0)}%</td>
                            <td data-label="신규 누적분 참고손실" className="fall">{formatWon(step.incremental_reference_loss_amount_krw)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="hint allocation-comparison-note">{option.tradeoff}</div>
                </div>
              ))}
              <div className="surface-note warning-note" style={{ marginTop: 12 }}>
                <span className="surface-note-dot" />
                <span>{plan.entry_plan_comparison.guarantee_boundary} · <a
                  href={plan.entry_plan_comparison.research_url} target="_blank" rel="noreferrer">
                  Vanguard 일시·분할 투입 연구
                </a></span>
              </div>
            </div>
          )}

          <div className="card">
            <div className="card-title">
              <span>위험등급 판정</span>
              <span className="hint">능력과 성향 중 더 보수적인 결과</span>
            </div>
            <div className="stat-grid portfolio-score-grid">
              <div className="stat">
                <div className="stat-label">재무 감내능력</div>
                <div className="stat-value">{plan.assessment.capacity_score}점 · {RISK_LABEL[plan.assessment.capacity_level]}</div>
              </div>
              <div className="stat">
                <div className="stat-label">심리·경험</div>
                <div className="stat-value">{plan.assessment.willingness_score}점 · {RISK_LABEL[plan.assessment.willingness_level]}</div>
              </div>
              <div className="stat">
                <div className="stat-label">최종 등급</div>
                <div className="stat-value">{RISK_LABEL[plan.assessment.confirmed_risk_level]}</div>
              </div>
            </div>
            {plan.assessment.reasons.map((reason) => (
              <div className="surface-note" key={reason} style={{ marginTop: 8 }}>
                <span className="surface-note-dot" /><span>{reason}</span>
              </div>
            ))}
          </div>

          <div className={`card goal-funding-card ${plan.goal_funding.status}`}>
            <div className="card-title">
              <span>목표자금 진단</span>
              <span className={`badge ${plan.goal_funding.status === "no_return_needed" ? "accent" : plan.goal_funding.status === "setup_needed" ? "neutral" : "warning"}`}>
                {GOAL_FUNDING_LABEL[plan.goal_funding.status]}
              </span>
            </div>
            <div className="goal-funding-headline">
              <strong>{plan.goal_funding.headline}</strong>
              <span>{plan.goal_funding.action}</span>
            </div>
            {plan.goal_funding.target_amount_krw > 0 && (
              <div className="goal-funding-grid">
                {plan.goal_funding.target_amount_basis === "today" && (
                  <>
                    <div><span>오늘 가치 목표금액</span><strong>{formatWon(plan.goal_funding.input_target_amount_krw)}</strong></div>
                    <div><span>사용자 물가 가정</span><strong>{plan.goal_funding.inflation_assumption_pct.toFixed(1)}%/년</strong></div>
                    <div><span>목표 시점 명목금액</span><strong>{formatWon(plan.goal_funding.effective_target_amount_krw)}</strong></div>
                    <div><span>구매력 환산 증가액</span><strong>{formatWon(plan.goal_funding.inflation_adjustment_amount_krw)}</strong></div>
                  </>
                )}
                {plan.goal_funding.target_amount_basis === "future_nominal" && (
                  <div><span>목표 시점 명목금액</span><strong>{formatWon(plan.goal_funding.effective_target_amount_krw)}</strong></div>
                )}
                <div><span>수익률 0% 경로</span><strong>{formatWon(plan.goal_funding.zero_return_amount_krw)}</strong></div>
                <div><span>0% 가정 부족액</span><strong>{formatWon(plan.goal_funding.zero_return_gap_krw)}</strong></div>
                <div><span>0% 가정 필요 월 적립</span><strong>{formatWon(plan.goal_funding.required_monthly_at_zero_return_krw)}</strong></div>
                <div><span>수학적 필요 연수익률</span><strong>{formatReturnPct(plan.goal_funding.required_annual_return_pct)}</strong></div>
                <div><span>현재 계획 기간</span><strong>{plan.goal_funding.horizon_years}년</strong></div>
              </div>
            )}
            <div className="surface-note warning-note" style={{ marginTop: 12 }}>
              <span className="surface-note-dot" /><span>{plan.goal_funding.method_note}</span>
            </div>
          </div>

          <div className="card rulebook-card">
            <div className="card-title">
              <span>내 포트폴리오 운용 규칙</span>
              <span
                className="hint"
                title={`개인 정책: ${plan.operating_policy.policy_fingerprint}\n전체 검증 방법: ${plan.operating_policy.methodology_fingerprint}\n정책·행동 방법: ${plan.operating_policy.core_methodology_fingerprint}\n실계좌 방법: ${plan.operating_policy.account_pilot_methodology_fingerprint}`}
              >
                정책 v{plan.operating_policy.policy_version}
                {' · '}개인 {plan.operating_policy.policy_fingerprint.slice(-8)}
                {' · '}방법 {plan.operating_policy.methodology_fingerprint.slice(-8)}
              </span>
            </div>
            <div className="rulebook-boundary">
              <strong>투자 가능한 큰 비중의 경계</strong>
              <span>{plan.operating_policy.investable_asset_boundary}</span>
            </div>
            <div className="surface-note warning-note" style={{ marginTop: 10 }}>
              <span className="surface-note-dot" />
              <span>{plan.operating_policy.guarantee_boundary}</span>
            </div>
            <div className="operating-rule-grid">
              {plan.operating_policy.rules.map((rule, index) => (
                <div className="operating-rule" key={rule.id}>
                  <span className="rule-number">{index + 1}</span>
                  <div>
                    <strong>{rule.title}</strong>
                    <small>{rule.when}</small>
                    <p>{rule.action}</p>
                  </div>
                </div>
              ))}
            </div>
            <div className="loss-contract">
              <div>
                <span className="eyebrow">나의 손실 대응 계약</span>
                <strong>선언한 감내 범위 · {plan.operating_policy.loss_contract.declared_tolerance}</strong>
              </div>
              <p>{plan.operating_policy.loss_contract.within_tolerance}</p>
              <p>{plan.operating_policy.loss_contract.beyond_tolerance}</p>
            </div>
            <div className="ignore-signals">
              <strong>이것만으로는 계획을 바꾸지 않아요</strong>
              <div>{plan.operating_policy.ignore_signals.map((item) => <span key={item}>{item}</span>)}</div>
            </div>
            <div className="surface-note" style={{ marginTop: 14 }}>
              <span className="surface-note-dot" /><span>{plan.operating_policy.confidence_note}</span>
            </div>
          </div>

          <div className="card contribution-card">
            <div className="card-title">
              <span>꾸준함이 만드는 월 투자 흐름</span>
              <span className={`badge ${plan.contribution_plan.status === "ready" ? "accent" : "neutral"}`}>
                매월 {plan.contribution_plan.contribution_day}일
              </span>
            </div>
            <div className="contribution-summary">
              <div><span>월 적립금</span><strong>{formatWon(plan.contribution_plan.monthly_amount_krw)}</strong></div>
              <p>{plan.contribution_plan.reason}</p>
            </div>
            {plan.contribution_plan.status === "ready" && (
              <div className="contribution-grid">
                {ASSET_ORDER.map((asset) => (
                  <div key={asset}>
                    <span>{ASSET_LABEL[asset]}</span>
                    <strong>{formatWon(plan.contribution_plan.allocations_krw[asset])}</strong>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card stress-card">
            <div className="card-title">
              <span>이 비중을 끝까지 지킬 수 있는지 확인</span>
              <span className="hint">예측이 아닌 고정 충격 테스트</span>
            </div>
            <div className={`capital-guard ${plan.stress_test.capital_guard.status}`}>
              <div className="capital-guard-head">
                <span>원화 손실예산 가드</span>
                <strong>{({
                  blocked: "투자 준비 먼저",
                  needs_inputs: "입력 필요",
                  within_limits: "입력한 손실 기준 안",
                  over_limits: "전체 투입 보류",
                })[plan.stress_test.capital_guard.status]}</strong>
              </div>
              <div className="capital-guard-metrics">
                <div><span>투자 가능 자산</span><b>{formatWon(plan.stress_test.investable_assets_krw)}</b></div>
                <div><span>설문 손실률 범위</span><b>{plan.stress_test.capital_guard.declared_tolerance_ceiling_pct === null
                  ? "25% 초과 · 상한 미정" : `${plan.stress_test.capital_guard.declared_tolerance_ceiling_pct.toFixed(0)}% 이내`}</b></div>
                <div><span>원화 손실예산</span><b>{formatWon(plan.stress_test.capital_guard.loss_budget_krw)}</b></div>
                <div><span>강한 고정 충격</span><b>{formatWon(plan.stress_test.capital_guard.worst_loss_amount_krw ?? undefined)}</b></div>
                {plan.stress_test.capital_guard.full_amount_within_fixed_shock_budget === false &&
                  plan.stress_test.capital_guard.fixed_shock_reference_principal_krw !== null && (
                    <div><span>고정 충격 단순 역산 원금</span>
                      <b>{formatWon(plan.stress_test.capital_guard.fixed_shock_reference_principal_krw)}</b></div>
                  )}
              </div>
              <p>{plan.stress_test.capital_guard.message}</p>
            </div>
            <div className="stress-grid">
              {plan.stress_test.scenarios.map((scenario) => (
                <div className={`stress-scenario ${scenario.id === plan.stress_test.worst_scenario_id ? "worst" : ""}`}
                  key={scenario.id}>
                  <span>{scenario.name}</span>
                  <strong>{scenario.portfolio_return_pct.toFixed(1)}%</strong>
                  <small>{scenario.description}</small>
                  {scenario.loss_amount_krw !== null && (
                    <b>충격 시 평가손실 {formatWon(scenario.loss_amount_krw)}</b>
                  )}
                </div>
              ))}
            </div>
            <div className="surface-note" style={{ marginTop: 14 }}>
              <span className="surface-note-dot" /><span>{plan.stress_test.decision_prompt}</span>
            </div>
            <div className="hint" style={{ marginTop: 9 }}>{plan.stress_test.method_note}</div>
          </div>

          <div className="card evidence-card">
            <div className="card-title">
              <span>과거 총수익 증거</span>
              <span className={`badge ${plan.historical_evidence.data_quality === "sufficient" ? "accent" : "warning"}`}>
                {plan.historical_evidence.data_quality === "sufficient"
                  ? "120개월 이상 · 원화 · 최신"
                  : plan.historical_evidence.is_stale ? "자료 오래됨" : "검증 자료 보완 필요"}
              </span>
            </div>
            {plan.historical_evidence.source_name && (
              <div className="evidence-source">
                <strong>{plan.historical_evidence.source_name}</strong>
                <span>{plan.historical_evidence.period_from}–{plan.historical_evidence.period_to}
                  · {plan.historical_evidence.observation_months}개월 · {plan.historical_evidence.return_currency}
                  {plan.historical_evidence.data_lag_months !== null
                    && ` · 최신 완료월 대비 ${plan.historical_evidence.data_lag_months}개월 지연`}
                  {plan.historical_evidence.source_url && plan.historical_evidence.evidence_integrity.source_url_valid && (
                    <> · <a href={plan.historical_evidence.source_url} target="_blank" rel="noreferrer">원자료 출처</a></>
                  )}</span>
                {plan.historical_evidence.evaluated_weights && (
                  <span>검증 비중 · {ASSET_ORDER.map((asset) =>
                    `${ASSET_LABEL[asset]} ${plan.historical_evidence.evaluated_weights?.[asset].toFixed(0)}%`,
                  ).join(" · ")}
                    {plan.historical_evidence.evaluation_basis === "final_target" && " · 시장 조정 포함 최종 목표"}
                  </span>
                )}
              </div>
            )}
            {(Object.keys(plan.historical_evidence.asset_sources).length > 0
              || plan.historical_evidence.dataset_sha256
              || plan.historical_evidence.record_integrity_status === "mismatch") && (
              <div className="evidence-provenance">
                <strong>{Object.keys(plan.historical_evidence.asset_sources).length > 0
                  ? "자산군별 시계열 기록" : "입력 데이터 지문"}</strong>
                {Object.keys(plan.historical_evidence.asset_sources).length > 0 && (
                  <div className="evidence-provenance-grid">
                    {ASSET_ORDER.map((asset) => {
                      const source = plan.historical_evidence.asset_sources[asset]
                      if (!source) return null
                      return (
                        <div key={asset}>
                          <span>{ASSET_LABEL[asset]}</span>
                          <b>{source.series_name || "시계열 이름 없음"}</b>
                          {source.source_url.startsWith("https://")
                            ? <a href={source.source_url} target="_blank" rel="noreferrer">출처 열기</a>
                            : <small>공개 HTTPS 출처 필요</small>}
                          {source.source_snapshot && (
                            <small className={source.source_snapshot.matches_dataset ? "rise" : "fall"}>
                              {source.source_snapshot.matches_dataset
                                ? `원본 ${source.source_snapshot.observation_months}개월 · 결합 CSV 일치`
                                : `원본 대조 실패${source.source_snapshot.mismatch_count
                                  ? ` · ${source.source_snapshot.mismatch_count}개월 불일치` : ""}`}
                            </small>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
                {plan.historical_evidence.market_signal_source && (
                  <div className="evidence-source" style={{ marginTop: 8 }}>
                    <strong>시장 신호 · {plan.historical_evidence.market_signal_source.symbol}</strong>
                    <span>{plan.historical_evidence.market_signal_source.series_name}
                      {" · "}{plan.historical_evidence.market_signal_source.observation_months}개월
                      {plan.historical_evidence.market_signal_source.matches_return_months
                        ? " · 총수익 CSV 월 목록 일치" : " · 월 목록 불일치"}
                      {plan.historical_evidence.market_signal_source.source_url.startsWith("https://") && (
                        <> · <a href={plan.historical_evidence.market_signal_source.source_url}
                          target="_blank" rel="noreferrer">VT 가격 출처</a></>
                      )}</span>
                  </div>
                )}
                {plan.historical_evidence.dataset_sha256 && (
                  <code title={plan.historical_evidence.dataset_sha256}>
                    현재 데이터 SHA-256 · {plan.historical_evidence.dataset_sha256}
                  </code>
                )}
                {plan.historical_evidence.evidence_integrity.fingerprint_status === "match" && (
                  <small>저장 당시 지문과 현재 데이터가 일치합니다.</small>
                )}
                {plan.historical_evidence.evidence_integrity.fingerprint_status === "mismatch"
                  && plan.historical_evidence.stored_dataset_sha256 && (
                    <code title={plan.historical_evidence.stored_dataset_sha256}>
                      저장 당시 SHA-256 · {plan.historical_evidence.stored_dataset_sha256}
                    </code>
                  )}
                {plan.historical_evidence.provenance_manifest && (
                  <code title={plan.historical_evidence.provenance_manifest.manifest_sha256}>
                    출처 묶음 SHA-256 · {plan.historical_evidence.provenance_manifest.manifest_sha256}
                  </code>
                )}
                {plan.historical_evidence.evidence_integrity.provenance_manifest_status === "match" && (
                  <small>출처 이름·URL·네 원본 스냅샷·결합 CSV가 저장 당시 묶음 지문과 일치합니다.</small>
                )}
                {plan.historical_evidence.profile_binding_status === "match" && (
                  <small>프로필 증거 개정 {plan.historical_evidence.stored_evidence_revision} · 연결 일치</small>
                )}
                {plan.historical_evidence.record_integrity_status === "match" && (
                  <small>증거 파일 전체 레코드 SHA-256 · 저장 당시 내용 일치</small>
                )}
                {plan.historical_evidence.record_integrity_status === "mismatch" && (
                  <small className="fall">
                    증거 파일 전체 레코드 불일치 · {plan.historical_evidence.record_integrity_error}
                  </small>
                )}
                {plan.historical_evidence.profile_binding_status !== "match" && (
                  <small className="fall">프로필 개정 연결을 확인할 수 없어 큰 비중 판단에는 사용하지 않습니다.</small>
                )}
                <small>출처 기록과 지문은 재현을 돕지만 원문 내용의 진위·정확성을 자동 인증하지 않습니다.</small>
              </div>
            )}
            <div className={`historical-guard ${plan.historical_evidence.evidence_integrity.meets_large_allocation_standard
              ? "within_observed_history"
              : plan.historical_evidence.evidence_integrity.status === "hypothetical"
                || plan.historical_evidence.evidence_integrity.status === "suspicious"
                || plan.historical_evidence.evidence_integrity.status === "profile_revision_mismatch"
                || plan.historical_evidence.evidence_integrity.status === "record_integrity_mismatch"
                || plan.historical_evidence.evidence_integrity.status === "fingerprint_mismatch"
                || plan.historical_evidence.evidence_integrity.status === "market_signal_mismatch"
                || plan.historical_evidence.evidence_integrity.status === "provenance_manifest_mismatch"
                ? "over_observed_limits" : "insufficient_evidence"}`}>
              <strong>{EVIDENCE_INTEGRITY_LABEL[plan.historical_evidence.evidence_integrity.status]}</strong>
              <span>{plan.historical_evidence.evidence_integrity.message}</span>
            </div>
            {plan.historical_evidence.metrics && (
              <>
                <div className="evidence-metrics">
                  <div><span>관측 CAGR</span><strong>{plan.historical_evidence.metrics.cagr_pct.toFixed(1)}%</strong></div>
                  <div><span>연환산 변동성</span><strong>{plan.historical_evidence.metrics.annualized_volatility_pct.toFixed(1)}%</strong></div>
                  <div><span>관측 최대낙폭</span><strong>{plan.historical_evidence.metrics.max_drawdown_pct === 0
                    ? "0.0%" : `-${plan.historical_evidence.metrics.max_drawdown_pct.toFixed(1)}%`}</strong></div>
                  <div><span>최악의 12개월</span><strong>{plan.historical_evidence.metrics.worst_12m_pct.toFixed(1)}%</strong></div>
                  <div><span>12개월 손실 구간</span><strong>{plan.historical_evidence.metrics.negative_12m_windows_pct.toFixed(1)}%</strong></div>
                  <div><span>최장 회복 대기</span><strong>{plan.historical_evidence.metrics.longest_underwater_months}개월</strong></div>
                </div>
                <div className="stability-section">
                  <div className="stability-title">
                    <strong>다기간 수익 일관성</strong>
                    <span>서로 겹치는 월별 구간·연환산</span>
                  </div>
                  <div className="table-wrap stability-table">
                    <table>
                      <thead><tr><th>기간</th><th>구간 수</th><th>최악</th><th>하위 10%</th><th>중앙</th><th>손실 구간</th></tr></thead>
                      <tbody>
                        {plan.historical_evidence.metrics.rolling_horizons.map((horizon) => (
                          <tr key={horizon.months}>
                            <td data-label="기간"><strong>{horizon.years}년</strong>
                              {horizon.sample_quality === "few_windows" && <small className="stability-sample-warning">구간 적음</small>}
                            </td>
                            <td data-label="구간 수">{horizon.window_count}개</td>
                            <td data-label="최악" className={(horizon.worst_annualized_return_pct ?? 0) < 0 ? "fall" : ""}>
                              {formatReturnPct(horizon.worst_annualized_return_pct)}</td>
                            <td data-label="하위 10%">{formatReturnPct(horizon.p10_annualized_return_pct)}</td>
                            <td data-label="중앙">{formatReturnPct(horizon.median_annualized_return_pct)}</td>
                            <td data-label="손실 구간">{horizon.negative_windows_pct === null
                              ? "—" : `${horizon.negative_windows}/${horizon.window_count} · ${horizon.negative_windows_pct.toFixed(1)}%`}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
                {plan.historical_evidence.stress_coverage.status !== "unavailable" && (
                  <div className="allocation-comparison-section">
                    <div className="stability-title">
                      <strong>하락·분산 실패 구간 포함 여부</strong>
                      <span className={`badge ${plan.historical_evidence.stress_coverage.status === "sufficient" ? "accent" : "warning"}`}>
                        {plan.historical_evidence.stress_coverage.status === "sufficient" ? "문턱 통과" : "구간 보완 필요"}
                      </span>
                    </div>
                    <p>{plan.historical_evidence.stress_coverage.message}</p>
                    <div className="readiness-criteria">
                      {plan.historical_evidence.stress_coverage.criteria.map((criterion) => (
                        <div className={`readiness-criterion ${criterion.passed ? "passed" : "pending"}`} key={criterion.id}>
                          <div>
                            <strong>{criterion.label}</strong>
                            <span>{criterion.passed ? "포함" : "미포함"}</span>
                          </div>
                          <p>{criterion.observed}</p>
                          <small className="hint">기준: {criterion.required}</small>
                        </div>
                      ))}
                    </div>
                    <div className="hint allocation-comparison-note">
                      {plan.historical_evidence.stress_coverage.methodology_note}
                    </div>
                  </div>
                )}
                {plan.historical_evidence.market_overlay_history.strategic
                  && plan.historical_evidence.market_overlay_history.dynamic_overlay && (
                    <div className="allocation-comparison-section">
                      <div className="stability-title">
                        <strong>시장 ±5%p 정책 과거 순서 재생</strong>
                        <span>{plan.historical_evidence.market_overlay_history.signal_basis === "vt_month_end_price"
                          ? "VT 월말 가격 신호" : "주식 총수익 대체 신호 · 큰 비중 근거 불가"}
                          {" · "}미래참조 없음 · 분기 5%p 실행 · 추가 비용 비교</span>
                      </div>
                      <div className="table-wrap allocation-comparison-table">
                        <table>
                          <thead><tr><th>경로</th><th>CAGR</th><th>변동성</th><th>MDD</th><th>최악 12개월</th><th>누적 회전율</th><th>재조정</th></tr></thead>
                          <tbody>
                            <tr>
                              <td data-label="경로"><strong>전략 기본비중</strong></td>
                              <td data-label="CAGR">{formatReturnPct(plan.historical_evidence.market_overlay_history.strategic.cagr_pct)}</td>
                              <td data-label="변동성">{plan.historical_evidence.market_overlay_history.strategic.annualized_volatility_pct.toFixed(1)}%</td>
                              <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.market_overlay_history.strategic.max_drawdown_pct)}</td>
                              <td data-label="최악 12개월">{formatReturnPct(plan.historical_evidence.market_overlay_history.strategic.worst_12m_pct)}</td>
                              <td data-label="누적 회전율">{plan.historical_evidence.market_overlay_history.strategic.turnover_pct.toFixed(1)}%</td>
                              <td data-label="재조정">{plan.historical_evidence.market_overlay_history.strategic.rebalance_events}회</td>
                            </tr>
                            <tr className="selected-allocation">
                              <td data-label="경로"><strong>동적 시장 조정</strong></td>
                              <td data-label="CAGR">{formatReturnPct(plan.historical_evidence.market_overlay_history.dynamic_overlay.cagr_pct)}</td>
                              <td data-label="변동성">{plan.historical_evidence.market_overlay_history.dynamic_overlay.annualized_volatility_pct.toFixed(1)}%</td>
                              <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.market_overlay_history.dynamic_overlay.max_drawdown_pct)}</td>
                              <td data-label="최악 12개월">{formatReturnPct(plan.historical_evidence.market_overlay_history.dynamic_overlay.worst_12m_pct)}</td>
                              <td data-label="누적 회전율">{plan.historical_evidence.market_overlay_history.dynamic_overlay.turnover_pct.toFixed(1)}%</td>
                              <td data-label="재조정">{plan.historical_evidence.market_overlay_history.dynamic_overlay.rebalance_events}회</td>
                            </tr>
                            {plan.historical_evidence.market_overlay_history.cost_stressed.strategic
                              && plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay && (<>
                                <tr>
                                  <td data-label="경로"><strong>비용 차감 · 기본</strong></td>
                                  <td data-label="CAGR">{formatReturnPct(plan.historical_evidence.market_overlay_history.cost_stressed.strategic.cagr_pct)}</td>
                                  <td data-label="변동성">{plan.historical_evidence.market_overlay_history.cost_stressed.strategic.annualized_volatility_pct.toFixed(1)}%</td>
                                  <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.market_overlay_history.cost_stressed.strategic.max_drawdown_pct)}</td>
                                  <td data-label="최악 12개월">{formatReturnPct(plan.historical_evidence.market_overlay_history.cost_stressed.strategic.worst_12m_pct)}</td>
                                  <td data-label="누적 회전율">{plan.historical_evidence.market_overlay_history.cost_stressed.strategic.turnover_pct.toFixed(1)}%</td>
                                  <td data-label="재조정">{plan.historical_evidence.market_overlay_history.cost_stressed.strategic.rebalance_events}회</td>
                                </tr>
                                <tr className="selected-allocation">
                                  <td data-label="경로"><strong>비용 차감 · 동적</strong></td>
                                  <td data-label="CAGR">{formatReturnPct(plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.cagr_pct)}</td>
                                  <td data-label="변동성">{plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.annualized_volatility_pct.toFixed(1)}%</td>
                                  <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.max_drawdown_pct)}</td>
                                  <td data-label="최악 12개월">{formatReturnPct(plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.worst_12m_pct)}</td>
                                  <td data-label="누적 회전율">{plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.turnover_pct.toFixed(1)}%</td>
                                  <td data-label="재조정">{plan.historical_evidence.market_overlay_history.cost_stressed.dynamic_overlay.rebalance_events}회</td>
                                </tr>
                              </>)}
                          </tbody>
                        </table>
                      </div>
                      {plan.historical_evidence.market_overlay_history.difference && (
                        <div className="regime-evidence">
                          <span className={plan.historical_evidence.market_overlay_history.difference.max_drawdown_pct > 0 ? "fall" : "rise"}>
                            MDD 변화 {formatReturnPct(plan.historical_evidence.market_overlay_history.difference.max_drawdown_pct)}p
                          </span>
                          <span>위험선호 {plan.historical_evidence.market_overlay_history.regime_months.risk_on}개월</span>
                          <span>중립 {plan.historical_evidence.market_overlay_history.regime_months.neutral}개월</span>
                          <span>위험회피 {plan.historical_evidence.market_overlay_history.regime_months.risk_off}개월</span>
                          <span>추가 연 {plan.historical_evidence.market_overlay_history.cost_assumptions.additional_annual_cost_pct?.toFixed(2)}%</span>
                          <span>거래 {plan.historical_evidence.market_overlay_history.cost_assumptions.rebalance_cost_bps?.toFixed(1)}bp</span>
                          {plan.historical_evidence.market_overlay_history.cost_impact.dynamic_cagr_drag_pct !== null && (
                            <span>비용 후 동적 CAGR {plan.historical_evidence.market_overlay_history.cost_impact.dynamic_cagr_drag_pct.toFixed(2)}%p 감소</span>
                          )}
                        </div>
                      )}
                      {plan.historical_evidence.market_overlay_history.quarterly_decisions.length > 0 && (
                        <div className="allocation-comparison-section">
                          <div className="stability-title">
                            <strong>최근 분기 결정 로그</strong>
                            <span>신호에 사용한 완료월 → 다음 분기 적용 · 전체 로그는 API 응답에 보존</span>
                          </div>
                          <div className="table-wrap allocation-comparison-table">
                            <table>
                              <thead><tr>
                                <th>적용월</th><th>사용한 신호</th><th>국면·목표</th><th>최대 이탈</th><th>결정</th>
                              </tr></thead>
                              <tbody>
                                {[...plan.historical_evidence.market_overlay_history.quarterly_decisions]
                                  .slice(-4).reverse().map((decision) => (
                                    <tr key={decision.applied_month}>
                                      <td data-label="적용월">{decision.applied_month}</td>
                                      <td data-label="사용한 신호">
                                        {decision.signal_status === "warmup_neutral"
                                          ? `준비 기간 · ${decision.signal_cutoff_month}까지`
                                          : decision.signal_evidence.map((row) => (
                                            `${row.month} ${TREND_POSITION_LABEL[row.position]} `
                                            + `(종가 ${row.close.toFixed(2)} / 평균 ${row.sma_10m.toFixed(2)})`
                                          )).join(" · ")}
                                      </td>
                                      <td data-label="국면·목표">
                                        {REGIME_LABEL[decision.regime]} · {ASSET_ORDER.map((asset) => (
                                          `${ASSET_LABEL[asset]} ${decision.target_weights[asset].toFixed(0)}%`
                                        )).join(" / ")}
                                      </td>
                                      <td data-label="최대 이탈">
                                        {decision.max_deviation_pct.toFixed(2)}%p · 현재 {ASSET_ORDER.map((asset) => (
                                          `${ASSET_LABEL[asset]} ${decision.current_weights_before[asset].toFixed(1)}%`
                                        )).join(" / ")}
                                      </td>
                                      <td data-label="결정" className={decision.rebalanced ? "fall" : ""}>
                                        {decision.rebalanced
                                          ? `재조정 · 회전율 ${decision.turnover_pct.toFixed(2)}%`
                                          : `${decision.threshold_pct.toFixed(0)}%p 미만 · 유지`}
                                      </td>
                                    </tr>
                                  ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                      <div className={`historical-guard ${plan.historical_evidence.market_overlay_history.policy_guard.status}`}>
                        <strong>{plan.historical_evidence.market_overlay_history.policy_guard.status === "within_observed_history"
                          ? "동적 정책 손실 기준 안" : plan.historical_evidence.market_overlay_history.policy_guard.status === "over_observed_limits"
                            ? "동적 정책 손실 기준 초과" : "동적 정책 근거 보완 필요"}</strong>
                        <span>{plan.historical_evidence.market_overlay_history.policy_guard.message}</span>
                        {plan.historical_evidence.market_overlay_history.policy_guard.observed_loss_amount_krw !== null && (
                          <b>비용 차감 동적 경로 관측 평가손실 {formatWon(plan.historical_evidence.market_overlay_history.policy_guard.observed_loss_amount_krw)}</b>
                        )}
                      </div>
                      <div className={`historical-guard ${plan.historical_evidence.market_overlay_history.relative_policy_guard.status}`}>
                        <strong>{plan.historical_evidence.market_overlay_history.relative_policy_guard.status === "tradeoff_or_better"
                          ? "기본비중에 동시 열위 아님" : plan.historical_evidence.market_overlay_history.relative_policy_guard.status === "dominated_by_strategic"
                            ? "수익·낙폭 동시 열위" : "상대 성과 근거 필요"}</strong>
                        <span>{plan.historical_evidence.market_overlay_history.relative_policy_guard.message}</span>
                      </div>
                      <div className="hint allocation-comparison-note">
                        {plan.historical_evidence.market_overlay_history.methodology_note}
                      </div>
                    </div>
                  )}
                <div className="allocation-comparison-section">
                  <div className="stability-title">
                    <strong>정책 시작 뒤 전진 관찰</strong>
                    <span className={`badge ${plan.historical_evidence.forward_observation.meets_large_allocation_standard
                      ? "accent" : "warning"}`}>
                      {plan.historical_evidence.forward_observation.meets_large_allocation_standard
                        ? "최소 관찰 문턱 통과"
                        : plan.historical_evidence.forward_observation.status === "stale"
                          ? `자료 ${plan.historical_evidence.forward_observation.data_lag_months}개월 지연`
                        : `${plan.historical_evidence.forward_observation.observation_months}/${plan.historical_evidence.forward_observation.minimum_months}개월`}
                    </span>
                  </div>
                  <p>{plan.historical_evidence.forward_observation.policy_guard.message}</p>
                  {plan.historical_evidence.forward_observation.period_from && (
                    <div className="regime-evidence">
                      <span>기준점 {plan.historical_evidence.forward_observation.baseline_recorded_at}</span>
                      <span>관찰 {plan.historical_evidence.forward_observation.period_from}–{plan.historical_evidence.forward_observation.period_to}</span>
                      <span>실제 VT 월말 가격 신호</span>
                    </div>
                  )}
                  {plan.historical_evidence.forward_observation.strategic
                    && plan.historical_evidence.forward_observation.dynamic_overlay && (
                    <div className="table-wrap allocation-comparison-table">
                      <table>
                        <thead><tr><th>전진 경로</th><th>누적수익</th><th>연환산 변동성</th><th>MDD</th><th>회전율</th><th>재조정</th></tr></thead>
                        <tbody>
                          <tr>
                            <td data-label="전진 경로"><strong>비용 후 기본비중</strong></td>
                            <td data-label="누적수익">{formatReturnPct(plan.historical_evidence.forward_observation.strategic.total_return_pct)}</td>
                            <td data-label="연환산 변동성">{plan.historical_evidence.forward_observation.strategic.annualized_volatility_pct.toFixed(1)}%</td>
                            <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.forward_observation.strategic.max_drawdown_pct)}</td>
                            <td data-label="회전율">{plan.historical_evidence.forward_observation.strategic.turnover_pct.toFixed(1)}%</td>
                            <td data-label="재조정">{plan.historical_evidence.forward_observation.strategic.rebalance_events}회</td>
                          </tr>
                          <tr className="selected-allocation">
                            <td data-label="전진 경로"><strong>비용 후 동적 조정</strong></td>
                            <td data-label="누적수익">{formatReturnPct(plan.historical_evidence.forward_observation.dynamic_overlay.total_return_pct)}</td>
                            <td data-label="연환산 변동성">{plan.historical_evidence.forward_observation.dynamic_overlay.annualized_volatility_pct.toFixed(1)}%</td>
                            <td data-label="MDD" className="fall">{formatReturnPct(-plan.historical_evidence.forward_observation.dynamic_overlay.max_drawdown_pct)}</td>
                            <td data-label="회전율">{plan.historical_evidence.forward_observation.dynamic_overlay.turnover_pct.toFixed(1)}%</td>
                            <td data-label="재조정">{plan.historical_evidence.forward_observation.dynamic_overlay.rebalance_events}회</td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  )}
                  {plan.historical_evidence.forward_observation.policy_guard.observed_loss_amount_krw !== null && (
                    <div className="regime-evidence">
                      <span>전진 관찰 평가손실 {formatWon(plan.historical_evidence.forward_observation.policy_guard.observed_loss_amount_krw)}</span>
                      {plan.historical_evidence.forward_observation.difference && (
                        <span>기본 대비 MDD 변화 {formatReturnPct(plan.historical_evidence.forward_observation.difference.max_drawdown_pct)}p</span>
                      )}
                    </div>
                  )}
                  <div className="hint allocation-comparison-note">
                    {plan.historical_evidence.forward_observation.methodology_note}
                  </div>
                </div>
                {plan.historical_evidence.path_uncertainty.dynamic_cost_stressed
                  && plan.historical_evidence.path_uncertainty.comparison && (
                    <div className="allocation-comparison-section">
                      <div className="stability-title">
                        <strong>경로 순서 불확실성</strong>
                        <span>{plan.historical_evidence.path_uncertainty.block_months}개월 블록 · {plan.historical_evidence.path_uncertainty.path_count}개 고정 재표본 경로</span>
                      </div>
                      <div className="evidence-metrics">
                        <div><span>CAGR 하위 10%</span><strong>{formatReturnPct(plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.cagr_pct.p10)}</strong></div>
                        <div><span>CAGR 중앙</span><strong>{formatReturnPct(plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.cagr_pct.median)}</strong></div>
                        <div><span>CAGR 상위 10%</span><strong>{formatReturnPct(plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.cagr_pct.p90)}</strong></div>
                        <div><span>MDD 중앙</span><strong className="fall">{formatReturnPct(-plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.max_drawdown_pct.median)}</strong></div>
                        <div><span>MDD 90백분위</span><strong className="fall">{formatReturnPct(-plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.max_drawdown_pct.p90)}</strong></div>
                        <div><span>가장 큰 합성 MDD</span><strong className="fall">{formatReturnPct(-plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.max_drawdown_pct.worst)}</strong></div>
                        <div><span>CAGR 음수 경로</span><strong>{plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.negative_cagr_paths}/{plan.historical_evidence.path_uncertainty.path_count}</strong></div>
                        <div><span>손실기준 초과 경로</span><strong>{plan.historical_evidence.path_uncertainty.dynamic_cost_stressed.combined_limit_breach_paths}/{plan.historical_evidence.path_uncertainty.path_count}</strong></div>
                        <div><span>기본비중 대비 동적 열위</span><strong>{plan.historical_evidence.path_uncertainty.comparison.dynamic_underperformed_strategic_paths_pct.toFixed(1)}%</strong></div>
                        <div><span>수익·MDD 동시 열위</span><strong>{plan.historical_evidence.path_uncertainty.comparison.dynamic_dominated_paths}/{plan.historical_evidence.path_uncertainty.path_count}</strong></div>
                        {plan.historical_evidence.path_uncertainty.goal_guard.p10_final_amount_krw !== null && (<>
                          <div><span>재표본 목표금액</span><strong>{formatWon(plan.historical_evidence.path_uncertainty.goal_guard.target_amount_krw)}</strong></div>
                          <div><span>종료금액 하위 {plan.historical_evidence.path_uncertainty.goal_guard.threshold_percentile}%</span><strong>{formatWon(plan.historical_evidence.path_uncertainty.goal_guard.p10_final_amount_krw)}</strong></div>
                          <div><span>목표 도달 합성경로</span><strong>{plan.historical_evidence.path_uncertainty.goal_guard.target_hit_paths}/{plan.historical_evidence.path_uncertainty.path_count}</strong></div>
                          <div><span>가장 큰 목표 부족액</span><strong>{formatWon(plan.historical_evidence.path_uncertainty.goal_guard.worst_shortfall_krw)}</strong></div>
                        </>)}
                      </div>
                      <div className={`historical-guard ${plan.historical_evidence.path_uncertainty.policy_guard.status}`}>
                        <strong>{plan.historical_evidence.path_uncertainty.policy_guard.status === "within_resampled_range"
                          ? "90백분위 손실 기준 안" : plan.historical_evidence.path_uncertainty.policy_guard.status === "over_resampled_limits"
                            ? "90백분위 손실 기준 초과" : "경로 근거 보완 필요"}</strong>
                        <span>{plan.historical_evidence.path_uncertainty.policy_guard.message}</span>
                        {plan.historical_evidence.path_uncertainty.policy_guard.p90_observed_loss_amount_krw !== null && (
                          <b>90백분위 평가손실 {formatWon(plan.historical_evidence.path_uncertainty.policy_guard.p90_observed_loss_amount_krw)}</b>
                        )}
                      </div>
                      <div className={`historical-guard ${plan.historical_evidence.path_uncertainty.relative_policy_guard.status}`}>
                        <strong>{plan.historical_evidence.path_uncertainty.relative_policy_guard.status === "not_dominated_across_resamples"
                          ? "재표본 동시 열위 절반 미만" : plan.historical_evidence.path_uncertainty.relative_policy_guard.status === "dominated_across_resamples"
                            ? "재표본 동시 열위 절반 이상" : "상대 성과 근거 필요"}</strong>
                        <span>{plan.historical_evidence.path_uncertainty.relative_policy_guard.message}</span>
                      </div>
                      <div className={`historical-guard ${plan.historical_evidence.path_uncertainty.goal_guard.status}`}>
                        <strong>{plan.historical_evidence.path_uncertainty.goal_guard.status === "within_resampled_goal"
                          ? "재표본 목표 문턱 통과" : plan.historical_evidence.path_uncertainty.goal_guard.status === "below_resampled_goal"
                            ? "재표본 목표 문턱 미달" : "재표본 목표 근거 필요"}</strong>
                        <span>{plan.historical_evidence.path_uncertainty.goal_guard.message}</span>
                      </div>
                      <div className="hint allocation-comparison-note">
                        {plan.historical_evidence.path_uncertainty.methodology_note}
                      </div>
                    </div>
                  )}
                {plan.historical_evidence.goal_history.status !== "unavailable" && (
                  <div className="goal-history-section">
                    <div className="stability-title">
                      <strong>목표기간 과거 경로 검사</strong>
                      <span className={`badge ${plan.historical_evidence.goal_history.status === "evaluated"
                        && plan.historical_evidence.goal_history.cost_headroom_passed ? "accent" : "warning"}`}>
                        {GOAL_HISTORY_LABEL[plan.historical_evidence.goal_history.status]}
                      </span>
                    </div>
                    <p>{plan.historical_evidence.goal_history.message}</p>
                    {plan.historical_evidence.goal_history.window_count > 0 && (
                      <div className="goal-history-grid">
                        <div><span>검사 목표금액</span><strong>{formatWon(plan.historical_evidence.goal_history.goal_target_krw)}</strong></div>
                        <div><span>전체 목표기간</span><strong>{plan.historical_evidence.goal_history.goal_horizon_months}개월</strong></div>
                        <div><span>과거 시작월 경로</span><strong>{plan.historical_evidence.goal_history.window_count}개</strong></div>
                        <div><span>관측 도달 경로</span><strong>{plan.historical_evidence.goal_history.target_hit_windows}/{plan.historical_evidence.goal_history.window_count}</strong></div>
                        <div><span>최악 종료금액</span><strong>{formatWon(plan.historical_evidence.goal_history.worst_final_amount_krw)}</strong></div>
                        <div><span>최악 부족액</span><strong>{formatWon(plan.historical_evidence.goal_history.worst_shortfall_krw)}</strong></div>
                        {plan.historical_evidence.goal_history.status === "evaluated" && (
                          <>
                            <div><span>연 {plan.historical_evidence.goal_history.cost_stress_annual_pct.toFixed(0)}% 비용충격 도달</span><strong>{plan.historical_evidence.goal_history.cost_stress_target_hit_windows}/{plan.historical_evidence.goal_history.window_count}</strong></div>
                            <div><span>비용충격 최악 종료</span><strong>{formatWon(plan.historical_evidence.goal_history.cost_stress_worst_final_amount_krw)}</strong></div>
                            <div><span>관측 연간 비용여유</span><strong>{formatCostHeadroom(
                              plan.historical_evidence.goal_history.max_annual_cost_drag_pct,
                              plan.historical_evidence.goal_history.cost_headroom_capped,
                            )}</strong></div>
                          </>
                        )}
                      </div>
                    )}
                    {plan.historical_evidence.goal_history.first_window_from && (
                      <div className="hint goal-history-period">
                        첫 경로 {plan.historical_evidence.goal_history.first_window_from}–{plan.historical_evidence.goal_history.first_window_to}
                        {" · "}마지막 경로 {plan.historical_evidence.goal_history.last_window_from}–{plan.historical_evidence.goal_history.last_window_to}
                      </div>
                    )}
                    <div className="hint goal-history-note">{plan.historical_evidence.goal_history.methodology_note}</div>
                  </div>
                )}
                {plan.historical_evidence.allocation_comparison.length > 0 && (
                  <div className="allocation-comparison-section">
                    <div className="stability-title">
                      <strong>기본비중 3종 비교</strong>
                      <span>같은 자료·같은 분기 5%p 규칙</span>
                    </div>
                    <div className="table-wrap allocation-comparison-table">
                      <table>
                        <thead><tr><th>등급</th><th>주/채/금/현</th><th>CAGR</th><th>변동성</th><th>MDD</th><th>최악 5년</th><th>5년 손실구간</th><th>손실기준</th></tr></thead>
                        <tbody>
                          {plan.historical_evidence.allocation_comparison.map((row) => (
                            <tr className={row.selected ? "selected-allocation" : ""} key={row.risk_level}>
                              <td data-label="등급"><strong>{RISK_LABEL[row.risk_level]}</strong>
                                {row.selected && <small className="selected-allocation-badge">내 선택</small>}</td>
                              <td data-label="주/채/금/현">{ASSET_ORDER.map((asset) => row.strategic_weights[asset].toFixed(0)).join("/")}</td>
                              <td data-label="CAGR">{formatReturnPct(row.cagr_pct)}</td>
                              <td data-label="변동성">{row.annualized_volatility_pct.toFixed(1)}%</td>
                              <td data-label="MDD" className="fall">{formatReturnPct(-row.max_drawdown_pct)}</td>
                              <td data-label="최악 5년">{formatReturnPct(row.worst_5y_annualized_return_pct)}</td>
                              <td data-label="5년 손실구간">{row.negative_5y_windows_pct === null
                                ? "—" : `${row.negative_5y_windows_pct.toFixed(1)}%`}</td>
                              <td data-label="손실기준" className={row.historical_guard_status === "over_observed_limits" ? "guard-over" : ""}>
                                {HISTORY_GUARD_LABEL[row.historical_guard_status]}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="hint allocation-comparison-note">{plan.historical_evidence.comparison_note}</div>
                  </div>
                )}
              </>
            )}
            <div className={`historical-guard ${plan.historical_evidence.historical_guard.status}`}>
              <strong>{plan.historical_evidence.historical_guard.status === "over_observed_limits"
                ? "관측 손실 기준 초과" : plan.historical_evidence.historical_guard.status === "within_observed_history"
                  ? "과거 관측 구간 안" : "큰 비중 판단 근거 부족"}</strong>
              <span>{plan.historical_evidence.historical_guard.message}</span>
              {plan.historical_evidence.historical_guard.observed_loss_amount_krw !== null && (
                <b>투자 가능 자산 기준 관측 평가손실 {formatWon(plan.historical_evidence.historical_guard.observed_loss_amount_krw)}</b>
              )}
            </div>
            {plan.historical_evidence.quality_issues.map((issue) => (
              <div className="surface-note warning-note" key={issue} style={{ marginTop: 8 }}>
                <span className="surface-note-dot" /><span>{issue}</span>
              </div>
            ))}
            <div className="evidence-upload">
              <div className="field">
                <label htmlFor="evidence-source">데이터 출처 이름</label>
                <input id="evidence-source" value={evidenceSource} placeholder="예: 공식 펀드 월별 총수익 자료"
                  onChange={(event) => setEvidenceSource(event.target.value)} />
              </div>
              <div className="field evidence-source-url">
                <label htmlFor="evidence-source-url">원자료 웹 출처</label>
                <input id="evidence-source-url" type="url" value={evidenceSourceUrl}
                  placeholder="https://… 월별 총수익률을 다시 확인할 수 있는 페이지"
                  onChange={(event) => setEvidenceSourceUrl(event.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="evidence-kind">자료 성격</label>
                <select id="evidence-kind" value={evidenceKind}
                  onChange={(event) => setEvidenceKind(event.target.value as "" | "observed" | "hypothetical")}>
                  <option value="">직접 선택</option>
                  <option value="observed">실제 공개·기록된 월별 자료</option>
                  <option value="hypothetical">합성·가정·모델 자료</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="evidence-currency">수익률 통화</label>
                <select id="evidence-currency" value={evidenceCurrency}
                  onChange={(event) => setEvidenceCurrency(event.target.value as "KRW" | "USD")}>
                  <option value="KRW">KRW · 환율 포함 원화 수익률</option>
                  <option value="USD">USD · 원화 환율 미포함</option>
                </select>
              </div>
              <div className="field evidence-file">
                <label htmlFor="evidence-file">월별 총수익률 CSV</label>
                <input ref={evidenceFileInput} id="evidence-file" type="file" accept=".csv,text/csv"
                  onChange={(event) => setEvidenceFile(event.target.files?.[0] ?? null)} />
              </div>
            </div>
            {evidenceKind === "observed" && (
              <div className="evidence-asset-sources">
                <div className="stability-title">
                  <strong>자산군별 관측 시계열 출처</strong>
                  <span>각 열이 어떤 공개 시계열에서 왔는지 기록</span>
                </div>
                {ASSET_ORDER.map((asset) => (
                  <div className="evidence-asset-source-row" key={asset}>
                    <strong>{ASSET_LABEL[asset]}</strong>
                    <label>
                      <span>시계열 이름</span>
                      <input value={evidenceAssetSources[asset].series_name}
                        placeholder={`${ASSET_LABEL[asset]} 월별 총수익 시계열`}
                        onChange={(event) => setEvidenceAssetSources((current) => ({
                          ...current,
                          [asset]: { ...current[asset], series_name: event.target.value },
                        }))} />
                    </label>
                    <label>
                      <span>공개 HTTPS 출처</span>
                      <input type="url" value={evidenceAssetSources[asset].source_url}
                        placeholder="https://…"
                        onChange={(event) => setEvidenceAssetSources((current) => ({
                          ...current,
                          [asset]: { ...current[asset], source_url: event.target.value },
                        }))} />
                    </label>
                    <label>
                      <span>원본 스냅샷 CSV</span>
                      <input key={`${asset}-${evidenceAssetFileVersion}`} type="file" accept=".csv,text/csv"
                        onChange={(event) => setEvidenceAssetFiles((current) => ({
                          ...current,
                          [asset]: event.target.files?.[0] ?? null,
                        }))} />
                    </label>
                  </div>
                ))}
                <div className="evidence-asset-source-row">
                  <strong>시장 신호 · VT</strong>
                  <label>
                    <span>가격 시계열 이름</span>
                    <input value={evidenceMarketSignalName}
                      placeholder="VT 월말 종가 시계열"
                      onChange={(event) => setEvidenceMarketSignalName(event.target.value)} />
                  </label>
                  <label>
                    <span>공개 HTTPS 출처</span>
                    <input type="url" value={evidenceMarketSignalUrl} placeholder="https://…"
                      onChange={(event) => setEvidenceMarketSignalUrl(event.target.value)} />
                  </label>
                  <label>
                    <span>월말 가격 CSV</span>
                    <input key={`market-signal-${evidenceAssetFileVersion}`} type="file"
                      accept=".csv,text/csv"
                      onChange={(event) => setEvidenceMarketSignalFile(event.target.files?.[0] ?? null)} />
                  </label>
                </div>
                <div className="hint">
                  원본 스냅샷 형식: month,total_return · 서버가 네 스냅샷의 월과 값을 결합 CSV의 각 열과 전부 대조합니다.
                  시장 신호 형식: month,close · 실제 운용과 같은 VT 월말 가격을 사용하며 총수익 CSV와 월 목록이 같아야 합니다.
                  웹페이지에서 직접 내려받은 파일인지까지 인증하지는 않습니다.
                </div>
              </div>
            )}
            <label className="portfolio-check">
              <input type="checkbox" checked={evidenceConfirmed}
                onChange={(event) => setEvidenceConfirmed(event.target.checked)} />
              <span>이 자료는 가격 등락뿐 아니라 배당·이자·분배금 재투자를 포함한 월별 총수익률입니다.</span>
            </label>
            <div className="hint" style={{ marginTop: 8 }}>
              CSV 형식: month,equity,bond,gold,cash · 월은 YYYY-MM, 수익률은 1.2 또는 -3.4처럼 % 단위
            </div>
            <div className="surface-note warning-note" style={{ marginTop: 8 }}>
              <span className="surface-note-dot" /><span>합성자료는 계산 연습에만 사용합니다. 큰 비중 검토에는 실제 관측자료 구분, 네 자산군의 공개 HTTPS 출처와 원본 스냅샷, 실제 운용과 같은 VT 월말 가격 신호, 결합 CSV 전수 일치, 전체 출처 묶음 지문, 최소 변동 형태가 모두 필요합니다.</span>
            </div>
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button className="btn" disabled={working || !evidenceFile || !evidenceSource.trim() || !evidenceKind || !evidenceConfirmed || !evidenceAssetSourcesComplete}
                onClick={saveEvidence}>CSV 검증하고 저장</button>
              {plan.historical_evidence.status !== "missing" && (
                <>
                  <button className="btn btn-secondary" disabled={working} onClick={exportEvidence}>검증 묶음 내보내기</button>
                  <button className="btn btn-secondary" disabled={working} onClick={clearEvidence}>검증 데이터 지우기</button>
                </>
              )}
            </div>
            <div className="hint" style={{ marginTop: 10 }}>{plan.historical_evidence.methodology_note}</div>
          </div>

          <div className="card">
            <div className="card-title">
              <span>최종 목표비중</span>
              <span className={`badge ${plan.market_regime.regime === "risk_off" ? "warning" : "neutral"}`}>
                시장 {REGIME_LABEL[plan.market_regime.regime]}
              </span>
            </div>
            <AllocationTable plan={plan} />
            <div className="surface-note" style={{ marginTop: 18 }}>
              <span className="surface-note-dot" />
              <span>{plan.market_regime.reason} {plan.market_regime.data_as_of && `(기준 ${plan.market_regime.data_as_of})`}</span>
            </div>
            <div className="hint" style={{ marginTop: 10 }}>{plan.market_regime.policy_note}</div>
            {plan.market_regime.cache_metadata && (
              <div className="hint" style={{ marginTop: 6 }}
                title={`전체 레코드 SHA-256 ${plan.market_regime.cache_metadata.record_sha256}\n캔들 SHA-256 ${plan.market_regime.cache_metadata.candles_sha256}`}>
                무결성 확인 캐시 {plan.market_regime.cache_metadata.symbol}·{plan.market_regime.cache_metadata.interval}
                {" · "}{plan.market_regime.cache_metadata.candle_count}개
                {" · 저장 "}{new Date(plan.market_regime.cache_metadata.fetched_at).toLocaleString("ko-KR")}
                {" · 토스 API 수집 표식"}
                {" · 전체 SHA-256 "}{plan.market_regime.cache_metadata.record_sha256.slice(0, 12)}…
                {" · 원자료 인증 아님"}
              </div>
            )}
            {plan.market_regime.evidence.length > 0 && (
              <div className="regime-evidence">
                {plan.market_regime.evidence.map((row) => (
                  <span key={row.month}>{row.month} · 종가 {row.close.toFixed(2)} / 10개월선 {row.sma_10m.toFixed(2)}</span>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-title">
              <span>분기 리밸런싱</span>
              <span className={`badge ${plan.review.is_due ? "accent" : "neutral"}`}>
                {plan.review.is_due ? "점검할 때예요" : `다음 점검 ${plan.review.next_review_date}`}
              </span>
            </div>
            <label className="portfolio-check compact">
              <input type="checkbox" checked={includeAccount}
                onChange={(e) => setIncludeAccount(e.target.checked)} />
              <span>토스 계좌를 포함해 현재 비중과 참고금액 계산</span>
            </label>
            <div className="btn-row" style={{ margin: "14px 0" }}>
              <button className="btn btn-secondary" disabled={working} onClick={() => {
                setWorking(true); setError(null)
                loadPlan(includeAccount).catch((e) => setError(message(e))).finally(() => setWorking(false))
              }}>현재 상태 다시 계산</button>
            </div>
            <div className="adherence-box">
              <strong>현재 정책 이행 기록 {plan.adherence.completed_reviews}회</strong>
              <span>연속 분기 {plan.adherence.quarterly_streak}회</span>
              <p>{plan.adherence.message}</p>
              {plan.adherence.record_integrity_required && (
                <small className={plan.adherence.record_integrity_error_records > 0 ? "warning-text" : undefined}>
                  점검 레코드 SHA-256 {plan.adherence.record_integrity_verified_records}/
                  {plan.adherence.record_integrity_checked_records}건 확인
                  {plan.adherence.record_integrity_error_records > 0
                    ? ` · 불일치 ${plan.adherence.record_integrity_error_records}건`
                    : ""}
                  {" · "}{plan.adherence.record_integrity_boundary}
                </small>
              )}
              {plan.adherence.excluded_policy_reviews > 0 && (
                <small>이전 정책 기록 {plan.adherence.excluded_policy_reviews}회는 감사 이력으로만 보관</small>
              )}
            </div>
            {plan.review.is_due && (
              <div className="review-checklist">
                <strong>{needsPolicyBaseline ? "현재 정책 시작 기준점" : "이번 분기 기록"}</strong>
                {needsPolicyBaseline && (
                  <p className="hint">오늘 기록은 분기 준수 횟수에 포함하지 않아요. 이후 한 분기를 실제로 지킨 뒤부터 집계합니다.</p>
                )}
                <label><input type="checkbox" checked={reviewChecks.no_impulse_trades}
                  onChange={(e) => setReviewChecks({ ...reviewChecks, no_impulse_trades: e.target.checked })} />
                  {needsPolicyBaseline ? "충동매매 금지 규칙을 확인했어요." : "정해진 조건 밖에서 충동 매매하지 않았어요."}</label>
                <label><input type="checkbox" checked={reviewChecks.protected_funds_untouched}
                  onChange={(e) => setReviewChecks({ ...reviewChecks, protected_funds_untouched: e.target.checked })} />
                  {needsPolicyBaseline ? "비상금과 3년 내 사용할 돈의 분리 상태를 확인했어요." : "비상금과 3년 내 사용할 돈을 투자하지 않았어요."}</label>
                <label><input type="checkbox" checked={reviewChecks.allocation_based_decisions}
                  onChange={(e) => setReviewChecks({ ...reviewChecks, allocation_based_decisions: e.target.checked })} />
                  {needsPolicyBaseline ? "뉴스가 아니라 목표비중으로 판단할 계획을 확인했어요." : "뉴스가 아니라 목표비중을 기준으로 판단했어요."}</label>
                <button className="btn" disabled={working || (needsPolicyBaseline && !allReviewChecksPassed)} onClick={completeReview}>
                  {needsPolicyBaseline ? "현재 정책 시작점 저장" : allReviewChecksPassed ? "규칙 준수로 기록" : "이탈 포함해 기록"}
                </button>
              </div>
            )}

            {!plan.account && <div className="empty">계좌를 제외한 목표 포트폴리오만 보고 있어요.</div>}
            {plan.account && !plan.account.connected && (
              <div className="surface-note"><span className="surface-note-dot" /><span>
                토스 계좌를 연결하지 못했어요. 목표비중은 그대로 사용할 수 있어요.<br />{plan.account.error}
              </span></div>
            )}
            {!plan.account?.connected && plan.account_pilot_loss_guard.blocks_amounts && (
              <div className="surface-note warning-note" style={{ marginTop: 8 }}>
                <span className="surface-note-dot" />
                <span>
                  <strong>파일럿 누적 손실 기준:</strong> {plan.account_pilot_loss_guard.message}
                  <small style={{ display: "block", marginTop: 4 }}>
                    계좌 조회를 생략하거나 연결하지 못해도 저장된 현재 정책 손실 기록은 월 적립금과
                    신규 진입 참고금액을 계속 잠급니다.
                  </small>
                </span>
              </div>
            )}
            {plan.account?.connected && (
              <>
                <div className="hint" style={{ marginBottom: 10 }}>
                  분석 대상 총액 {formatWon(plan.account.total_value_krw)} · 한 자산군이라도 5%p 이상 벗어나면 전체 목표 차이를 계산
                </div>
                {plan.account.rebalance_sequence && (
                  <div className={`surface-note ${plan.account.rebalance_sequence.status === "blocked" ? "warning-note" : ""}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span><strong>현금 우선 순서:</strong> {plan.account.rebalance_sequence.message}</span>
                  </div>
                )}
                {plan.account.holdings_api_scope_note && (
                  <div className={`surface-note ${plan.account.holdings_api_scope_confirmed ? "" : "warning-note"}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>토스 보유자산 API 범위:</strong> {plan.account.holdings_api_scope_note}
                      {!plan.account.holdings_api_scope_confirmed && (
                        <small style={{ display: "block", marginTop: 4 }}>
                          프로필 다시 평가에서 계좌 상품 범위를 확인하기 전에는 참고금액과 실계좌 관찰을 중지합니다.
                        </small>
                      )}
                    </span>
                  </div>
                )}
                {plan.account.scope_guard && (
                  <div className={`surface-note ${plan.account.scope_guard.can_use_account_amounts ? "" : "warning-note"}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span><strong>계좌 분석 범위:</strong> {plan.account.scope_guard.message}</span>
                  </div>
                )}
                {plan.account.cash_continuity_guard && (
                  <div className={`surface-note ${plan.account.cash_continuity_guard.blocks_amounts ? "warning-note" : ""}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>마지막 관찰 뒤 현금 증가:</strong> {plan.account.cash_continuity_guard.message}
                      {plan.account.cash_continuity_guard.maximum_continuity_preserving_increase_krw !== null && (
                        <small style={{ display: "block", marginTop: 4 }}>
                          새 관찰 전 현금 순증가 한도 {formatWon(plan.account.cash_continuity_guard.maximum_continuity_preserving_increase_krw)}
                          {" · "}{plan.account.cash_continuity_guard.maximum_increase_pct.toFixed(0)}% 미만
                        </small>
                      )}
                    </span>
                  </div>
                )}
                {plan.account.scale_continuity_guard && (
                  <div className={`surface-note ${plan.account.scale_continuity_guard.blocks_amounts ? "warning-note" : ""}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>마지막 관찰 뒤 계좌 규모:</strong> {plan.account.scale_continuity_guard.message}
                      {plan.account.scale_continuity_guard.maximum_continuity_preserving_total_increase_krw !== null && (
                        <small style={{ display: "block", marginTop: 4 }}>
                          새 관찰 전 계좌 총액 순증가 한도 {formatWon(plan.account.scale_continuity_guard.maximum_continuity_preserving_total_increase_krw)}
                          {" · "}{plan.account.scale_continuity_guard.maximum_increase_pct.toFixed(0)}% 미만
                        </small>
                      )}
                    </span>
                  </div>
                )}
                {plan.account.interim_loss_guard && (
                  <div className={`surface-note ${plan.account.interim_loss_guard.blocks_amounts ? "warning-note" : ""}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>월 관찰 사이 계좌 감소:</strong> {plan.account.interim_loss_guard.message}
                      {plan.account.interim_loss_guard.applied_loss_ceiling_pct !== null && (
                        <small style={{ display: "block", marginTop: 4 }}>
                          감소 {formatWon(plan.account.interim_loss_guard.interim_decrease_krw ?? 0)}
                          {" · 적용 비율 "}{plan.account.interim_loss_guard.applied_loss_ceiling_pct.toFixed(1)}%
                          {plan.account.interim_loss_guard.loss_budget_krw !== null
                            ? ` · 원화 예산 ${formatWon(plan.account.interim_loss_guard.loss_budget_krw)}` : ""}
                        </small>
                      )}
                    </span>
                  </div>
                )}
                {plan.account.account_pilot_loss_guard && (
                  <div className={`surface-note ${plan.account.account_pilot_loss_guard.blocks_amounts ? "warning-note" : ""}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>파일럿 누적 손실 기준:</strong> {plan.account.account_pilot_loss_guard.message}
                      {plan.account.account_pilot_loss_guard.loss_breach_drawdown_pct !== null
                        && plan.account.account_pilot_loss_guard.loss_breach_ceiling_pct !== null && (
                        <small style={{ display: "block", marginTop: 4 }}>
                          확인 낙폭 {plan.account.account_pilot_loss_guard.loss_breach_drawdown_pct.toFixed(1)}%
                          {" · 적용 기준 "}{plan.account.account_pilot_loss_guard.loss_breach_ceiling_pct.toFixed(1)}%
                        </small>
                      )}
                    </span>
                  </div>
                )}
                {plan.account.valuation_reconciliation && (
                  <div className={`surface-note ${plan.account.valuation_reconciliation.within_tolerance ? "" : "warning-note"}`}
                    style={{ marginBottom: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>계좌 평가액 대조:</strong> {plan.account.valuation_reconciliation.message}
                      <small style={{ display: "block", marginTop: 4 }}>
                        종목별 시장 평가액을 환율 적용 전에 통화별 합계와 대조 · 허용 오차 {plan.account.valuation_reconciliation.tolerance_pct}%
                      </small>
                    </span>
                  </div>
                )}
                {plan.account.loss_guard && (
                  <div className={`surface-note ${plan.account.loss_guard.status === "within_limits" ? "" : "warning-note"}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span><strong>연결 계좌 고정 충격 재검사:</strong> {plan.account.loss_guard.message}</span>
                  </div>
                )}
                {plan.account.reference_loss_guard && (
                  <div className={`surface-note ${plan.account.reference_loss_guard.within_limit ? "" : "warning-note"}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>연결 계좌 복합 손실 재검사:</strong> {plan.account.reference_loss_guard.message}
                      <small style={{ display: "block", marginTop: 4 }}>{plan.account.reference_loss_guard.method_boundary}</small>
                    </span>
                  </div>
                )}
                {plan.account.current_loss_guard && (
                  <div className={`surface-note ${plan.account.current_loss_guard.within_limit ? "" : "warning-note"}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>현재 미실현 손실:</strong> {plan.account.current_loss_guard.message}
                      <small style={{ display: "block", marginTop: 4 }}>
                        손익 대조: {plan.account.current_loss_guard.profit_loss_reconciliation.message}
                      </small>
                      <small style={{ display: "block", marginTop: 4 }}>{plan.account.current_loss_guard.method_boundary}</small>
                    </span>
                  </div>
                )}
                {plan.account.concentration_guard && (
                  <div className={`surface-note ${plan.account.concentration_guard.within_limit ? "" : "warning-note"}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span><strong>개별 종목 집중도:</strong> {plan.account.concentration_guard.message}</span>
                  </div>
                )}
                {plan.account.instrument_eligibility_guard && (
                  <div className={`surface-note ${plan.account.instrument_eligibility_guard.within_limit ? "" : "warning-note"}`}
                    style={{ marginBottom: 10 }}>
                    <span className="surface-note-dot" />
                    <span><strong>보유상품 적격성:</strong> {plan.account.instrument_eligibility_guard.message}
                      <small style={{ display: "block", marginTop: 4 }}>
                        레지스트리 밖 위성자산 합계 {plan.account.instrument_eligibility_guard.satellite_total_pct.toFixed(1)}%
                        {" / 한도 "}{plan.account.instrument_eligibility_guard.satellite_limit_pct.toFixed(1)}%
                      </small>
                    </span>
                  </div>
                )}
                <div id="account-pilot" className={`account-pilot ${plan.account_pilot.status}`}>
                  <div className="account-pilot-head">
                    <div>
                      <strong>실계좌 월별 파일럿</strong>
                      <span title={plan.operating_policy.account_pilot_policy_fingerprint}>
                        평가액과 외부 입·출금을 분리한 개인 관찰 · 기준 {plan.operating_policy.account_pilot_policy_fingerprint.slice(-8)}
                      </span>
                    </div>
                    <span className={`badge ${plan.account_pilot.status === "sufficient" ? "accent" : "neutral"}`}>
                      {ACCOUNT_PILOT_LABEL[plan.account_pilot.status]}
                    </span>
                  </div>
                  <div className="account-pilot-metrics">
                    <span><small>연속 유효 구간</small><b>{plan.account_pilot.current_interval_streak}/{plan.account_pilot.required_intervals}</b></span>
                    <span><small>누적 추정 수익률</small><b>{formatReturnPct(plan.account_pilot.cumulative_return_pct)}</b></span>
                    <span><small>관찰 끝점 최대낙폭</small><b>{formatReturnPct(plan.account_pilot.max_drawdown_pct === null ? null : -plan.account_pilot.max_drawdown_pct)}</b></span>
                    <span><small>최신 목표 차이</small><b>{plan.account_pilot.latest_max_deviation_pct === null
                      ? "—" : `${plan.account_pilot.latest_max_deviation_pct.toFixed(1)}%p`}</b></span>
                  </div>
                  <div className="progress-track" role="progressbar"
                    aria-label={`실계좌 파일럿 ${plan.account_pilot.current_interval_streak}개월`}
                    aria-valuemin={0} aria-valuemax={plan.account_pilot.required_intervals}
                    aria-valuenow={plan.account_pilot.current_interval_streak}>
                    <span style={{ width: `${Math.min(plan.account_pilot.current_interval_streak / plan.account_pilot.required_intervals * 100, 100)}%` }} />
                  </div>
                  <p>{plan.account_pilot.message}</p>
                  <div className={`surface-note ${
                    plan.account_pilot.record_integrity_error_records > 0
                    || plan.account_pilot.cash_flow_valuation_integrity_error_records > 0
                    || plan.account_pilot.observation_store_integrity.status === "legacy_audit_only"
                    || plan.account_pilot.cash_flow_valuation_store_integrity.status === "legacy_audit_only"
                      ? "warning-note" : ""
                  }`} style={{ marginTop: 8 }}>
                    <span className="surface-note-dot" />
                    <span>
                      <strong>서버 관찰 체크섬:</strong>{" "}
                      {plan.account_pilot.record_integrity_verified_records}/
                      {plan.account_pilot.record_integrity_checked_records}건 확인
                      {plan.account_pilot.record_integrity_error_records > 0
                        ? ` · 불일치 ${plan.account_pilot.record_integrity_error_records}건`
                        : ""}
                      <small style={{ display: "block", marginTop: 4 }}>
                        {plan.account_pilot.record_integrity_boundary}
                      </small>
                      <small style={{ display: "block", marginTop: 4 }}
                        title={plan.account_pilot.observation_store_integrity.record_sha256 ?? undefined}>
                        목록 전체: {plan.account_pilot.observation_store_integrity.status === "sealed"
                          ? `${plan.account_pilot.observation_store_integrity.record_count}건 봉인 · SHA-256 ${plan.account_pilot.observation_store_integrity.record_sha256?.slice(0, 12)}…`
                          : plan.account_pilot.observation_store_integrity.status === "legacy_audit_only"
                            ? "이전 정책 감사자료 · 다음 정상 기록 때 전체 봉인"
                            : "저장된 관찰 없음"}
                      </small>
                      <small style={{ display: "block", marginTop: 4 }}>
                        입·출금 직전 평가: {plan.account_pilot.cash_flow_valuation_integrity_verified_records}/
                        {plan.account_pilot.cash_flow_valuation_integrity_checked_records}건 확인
                        {plan.account_pilot.cash_flow_valuation_integrity_error_records > 0
                          ? ` · 불일치 ${plan.account_pilot.cash_flow_valuation_integrity_error_records}건`
                          : ""}
                      </small>
                      <small style={{ display: "block", marginTop: 4 }}
                        title={plan.account_pilot.cash_flow_valuation_store_integrity.record_sha256 ?? undefined}>
                        평가 목록 전체: {plan.account_pilot.cash_flow_valuation_store_integrity.status === "sealed"
                          ? `${plan.account_pilot.cash_flow_valuation_store_integrity.record_count}건 봉인 · SHA-256 ${plan.account_pilot.cash_flow_valuation_store_integrity.record_sha256?.slice(0, 12)}…`
                          : plan.account_pilot.cash_flow_valuation_store_integrity.status === "legacy_audit_only"
                            ? "이전 정책 감사자료 · 다음 정상 평가 때 전체 봉인"
                            : "저장된 평가 없음"}
                      </small>
                      <small style={{ display: "block", marginTop: 4 }}>
                        {plan.account_pilot.cash_flow_valuation_integrity_boundary}
                      </small>
                    </span>
                  </div>
                  {plan.account_pilot.latest_recorded_at && (
                    <small className="hint">
                      마지막 {plan.account_pilot.latest_recorded_at.slice(0, 10)}
                      {plan.account_pilot.latest_total_value_krw !== null
                        ? ` · 평가액 ${formatWon(plan.account_pilot.latest_total_value_krw)}` : ""}
                      {" · 다음 기록 "}{plan.account_pilot.earliest_next_observation_date}–{plan.account_pilot.observation_due_date}
                    </small>
                  )}
                  {plan.account_pilot.effective_loss_ceiling_pct !== null && (
                    <small className="hint account-pilot-limit">
                      적용 손실 기준 {plan.account_pilot.effective_loss_ceiling_pct.toFixed(1)}%
                      {plan.account_pilot.loss_budget_ceiling_pct !== null
                        ? ` · 원화 손실예산÷투자 가능 자산 ${plan.account_pilot.loss_budget_ceiling_pct.toFixed(1)}%`
                        : ""}
                    </small>
                  )}
                  {plan.account_pilot.latest_instrument_eligibility_within_policy === false && (
                    <div className="surface-note warning-note">
                      <span className="surface-note-dot" />
                      <span>
                        이 관찰은 상품 적격성 미통과로 준수 월수에서 제외됩니다.
                        {plan.account_pilot.latest_restricted_instruments.length > 0
                          ? ` 대상 ${plan.account_pilot.latest_restricted_instruments.map((item) => item.symbol).join(", ")}.`
                          : ""}
                      </span>
                    </div>
                  )}
                  {plan.account_pilot.current_policy_loss_breach && (
                    <div className="surface-note warning-note" style={{ marginTop: 8 }}>
                      <span className="surface-note-dot" />
                      <span>
                        같은 정책에서 계산 가능한 실계좌 손실 기준 초과는 관찰 공백·비중 이탈이나 이후
                        허용손실·손실예산 상향으로 지워지지 않습니다.
                        {plan.account_pilot.loss_breach_drawdown_pct !== null
                          && plan.account_pilot.loss_breach_ceiling_pct !== null
                          ? ` 확인 낙폭 ${plan.account_pilot.loss_breach_drawdown_pct.toFixed(1)}% · 당시와 현재 중 엄격한 기준 ${plan.account_pilot.loss_breach_ceiling_pct.toFixed(1)}%.`
                          : ""}
                        {plan.account_pilot.loss_breach_period_from && plan.account_pilot.loss_breach_period_to
                          ? ` 위반 구간 ${plan.account_pilot.loss_breach_period_from}–${plan.account_pilot.loss_breach_period_to}.`
                          : ""}
                      </span>
                    </div>
                  )}
                  {plan.account_pilot.prior_policy_loss_breach && (
                    <div className="surface-note warning-note" style={{ marginTop: 8 }}>
                      <span className="surface-note-dot" />
                      <span>
                        <strong>이전 정책 손실 경험:</strong>{" "}
                        {plan.account_pilot.prior_policy_loss_experience_note}
                        {plan.account_pilot.prior_policy_worst_breach_fingerprint
                          ? ` 정책 기록 ${plan.account_pilot.prior_policy_worst_breach_fingerprint.slice(-8)}.`
                          : ""}
                        {plan.account_pilot.prior_policy_worst_breach_amendment_count > 0
                          ? ` 입·출금 정정 ${plan.account_pilot.prior_policy_worst_breach_amendment_count}회.`
                          : ""}
                        {plan.account_pilot.prior_policy_worst_breach_recorded_at && (
                          <button type="button" className="btn btn-secondary" disabled={working}
                            style={{ display: "block", marginTop: 8 }}
                            onClick={() => openObservationCorrection(
                              plan.account_pilot.prior_policy_worst_breach_recorded_at as string,
                              plan.account_pilot.prior_policy_worst_breach_external_cash_flows,
                              "이전 정책 손실 경고의 종료 관찰",
                            )}>해당 입·출금 감사정정</button>
                        )}
                      </span>
                    </div>
                  )}
                  {plan.account_pilot.superseded_loss_breach && (
                    <div className={`surface-note ${
                      plan.account_pilot.current_policy_loss_amendment_recheck_required
                        || plan.account_pilot.current_policy_loss_amendment_integrity_blocked
                        ? "warning-note" : ""
                    }`} style={{ marginTop: 8 }}>
                      <span className="surface-note-dot" />
                      <span>
                        <strong>정정 전 손실 계산 감사:</strong>{" "}
                        {plan.account_pilot.superseded_loss_breach_note}
                        {plan.account_pilot.current_policy_superseded_loss_breach && (
                          <small style={{ display: "block", marginTop: 4 }}>
                            {plan.account_pilot.current_policy_loss_amendment_note}
                          </small>
                        )}
                      </span>
                    </div>
                  )}
                  <small className="hint account-pilot-limit">
                    최대낙폭은 기록한 계좌 평가 끝점만 연결한 값입니다. 두 기록 사이의 장중·일중
                    저점은 포착하지 못하므로 실제 낙폭은 더 클 수 있어요.
                  </small>
                  {plan.account_pilot.qualified_policy_segments > 1
                    && plan.account_pilot.current_streak_max_drawdown_pct !== null && (
                    <small className="hint account-pilot-limit">
                      현재 연속 구간 최대낙폭 {formatReturnPct(-plan.account_pilot.current_streak_max_drawdown_pct)}
                      {` · 정책 준수 구간 묶음 ${plan.account_pilot.qualified_policy_segments}개, 위 값은 별도 실계좌 손실감시 기준`}
                    </small>
                  )}
                  {plan.account_pilot.loss_surveillance_intervals
                    > plan.account_pilot.measurement_qualified_intervals && (
                    <small className="hint account-pilot-limit">
                      정책 준수 성과 {plan.account_pilot.measurement_qualified_intervals}구간과 별도로,
                      목표비중 이탈·상품 부적격 구간을 포함한 손실감시 {plan.account_pilot.loss_surveillance_intervals}구간을 보존해요.
                    </small>
                  )}
                  {plan.account_pilot.latest_gross_cash_flow_pct !== null && (
                    <small className="hint account-pilot-limit">
                      최근 구간 외부 입·출금 절대액 {plan.account_pilot.latest_gross_cash_flow_pct.toFixed(1)}%
                      {` · ${plan.account_pilot.large_cash_flow_pct.toFixed(1)}%부터 현금흐름 시점 재평가 필요`}
                    </small>
                  )}
                  {plan.account_pilot.latest_cash_flow_time_valued && (
                    <small className="hint account-pilot-limit">
                      최근 큰 현금흐름 {plan.account_pilot.latest_cash_flow_valuation_count}건은
                      서버가 직전에 조회한 평가액으로 하위기간 수익률과 손실감시에 연결했어요.
                      큰 비중 준비용 연속 횟수는 새 계좌 규모에서 다시 시작합니다.
                    </small>
                  )}
                  {plan.account_pilot.current_policy_observations > 0
                    && !["stale", "invalid"].includes(plan.account_pilot.status) && (
                    <div className="account-pilot-form account-pilot-cash-flow-valuation">
                      <div className="account-pilot-form-title">
                        <strong>큰 입·출금 직전 계좌 평가</strong>
                      </div>
                      <span className="hint">
                        이번 관찰 구간의 입·출금 절대액 합계가 시작 평가액의 {plan.account_pilot.large_cash_flow_pct.toFixed(1)}%
                        이상일 수 있다면, 돈을 옮기기 직전에 오늘의 예정금액을 입력하세요. 계좌만 조회하며 이체·주문은 하지 않습니다.
                      </span>
                      <input type="number" step={10000} value={cashFlowValuationAmount} disabled={working}
                        aria-label="오늘 예정 입출금액" placeholder="+입금 / -출금 예정액"
                        onChange={(event) => setCashFlowValuationAmount(event.target.value)} />
                      <label className="portfolio-check compact">
                        <input type="checkbox" checked={cashFlowValuationConfirmed} disabled={working}
                          onChange={(event) => setCashFlowValuationConfirmed(event.target.checked)} />
                        <span>평가 직후 오늘 같은 금액을 외부에서 넣거나 뺄 예정이며, 이 버튼이 이체를 실행하지 않음을 이해했어요.</span>
                      </label>
                      <button type="button" className="btn btn-secondary"
                        disabled={working || !cashFlowValuationConfirmed || !cashFlowValuationAmount
                          || !(plan.account?.holdings_api_scope_confirmed ?? false)}
                        onClick={recordCashFlowValuation}>입·출금 직전 평가액 기록</button>
                      {plan.account_pilot.pending_cash_flow_valuations.length > 0 && (
                        <div className="hint">
                          연결 대기 {plan.account_pilot.pending_cash_flow_valuations.length}건
                          {plan.account_pilot.superseded_cash_flow_valuation_records > 0
                            ? ` · 더 최근 평가로 대체된 감사기록 ${plan.account_pilot.superseded_cash_flow_valuation_records}건`
                            : ""}
                          {plan.account_pilot.pending_cash_flow_valuations.slice(0, 3).map((item) => (
                            <span key={item.valuation_id} style={{ display: "block" }}>
                              {item.expected_occurrence_on} {formatWon(item.expected_amount_krw)} · 직전 계좌 {formatWon(item.total_value_krw)}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  {plan.account_pilot.current_policy_observations > 1 && !correctionOpen && (
                    <div className="account-pilot-correction-trigger">
                      <small className="hint">
                        최근 관찰 입·출금 정정 {plan.account_pilot.latest_amendment_count}회 · 이전 값과 사유 보존
                      </small>
                      <button type="button" className="btn btn-secondary" disabled={working}
                        onClick={openLatestObservationCorrection}>최근 입·출금 정정</button>
                    </div>
                  )}
                  {correctionOpen && correctionTargetRecordedAt && (
                    <div className="account-pilot-form account-pilot-correction">
                      <div className="account-pilot-form-title">
                        <strong>{correctionTargetLabel}의 외부 입·출금 정정</strong>
                        <button type="button" className="btn btn-secondary" disabled={working}
                          onClick={() => setCorrectionCashFlows((rows) => [
                            ...rows, { occurred_on: localDateIso(), amount_krw: "" },
                          ])}>입·출금 추가</button>
                      </div>
                      <span className="hint">
                        {correctionTargetRecordedAt.slice(0, 10)} 계좌 평가액·자산비중·당시 손실기준은 바뀌지 않습니다.
                        정정 전·후 값과 사유는 비공개 감사이력에 남습니다.
                      </span>
                      {correctionCashFlows.length === 0 && (
                        <span className="hint">외부 입·출금이 없었던 것으로 정정하려면 빈 목록을 유지하세요.</span>
                      )}
                      {correctionCashFlows.map((row, index) => (
                        <div className="account-cash-flow-row" key={`correction-${index}-${row.occurred_on}`}>
                          <input type="date" aria-label={`정정 ${index + 1}번째 입출금일`}
                            value={row.occurred_on} disabled={working}
                            onChange={(event) => setCorrectionCashFlows((rows) => rows.map((item, rowIndex) => (
                              rowIndex === index ? { ...item, occurred_on: event.target.value } : item
                            )))} />
                          <input type="number" step={10000} aria-label={`정정 ${index + 1}번째 입출금액`}
                            placeholder="+입금 / -출금" value={row.amount_krw} disabled={working}
                            onChange={(event) => setCorrectionCashFlows((rows) => rows.map((item, rowIndex) => (
                              rowIndex === index ? { ...item, amount_krw: event.target.value } : item
                            )))} />
                          <button type="button" className="btn btn-secondary" disabled={working}
                            onClick={() => setCorrectionCashFlows((rows) => rows.filter((_, rowIndex) => rowIndex !== index))}>삭제</button>
                        </div>
                      ))}
                      <input value={correctionReason} maxLength={200} disabled={working}
                        placeholder="필수 · 정정 사유"
                        onChange={(event) => setCorrectionReason(event.target.value)} />
                      <label className="portfolio-check compact">
                        <input type="checkbox" checked={correctionConfirmed} disabled={working}
                          onChange={(event) => setCorrectionConfirmed(event.target.checked)} />
                        <span>해당 구간의 모든 외부 입·출금을 다시 확인했고, 계좌 평가액·비중·손실기준은 수정되지 않음을 이해했어요.</span>
                      </label>
                      <div className="btn-row">
                        <button className="btn" disabled={working || !correctionConfirmed || !correctionReason.trim()}
                          onClick={correctObservation}>감사이력과 함께 정정</button>
                        <button type="button" className="btn btn-secondary" disabled={working}
                          onClick={closeObservationCorrection}>취소</button>
                      </div>
                    </div>
                  )}
                  <div className="account-pilot-form">
                    {plan.account_pilot.status !== "baseline_needed" && (
                      <>
                        <div className="account-pilot-form-title">
                          <strong>이전 관찰 후 외부 입·출금</strong>
                          <button type="button" className="btn btn-secondary" disabled={working}
                            onClick={() => setObservationCashFlows((rows) => [
                              ...rows, { occurred_on: localDateIso(), amount_krw: "" },
                            ])}>입·출금 추가</button>
                        </div>
                        {observationCashFlows.length === 0 && (
                          <span className="hint">외부에서 넣거나 뺀 돈이 없었다면 추가하지 않아도 됩니다.</span>
                        )}
                        {observationCashFlows.map((row, index) => (
                          <div className="account-cash-flow-row" key={`${index}-${row.occurred_on}`}>
                            <input type="date" aria-label={`${index + 1}번째 입출금일`}
                              value={row.occurred_on} disabled={working}
                              onChange={(event) => setObservationCashFlows((rows) => rows.map((item, rowIndex) => (
                                rowIndex === index ? { ...item, occurred_on: event.target.value } : item
                              )))} />
                            <input type="number" step={10000} aria-label={`${index + 1}번째 입출금액`}
                              placeholder="+입금 / -출금" value={row.amount_krw} disabled={working}
                              onChange={(event) => setObservationCashFlows((rows) => rows.map((item, rowIndex) => (
                                rowIndex === index ? { ...item, amount_krw: event.target.value } : item
                              )))} />
                            <button type="button" className="btn btn-secondary" disabled={working}
                              onClick={() => setObservationCashFlows((rows) => rows.filter((_, rowIndex) => rowIndex !== index))}>삭제</button>
                          </div>
                        ))}
                      </>
                    )}
                    <label className="portfolio-check compact">
                      <input type="checkbox" checked={observationFlowsConfirmed} disabled={working}
                        onChange={(event) => setObservationFlowsConfirmed(event.target.checked)} />
                      <span>{plan.account_pilot.status === "baseline_needed"
                        ? "첫 기준점이며 이전 성과 구간이 없음을 확인했어요."
                        : plan.account_pilot.status === "stale"
                          ? `놓친 ${plan.account_pilot.maximum_interval_days}일 초과 구간은 월간 성과에서 제외하고, 계산 가능한 끝점 손실은 감시에 보존한 뒤 오늘 계좌값을 새 기준점으로 사용함을 확인했어요.`
                        : "이전 관찰 후의 모든 외부 입·출금 날짜와 금액을 확인했어요."}</span>
                    </label>
                    <input value={observationNote} maxLength={200} disabled={working}
                      placeholder="선택 메모 · 이번 달의 특이사항"
                      onChange={(event) => setObservationNote(event.target.value)} />
                    <div className="btn-row">
                      <button className="btn" disabled={working || !observationFlowsConfirmed
                        || !(plan.account?.holdings_api_scope_confirmed ?? false)}
                        onClick={() => recordAccountObservation("scheduled")}>
                        {plan.account_pilot.status === "baseline_needed"
                          ? "오늘 계좌 기준점 기록"
                          : plan.account_pilot.status === "stale"
                            ? "오늘 새 기준점으로 복구"
                            : "오늘 월 관찰 기록"}
                      </button>
                      {plan.account_pilot.current_policy_observations > 0 && (
                        <button type="button" className="btn btn-secondary"
                          disabled={working || !observationFlowsConfirmed
                            || !(plan.account?.holdings_api_scope_confirmed ?? false)}
                          onClick={() => recordAccountObservation("loss_checkpoint")}>
                          지금 손실 체크포인트 기록
                        </button>
                      )}
                    </div>
                    {plan.account_pilot.current_policy_observations > 0 && (
                      <small className="hint">
                        조기 체크포인트는 손실감시에만 남고 월간 성과로 세지 않습니다.
                        다음 표준 관찰은 체크포인트 뒤 {plan.account_pilot.minimum_interval_days}일부터 가능합니다.
                      </small>
                    )}
                  </div>
                  <div className="hint account-pilot-boundary">
                    {plan.account_pilot.methodology_note} {plan.account_pilot.guarantee_boundary}{" "}
                    <a href={plan.account_pilot.research_url} target="_blank" rel="noreferrer">계산 기준</a>
                  </div>
                  {plan.account_pilot.stored_observations > 0 && (
                    <div className="btn-row" style={{ marginTop: 10 }}>
                      <button type="button" className="btn btn-secondary" disabled={working}
                        onClick={exportAccountObservations}>관찰·감사이력 JSON 내보내기</button>
                    </div>
                  )}
                </div>
                <div className="table-wrap mobile-cards">
                  <table>
                    <thead><tr><th>자산군</th><th>현재</th><th>목표</th><th>차이</th><th>참고 행동</th></tr></thead>
                    <tbody>
                      {ASSET_ORDER.map((asset) => {
                        const current = plan.account?.current_weights?.[asset] ?? 0
                        const target = plan.allocation.final[asset]
                        const suggestion = plan.account?.suggestions?.find((row) => row.asset_class === asset)
                        return (
                          <tr key={asset}>
                            <td data-label="자산군">{ASSET_LABEL[asset]}</td>
                            <td data-label="현재">{current.toFixed(1)}%</td>
                            <td data-label="목표">{target.toFixed(1)}%</td>
                            <td data-label="차이" className={current > target ? "rise" : current < target ? "fall" : ""}>
                              {current - target > 0 ? "+" : ""}{(current - target).toFixed(1)}%p
                            </td>
                            <td data-label="참고 행동">
                              {suggestion
                                ? formatPortfolioSuggestion(suggestion)
                                : <span className="hint">{plan.account?.actionable ? "허용 범위" : "금액 제안 중지"}</span>}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                {plan.account.warnings
                  ?.filter((warning) => warning !== plan.account?.concentration_guard?.message
                    && warning !== plan.account?.instrument_eligibility_guard?.message)
                  .map((warning) => (
                  <div className="surface-note" key={warning} style={{ marginTop: 8 }}>
                    <span className="surface-note-dot" /><span>{warning}</span>
                  </div>
                ))}
                {(plan.account.unclassified?.length ?? 0) > 0 && (
                  <div className="classification-box">
                    <strong>미분류 보유자산</strong>
                    <p className="hint">자산군 지정 뒤에도 상장·거래 상태와 레버리지 적격성을 통과해야 금액 제안을 만들어요.</p>
                    {plan.account.unclassified?.map((item) => (
                      <label className="classification-row" key={item.symbol}>
                        <span>{item.name ?? item.symbol} <small>{item.symbol}</small></span>
                        <select defaultValue="" disabled={working}
                          onChange={(e) => e.target.value && classify(item.symbol, e.target.value as AssetClass)}>
                          <option value="">자산군 선택</option>
                          {ASSET_ORDER.map((asset) => <option value={asset} key={asset}>{ASSET_LABEL[asset]}</option>)}
                        </select>
                      </label>
                    ))}
                  </div>
                )}
                {plan.account.connected && !plan.account.actionable
                  && (plan.account.holdings_api_scope_confirmed ?? false)
                  && (plan.account.unclassified?.length ?? 0) === 0
                  && (plan.account.scope_guard?.can_use_account_amounts ?? true)
                  && (!plan.account.loss_guard || plan.account.loss_guard.status === "within_limits")
                  && (!plan.account.reference_loss_guard || plan.account.reference_loss_guard.status !== "over_limits")
                  && (!plan.account.current_loss_guard || plan.account.current_loss_guard.status === "within_limits") && (
                  <div className="empty">{plan.account.note ?? "분기 점검 조건을 충족하면 금액 제안을 표시해요."}</div>
                )}
              </>
            )}
          </div>

          {plan.instruments.length > 0 && (
            <div className="card">
              <div className="card-title">
                <span>자산군별 ETF 예시</span>
                <span className="hint">미국 우선 · 국내 대안</span>
              </div>
              <div className={`surface-note ${plan.instrument_registry_guard.is_current ? "" : "warning-note"}`}
                style={{ marginBottom: 14 }}>
                <span className="surface-note-dot" />
                <span>{plan.instrument_registry_guard.message}</span>
              </div>
              <div className="instrument-grid">
                {ASSET_ORDER.map((asset) => (
                  <div className="instrument-card" key={asset}>
                    <strong>{ASSET_LABEL[asset]}</strong>
                    {plan.instruments.filter((item) => item.asset_class === asset).map((item) => (
                      <a href={item.url} target="_blank" rel="noreferrer" key={item.symbol}>
                        <span><b>{item.symbol}</b> · {item.name}</span>
                        <small>{item.market === "US" ? "미국 우선" : "국내 대안"} · {item.note}</small>
                      </a>
                    ))}
                    {asset === "cash" && <small>원화·달러 현금 보유도 현금 비중으로 계산해요.</small>}
                  </div>
                ))}
              </div>
              <div className="hint" style={{ marginTop: 12 }}>{plan.instrument_registry_guard.boundary}</div>
            </div>
          )}

          <div className="surface-note portfolio-disclaimer">
            <span className="surface-note-dot" /><span>{plan.disclaimer}</span>
          </div>
        </>
      )}
    </div>
  )
}
