"""개인 맞춤 자산배분 엔진.

설문 응답, 캐시된 VT 일봉, 선택적으로 연결한 계좌 보유내역을 받아 설명 가능한
목표 비중과 리밸런싱 *제안*만 만든다. 네트워크 호출과 주문 실행은 이 모듈에 없다.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import random
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from statistics import median, pstdev
from typing import Any
from urllib.parse import urlparse


RISK_LEVELS = ("defensive", "moderate", "aggressive")
ASSET_CLASSES = ("equity", "bond", "gold", "cash")
OPERATING_POLICY_VERSION = 42
GOAL_COST_STRESS_PCT = 1.0
GOAL_COST_HEADROOM_CAP_PCT = 20.0
DEFAULT_ADDITIONAL_ANNUAL_COST_PCT = 1.0
DEFAULT_REBALANCE_COST_BPS = 25.0
PORTFOLIO_REBALANCE_THRESHOLD_PCT = 5.0
MARKET_TREND_LOOKBACK_MONTHS = 10
MARKET_TREND_CONFIRMATION_MONTHS = 2
# 전략 파라미터가 아니라, '월말 종가'라고 부를 수 있는 자료인지 확인하는 품질 한계다.
MARKET_MONTH_END_MAX_LAG_DAYS = 7
MIN_TOTAL_RETURN_EVIDENCE_MONTHS = 120
MIN_HISTORICAL_GOAL_WINDOWS = 12
REQUIRED_REVIEW_STREAK = 4
MIN_DISTINCT_RISKY_RETURNS = 6
PLACEHOLDER_SOURCE_HOSTS = {"example.com", "example.org", "example.net", "invalid", "test"}
GOAL_TARGET_BASES = ("today", "future_nominal")
ACCOUNT_SCOPE_TOLERANCE_PCT = 5.0
MAX_EVIDENCE_LAG_MONTHS = 3
SINGLE_SECURITY_LIMIT_PCT = 10.0
MATERIAL_EQUITY_DRAWDOWN_PCT = 20.0
PATH_RESAMPLE_COUNT = 300
PATH_RESAMPLE_BLOCK_MONTHS = 12
PATH_RESAMPLE_SEED = 20260904
PATH_RESAMPLE_MDD_PERCENTILE = 90
PATH_RESAMPLE_GOAL_PERCENTILE = 10
PATH_DOMINANCE_BLOCK_PCT = 50.0
MIN_FORWARD_OBSERVATION_MONTHS = 12
ACCOUNT_PILOT_REQUIRED_INTERVALS = 12
ACCOUNT_PILOT_MIN_INTERVAL_DAYS = 20
ACCOUNT_PILOT_MAX_INTERVAL_DAYS = 45
ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT = 10.0
ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT = 0.01
ACCOUNT_PILOT_POLICY_VERSION = 35
ACCOUNT_OBSERVATION_SCHEMA_VERSION = 5
ACCOUNT_OBSERVATION_INTEGRITY_VERSION = 1
ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION = 1
ACCOUNT_OBSERVATION_FILE_INTEGRITY_VERSION = 1
ACCOUNT_OBSERVATION_FILE_DATA_SOURCE = "portfolio_observation_store"
ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION = 2
ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION = 1
ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION = 1
ACCOUNT_CASH_FLOW_VALUATION_FILE_INTEGRITY_VERSION = 1
ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE = (
    "portfolio_cash_flow_valuation_store"
)
OPERATING_REVIEW_SCHEMA_VERSION = 1
OPERATING_REVIEW_INTEGRITY_VERSION = 1
NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT = 10.0
INSTRUMENT_REGISTRY_REVIEW_MONTHS = 3
NON_BLOCKING_TRANSIENT_WARNING_TYPES = frozenset({
    "VI_STATIC", "VI_DYNAMIC", "VI_STATIC_AND_DYNAMIC",
})
SUPPORTED_PORTFOLIO_MARKETS = frozenset({
    "KOSPI", "KOSDAQ", "NYSE", "NASDAQ", "AMEX", "KR_ETC", "US_ETC",
})
SUPPORTED_PORTFOLIO_SECURITY_TYPES = frozenset({
    "STOCK", "FOREIGN_STOCK", "DEPOSITARY_RECEIPT", "INFRASTRUCTURE_FUND",
    "REIT", "ETF", "FOREIGN_ETF", "ETN", "STOCK_WARRANTS",
})
TOSS_HOLDINGS_API_SCOPE_NOTE = (
    "토스 보유자산 API는 국내·미국 주식을 반환하고 해외 옵션·직접 채권은 "
    "제외해요. 큰 비중 투자 검토와 실계좌 관찰 전에 연결 계좌에 이런 미포함 "
    "상품이 없는지 직접 확인해야 해요."
)
PROFILE_RECONFIRMATION_MONTHS = 3
PROFILE_RECORD_SCHEMA_VERSION = 1
PROFILE_RECORD_INTEGRITY_VERSION = 1
PROFILE_RECORD_DATA_SOURCE = "portfolio_profile_store"
PROFILE_RECORD_INTEGRITY_BOUNDARY = (
    "프로필 전체 체크섬은 설문·손실예산·분류 수정·점검 이력을 함께 묶어 앱 밖 "
    "수정·손상을 탐지하지만, 비밀키 전자서명이나 입력 내용의 진실성 인증은 아니에요."
)
EVIDENCE_PROVENANCE_SCHEMA_VERSION = 2
EVIDENCE_REVISION_SCHEMA_VERSION = 1
EVIDENCE_PROFILE_BINDING_SCHEMA_VERSION = 1
EVIDENCE_RECORD_SCHEMA_VERSION = 1
EVIDENCE_RECORD_INTEGRITY_VERSION = 1
EVIDENCE_RECORD_INTEGRITY_BOUNDARY = (
    "총수익 증거 전체 체크섬은 프로필 연결과 저장 시각까지 포함해 앱 밖 수정·손상을 "
    "탐지하지만, 비밀키 전자서명이나 원자료 진위 인증은 아니에요."
)

RISK_LABELS = {
    "defensive": "방어형",
    "moderate": "중간형",
    "aggressive": "공격형",
}

MARKET_POLICY_NOTE = (
    "10개월 이동평균은 이미 나온 가격을 보는 후행 규칙이라 급변에 늦을 수 있고, "
    "횡보장에서는 비중을 되돌리는 휩쏘가 반복될 수 있어요. 시장 예측이나 수익 보장 규칙이 아니에요."
)
ALLOCATION_COMPARISON_NOTE = (
    "같은 총수익 자료와 분기 5%p 리밸런싱 규칙으로 세 기본비중을 비교한 기술 통계예요. "
    "과거 수익이 높은 등급을 자동 선택하거나 비중을 최적화하지 않으며, "
    "어느 행도 미래 수익·원금·최대손실을 보장하지 않아요."
)
ASSET_LABELS = {
    "equity": "주식",
    "bond": "채권",
    "gold": "금",
    "cash": "현금",
}

BASE_ALLOCATIONS: dict[str, dict[str, float]] = {
    "defensive": {"equity": 35.0, "bond": 40.0, "gold": 10.0, "cash": 15.0},
    "moderate": {"equity": 60.0, "bond": 25.0, "gold": 10.0, "cash": 5.0},
    "aggressive": {"equity": 80.0, "bond": 10.0, "gold": 5.0, "cash": 5.0},
}

REGIME_TILTS: dict[str, dict[str, float]] = {
    "risk_on": {"equity": 5.0, "bond": -3.0, "gold": -2.0, "cash": 0.0},
    "neutral": {asset: 0.0 for asset in ASSET_CLASSES},
    "risk_off": {"equity": -5.0, "bond": 3.0, "gold": 2.0, "cash": 0.0},
    "unavailable": {asset: 0.0 for asset in ASSET_CLASSES},
}

FIXED_STRESS_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "equity_correction",
        "name": "주식 조정",
        "description": "주식만 20% 하락하고 다른 자산은 제자리인 단순 충격",
        "shocks_pct": {"equity": -20.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
    },
    {
        "id": "inflation_rate_shock",
        "name": "인플레이션·금리 충격",
        "description": "주식과 채권이 함께 하락하고 금이 일부 완충하는 충격",
        "shocks_pct": {"equity": -15.0, "bond": -12.0, "gold": 8.0, "cash": 0.0},
    },
    {
        "id": "diversification_failure",
        "name": "분산효과 약화",
        "description": "주식·채권·금이 동시에 하락하는 강한 충격",
        "shocks_pct": {"equity": -35.0, "bond": -15.0, "gold": -10.0, "cash": 0.0},
    },
)

# 상품을 자동 선택하지 않고, 자산군 분류와 "구현 예시"에만 쓰는 고정 레지스트리다.
# 상품 정보가 바뀔 수 있으므로 확인일과 공식 페이지를 함께 둔다.
INSTRUMENTS: list[dict[str, Any]] = [
    {
        "asset_class": "equity", "market": "US", "symbol": "VT",
        "name": "Vanguard Total World Stock ETF", "primary": True,
        "verified_at": "2026-09-04",
        "url": "https://investor.vanguard.com/investment-products/etfs/profile/vt",
        "note": "미국을 포함한 전 세계 주식시장에 분산하는 예시예요.",
    },
    {
        "asset_class": "bond", "market": "US", "symbol": "BND",
        "name": "Vanguard Total Bond Market ETF", "primary": True,
        "verified_at": "2026-09-04",
        "url": "https://investor.vanguard.com/investment-products/etfs/profile/bnd",
        "note": "미국 투자등급 채권시장에 폭넓게 분산하는 예시예요.",
    },
    {
        "asset_class": "gold", "market": "US", "symbol": "IAU",
        "name": "iShares Gold Trust", "primary": True,
        "verified_at": "2026-09-04",
        "url": "https://www.ishares.com/us/products/239561/ishares-gold-trust-fund",
        "note": "금 현물 가격 노출을 위한 예시예요.",
    },
    {
        "asset_class": "cash", "market": "US", "symbol": "SGOV",
        "name": "iShares 0-3 Month Treasury Bond ETF", "primary": True,
        "verified_at": "2026-09-04",
        "url": "https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf",
        "note": "현금 자체가 아니라 초단기 미국 국채 ETF인 현금성 대안이에요.",
    },
    {
        "asset_class": "equity", "market": "KR", "symbol": "379800",
        "name": "KODEX 미국S&P500", "primary": False,
        "verified_at": "2026-09-04",
        "url": "https://www.samsungfund.com/etf/product/view.do?id=2ETFE4",
        "note": "VT와 달리 미국 대형주 중심이라 동일한 상품은 아니에요.",
    },
    {
        "asset_class": "bond", "market": "KR", "symbol": "273130",
        "name": "KODEX 종합채권(AA-이상) 액티브", "primary": False,
        "verified_at": "2026-09-04",
        "url": "https://www.samsungfund.com/etf/product/view.do?id=2ETF88",
        "note": "국내 우량채권에 투자하는 대안 예시예요.",
    },
    {
        "asset_class": "gold", "market": "KR", "symbol": "411060",
        "name": "ACE KRX금현물", "primary": False,
        "verified_at": "2026-09-04",
        "url": "https://kind.krx.co.kr/disclosure/etfisudetail.do?method=searchEtfIsuSummary&strIsurCd=41106",
        "note": "원화 환산 KRX 금현물지수를 추종하는 대안 예시예요.",
    },
]

INSTRUMENT_ASSET_CLASS = {str(i["symbol"]): str(i["asset_class"]) for i in INSTRUMENTS}


def _risk_from_score(score: int, thresholds: tuple[int, int]) -> str:
    if score <= thresholds[0]:
        return "defensive"
    if score <= thresholds[1]:
        return "moderate"
    return "aggressive"


def resolve_goal_target(profile: dict[str, Any]) -> dict[str, Any]:
    """입력 목표를 목표 시점의 명목 원화로 환산한다.

    기존 저장 프로필에는 기준 필드가 없으므로 과거 의미였던 미래 명목금액을
    기본값으로 둔다. 물가율은 사용자가 정한 계획 시나리오일 뿐 예측값이 아니다.
    """
    input_target = float(profile.get("target_amount_krw") or 0)
    years = int(profile.get("horizon_years") or 0)
    basis = str(profile.get("target_amount_basis") or "future_nominal")
    inflation = float(profile.get("inflation_assumption_pct") or 0)
    if not math.isfinite(input_target) or input_target < 0:
        raise ValueError("target_amount_krw 는 유한한 0 이상의 값이어야 해요.")
    if not 0 <= years <= 80:
        raise ValueError("horizon_years 는 0~80 사이여야 해요.")
    if basis not in GOAL_TARGET_BASES:
        raise ValueError("target_amount_basis 는 today 또는 future_nominal 이어야 해요.")
    if not math.isfinite(inflation) or not 0 <= inflation <= 20:
        raise ValueError("inflation_assumption_pct 는 0~20 사이여야 해요.")

    rounded_input = int(round(input_target))
    effective_target = rounded_input
    if basis == "today" and rounded_input > 0:
        try:
            effective_target = int(round(
                input_target * (1 + inflation / 100) ** years,
            ))
        except (OverflowError, ValueError) as error:
            raise ValueError("목표금액의 물가 환산 결과가 계산 범위를 벗어나요.") from error
    return {
        "input_target_amount_krw": rounded_input,
        "target_amount_basis": basis,
        "inflation_assumption_pct": round(inflation, 4),
        "effective_target_amount_krw": effective_target,
        "inflation_adjustment_amount_krw": max(effective_target - rounded_input, 0),
    }


def resolve_cost_assumptions(profile: dict[str, Any]) -> dict[str, float]:
    """총수익률 자료에 아직 반영되지 않은 추가 비용 가정을 검증한다.

    연간 비용은 매월 복리로, 리밸런싱 비용은 실제 거래한 명목금액에만 적용한다.
    둘 다 사용자의 계획 가정이지 미래 비용 예측이 아니다.
    """
    annual_raw = profile.get("additional_annual_cost_pct")
    rebalance_raw = profile.get("rebalance_cost_bps")
    annual = float(
        DEFAULT_ADDITIONAL_ANNUAL_COST_PCT if annual_raw is None else annual_raw
    )
    rebalance = float(
        DEFAULT_REBALANCE_COST_BPS if rebalance_raw is None else rebalance_raw
    )
    if not math.isfinite(annual) or not 0 <= annual <= 20:
        raise ValueError("additional_annual_cost_pct 는 0~20 사이여야 해요.")
    if not math.isfinite(rebalance) or not 0 <= rebalance <= 500:
        raise ValueError("rebalance_cost_bps 는 0~500 사이여야 해요.")
    return {
        "additional_annual_cost_pct": round(annual, 4),
        "rebalance_cost_bps": round(rebalance, 4),
    }


def assess_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """설문을 재무 감내능력과 심리·경험으로 나눠 보수적으로 합친다."""
    age = int(profile["age"])
    horizon = int(profile["horizon_years"])
    emergency = float(profile["emergency_fund_months"])
    if not 18 <= age <= 100:
        raise ValueError("age 는 18~100 사이여야 해요.")
    if not 0 <= horizon <= 80:
        raise ValueError("horizon_years 는 0~80 사이여야 해요.")
    if not math.isfinite(emergency) or emergency < 0:
        raise ValueError("emergency_fund_months 는 유한한 0 이상의 값이어야 해요.")
    finite_nonnegative_fields = (
        "investable_assets_krw",
        "planned_lump_sum_krw",
        "monthly_contribution_krw",
        "max_loss_budget_krw",
        "total_financial_assets_krw",
        "monthly_essential_expenses_krw",
        "monthly_net_income_krw",
        "monthly_debt_payments_krw",
        "emergency_reserve_krw",
        "near_term_spending_krw",
        "near_term_protected_funds_krw",
    )
    normalized_amounts: dict[str, float] = {}
    for field in finite_nonnegative_fields:
        try:
            value = float(profile.get(field) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} 는 유한한 0 이상의 값이어야 해요.") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{field} 는 유한한 0 이상의 값이어야 해요.")
        normalized_amounts[field] = value
    investable_assets = normalized_amounts["investable_assets_krw"]
    planned_lump_sum = normalized_amounts["planned_lump_sum_krw"]
    if planned_lump_sum > investable_assets:
        raise ValueError(
            "신규 투입 검토액은 비상금·3년 내 사용 자금을 뺀 투자 가능 자산보다 "
            "클 수 없어요."
        )
    resolve_goal_target(profile)
    resolve_cost_assumptions(profile)

    income = str(profile["income_stability"])
    debt = str(profile["debt_status"])
    loss = str(profile["max_loss_tolerance"])
    reaction = str(profile["loss_reaction"])
    experience = str(profile["experience_level"])
    if income not in {"unstable", "variable", "stable"}:
        raise ValueError("income_stability 값이 올바르지 않아요.")
    if debt not in {"none", "manageable", "high_interest"}:
        raise ValueError("debt_status 값이 올바르지 않아요.")
    if loss not in {"up_to_10", "up_to_25", "over_25"}:
        raise ValueError("max_loss_tolerance 값이 올바르지 않아요.")
    if reaction not in {"sell_all", "sell_some", "hold", "buy_more"}:
        raise ValueError("loss_reaction 값이 올바르지 않아요.")
    if experience not in {"none", "under_3y", "over_3y"}:
        raise ValueError("experience_level 값이 올바르지 않아요.")

    capacity_parts = {
        "age": 2 if age <= 29 else 1 if age <= 44 else 0 if age <= 59 else -1,
        "horizon": -2 if horizon <= 4 else -1 if horizon <= 9 else 1 if horizon <= 19 else 2,
        "emergency_fund": 1 if emergency >= 6 else 0,
        "income_stability": {"unstable": -2, "variable": 0, "stable": 1}[income],
        "debt": {"none": 1, "manageable": -1, "high_interest": 0}[debt],
    }
    willingness_parts = {
        "max_loss_tolerance": {"up_to_10": 0, "up_to_25": 1, "over_25": 2}[loss],
        "loss_reaction": {"sell_all": 0, "sell_some": 1, "hold": 2, "buy_more": 2}[reaction],
        "experience": {"none": 0, "under_3y": 1, "over_3y": 2}[experience],
    }
    capacity_score = sum(capacity_parts.values())
    willingness_score = sum(willingness_parts.values())
    capacity_level = _risk_from_score(capacity_score, (0, 4))
    willingness_level = _risk_from_score(willingness_score, (2, 4))
    recommended = RISK_LEVELS[min(RISK_LEVELS.index(capacity_level), RISK_LEVELS.index(willingness_level))]

    blockers: list[str] = []
    if not bool(profile.get("near_term_funds_separated", False)):
        blockers.append("3년 안에 쓸 돈과 비상금을 투자자금에서 먼저 분리하세요.")
    if horizon < 3:
        blockers.append("투자기간이 3년 미만이면 이 자산배분 서비스보다 원금 변동이 작은 수단을 먼저 검토하세요.")
    if emergency < 3:
        blockers.append("최소 3개월치 비상금을 먼저 마련하세요.")
    if debt == "high_interest":
        blockers.append("카드론·리볼빙 등 고금리 부채를 먼저 줄이세요.")

    confirmed = profile.get("confirmed_risk_level") or recommended
    if confirmed not in RISK_LEVELS:
        raise ValueError("confirmed_risk_level 값이 올바르지 않아요.")
    if RISK_LEVELS.index(str(confirmed)) > RISK_LEVELS.index(recommended):
        raise ValueError(
            f"추천 등급({RISK_LABELS[recommended]})보다 높은 위험등급으로 올릴 수 없어요. "
            "재무 상황이나 설문 응답을 다시 확인하세요."
        )

    reasons = [
        f"재무 감내능력 {capacity_score}점 → {RISK_LABELS[capacity_level]}",
        f"심리·경험 {willingness_score}점 → {RISK_LABELS[willingness_level]}",
        f"둘 중 더 보수적인 {RISK_LABELS[recommended]}을 추천했어요.",
    ]
    if confirmed != recommended:
        reasons.append(f"사용자가 위험등급을 {RISK_LABELS[confirmed]}으로 낮췄어요.")

    return {
        "status": "action_required" if blockers else "ready",
        "blockers": blockers,
        "capacity_score": capacity_score,
        "capacity_parts": capacity_parts,
        "capacity_level": capacity_level,
        "willingness_score": willingness_score,
        "willingness_parts": willingness_parts,
        "willingness_level": willingness_level,
        "recommended_risk_level": recommended,
        "confirmed_risk_level": confirmed,
        "reasons": reasons,
    }


def build_protected_capital_guard(profile: dict[str, Any]) -> dict[str, Any]:
    """큰 비중 투자 전에 실제 생활·단기자금이 금액으로 분리됐는지 대조한다.

    3~6개월 비상금은 보편적 범위이지만, 여기서는 소득이 변동적이거나
    불안정하면 6개월을 요구하는 보수적 제품 정책으로 고정한다. 이 검사는
    수익이나 안전성을 보장하지 않는다.
    """
    amount_fields = (
        "total_financial_assets_krw",
        "monthly_essential_expenses_krw",
        "monthly_net_income_krw",
        "monthly_debt_payments_krw",
        "emergency_reserve_krw",
        "near_term_spending_krw",
        "near_term_protected_funds_krw",
        "investable_assets_krw",
        "monthly_contribution_krw",
    )
    values: dict[str, int] = {}
    for field in amount_fields:
        try:
            raw = float(profile.get(field) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} 는 유한한 0 이상의 값이어야 해요.") from exc
        if not math.isfinite(raw) or raw < 0:
            raise ValueError(f"{field} 는 유한한 0 이상의 값이어야 해요.")
        values[field] = int(round(raw))

    total_assets = values["total_financial_assets_krw"]
    monthly_expenses = values["monthly_essential_expenses_krw"]
    monthly_income = values["monthly_net_income_krw"]
    monthly_debt_payments = values["monthly_debt_payments_krw"]
    emergency_reserve = values["emergency_reserve_krw"]
    near_term_spending = values["near_term_spending_krw"]
    near_term_protected = values["near_term_protected_funds_krw"]
    declared_investable = values["investable_assets_krw"]
    monthly_contribution = values["monthly_contribution_krw"]
    income = str(profile.get("income_stability") or "")
    if income not in {"unstable", "variable", "stable"}:
        raise ValueError("income_stability 값이 올바르지 않아요.")
    try:
        declared_emergency_months = float(profile.get("emergency_fund_months") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("emergency_fund_months 는 유한한 0 이상의 값이어야 해요.") from exc
    if not math.isfinite(declared_emergency_months) or declared_emergency_months < 0:
        raise ValueError("emergency_fund_months 는 유한한 0 이상의 값이어야 해요.")

    declared_floor = (
        6 if declared_emergency_months >= 6
        else 3 if declared_emergency_months >= 3
        else math.ceil(declared_emergency_months)
    )
    income_floor = 3 if income == "stable" else 6
    required_months = max(declared_floor, income_floor)
    required_reserve = math.ceil(monthly_expenses * required_months)
    actual_months = (
        round(emergency_reserve / monthly_expenses, 2)
        if monthly_expenses > 0 else None
    )
    protected_total = emergency_reserve + near_term_protected
    reconciled_total = declared_investable + protected_total
    unallocated_assets = total_assets - reconciled_total if total_assets > 0 else None
    available_investable = (
        max(total_assets - protected_total, 0) if total_assets > 0 else None
    )
    monthly_surplus_before_investing = monthly_income - monthly_expenses - monthly_debt_payments
    monthly_cashflow_after_contribution = monthly_surplus_before_investing - monthly_contribution
    available_monthly_contribution = max(monthly_surplus_before_investing, 0)

    issues: list[str] = []
    missing_inputs = total_assets <= 0 or monthly_expenses <= 0 or monthly_income <= 0
    if total_assets <= 0:
        issues.append("총 금융자산을 입력하세요.")
    if monthly_expenses <= 0:
        issues.append("월 필수생활비를 입력하세요.")
    if monthly_income <= 0:
        issues.append("보수적으로 잡은 월 실수령액을 입력하세요.")
    if not missing_inputs and emergency_reserve < required_reserve:
        issues.append(
            f"실제 비상금을 최소 {required_reserve:,}원({required_months}개월치)까지 "
            f"마련하세요. 현재 {emergency_reserve:,}원이에요."
        )
    near_term_separated = bool(profile.get("near_term_funds_separated"))
    if not near_term_separated:
        issues.append("비상금과 3년 내 사용 자금을 투자자금에서 분리했다고 확인하세요.")
    if near_term_protected < near_term_spending:
        issues.append(
            f"3년 내 예정지출 {near_term_spending:,}원 중 {near_term_spending - near_term_protected:,}원을 "
            "더 투자위험 밖으로 분리하세요."
        )
    overallocated = total_assets > 0 and reconciled_total > total_assets
    if overallocated:
        issues.append(
            f"투자 가능 자산·비상금·단기 보호자금 합계 {reconciled_total:,}원이 "
            f"총 금융자산 {total_assets:,}원보다 커요. 중복 계산을 수정하세요."
        )
    cashflow_ready = not missing_inputs and monthly_cashflow_after_contribution >= 0
    if not missing_inputs and monthly_surplus_before_investing < 0:
        issues.append(
            f"필수생활비·의무부채상환액 합계 {monthly_expenses + monthly_debt_payments:,}원이 "
            f"월 실수령액 {monthly_income:,}원을 {abs(monthly_surplus_before_investing):,}원 넘어요."
        )
    elif not missing_inputs and monthly_contribution > monthly_surplus_before_investing:
        issues.append(
            f"월 적립금 {monthly_contribution:,}원이 필수지출 후 가능액 "
            f"{available_monthly_contribution:,}원보다 {monthly_contribution - available_monthly_contribution:,}원 커요."
        )

    emergency_ready = not missing_inputs and emergency_reserve >= required_reserve
    near_term_ready = near_term_separated and near_term_protected >= near_term_spending
    ready = (
        not missing_inputs and emergency_ready and near_term_ready
        and not overallocated and cashflow_ready
    )
    if missing_inputs:
        status = "needs_inputs"
        message = "총 금융자산·월 필수생활비·보수적 월 실수령액을 입력해야 큰 비중 금액 검토를 시작할 수 있어요."
    elif overallocated:
        status = "overallocated"
        message = next(issue for issue in issues if "중복 계산" in issue)
    elif not cashflow_ready:
        status = "cashflow_shortfall"
        message = next(
            issue for issue in issues
            if "월 실수령액" in issue or "월 적립금" in issue
        )
    elif not emergency_ready:
        status = "insufficient_emergency"
        message = next(issue for issue in issues if "실제 비상금" in issue)
    elif not near_term_ready:
        status = "insufficient_near_term"
        message = next(
            issue for issue in issues
            if "3년 내" in issue or "투자자금에서 분리" in issue
        )
    else:
        status = "ready"
        message = (
            f"실제 비상금 {emergency_reserve:,}원이 필요액 {required_reserve:,}원을 충족하고, "
            f"3년 내 예정지출 {near_term_spending:,}원을 별도로 보호했으며, "
            f"월 적립 후에도 {monthly_cashflow_after_contribution:,}원이 남아요."
        )

    return {
        "status": status,
        "meets_large_allocation_standard": ready,
        "total_financial_assets_krw": total_assets,
        "monthly_essential_expenses_krw": monthly_expenses,
        "monthly_net_income_krw": monthly_income,
        "monthly_debt_payments_krw": monthly_debt_payments,
        "monthly_surplus_before_investing_krw": monthly_surplus_before_investing,
        "monthly_contribution_krw": monthly_contribution,
        "available_monthly_contribution_krw": available_monthly_contribution,
        "monthly_cashflow_after_contribution_krw": monthly_cashflow_after_contribution,
        "emergency_reserve_krw": emergency_reserve,
        "actual_emergency_months": actual_months,
        "required_emergency_months": required_months,
        "required_emergency_reserve_krw": required_reserve,
        "near_term_spending_krw": near_term_spending,
        "near_term_protected_funds_krw": near_term_protected,
        "available_investable_assets_krw": available_investable,
        "declared_investable_assets_krw": declared_investable,
        "unallocated_financial_assets_krw": unallocated_assets,
        "issues": issues,
        "message": message,
        "methodology_note": (
            "3~6개월 범위와 월 실수령액·필수지출·적립금을 금액으로 대조하는 제품 가드예요. "
            "변동·불안정 소득은 "
            "6개월을 적용하며, 비상금과 3년 내 자금은 투자위험 밖의 안전하고 "
            "즉시 접근 가능한 곳에 둔다고 가정해요. 이는 수익·원금 보장이 아니에요."
        ),
    }


def target_allocation(risk_level: str, regime: str = "neutral") -> dict[str, Any]:
    if risk_level not in BASE_ALLOCATIONS:
        raise ValueError(f"risk_level 은 {RISK_LEVELS} 중 하나여야 해요.")
    if regime not in REGIME_TILTS:
        raise ValueError("regime 값이 올바르지 않아요.")
    strategic = BASE_ALLOCATIONS[risk_level].copy()
    tilt = REGIME_TILTS[regime].copy()
    final = {asset: strategic[asset] + tilt[asset] for asset in ASSET_CLASSES}
    if any(value < 0 for value in final.values()) or abs(sum(final.values()) - 100.0) > 1e-9:
        raise AssertionError("최종 목표비중 계산 결과가 올바르지 않아요.")
    return {"strategic": strategic, "tilt": tilt, "final": final}


def _parse_timestamp(value: Any) -> datetime:
    raw = str(value or "").replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"캔들 timestamp 형식이 올바르지 않아요: {value}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"캔들 timestamp에 시간대가 없어요: {value}")
    return parsed


def _previous_month(day: date) -> tuple[int, int]:
    return (day.year - 1, 12) if day.month == 1 else (day.year, day.month - 1)


def _trend_position(close: float, average: float) -> str:
    """실시간 판정과 과거 재생이 같은 위·아래·동일 규칙을 쓰게 한다."""
    return "above" if close > average else "below" if close < average else "equal"


def _completed_month_ends(
    candles: list[dict[str, Any]], as_of: date,
) -> list[tuple[tuple[int, int], datetime, float]]:
    """완료 월별 마지막 유효 일봉을 만들고 충돌하는 중복 시각은 거부한다."""
    current_month = (as_of.year, as_of.month)
    month_ends: dict[tuple[int, int], tuple[datetime, float]] = {}
    closes_by_timestamp: dict[datetime, float] = {}
    for candle in candles:
        timestamp = _parse_timestamp(candle.get("timestamp"))
        key = (timestamp.year, timestamp.month)
        if key >= current_month:
            continue
        try:
            close = float(candle["closePrice"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("VT 캔들의 closePrice 를 숫자로 읽을 수 없어요.") from exc
        if not math.isfinite(close) or close <= 0:
            raise ValueError("VT 종가는 0보다 큰 유한한 값이어야 해요.")
        duplicate_close = closes_by_timestamp.get(timestamp)
        if duplicate_close is not None and duplicate_close != close:
            raise ValueError(
                f"VT 캔들의 같은 timestamp에 서로 다른 종가가 있어요: {timestamp.isoformat()}"
            )
        closes_by_timestamp[timestamp] = close
        prior = month_ends.get(key)
        if prior is None or timestamp > prior[0]:
            month_ends[key] = (timestamp, close)
    return [(key, *month_ends[key]) for key in sorted(month_ends)]


def _month_serial(key: tuple[int, int]) -> int:
    return key[0] * 12 + key[1] - 1


def _consecutive_month_issue(
    month_ends: list[tuple[tuple[int, int], datetime, float]],
) -> str | None:
    for previous, current in zip(month_ends, month_ends[1:]):
        if _month_serial(current[0]) != _month_serial(previous[0]) + 1:
            return (
                f"완료 월이 연속되지 않아요({previous[0][0]}-{previous[0][1]:02d} 다음이 "
                f"{current[0][0]}-{current[0][1]:02d})."
            )
    return None


def _month_end_proximity_issue(
    month_ends: list[tuple[tuple[int, int], datetime, float]],
) -> str | None:
    for key, timestamp, _close in month_ends:
        last_calendar_day = monthrange(key[0], key[1])[1]
        lag_days = last_calendar_day - timestamp.day
        if lag_days > MARKET_MONTH_END_MAX_LAG_DAYS:
            return (
                f"{key[0]}-{key[1]:02d}의 마지막 일봉이 {timestamp.date().isoformat()}이라 "
                f"월말에서 {lag_days}일 떨어져 있어 월말 종가로 확인할 수 없어요."
            )
    return None


def analyze_market_regime(candles: list[dict[str, Any]], as_of: date | None = None) -> dict[str, Any]:
    """완료된 월말 종가와 10개월 SMA 두 번으로 VT 국면을 판정한다.

    진행 중인 달의 캔들은 버리고, 최신 완료 월 데이터가 없으면 오래된 신호를 적용하지 않는다.
    """
    as_of = as_of or date.today()
    ordered = _completed_month_ends(candles, as_of)
    expected = _previous_month(as_of)
    if not ordered:
        return _unavailable_regime("VT 월말 데이터가 없어요.")
    if ordered[-1][0] != expected:
        return _unavailable_regime(
            f"최신 완료 월({expected[0]}-{expected[1]:02d}) 데이터가 없어 시장 조정을 적용하지 않았어요.",
            data_as_of=ordered[-1][1].date().isoformat(),
        )
    required_months = MARKET_TREND_LOOKBACK_MONTHS + MARKET_TREND_CONFIRMATION_MONTHS - 1
    if len(ordered) < required_months:
        return _unavailable_regime(
            f"{MARKET_TREND_LOOKBACK_MONTHS}개월 추세를 "
            f"{MARKET_TREND_CONFIRMATION_MONTHS}번 확인하려면 완료 월 {required_months}개가 "
            f"필요한데 {len(ordered)}개뿐이에요.",
            data_as_of=ordered[-1][1].date().isoformat(),
        )
    signal_months = ordered[-required_months:]
    quality_issue = (
        _consecutive_month_issue(signal_months)
        or _month_end_proximity_issue(signal_months)
    )
    if quality_issue:
        return _unavailable_regime(
            f"{quality_issue} 시장 조정을 적용하지 않았어요.",
            data_as_of=ordered[-1][1].date().isoformat(),
        )

    evidence = []
    states: list[str] = []
    for index in range(-MARKET_TREND_CONFIRMATION_MONTHS, 0):
        absolute = len(ordered) + index
        window = ordered[
            absolute - MARKET_TREND_LOOKBACK_MONTHS + 1:absolute + 1
        ]
        sma = sum(row[2] for row in window) / MARKET_TREND_LOOKBACK_MONTHS
        key, timestamp, close = ordered[absolute]
        state = _trend_position(close, sma)
        states.append(state)
        evidence.append({
            "month": f"{key[0]}-{key[1]:02d}",
            "close": round(close, 6),
            "sma_10m": round(sma, 6),
            "position": state,
        })

    if all(state == "above" for state in states):
        regime = "risk_on"
        reason = "완료된 두 달의 VT 월말 종가가 모두 10개월 이동평균 위라 주식 비중을 5%p만 높였어요."
    elif all(state == "below" for state in states):
        regime = "risk_off"
        reason = "완료된 두 달의 VT 월말 종가가 모두 10개월 이동평균 아래라 주식 비중을 5%p만 낮췄어요."
    else:
        regime = "neutral"
        reason = "두 달 연속 같은 추세가 확인되지 않아 장기 기본비중을 유지했어요."
    return {
        "regime": regime,
        "data_as_of": ordered[-1][1].date().isoformat(),
        "reason": reason,
        "policy_note": MARKET_POLICY_NOTE,
        "evidence": evidence,
        "is_stale": False,
    }


def _unavailable_regime(reason: str, data_as_of: str | None = None) -> dict[str, Any]:
    return {
        "regime": "unavailable",
        "data_as_of": data_as_of,
        "reason": reason,
        "policy_note": MARKET_POLICY_NOTE,
        "evidence": [],
        "is_stale": True,
    }


def _historical_regime(month_ends: list[tuple[tuple[int, int], datetime, float]], signal_index: int) -> str:
    """signal_index까지 나온 정보만 써서 다음 달에 적용할 국면을 계산한다."""
    minimum_signal_index = MARKET_TREND_LOOKBACK_MONTHS + MARKET_TREND_CONFIRMATION_MONTHS - 2
    if signal_index < minimum_signal_index:
        raise ValueError(
            f"{MARKET_TREND_CONFIRMATION_MONTHS}번 확인을 포함한 "
            f"{MARKET_TREND_LOOKBACK_MONTHS}개월 추세에는 완료 월 "
            f"{minimum_signal_index + 1}개가 필요해요."
        )
    states: list[str] = []
    for index in range(
        signal_index - MARKET_TREND_CONFIRMATION_MONTHS + 1,
        signal_index + 1,
    ):
        window = month_ends[
            index - MARKET_TREND_LOOKBACK_MONTHS + 1:index + 1
        ]
        sma = sum(row[2] for row in window) / MARKET_TREND_LOOKBACK_MONTHS
        close = month_ends[index][2]
        states.append(_trend_position(close, sma))
    if all(state == "above" for state in states):
        return "risk_on"
    if all(state == "below" for state in states):
        return "risk_off"
    return "neutral"


def _max_drawdown_pct(curve: list[float]) -> float:
    peak = curve[0]
    worst = 0.0
    for value in curve:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak * 100)
    return worst


def evaluate_market_overlay(
    candles: list[dict[str, Any]],
    risk_level: str,
    as_of: date | None = None,
) -> dict[str, Any]:
    """고정 시장 조정의 MDD·회전율을 기본비중과 같은 구간에서 비교한다.

    VT만으로 실행할 수 있는 정책 회귀 진단이라 비주식 자산의 월수익률은 0%로 두는 보수적인
    단순화다. 신호는 직전 두 완료 월로 만들고 그 다음 달 수익률에만 적용해 미래참조를 막는다.
    숫자를 탐색하거나 수익률에 맞춰 조정 폭을 바꾸지 않는다.
    """
    if risk_level not in BASE_ALLOCATIONS:
        raise ValueError(f"risk_level 은 {RISK_LEVELS} 중 하나여야 해요.")
    as_of = as_of or date.today()
    month_ends = _completed_month_ends(candles, as_of)
    minimum_diagnostic_months = (
        MARKET_TREND_LOOKBACK_MONTHS + MARKET_TREND_CONFIRMATION_MONTHS
    )
    if len(month_ends) < minimum_diagnostic_months:
        raise ValueError(
            f"시장 조정 회귀 진단에는 완료 월 {minimum_diagnostic_months}개가 필요한데 "
            f"{len(month_ends)}개뿐이에요."
        )
    quality_issue = (
        _consecutive_month_issue(month_ends)
        or _month_end_proximity_issue(month_ends)
    )
    if quality_issue:
        raise ValueError(f"시장 조정 회귀 진단 자료가 불완전해요: {quality_issue}")

    strategic = BASE_ALLOCATIONS[risk_level]
    baseline_curve = [1.0]
    overlay_curve = [1.0]
    previous_weights = strategic
    overlay_turnover = 0.0
    observations: list[dict[str, Any]] = []

    # i월 수익에는 i-1월까지 확정된 신호만 적용한다.
    for i in range(minimum_diagnostic_months - 1, len(month_ends)):
        regime = _historical_regime(month_ends, i - 1)
        weights = target_allocation(risk_level, regime)["final"]
        vt_return = month_ends[i][2] / month_ends[i - 1][2] - 1
        baseline_return = strategic["equity"] / 100 * vt_return
        overlay_return = weights["equity"] / 100 * vt_return
        baseline_curve.append(baseline_curve[-1] * (1 + baseline_return))
        overlay_curve.append(overlay_curve[-1] * (1 + overlay_return))
        overlay_turnover += sum(
            abs(weights[asset] - previous_weights[asset]) for asset in ASSET_CLASSES
        ) / 2
        previous_weights = weights
        key = month_ends[i][0]
        observations.append({
            "month": f"{key[0]}-{key[1]:02d}",
            "applied_regime": regime,
            "vt_return_pct": vt_return * 100,
            "equity_weight_pct": weights["equity"],
        })

    return {
        "risk_level": risk_level,
        "observation_months": len(observations),
        "data_from": observations[0]["month"],
        "data_to": observations[-1]["month"],
        "baseline": {
            "max_drawdown_pct": _max_drawdown_pct(baseline_curve),
            "turnover_pct": 0.0,
        },
        "overlay": {
            "max_drawdown_pct": _max_drawdown_pct(overlay_curve),
            "turnover_pct": overlay_turnover,
        },
        "assumption": (
            "VT 월수익률에는 각 시점의 주식 비중만 곱하고 채권·금·현금 수익률은 0%로 둔 "
            "정책 회귀 진단이에요. 실제 포트폴리오 성과 예측이 아니며 파라미터 최적화에 쓰지 않아요."
        ),
    }


def instrument_examples() -> list[dict[str, Any]]:
    return [item.copy() for item in INSTRUMENTS]


def assess_instrument_registry(
    *,
    as_of: date | None = None,
    instruments: list[dict[str, Any]] | None = None,
    review_months: int = INSTRUMENT_REGISTRY_REVIEW_MONTHS,
) -> dict[str, Any]:
    """고정 구현 예시의 수동 확인일과 공식 URL이 아직 유효한지 검사한다.

    네트워크를 자동 호출하거나 상품의 적합성을 인증하지 않는다. 다만 오래된 고정
    레지스트리를 영구히 신뢰해 금액 판단을 만드는 경로는 실패-폐쇄로 막는다.
    """
    if review_months < 1 or review_months > 24:
        raise ValueError("상품 레지스트리 재확인 주기는 1~24개월이어야 해요.")
    today = as_of or date.today()
    rows = INSTRUMENTS if instruments is None else instruments
    issues: list[dict[str, Any]] = []
    reviewed: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()

    for raw in rows:
        item = raw if isinstance(raw, dict) else {}
        symbol = str(item.get("symbol") or "").strip().upper()
        name = str(item.get("name") or "").strip() or None
        verified_raw = str(item.get("verified_at") or "").strip()
        official_url = str(item.get("url") or "").strip()
        common = {
            "symbol": symbol or None,
            "name": name,
            "verified_at": verified_raw or None,
            "next_review_date": None,
            "age_days": None,
            "official_url": official_url or None,
        }
        reason: str | None = None
        verified_date: date | None = None
        if not symbol:
            reason = "상품 코드가 누락됐어요."
        elif symbol in seen_symbols:
            reason = f"상품 코드 {symbol}가 중복됐어요."
        else:
            seen_symbols.add(symbol)
        if reason is None and not name:
            reason = f"{symbol}의 상품명이 누락됐어요."
        if reason is None and not _is_public_https_url(official_url):
            reason = f"{symbol}의 공개 HTTPS 공식 상품 URL을 확인할 수 없어요."
        if reason is None:
            try:
                verified_date = date.fromisoformat(verified_raw)
            except ValueError:
                reason = f"{symbol}의 상품 확인일을 읽을 수 없어요."
        if reason is None and verified_date is not None and verified_date > today:
            reason = f"{symbol}의 상품 확인일이 미래예요."

        next_review: date | None = None
        if verified_date is not None:
            month_index = verified_date.year * 12 + verified_date.month - 1 + review_months
            due_year, due_zero_based_month = divmod(month_index, 12)
            due_month = due_zero_based_month + 1
            next_review = date(
                due_year,
                due_month,
                min(verified_date.day, monthrange(due_year, due_month)[1]),
            )
            common["next_review_date"] = next_review.isoformat()
            common["age_days"] = (today - verified_date).days
        if reason is None and next_review is not None and today >= next_review:
            reason = (
                f"{symbol}은 {verified_raw} 확인 뒤 {review_months}개월이 지나 상품 목적과 "
                "공식 페이지를 다시 확인해야 해요."
            )

        result = {**common, "status": "blocked" if reason else "current"}
        if reason:
            result["reason"] = reason
            issues.append(result)
        else:
            reviewed.append(result)

    within_limit = bool(rows) and not issues and len(reviewed) == len(rows)
    next_dates = [
        date.fromisoformat(str(row["next_review_date"]))
        for row in reviewed if row.get("next_review_date")
    ]
    next_review_date = min(next_dates).isoformat() if next_dates else None
    if within_limit:
        message = (
            f"고정 상품 예시 {len(reviewed)}개의 공개 HTTPS 공식 페이지와 수동 확인일을 "
            f"검사했어요. {next_review_date} 전에 다시 확인해야 하며, 상품 적합성이나 "
            "미래 성과를 인증하는 검사는 아니에요."
        )
        status = "current"
    elif not rows:
        message = "고정 상품 예시가 없어 금액 판단에 사용할 구현 수단을 확인할 수 없어요."
        status = "blocked"
    else:
        message = (
            "고정 상품 예시의 공식 페이지 또는 최근 수동 확인 근거가 부족해 금액 판단을 "
            "잠갔어요: " + "; ".join(str(row["reason"]) for row in issues)
        )
        status = "blocked"
    return {
        "status": status,
        "is_current": within_limit,
        "review_months": review_months,
        "checked_at": today.isoformat(),
        "next_review_date": next_review_date,
        "reviewed_instruments": reviewed,
        "issues": issues,
        "message": message,
        "boundary": (
            "이 검사는 코드에 기록된 공식 URL 형식과 마지막 수동 확인일의 최신성만 확인해요. "
            "페이지 내용을 자동 검증하거나 비용·추적오차·유동성·수익을 보장하지 않아요."
        ),
    }


def _allocate_whole_won(amount: int, weights: dict[str, float]) -> dict[str, int]:
    raw = {asset: amount * max(weights.get(asset, 0.0), 0.0) for asset in ASSET_CLASSES}
    total_weight = sum(raw.values())
    if total_weight <= 0:
        return {asset: 0 for asset in ASSET_CLASSES}
    scaled = {asset: raw[asset] / total_weight * amount for asset in ASSET_CLASSES}
    result = {asset: int(scaled[asset]) for asset in ASSET_CLASSES}
    remainder = amount - sum(result.values())
    order = sorted(ASSET_CLASSES, key=lambda asset: scaled[asset] - result[asset], reverse=True)
    for asset in order[:remainder]:
        result[asset] += 1
    return result


def build_contribution_plan(
    monthly_amount_krw: float,
    contribution_day: int,
    target_weights: dict[str, float],
    *,
    current_values_krw: dict[str, float] | None = None,
    can_invest: bool = True,
    blocked_reason: str | None = None,
) -> dict[str, Any]:
    """새 돈을 매도보다 먼저 부족 자산군에 배분하는 월 적립 규칙을 만든다."""
    if set(target_weights) != set(ASSET_CLASSES) or abs(sum(target_weights.values()) - 100.0) > 1e-6:
        raise ValueError("target_weights 는 주식·채권·금·현금 합이 100이어야 해요.")
    amount = int(round(float(monthly_amount_krw)))
    if amount < 0:
        raise ValueError("monthly_contribution_krw 는 0 이상이어야 해요.")
    if not 1 <= int(contribution_day) <= 28:
        raise ValueError("monthly_contribution_day 는 1~28 사이여야 해요.")

    if not can_invest:
        return {
            "status": "blocked", "monthly_amount_krw": amount,
            "contribution_day": int(contribution_day),
            "allocations_krw": {asset: 0 for asset in ASSET_CLASSES},
            "method": "none",
            "reason": blocked_reason or "투자 준비 항목을 해결하기 전에는 월 적립을 시작하지 않아요.",
        }
    if amount == 0:
        return {
            "status": "setup_needed", "monthly_amount_krw": 0,
            "contribution_day": int(contribution_day),
            "allocations_krw": {asset: 0 for asset in ASSET_CLASSES},
            "method": "none",
            "reason": "수익률보다 먼저, 무리 없이 계속 낼 수 있는 월 적립금부터 정하세요.",
        }

    method = "target_split"
    reason = "계좌를 연결하지 않아 최종 목표비중대로 새 투자금을 나눴어요."
    allocation_weights = target_weights
    if current_values_krw is not None:
        current = {asset: max(float(current_values_krw.get(asset, 0.0)), 0.0) for asset in ASSET_CLASSES}
        total_after = sum(current.values()) + amount
        deficits = {
            asset: max(total_after * target_weights[asset] / 100 - current[asset], 0.0)
            for asset in ASSET_CLASSES
        }
        if sum(deficits.values()) > 0:
            allocation_weights = deficits
            method = "underweight_first"
            reason = "현재 계좌에서 목표보다 부족한 자산군에 새 투자금을 먼저 배분했어요. 매도는 만들지 않아요."

    allocations = _allocate_whole_won(amount, allocation_weights)
    return {
        "status": "ready", "monthly_amount_krw": amount,
        "contribution_day": int(contribution_day),
        "allocations_krw": allocations,
        "method": method, "reason": reason,
    }


def account_pilot_methodology() -> dict[str, Any]:
    """실계좌 관찰만 재시작시키는 독립 측정 방법을 정규화한다."""
    return {
        "pilot_policy_version": ACCOUNT_PILOT_POLICY_VERSION,
        "observation_schema_version": ACCOUNT_OBSERVATION_SCHEMA_VERSION,
        "observation_integrity": {
            "version": ACCOUNT_OBSERVATION_INTEGRITY_VERSION,
            "algorithm": "sha256_canonical_json",
            "scope": "entire_observation_except_record_sha256",
            "required_for_current_policy": True,
            "mismatch_treatment": "invalid_and_block_all_amount_suggestions",
            "amount_treatment": (
                "block_contribution_rebalancing_entry_and_large_allocation"
            ),
            "checksum_is_signature": False,
        },
        "observation_file_integrity": {
            "schema_version": ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION,
            "version": ACCOUNT_OBSERVATION_FILE_INTEGRITY_VERSION,
            "algorithm": "sha256_canonical_json",
            "scope": "entire_observation_file_except_record_sha256",
            "source": ACCOUNT_OBSERVATION_FILE_DATA_SOURCE,
            "record_count_and_order_bound": True,
            "required_for_current_policy": True,
            "legacy_treatment": "audit_only_and_migrate_on_next_write",
            "mismatch_treatment": "block_all_amount_suggestions",
            "checksum_is_signature": False,
        },
        "return_method": "modified_dietz_or_cash_flow_time_twr",
        "required_intervals": ACCOUNT_PILOT_REQUIRED_INTERVALS,
        "minimum_interval_days": ACCOUNT_PILOT_MIN_INTERVAL_DAYS,
        "early_loss_checkpoint_supported": True,
        "early_loss_checkpoint_counts_as_monthly_return": False,
        "early_loss_checkpoint_resets_monthly_baseline": True,
        "observation_retention": "append_only_no_automatic_truncation",
        "observation_capacity_behavior": "reject_new_write_without_deleting_history",
        "cash_flow_valuation_retention": "append_only_no_automatic_truncation",
        "cash_flow_valuation_capacity_behavior": (
            "reject_new_write_without_deleting_history"
        ),
        "cash_flow_valuation_schema_version": (
            ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION
        ),
        "cash_flow_valuation_integrity": {
            "version": ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION,
            "algorithm": "sha256_canonical_json",
            "scope": "entire_valuation_except_record_sha256",
            "required_for_current_policy": True,
            "mismatch_treatment": "exclude_from_linking_and_block_all_amount_suggestions",
            "checksum_is_signature": False,
        },
        "cash_flow_valuation_file_integrity": {
            "schema_version": ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION,
            "version": ACCOUNT_CASH_FLOW_VALUATION_FILE_INTEGRITY_VERSION,
            "algorithm": "sha256_canonical_json",
            "scope": "entire_valuation_file_except_record_sha256",
            "source": ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE,
            "record_count_and_order_bound": True,
            "required_for_current_policy": True,
            "legacy_treatment": "audit_only_and_migrate_on_next_write",
            "mismatch_treatment": "block_all_amount_suggestions",
            "checksum_is_signature": False,
        },
        "audit_write_serialization": "thread_lock_and_sidecar_flock",
        "audit_write_durability": "file_fsync_atomic_replace_directory_fsync",
        "maximum_interval_days": ACCOUNT_PILOT_MAX_INTERVAL_DAYS,
        "long_gap_treatment": "preserve_as_restart_baseline_without_return",
        "long_gap_return_method": "not_calculated",
        "long_gap_loss_surveillance": (
            "cash_flow_adjusted_endpoint_return_not_monthly_performance"
        ),
        "long_gap_erases_loss_breach": False,
        "cash_flow_dates_required": True,
        "large_cash_flow_pct": ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
        "large_cash_flow_basis": "gross_absolute_flows_divided_by_beginning_value",
        "large_cash_flow_requires_subperiod_valuation": True,
        "large_cash_flow_readiness_treatment": (
            "reset_streak_even_when_cash_flow_time_valued"
        ),
        "cash_flow_time_valued_usage": (
            "performance_and_loss_surveillance_not_readiness_streak"
        ),
        "subperiod_valuation_supported": True,
        "subperiod_valuation_source": "toss_account_query_before_each_external_cash_flow",
        "subperiod_linking": "geometric",
        "subperiod_snapshot_selection": "latest_same_policy_date_amount_snapshot",
        "account_value_source": "toss_holdings_item_market_value_amount",
        "holdings_summary_reconciliation": "per_currency_before_fx_required",
        "holdings_reconciliation_tolerance_pct": (
            ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT
        ),
        "buying_power_added_after_holdings_reconciliation": True,
        "buying_power_validation": (
            "required_currency_match_finite_nonnegative_cash_buying_power"
        ),
        "exchange_rate_validation": (
            "official_pair_positive_finite_rate_and_current_validity_window"
        ),
        "holdings_api_scope": "kr_us_stocks_excludes_overseas_options_and_bonds",
        "holdings_api_scope_confirmation_required": True,
        "security_type_source": "fresh_get_api_v1_stocks_for_all_current_holdings",
        "active_warning_source": (
            "fresh_get_api_v1_stocks_symbol_warnings_for_korean_current_holdings"
        ),
        "missing_security_type_treatment": "unclassified_and_blocked",
        "instrument_eligibility": (
            "active_non_suspended_non_liquidation_unleveraged_no_blocking_warning_and_"
            "registered_core_or_aggregate_satellite_limit_required"
        ),
        "non_registry_satellite_total_limit_pct": (
            NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT
        ),
        "blocking_active_warning_policy": "all_except_transient_vi",
        "ineligible_instrument_observation_treatment": "retain_loss_observations_but_block_amounts",
        "instrument_eligibility_snapshot_required_per_observation": True,
        "ineligible_interval_treatment": "exclude_from_adherence_but_retain_loss_surveillance",
        "policy_fingerprint_scope": "risk_level_and_asset_classification",
        "registered_instrument_classification_precedence": True,
        "known_stock_classification": "equity_even_when_override_conflicts",
        "classification_override_scope": "unregistered_non_stock_or_unknown_only",
        "maximum_target_deviation_pct": PORTFOLIO_REBALANCE_THRESHOLD_PCT,
        "target_deviation_trigger": "greater_than_or_equal",
        "loss_ceiling": "minimum_of_declared_pct_and_krw_budget_pct",
        "loss_ceiling_snapshot_source": "server_profile_at_each_observation",
        "interval_loss_ceiling": "minimum_of_start_end_and_current",
        "later_ceiling_increase_erases_breach": False,
        "loss_breach_scope": "maximum_drawdown_across_all_loss_surveillance_segments",
        "loss_surveillance_scope": (
            "all_valid_cash_flow_qualified_intervals_regardless_of_allocation_adherence"
        ),
        "allocation_deviation_erases_loss_breach": False,
        "measurement_breaks_erase_loss_breach": False,
        "loss_breach_readiness_precedence": (
            "blocked_regardless_of_operational_status"
        ),
        "drawdown_observation_boundary": "recorded_endpoints_only",
        "intraperiod_troughs_captured": False,
        "prior_policy_loss_experience": (
            "analyze_each_policy_separately_without_linking_returns"
        ),
        "prior_policy_loss_experience_effect": (
            "persistent_warning_not_current_policy_performance"
        ),
        "cash_flow_correction_scope": "all_policy_observations_by_server_timestamp",
        "prior_policy_breach_correction_supported": True,
        "cash_flow_correction_immutable_fields": (
            "account_value_allocation_loss_ceiling"
        ),
        "superseded_breach_calculation_retained": True,
        "superseded_breach_effect": "audit_notice_only_not_active_breach",
        "cumulative_return_scope": "current_trailing_qualified_segment",
    }


def operating_policy_methodology() -> dict[str, Any]:
    """행동 기록과 검증 결과의 의미를 바꾸는 고정 방법론을 정규화한다.

    반환값은 상수의 복사본이므로 호출자가 수정해도 실제 운용 규칙은 바뀌지 않는다.
    이 명세와 지문은 서로 다른 검증 방법의 기록을 섞지 않기 위한 것이며, 수익이나
    안전성을 인증하는 전자서명이 아니다.
    """
    return {
        "policy_version": OPERATING_POLICY_VERSION,
        "allocations": {
            risk: {asset: float(weights[asset]) for asset in ASSET_CLASSES}
            for risk, weights in BASE_ALLOCATIONS.items()
        },
        "market_rule": {
            "signal_symbol": "VT",
            "signal_basis": "completed_month_end_close",
            "lookback_months": MARKET_TREND_LOOKBACK_MONTHS,
            "confirmation_months": MARKET_TREND_CONFIRMATION_MONTHS,
            "apply_from_next_month": True,
            "cache": {
                "schema_version": 2,
                "record_integrity_version": 1,
                "algorithm": "sha256_canonical_json",
                "scope": "entire_cache_record_except_record_sha256",
                "required_data_source": "toss_market_api",
                "completed_month_rollback_blocked": True,
                "invalid_or_legacy_treatment": "neutral_without_market_tilt",
                "checksum_is_signature": False,
            },
            "tilts_pct": {
                regime: {asset: float(tilt[asset]) for asset in ASSET_CLASSES}
                for regime, tilt in REGIME_TILTS.items()
            },
        },
        "rebalancing": {
            "cadence": "quarterly",
            "threshold_pct": PORTFOLIO_REBALANCE_THRESHOLD_PCT,
            "trigger_scope": "any_asset_at_or_above_threshold",
            "rebalance_scope_after_trigger": "all_nonzero_target_gaps",
            "cash_first": True,
            "cash_allocation_order": "largest_asset_class_deficit_first",
            "noncash_reduction_only_after_excess_cash": True,
        },
        "fixed_stress_scenarios": [
            {
                "id": str(scenario["id"]),
                "name": str(scenario["name"]),
                "description": str(scenario["description"]),
                "shocks_pct": {
                    asset: float(scenario["shocks_pct"][asset])
                    for asset in ASSET_CLASSES
                },
            }
            for scenario in FIXED_STRESS_SCENARIOS
        ],
        "historical_evidence": {
            "minimum_months": MIN_TOTAL_RETURN_EVIDENCE_MONTHS,
            "maximum_lag_months": MAX_EVIDENCE_LAG_MONTHS,
            "minimum_goal_windows": MIN_HISTORICAL_GOAL_WINDOWS,
            "minimum_distinct_risky_returns": MIN_DISTINCT_RISKY_RETURNS,
            "material_equity_drawdown_pct": MATERIAL_EQUITY_DRAWDOWN_PCT,
            "requires_negative_bond_12m": True,
            "requires_joint_equity_bond_down_month": True,
            "provenance_schema_version": EVIDENCE_PROVENANCE_SCHEMA_VERSION,
            "revision_schema_version": EVIDENCE_REVISION_SCHEMA_VERSION,
            "profile_binding_schema_version": EVIDENCE_PROFILE_BINDING_SCHEMA_VERSION,
            "profile_evidence_revision_match_required": True,
            "record_schema_version": EVIDENCE_RECORD_SCHEMA_VERSION,
            "record_integrity": {
                "version": EVIDENCE_RECORD_INTEGRITY_VERSION,
                "algorithm": "sha256_canonical_json",
                "scope": "entire_evidence_record_except_record_sha256",
                "source": "portfolio_evidence_endpoint",
                "required_for_current_policy": True,
                "mismatch_treatment": "block_historical_evidence_and_large_allocation",
                "checksum_is_signature": False,
            },
            "append_only_updates_keep_policy": True,
            "replacement_resets_policy_records": True,
        },
        "path_resampling": {
            "count": PATH_RESAMPLE_COUNT,
            "block_months": PATH_RESAMPLE_BLOCK_MONTHS,
            "seed": PATH_RESAMPLE_SEED,
            "mdd_percentile": PATH_RESAMPLE_MDD_PERCENTILE,
            "goal_percentile": PATH_RESAMPLE_GOAL_PERCENTILE,
            "dominance_block_pct": PATH_DOMINANCE_BLOCK_PCT,
        },
        "goal": {
            "additional_cost_stress_pct": GOAL_COST_STRESS_PCT,
            "cost_headroom_cap_pct": GOAL_COST_HEADROOM_CAP_PCT,
        },
        "cost_defaults": {
            "additional_annual_cost_pct": DEFAULT_ADDITIONAL_ANNUAL_COST_PCT,
            "rebalance_cost_bps": DEFAULT_REBALANCE_COST_BPS,
        },
        "instrument_registry": {
            "review_months": INSTRUMENT_REGISTRY_REVIEW_MONTHS,
            "all_examples_required_for_amounts": True,
            "public_https_url_required": True,
            "automatic_network_verification": False,
            "stale_treatment": "block_amounts_and_large_allocation",
        },
        "forward_observation": {
            "minimum_months": MIN_FORWARD_OBSERVATION_MONTHS,
            "latest_completed_month_required": True,
        },
        "behavior": {
            "required_review_streak": REQUIRED_REVIEW_STREAK,
            "baseline_before_reviews": True,
            "review_schema_version": OPERATING_REVIEW_SCHEMA_VERSION,
            "review_integrity": {
                "version": OPERATING_REVIEW_INTEGRITY_VERSION,
                "algorithm": "sha256_canonical_json",
                "scope": "entire_review_except_record_sha256",
                "source": "portfolio_review_endpoint",
                "required_for_current_policy": True,
                "mismatch_treatment": (
                    "exclude_from_adherence_and_block_large_allocation"
                ),
                "checksum_is_signature": False,
            },
        },
        "profile": {
            "reconfirmation_months": PROFILE_RECONFIRMATION_MONTHS,
            "record_schema_version": PROFILE_RECORD_SCHEMA_VERSION,
            "record_integrity": {
                "version": PROFILE_RECORD_INTEGRITY_VERSION,
                "algorithm": "sha256_canonical_json",
                "scope": "entire_profile_except_profile_record_sha256",
                "source": PROFILE_RECORD_DATA_SOURCE,
                "required_for_current_policy": True,
                "mismatch_treatment": "block_all_portfolio_analysis_and_writes",
                "legacy_treatment": "require_explicit_profile_resave",
                "checksum_is_signature": False,
            },
        },
        "account": {
            "scope_tolerance_pct": ACCOUNT_SCOPE_TOLERANCE_PCT,
            "single_security_limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            "connected_cash_required_for_large_entry_amounts": True,
            "current_connected_account_required_for_large_allocation": True,
            "buying_power": {
                "source": "cashBuyingPower",
                "margin_excluded_by_api_contract": True,
                "response_currency_must_match_request": True,
                "finite_nonnegative_required": True,
            },
            "exchange_rate": {
                "request": "baseCurrency_and_quoteCurrency",
                "response_pair_must_match_request": True,
                "source": "rate",
                "positive_finite_required": True,
                "valid_from_and_valid_until_required": True,
                "current_time_must_be_inside_validity_window": True,
                "reference_rate_not_execution_rate": True,
            },
            "holdings_api_scope": {
                "included": "kr_and_us_stocks",
                "excluded": ["overseas_options", "direct_bonds"],
                "user_confirmation_required": True,
                "unconfirmed_blocks_amounts_and_large_allocation": True,
            },
            "classification": {
                "security_type_source": "fresh_get_api_v1_stocks_for_all_current_holdings",
                "active_warning_source": (
                    "fresh_get_api_v1_stocks_symbol_warnings_for_korean_current_holdings"
                ),
                "missing_security_type_treatment": "unclassified_and_blocked",
                "instrument_eligibility": (
                    "active_non_suspended_non_liquidation_unleveraged_no_blocking_warning_and_"
                    "registered_core_or_aggregate_satellite_limit_required"
                ),
                "non_registry_satellite_total_limit_pct": (
                    NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT
                ),
                "blocking_active_warning_policy": "all_except_transient_vi",
                "ineligible_instrument_observation_treatment": (
                    "retain_loss_observations_but_block_amounts"
                ),
                "instrument_eligibility_snapshot_required_per_observation": True,
                "ineligible_interval_treatment": (
                    "exclude_from_adherence_but_retain_loss_surveillance"
                ),
                "registered_instrument_precedence": True,
                "known_stock_forced_to_equity": True,
                "override_scope": "unregistered_non_stock_or_unknown_only",
                "conflicting_override_disclosed": True,
            },
            "current_unrealized_loss_guard": {
                "source": "toss_holdings_item_profit_loss_amount_after_cost",
                "summary_reconciliation": "per_currency_before_fx_required",
                "reconciliation_tolerance_pct": (
                    ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT
                ),
                "budget_basis": "negative_of_net_after_cost_profit_loss",
                "actual_liquidation_costs_may_differ": True,
            },
            "reference_loss_recheck": {
                "principal": "current_connected_account_total",
                "inputs": [
                    "fixed_shock",
                    "observed_max_drawdown",
                    "block_resampled_mdd_p90",
                ],
                "aggregation": "maximum_loss_pct",
                "threshold": "less_than_or_equal_to_krw_loss_budget",
            },
            "entry_comparison": {
                "options": ["immediate", "three_month_equal"],
                "ranks_or_recommends": False,
                "each_step_live_recheck_required": True,
                "spendable_cash_source": (
                    "buying_power_capped_by_cash_class_excess"
                ),
                "future_dates_are_authorizations": False,
                "schedule": "rolling_example_not_persisted",
                "loss_disclosure": "incremental_cash_and_full_connected_account",
                "capital_scale_reference": "latest_current_policy_account_observation",
                "maximum_new_cash_step_pct": ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
                "maximum_new_cash_step_boundary": "strictly_less_than",
                "oversized_step_treatment": (
                    "lock_entry_options_and_observe_new_account_scale"
                ),
            },
            "unobserved_cash_continuity": {
                "reference": "latest_current_policy_observation_cash_class_value",
                "current_source": "fresh_connected_account_cash_class_value",
                "threshold_basis": "latest_observation_total_value",
                "maximum_increase_pct": ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
                "boundary": "strictly_less_than",
                "over_limit_treatment": (
                    "block_amounts_and_large_allocation_until_observed"
                ),
            },
            "unobserved_account_scale": {
                "reference": "latest_current_policy_observation_total_value",
                "current_source": "fresh_connected_account_total_value",
                "maximum_increase_pct": ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
                "boundary": "strictly_less_than",
                "over_limit_treatment": (
                    "block_amounts_and_large_allocation_until_observed"
                ),
                "market_gain_treatment": (
                    "conservatively_require_new_observation_when_indistinguishable"
                ),
            },
            "interim_account_loss": {
                "reference": "latest_current_policy_observation_total_value",
                "current_source": "fresh_connected_account_total_value",
                "threshold": (
                    "strictest_of_latest_observation_current_profile_and_krw_budget"
                ),
                "boundary": "strictly_greater_than",
                "cash_flow_ambiguity_treatment": (
                    "block_amounts_until_cash_flows_are_recorded"
                ),
                "over_limit_treatment": (
                    "block_amounts_and_large_allocation_and_prompt_loss_checkpoint"
                ),
            },
            "active_account_pilot_loss": {
                "scope": "current_account_pilot_policy_only",
                "account_connection_required": False,
                "status_independent_breach_flag_required": True,
                "prior_policy_breach_treatment": "warning_not_automatic_block",
                "current_policy_superseded_breach_treatment": (
                    "block_amounts_until_post_amendment_regular_observation"
                ),
                "loss_checkpoint_clears_amendment_recheck": False,
                "active_breach_treatment": (
                    "block_contribution_rebalancing_entry_and_large_allocation"
                ),
            },
            "pilot": account_pilot_methodology(),
        },
        "protected_capital": {
            "stable_income_emergency_months": 3,
            "variable_or_unstable_income_emergency_months": 6,
            "near_term_spending_years": 3,
            "requires_actual_asset_reconciliation": True,
            "requires_nonnegative_cashflow_after_contribution": True,
        },
    }


def operating_policy_methodology_fingerprint() -> str:
    """현재 고정 방법론의 결정적 SHA-256 식별자를 반환한다."""
    encoded = json.dumps(
        operating_policy_methodology(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"m{OPERATING_POLICY_VERSION}-{hashlib.sha256(encoded).hexdigest()}"


def operating_policy_core_methodology_fingerprint() -> str:
    """분기 행동·정책 모형 관찰에만 해당하는 방법 지문을 반환한다."""
    methodology = operating_policy_methodology()
    account_methodology = {
        key: value for key, value in methodology["account"].items()
        if key != "pilot"
    }
    canonical = {
        **methodology,
        "account": account_methodology,
        "separate_methodology_fingerprints": {"account_pilot": True},
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return f"c{OPERATING_POLICY_VERSION}-{hashlib.sha256(encoded).hexdigest()}"


def account_pilot_methodology_fingerprint() -> str:
    """실계좌 파일럿 계산 방법의 독립 SHA-256 식별자를 반환한다."""
    encoded = json.dumps(
        account_pilot_methodology(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"pm{ACCOUNT_PILOT_POLICY_VERSION}-{hashlib.sha256(encoded).hexdigest()}"


def operating_policy_fingerprint(profile: dict[str, Any], risk_level: str) -> str:
    """현재 운용 규칙과 중요한 개인 조건을 재현 가능한 요약 식별자로 묶는다.

    점검 기록이 서로 다른 계획 사이에서 재사용되는 것을 막기 위한 식별자일 뿐,
    데이터 위변조를 막는 전자서명이나 안전성 인증은 아니다.
    """
    if risk_level not in RISK_LEVELS:
        raise ValueError("선택한 위험등급이 올바르지 않아요.")
    overrides = profile.get("classification_overrides") or {}
    if not isinstance(overrides, dict):
        raise ValueError("자산군 분류 수정값이 올바르지 않아요.")
    evidence_revision = profile.get("evidence_revision", 0)
    if type(evidence_revision) is not int or evidence_revision < 0:
        raise ValueError("총수익 증거 개정 번호가 올바르지 않아요.")
    canonical = {
        "version": OPERATING_POLICY_VERSION,
        "risk_level": risk_level,
        "fixed_rules": {
            "methodology_fingerprint": operating_policy_core_methodology_fingerprint(),
            "base_allocation": BASE_ALLOCATIONS[risk_level],
            "market_tilts": REGIME_TILTS,
            "rebalance_threshold_pct": PORTFOLIO_REBALANCE_THRESHOLD_PCT,
            "review_cadence": "quarterly",
            "baseline_before_quarterly_reviews": True,
            "single_security_warning_pct": SINGLE_SECURITY_LIMIT_PCT,
        },
        "personal_rules": {
            "primary_goal": str(profile.get("primary_goal") or "").strip(),
            "target_amount_krw": int(round(
                float(profile.get("target_amount_krw") or 0),
            )),
            "target_amount_basis": str(
                profile.get("target_amount_basis") or "future_nominal"
            ),
            "inflation_assumption_pct": round(
                float(profile.get("inflation_assumption_pct") or 0), 4,
            ),
            "horizon_years": int(profile.get("horizon_years") or 0),
            "near_term_funds_separated": bool(profile.get("near_term_funds_separated")),
            "emergency_fund_months": round(
                float(profile.get("emergency_fund_months") or 0), 4,
            ),
            "income_stability": str(profile.get("income_stability") or ""),
            "debt_status": str(profile.get("debt_status") or ""),
            "max_loss_tolerance": str(profile.get("max_loss_tolerance") or ""),
            "loss_reaction": str(profile.get("loss_reaction") or ""),
            "monthly_contribution_krw": int(round(
                float(profile.get("monthly_contribution_krw") or 0),
            )),
            "monthly_contribution_day": int(profile.get("monthly_contribution_day") or 25),
            "investable_assets_krw": int(round(
                float(profile.get("investable_assets_krw") or 0),
            )),
            "total_financial_assets_krw": int(round(
                float(profile.get("total_financial_assets_krw") or 0),
            )),
            "monthly_essential_expenses_krw": int(round(
                float(profile.get("monthly_essential_expenses_krw") or 0),
            )),
            "monthly_net_income_krw": int(round(
                float(profile.get("monthly_net_income_krw") or 0),
            )),
            "monthly_debt_payments_krw": int(round(
                float(profile.get("monthly_debt_payments_krw") or 0),
            )),
            "emergency_reserve_krw": int(round(
                float(profile.get("emergency_reserve_krw") or 0),
            )),
            "near_term_spending_krw": int(round(
                float(profile.get("near_term_spending_krw") or 0),
            )),
            "near_term_protected_funds_krw": int(round(
                float(profile.get("near_term_protected_funds_krw") or 0),
            )),
            "max_loss_budget_krw": int(round(
                float(profile.get("max_loss_budget_krw") or 0),
            )),
            "cost_assumptions": resolve_cost_assumptions(profile),
            "evidence_revision": evidence_revision,
            "classification_overrides": {
                str(symbol).upper(): str(asset)
                for symbol, asset in sorted(overrides.items(), key=lambda row: str(row[0]).upper())
            },
        },
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return f"v{OPERATING_POLICY_VERSION}-{hashlib.sha256(encoded).hexdigest()}"


def account_pilot_policy_fingerprint(profile: dict[str, Any], risk_level: str) -> str:
    """실계좌 수익 관찰을 계속할 수 있는 독립 정책 식별자를 만든다.

    투자 가능 자산·총자산·손실예산과 같은 최신 금액은 적립·시장 변동으로
    바뀌어도 같은 자산배분의 실제 수익 관찰을 무효화하지 않는다. 대신 최신
    금액·손실 기준은 관찰 전체에 매번 다시 적용한다. 위험등급, 측정 방법,
    자산군 분류가 바뀌면 비교 기준이 달라지므로 새 기준점을 요구한다.
    """
    if risk_level not in RISK_LEVELS:
        raise ValueError("선택한 위험등급이 올바르지 않아요.")
    overrides = profile.get("classification_overrides") or {}
    if not isinstance(overrides, dict):
        raise ValueError("자산군 분류 수정값이 올바르지 않아요.")
    evidence_revision = profile.get("evidence_revision", 0)
    if type(evidence_revision) is not int or evidence_revision < 0:
        raise ValueError("총수익 증거 개정 번호가 올바르지 않아요.")
    canonical = {
        "pilot_policy_version": ACCOUNT_PILOT_POLICY_VERSION,
        "methodology_fingerprint": account_pilot_methodology_fingerprint(),
        "risk_level": risk_level,
        "evidence_revision": evidence_revision,
        "base_allocation": BASE_ALLOCATIONS[risk_level],
        "market_tilts": REGIME_TILTS,
        "registered_instruments": {
            str(item["symbol"]).upper(): str(item["asset_class"])
            for item in sorted(INSTRUMENTS, key=lambda row: str(row["symbol"]).upper())
        },
        "classification_overrides": {
            str(symbol).upper(): str(asset)
            for symbol, asset in sorted(overrides.items(), key=lambda row: str(row[0]).upper())
        },
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return f"p{ACCOUNT_PILOT_POLICY_VERSION}-{hashlib.sha256(encoded).hexdigest()}"


def profile_record_integrity_required(profile: dict[str, Any]) -> bool:
    """프로필 보호 필드가 하나라도 있으면 현재 전체 레코드 검증을 강제한다."""
    if not isinstance(profile, dict):
        return False
    return bool(
        any(
            key in profile
            for key in (
                "profile_record_schema_version",
                "profile_record_integrity_version",
                "profile_data_source",
                "profile_record_sha256",
            )
        )
    )


def profile_record_sha256(profile: dict[str, Any]) -> str:
    """설문과 운용 상태를 포함한 프로필 전체의 재현 가능한 체크섬을 만든다."""
    if not isinstance(profile, dict):
        raise ValueError("포트폴리오 프로필은 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in profile.items()
        if key != "profile_record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("프로필을 무결성 지문으로 직렬화할 수 없어요.") from exc
    return hashlib.sha256(encoded).hexdigest()


def verify_profile_record(
    profile: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """프로필의 스키마·저장 출처·내부 점검 이력·전체 체크섬을 검증한다."""
    if not required:
        return {"valid": True, "required": False, "error": None}
    try:
        if not isinstance(profile, dict):
            raise ValueError("포트폴리오 프로필은 객체 형식이어야 해요.")
        if profile.get("profile_record_schema_version") != PROFILE_RECORD_SCHEMA_VERSION:
            raise ValueError(
                f"프로필 레코드 스키마가 v{PROFILE_RECORD_SCHEMA_VERSION}가 아니에요."
            )
        if (
            profile.get("profile_record_integrity_version")
            != PROFILE_RECORD_INTEGRITY_VERSION
        ):
            raise ValueError("프로필 레코드 무결성 버전이 현재 방식과 다릅니다.")
        if str(profile.get("profile_data_source") or "") != PROFILE_RECORD_DATA_SOURCE:
            raise ValueError("프로필의 서버 저장 출처를 확인할 수 없어요.")
        if profile.get("schema_version") != 1:
            raise ValueError("투자 프로필 설문 스키마가 v1이 아니에요.")
        updated_at = datetime.fromisoformat(str(profile.get("updated_at") or ""))
        if updated_at.tzinfo is None or updated_at.utcoffset() is None:
            raise ValueError("프로필 저장 시각에 시간대가 없어요.")

        review_history = profile.get("review_history", [])
        if not isinstance(review_history, list) or any(
            not isinstance(review, dict) for review in review_history
        ):
            raise ValueError("저장된 분기 점검 이력 형식이 올바르지 않아요.")
        for review in review_history:
            review_required = operating_review_integrity_required(review)
            review_verification = verify_operating_review_record(
                review, required=review_required,
            )
            if not review_verification["valid"]:
                raise ValueError(
                    "프로필 안의 분기 점검 기록 무결성이 맞지 않아요. "
                    + str(review_verification["error"])
                )

        stored_sha256 = str(profile.get("profile_record_sha256") or "").strip().lower()
        if len(stored_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_sha256
        ):
            raise ValueError("프로필 레코드 SHA-256이 누락되거나 올바르지 않아요.")
        expected_sha256 = profile_record_sha256(profile)
        if not hmac.compare_digest(stored_sha256, expected_sha256):
            raise ValueError("프로필 레코드 SHA-256이 현재 내용과 일치하지 않아요.")
    except (TypeError, ValueError) as exc:
        return {"valid": False, "required": True, "error": str(exc)}
    return {"valid": True, "required": True, "error": None}


def seal_profile_record(profile: dict[str, Any]) -> dict[str, Any]:
    """검증된 서버 쓰기 결과를 현재 프로필 보호 형식으로 봉인한다."""
    if not isinstance(profile, dict):
        raise ValueError("포트폴리오 프로필은 객체 형식이어야 해요.")
    sealed = {
        **profile,
        "profile_record_schema_version": PROFILE_RECORD_SCHEMA_VERSION,
        "profile_record_integrity_version": PROFILE_RECORD_INTEGRITY_VERSION,
        "profile_data_source": PROFILE_RECORD_DATA_SOURCE,
    }
    sealed["profile_record_sha256"] = profile_record_sha256(sealed)
    verification = verify_profile_record(sealed, required=True)
    if not verification["valid"]:
        raise ValueError(str(verification["error"]))
    return sealed


def operating_review_integrity_required(review: dict[str, Any]) -> bool:
    """현재 보호 형식으로 표시된 분기 점검은 정책 지문이 바뀌어도 검증한다."""
    if not isinstance(review, dict):
        return False
    return bool(
        review.get("schema_version") == OPERATING_REVIEW_SCHEMA_VERSION
        or review.get("record_integrity_version")
        == OPERATING_REVIEW_INTEGRITY_VERSION
        or str(review.get("policy_fingerprint") or "").startswith(
            f"v{OPERATING_POLICY_VERSION}-"
        )
    )


def operating_review_record_sha256(review: dict[str, Any]) -> str:
    """분기 점검 한 건의 전체 내용 체크섬을 만든다.

    API 밖 수정과 우발적 손상을 찾기 위한 지문이며 비밀키 전자서명은 아니다.
    """
    if not isinstance(review, dict):
        raise ValueError("분기 점검 기록은 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in review.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("분기 점검 기록을 무결성 지문으로 직렬화할 수 없어요.") from exc
    return hashlib.sha256(encoded).hexdigest()


def verify_operating_review_record(
    review: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """보호 형식 분기 점검의 스키마·출처·내용 체크섬을 검증한다."""
    if not required:
        return {"valid": True, "required": False, "error": None}
    try:
        if not isinstance(review, dict):
            raise ValueError("분기 점검 기록은 객체 형식이어야 해요.")
        if review.get("schema_version") != OPERATING_REVIEW_SCHEMA_VERSION:
            raise ValueError(
                f"분기 점검 스키마가 v{OPERATING_REVIEW_SCHEMA_VERSION}가 아니에요."
            )
        if (
            review.get("record_integrity_version")
            != OPERATING_REVIEW_INTEGRITY_VERSION
        ):
            raise ValueError("분기 점검 무결성 버전이 현재 방식과 다릅니다.")
        if str(review.get("data_source") or "") != "portfolio_review_endpoint":
            raise ValueError("분기 점검의 서버 기록 출처를 확인할 수 없어요.")

        reviewed_at = str(review.get("reviewed_at") or "")
        parsed_reviewed_at = date.fromisoformat(reviewed_at)
        if parsed_reviewed_at.isoformat() != reviewed_at:
            raise ValueError("분기 점검일 형식이 올바르지 않아요.")

        policy_fingerprint = str(review.get("policy_fingerprint") or "").strip()
        prefix, separator, digest = policy_fingerprint.partition("-")
        if (
            separator != "-"
            or not prefix.startswith("v")
            or not prefix[1:].isdigit()
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest.lower())
        ):
            raise ValueError("분기 점검의 운용정책 지문이 올바르지 않아요.")

        checks = (
            "no_impulse_trades",
            "protected_funds_untouched",
            "allocation_based_decisions",
        )
        if any(type(review.get(key)) is not bool for key in checks):
            raise ValueError("분기 점검의 세 가지 운용 규칙 값이 올바르지 않아요.")
        if type(review.get("baseline_only")) is not bool:
            raise ValueError("분기 점검의 정책 시작점 표시가 올바르지 않아요.")
        if type(review.get("rules_followed")) is not bool:
            raise ValueError("분기 점검의 규칙 준수 결과가 올바르지 않아요.")
        expected_followed = (
            False if review["baseline_only"]
            else all(bool(review[key]) for key in checks)
        )
        if review["rules_followed"] is not expected_followed:
            raise ValueError("분기 점검의 규칙 준수 결과와 확인값이 일치하지 않아요.")
        if review["baseline_only"] and not all(bool(review[key]) for key in checks):
            raise ValueError("정책 시작 기준점의 운용 규칙 확인값이 올바르지 않아요.")

        stored_sha256 = str(review.get("record_sha256") or "").strip().lower()
        if len(stored_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_sha256
        ):
            raise ValueError("분기 점검 레코드 SHA-256이 누락되거나 올바르지 않아요.")
        expected_sha256 = operating_review_record_sha256(review)
        if not hmac.compare_digest(stored_sha256, expected_sha256):
            raise ValueError("분기 점검 레코드 SHA-256이 현재 내용과 일치하지 않아요.")
    except (TypeError, ValueError) as exc:
        return {"valid": False, "required": True, "error": str(exc)}
    return {"valid": True, "required": True, "error": None}


def total_return_evidence_record_integrity_required(
    evidence: dict[str, Any],
) -> bool:
    """보호 형식으로 표시된 총수익 증거 파일은 전체 레코드를 검증한다."""
    if not isinstance(evidence, dict):
        return False
    return bool(
        any(
            key in evidence
            for key in (
                "record_schema_version",
                "record_integrity_version",
                "record_sha256",
            )
        )
        or evidence.get("data_source") == "portfolio_evidence_endpoint"
    )


def total_return_evidence_record_sha256(evidence: dict[str, Any]) -> str:
    """프로필 연결과 저장 시각까지 포함한 총수익 증거 전체 체크섬을 만든다."""
    if not isinstance(evidence, dict):
        raise ValueError("총수익 증거는 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in evidence.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("총수익 증거를 무결성 지문으로 직렬화할 수 없어요.") from exc
    return hashlib.sha256(encoded).hexdigest()


def verify_total_return_evidence_record(
    evidence: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """총수익 증거 파일의 스키마·서버 출처·프로필 연결·전체 체크섬을 검증한다."""
    if not required:
        return {"valid": True, "required": False, "error": None}
    try:
        if not isinstance(evidence, dict):
            raise ValueError("총수익 증거는 객체 형식이어야 해요.")
        if evidence.get("record_schema_version") != EVIDENCE_RECORD_SCHEMA_VERSION:
            raise ValueError(
                f"총수익 증거 레코드 스키마가 v{EVIDENCE_RECORD_SCHEMA_VERSION}가 아니에요."
            )
        if (
            evidence.get("record_integrity_version")
            != EVIDENCE_RECORD_INTEGRITY_VERSION
        ):
            raise ValueError("총수익 증거 레코드 무결성 버전이 현재 방식과 다릅니다.")
        if str(evidence.get("data_source") or "") != "portfolio_evidence_endpoint":
            raise ValueError("총수익 증거의 서버 저장 출처를 확인할 수 없어요.")
        saved_at = datetime.fromisoformat(str(evidence.get("saved_at") or ""))
        if saved_at.tzinfo is None or saved_at.utcoffset() is None:
            raise ValueError("총수익 증거 저장 시각에 시간대가 없어요.")
        binding = evidence.get("profile_binding")
        if not isinstance(binding, dict):
            raise ValueError("총수익 증거의 프로필 연결 정보가 없어요.")
        if (
            binding.get("schema_version") != EVIDENCE_PROFILE_BINDING_SCHEMA_VERSION
            or type(binding.get("evidence_revision")) is not int
            or binding["evidence_revision"] < 0
        ):
            raise ValueError("총수익 증거의 프로필 연결 정보가 올바르지 않아요.")
        stored_sha256 = str(evidence.get("record_sha256") or "").strip().lower()
        if len(stored_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_sha256
        ):
            raise ValueError("총수익 증거 레코드 SHA-256이 누락되거나 올바르지 않아요.")
        expected_sha256 = total_return_evidence_record_sha256(evidence)
        if not hmac.compare_digest(stored_sha256, expected_sha256):
            raise ValueError("총수익 증거 레코드 SHA-256이 현재 내용과 일치하지 않아요.")
    except (TypeError, ValueError) as exc:
        return {"valid": False, "required": True, "error": str(exc)}
    return {"valid": True, "required": True, "error": None}


def account_observations_fingerprint(observations: list[dict[str, Any]]) -> str:
    """관찰·정정 감사이력 전체의 재현 가능한 내용 SHA-256을 반환한다."""
    if not isinstance(observations, list) or any(
        not isinstance(item, dict) for item in observations
    ):
        raise ValueError("실계좌 관찰 목록 형식이 올바르지 않아요.")
    try:
        encoded = json.dumps(
            observations,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "실계좌 관찰 목록을 무결성 지문으로 직렬화할 수 없어요."
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def account_observation_file_record_sha256(payload: dict[str, Any]) -> str:
    """관찰 개수·순서·내용을 포함한 저장 파일 전체 체크섬을 만든다."""
    if not isinstance(payload, dict):
        raise ValueError("실계좌 관찰 저장 파일은 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in payload.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "실계좌 관찰 저장 파일을 무결성 지문으로 직렬화할 수 없어요."
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def seal_account_observation_file(
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    """관찰 목록을 전체 파일 봉인 형식으로 만든다."""
    observations_sha256 = account_observations_fingerprint(observations)
    payload: dict[str, Any] = {
        "schema_version": ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION,
        "record_integrity_version": ACCOUNT_OBSERVATION_FILE_INTEGRITY_VERSION,
        "data_source": ACCOUNT_OBSERVATION_FILE_DATA_SOURCE,
        "record_count": len(observations),
        "observations_sha256": observations_sha256,
        "items": observations,
    }
    payload["record_sha256"] = account_observation_file_record_sha256(payload)
    return payload


def verify_account_observation_file(payload: Any) -> dict[str, Any]:
    """봉인된 관찰 저장 파일의 스키마·개수·순서·전체 체크섬을 검증한다."""
    try:
        if not isinstance(payload, dict):
            raise ValueError("실계좌 관찰 저장 파일은 봉인된 객체 형식이어야 해요.")
        if payload.get("schema_version") != ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION:
            raise ValueError(
                f"실계좌 관찰 저장 파일 스키마가 "
                f"v{ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION}가 아니에요."
            )
        if (
            payload.get("record_integrity_version")
            != ACCOUNT_OBSERVATION_FILE_INTEGRITY_VERSION
        ):
            raise ValueError("실계좌 관찰 저장 파일 무결성 버전이 현재 방식과 다릅니다.")
        if str(payload.get("data_source") or "") != ACCOUNT_OBSERVATION_FILE_DATA_SOURCE:
            raise ValueError("실계좌 관찰 저장 파일의 서버 저장 출처를 확인할 수 없어요.")
        items = payload.get("items")
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise ValueError("실계좌 관찰 저장 파일의 항목 형식이 올바르지 않아요.")
        record_count = payload.get("record_count")
        if type(record_count) is not int or record_count < 0:
            raise ValueError("실계좌 관찰 저장 파일의 항목 개수가 올바르지 않아요.")
        if record_count != len(items):
            raise ValueError("실계좌 관찰 저장 파일의 항목 개수가 현재 내용과 달라요.")
        stored_items_sha256 = str(
            payload.get("observations_sha256") or ""
        ).strip().lower()
        if len(stored_items_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_items_sha256
        ):
            raise ValueError("실계좌 관찰 목록 SHA-256이 누락되거나 올바르지 않아요.")
        expected_items_sha256 = account_observations_fingerprint(items)
        if not hmac.compare_digest(stored_items_sha256, expected_items_sha256):
            raise ValueError(
                "실계좌 관찰 목록 SHA-256이 현재 개수·순서·내용과 일치하지 않아요."
            )
        stored_record_sha256 = str(
            payload.get("record_sha256") or ""
        ).strip().lower()
        if len(stored_record_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_record_sha256
        ):
            raise ValueError(
                "실계좌 관찰 저장 파일 전체 SHA-256이 누락되거나 올바르지 않아요."
            )
        expected_record_sha256 = account_observation_file_record_sha256(payload)
        if not hmac.compare_digest(stored_record_sha256, expected_record_sha256):
            raise ValueError(
                "실계좌 관찰 저장 파일 전체 SHA-256이 현재 내용과 일치하지 않아요."
            )
    except (TypeError, ValueError) as exc:
        return {"valid": False, "error": str(exc), "items": None}
    return {"valid": True, "error": None, "items": items}


def account_observation_record_sha256(observation: dict[str, Any]) -> str:
    """관찰 한 건의 재현 가능한 체크섬을 만든다.

    체크섬 필드 자신만 제외하고 정정 감사이력과 사용자 확인 입·출금까지 포함한다.
    우발적 손상과 정상 API 밖 수정을 탐지하기 위한 지문이지 비밀키로 서명한 증명은 아니다.
    """
    if not isinstance(observation, dict):
        raise ValueError("실계좌 관찰은 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in observation.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("실계좌 관찰을 무결성 지문으로 직렬화할 수 없어요.") from exc
    return hashlib.sha256(encoded).hexdigest()


def verify_account_observation_record(
    observation: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """현재 보호 형식 관찰의 스키마·출처·전체 레코드 체크섬을 검증한다."""
    if not required:
        return {"valid": True, "required": False, "error": None}
    try:
        schema_version = observation.get("schema_version")
        integrity_version = observation.get("record_integrity_version")
        source = str(observation.get("data_source") or "")
        role = str(observation.get("observation_role") or "")
        stored_sha256 = str(observation.get("record_sha256") or "").strip().lower()
        if schema_version != ACCOUNT_OBSERVATION_SCHEMA_VERSION:
            raise ValueError(
                f"관찰 스키마가 v{ACCOUNT_OBSERVATION_SCHEMA_VERSION}가 아니에요."
            )
        if integrity_version != ACCOUNT_OBSERVATION_INTEGRITY_VERSION:
            raise ValueError("관찰 무결성 버전이 현재 방식과 다릅니다.")
        if source != "toss_account_query":
            raise ValueError("관찰 평가액의 서버 조회 출처를 확인할 수 없어요.")
        if role not in {
            "initial_baseline", "monthly_observation", "restart_baseline",
            "loss_checkpoint",
        }:
            raise ValueError("관찰 역할을 확인할 수 없어요.")
        if schema_version == ACCOUNT_OBSERVATION_SCHEMA_VERSION:
            flows = observation.get("external_cash_flows") or []
            if not isinstance(flows, list):
                raise ValueError("관찰의 외부 입·출금 목록 형식이 올바르지 않아요.")
            for flow in flows:
                if not isinstance(flow, dict):
                    raise ValueError("관찰의 외부 입·출금 항목 형식이 올바르지 않아요.")
                if not str(flow.get("valuation_id") or "").strip():
                    continue
                valuation_sha256 = str(
                    flow.get("valuation_record_sha256") or ""
                ).strip().lower()
                if len(valuation_sha256) != 64 or any(
                    char not in "0123456789abcdef" for char in valuation_sha256
                ):
                    raise ValueError(
                        "연결된 현금흐름 시점 평가의 SHA-256이 누락되거나 올바르지 않아요."
                    )
        if len(stored_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_sha256
        ):
            raise ValueError("관찰 레코드 SHA-256이 누락되거나 올바르지 않아요.")
        expected_sha256 = account_observation_record_sha256(observation)
        if not hmac.compare_digest(stored_sha256, expected_sha256):
            raise ValueError("관찰 레코드 SHA-256이 현재 내용과 일치하지 않아요.")
    except (TypeError, ValueError) as exc:
        return {"valid": False, "required": True, "error": str(exc)}
    return {"valid": True, "required": True, "error": None}


def account_cash_flow_valuations_fingerprint(
    valuations: list[dict[str, Any]],
) -> str:
    """현금흐름 직전 서버 평가 기록 전체의 재현 가능한 내용 SHA-256을 반환한다."""
    if not isinstance(valuations, list) or any(
        not isinstance(item, dict) for item in valuations
    ):
        raise ValueError("현금흐름 시점 평가 목록 형식이 올바르지 않아요.")
    try:
        encoded = json.dumps(
            valuations,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "현금흐름 시점 평가 목록을 무결성 지문으로 직렬화할 수 없어요."
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def account_cash_flow_valuation_file_record_sha256(
    payload: dict[str, Any],
) -> str:
    """현금흐름 평가 개수·순서·내용을 포함한 저장 파일 전체 체크섬을 만든다."""
    if not isinstance(payload, dict):
        raise ValueError("현금흐름 시점 평가 저장 파일은 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in payload.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "현금흐름 시점 평가 저장 파일을 무결성 지문으로 직렬화할 수 없어요."
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def seal_account_cash_flow_valuation_file(
    valuations: list[dict[str, Any]],
) -> dict[str, Any]:
    """현금흐름 시점 평가 목록을 전체 파일 봉인 형식으로 만든다."""
    valuations_sha256 = account_cash_flow_valuations_fingerprint(valuations)
    payload: dict[str, Any] = {
        "schema_version": ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION,
        "record_integrity_version": (
            ACCOUNT_CASH_FLOW_VALUATION_FILE_INTEGRITY_VERSION
        ),
        "data_source": ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE,
        "record_count": len(valuations),
        "valuations_sha256": valuations_sha256,
        "items": valuations,
    }
    payload["record_sha256"] = account_cash_flow_valuation_file_record_sha256(
        payload,
    )
    return payload


def verify_account_cash_flow_valuation_file(payload: Any) -> dict[str, Any]:
    """봉인된 현금흐름 평가 파일의 개수·순서·전체 체크섬을 검증한다."""
    try:
        if not isinstance(payload, dict):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일은 봉인된 객체 형식이어야 해요."
            )
        if (
            payload.get("schema_version")
            != ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION
        ):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일 스키마가 "
                f"v{ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION}가 아니에요."
            )
        if (
            payload.get("record_integrity_version")
            != ACCOUNT_CASH_FLOW_VALUATION_FILE_INTEGRITY_VERSION
        ):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일 무결성 버전이 현재 방식과 다릅니다."
            )
        if (
            str(payload.get("data_source") or "")
            != ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE
        ):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일의 서버 저장 출처를 확인할 수 없어요."
            )
        items = payload.get("items")
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일의 항목 형식이 올바르지 않아요."
            )
        record_count = payload.get("record_count")
        if type(record_count) is not int or record_count < 0:
            raise ValueError(
                "현금흐름 시점 평가 저장 파일의 항목 개수가 올바르지 않아요."
            )
        if record_count != len(items):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일의 항목 개수가 현재 내용과 달라요."
            )
        stored_items_sha256 = str(
            payload.get("valuations_sha256") or ""
        ).strip().lower()
        if len(stored_items_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_items_sha256
        ):
            raise ValueError(
                "현금흐름 시점 평가 목록 SHA-256이 누락되거나 올바르지 않아요."
            )
        expected_items_sha256 = account_cash_flow_valuations_fingerprint(items)
        if not hmac.compare_digest(stored_items_sha256, expected_items_sha256):
            raise ValueError(
                "현금흐름 시점 평가 목록 SHA-256이 현재 개수·순서·내용과 일치하지 않아요."
            )
        stored_record_sha256 = str(
            payload.get("record_sha256") or ""
        ).strip().lower()
        if len(stored_record_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_record_sha256
        ):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일 전체 SHA-256이 누락되거나 올바르지 않아요."
            )
        expected_record_sha256 = account_cash_flow_valuation_file_record_sha256(
            payload,
        )
        if not hmac.compare_digest(stored_record_sha256, expected_record_sha256):
            raise ValueError(
                "현금흐름 시점 평가 저장 파일 전체 SHA-256이 현재 내용과 일치하지 않아요."
            )
    except (TypeError, ValueError) as exc:
        return {"valid": False, "error": str(exc), "items": None}
    return {"valid": True, "error": None, "items": items}


def account_cash_flow_valuation_integrity_required(
    valuation: dict[str, Any],
) -> bool:
    """현재 보호 형식이라고 표시된 평가 기록은 정책 지문 손상도 놓치지 않는다."""
    if not isinstance(valuation, dict):
        return False
    return bool(
        valuation.get("schema_version")
        == ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION
        or valuation.get("record_integrity_version")
        == ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION
        or str(valuation.get("policy_fingerprint") or "").startswith(
            f"p{ACCOUNT_PILOT_POLICY_VERSION}-"
        )
    )


def account_cash_flow_valuation_record_sha256(
    valuation: dict[str, Any],
) -> str:
    """입·출금 직전 서버 평가 한 건의 재현 가능한 체크섬을 만든다."""
    if not isinstance(valuation, dict):
        raise ValueError("현금흐름 시점 평가는 객체 형식이어야 해요.")
    canonical = {
        key: value for key, value in valuation.items()
        if key != "record_sha256"
    }
    try:
        encoded = json.dumps(
            canonical,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "현금흐름 시점 평가를 무결성 지문으로 직렬화할 수 없어요."
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def verify_account_cash_flow_valuation_record(
    valuation: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """현재 보호 형식 평가의 스키마·출처·전체 레코드 체크섬을 검증한다."""
    if not required:
        return {"valid": True, "required": False, "error": None}
    try:
        schema_version = valuation.get("schema_version")
        integrity_version = valuation.get("record_integrity_version")
        source = str(valuation.get("data_source") or "")
        purpose = str(valuation.get("purpose") or "")
        policy_fingerprint = str(
            valuation.get("policy_fingerprint") or ""
        ).strip()
        valuation_id = str(valuation.get("valuation_id") or "").strip().lower()
        stored_sha256 = str(valuation.get("record_sha256") or "").strip().lower()
        if schema_version != ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION:
            raise ValueError(
                "현금흐름 시점 평가 스키마가 "
                f"v{ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION}가 아니에요."
            )
        if integrity_version != ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION:
            raise ValueError("현금흐름 시점 평가 무결성 버전이 현재 방식과 다릅니다.")
        if source != "toss_account_query":
            raise ValueError("현금흐름 시점 평가의 서버 조회 출처를 확인할 수 없어요.")
        if purpose != "before_external_cash_flow":
            raise ValueError("현금흐름 시점 평가의 기록 목적을 확인할 수 없어요.")
        if valuation.get("user_confirmation") is not True:
            raise ValueError("현금흐름 시점 평가의 사용자 확인을 검증할 수 없어요.")
        if not policy_fingerprint:
            raise ValueError("현금흐름 시점 평가의 정책 지문이 없어요.")
        if len(valuation_id) != 64 or any(
            char not in "0123456789abcdef" for char in valuation_id
        ):
            raise ValueError("현금흐름 시점 평가 식별자가 올바르지 않아요.")
        if len(stored_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in stored_sha256
        ):
            raise ValueError("현금흐름 시점 평가 SHA-256이 누락되거나 올바르지 않아요.")
        recorded_at = datetime.fromisoformat(str(valuation.get("recorded_at") or ""))
        expected_on = date.fromisoformat(
            str(valuation.get("expected_occurrence_on") or "")
        )
        if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
            raise ValueError("현금흐름 시점 평가 기록 시각에 시간대가 없어요.")
        if recorded_at.date() != expected_on:
            raise ValueError("현금흐름 예정일이 서버 평가 기록일과 다릅니다.")
        expected_amount = float(valuation.get("expected_amount_krw"))
        total_value = float(valuation.get("total_value_krw"))
        if (
            not math.isfinite(expected_amount) or expected_amount == 0
            or not math.isfinite(total_value) or total_value <= 0
        ):
            raise ValueError("현금흐름 시점 평가액과 예정금액이 올바르지 않아요.")
        expected_sha256 = account_cash_flow_valuation_record_sha256(valuation)
        if not hmac.compare_digest(stored_sha256, expected_sha256):
            raise ValueError("현금흐름 시점 평가 SHA-256이 현재 내용과 일치하지 않아요.")
    except (TypeError, ValueError) as exc:
        return {"valid": False, "required": True, "error": str(exc)}
    return {"valid": True, "required": True, "error": None}


def build_goal_funding_plan(profile: dict[str, Any]) -> dict[str, Any]:
    """목표금액에 필요한 적립과 수익률을 예측 없이 수학적으로 역산한다."""
    goal_target = resolve_goal_target(profile)
    target = goal_target["effective_target_amount_krw"]
    principal = int(round(float(profile.get("investable_assets_krw") or 0)))
    monthly = int(round(float(profile.get("monthly_contribution_krw") or 0)))
    years = int(profile.get("horizon_years") or 0)
    if principal < 0 or monthly < 0:
        raise ValueError("목표금액·투자 가능 자산·월 적립금은 0 이상이어야 해요.")
    if years <= 0:
        raise ValueError("투자기간은 1년 이상이어야 해요.")

    months = years * 12
    zero_return_amount = principal + monthly * months
    zero_return_gap = max(target - zero_return_amount, 0)
    required_monthly_at_zero = (
        max(math.ceil((target - principal) / months), 0) if target > 0 else 0
    )
    additional_monthly_at_zero = max(required_monthly_at_zero - monthly, 0)
    common = {
        **goal_target,
        # 기존 API 소비자는 이 필드를 계산에 사용하므로 환산된 명목 목표를 유지한다.
        "target_amount_krw": target,
        "horizon_years": years,
        "horizon_months": months,
        "starting_amount_krw": principal,
        "monthly_contribution_krw": monthly,
        "zero_return_amount_krw": zero_return_amount,
        "zero_return_gap_krw": zero_return_gap,
        "required_monthly_at_zero_return_krw": required_monthly_at_zero,
        "additional_monthly_at_zero_return_krw": additional_monthly_at_zero,
        "method_note": (
            (
                f"오늘 가치의 목표금액을 연 {goal_target['inflation_assumption_pct']:.1f}% 물가 가정으로 "
                f"{years}년 복리 환산한 미래 명목 원화를 사용해요. 이 물가율은 사용자가 정한 계획 "
                "시나리오이며 물가 예측이나 보장이 아니에요. "
            )
            if goal_target["target_amount_basis"] == "today" else
            "입력한 목표 시점의 명목 원화를 그대로 사용하며 물가가 이미 반영됐다고 간주해요. "
        ) + (
            "월말에 같은 금액을 적립한다고 가정한 단순 복리 역산이고 세금·보수·거래비용은 포함하지 "
            "않아 실제 필요 수익률은 더 높을 수 있어요. 필요한 수익률은 예상·추천·달성확률·보장이 "
            "아니며 위험등급을 올리는 근거가 아니에요."
        ),
    }
    if target == 0:
        return {
            **common,
            "status": "setup_needed",
            "required_annual_return_pct": None,
            "headline": "목표 시점의 금액을 먼저 정하세요",
            "action": (
                "오늘의 구매력 목표를 입력하면 선택한 물가 가정으로 미래 명목금액을 환산해요."
                if goal_target["target_amount_basis"] == "today" else
                "물가를 이미 반영한 미래 명목금액을 입력하면 적립금과 수익 의존도를 계산해요."
            ),
        }
    if target <= zero_return_amount:
        return {
            **common,
            "status": "no_return_needed",
            "required_annual_return_pct": 0.0,
            "headline": "현재 적립 계획은 수익률 0% 가정에서도 목표금액에 도달해요",
            "action": (
                "목표 때문에 더 높은 위험등급을 선택할 필요가 없어요. 실제 시장가치는 변동하므로 "
                "손실 가드와 분기 점검은 그대로 유지하세요."
            ),
        }
    if principal == 0 and monthly == 0:
        return {
            **common,
            "status": "funding_source_needed",
            "required_annual_return_pct": None,
            "headline": "목표를 계산할 투자 원금이나 월 적립금이 없어요",
            "action": "수익률을 가정하기 전에 지속 가능한 월 적립금부터 정하세요.",
        }

    def future_value(monthly_rate: float) -> float:
        try:
            growth = (1 + monthly_rate) ** months
            return principal * growth + monthly * (growth - 1) / monthly_rate
        except OverflowError:
            return math.inf

    low = 0.0
    high = 0.01
    while future_value(high) < target and high < 1.0:
        high = min(high * 2, 1.0)
    if future_value(high) < target:
        return {
            **common,
            "status": "outside_model",
            "required_annual_return_pct": None,
            "headline": "현재 기간과 적립금으로는 필요한 수익률이 계산 범위를 벗어나요",
            "action": "위험을 높이기보다 목표금액·기간·월 적립금을 먼저 다시 정하세요.",
        }
    for _ in range(100):
        midpoint = (low + high) / 2
        if future_value(midpoint) >= target:
            high = midpoint
        else:
            low = midpoint
    required_annual_return = ((1 + high) ** 12 - 1) * 100
    return {
        **common,
        "status": "return_required",
        "required_annual_return_pct": round(required_annual_return, 6),
        "headline": "현재 적립 계획만으로는 목표가 불확실한 시장수익에 의존해요",
        "action": (
            f"수익률을 좇기 전에 월 적립금을 최소 {additional_monthly_at_zero:,}원 늘리거나 "
            "기간·목표금액을 조정하는 선택부터 비교하세요."
        ),
    }


def summarize_adherence(
    review_history: list[dict[str, Any]] | None,
    current_policy_fingerprint: str | None = None,
) -> dict[str, Any]:
    raw_history = review_history or []
    if not isinstance(raw_history, list):
        raw_history = [raw_history]
    valid_history: list[dict[str, Any]] = []
    integrity_checked = 0
    integrity_verified = 0
    integrity_errors = 0
    integrity_required = bool(
        str(current_policy_fingerprint or "").startswith(
            f"v{OPERATING_POLICY_VERSION}-"
        )
    )
    for row in raw_history:
        if not isinstance(row, dict):
            integrity_errors += 1
            continue
        required = operating_review_integrity_required(row)
        integrity_required = integrity_required or required
        verification = verify_operating_review_record(row, required=required)
        if required:
            integrity_checked += 1
        if not verification["valid"]:
            integrity_errors += 1
            continue
        if required:
            integrity_verified += 1
        valid_history.append(row)
    stored_history = sorted(
        valid_history, key=lambda row: str(row.get("reviewed_at", "")),
    )
    policy_history = (
        [
            row for row in stored_history
            if str(row.get("policy_fingerprint") or "") == current_policy_fingerprint
        ]
        if current_policy_fingerprint else stored_history
    )
    history = [row for row in policy_history if not bool(row.get("baseline_only"))]
    baseline_records = [row for row in policy_history if bool(row.get("baseline_only"))]
    excluded_policy_reviews = len(stored_history) - len(policy_history)
    followed = sum(1 for row in history if bool(row.get("rules_followed")))
    streak = 0
    for row in reversed(history):
        if not bool(row.get("rules_followed")):
            break
        streak += 1

    # 한 분기에 여러 번 기록해도 큰 비중 게이트를 빠르게 통과할 수 없도록
    # 각 분기의 마지막 기록만 사용하고 연속된 분기인지도 확인한다.
    quarterly_records: dict[int, dict[str, Any]] = {}
    for row in history:
        try:
            reviewed = date.fromisoformat(str(row.get("reviewed_at", ""))[:10])
        except ValueError:
            continue
        quarter_index = reviewed.year * 4 + (reviewed.month - 1) // 3
        quarterly_records[quarter_index] = row
    quarterly_streak = 0
    previous_quarter: int | None = None
    for quarter_index, row in sorted(quarterly_records.items(), reverse=True):
        if previous_quarter is not None and previous_quarter - quarter_index != 1:
            break
        if not bool(row.get("rules_followed")):
            break
        quarterly_streak += 1
        previous_quarter = quarter_index
    baseline_recorded_at = (
        str(baseline_records[0].get("reviewed_at")) if baseline_records else None
    )
    if integrity_errors:
        message = (
            f"분기 점검 기록 {integrity_errors}건의 스키마·출처 또는 SHA-256이 "
            "맞지 않아 준수 횟수에서 제외했어요. 원본을 확인하기 전에는 큰 비중 검토를 잠가요."
        )
    elif not policy_history and excluded_policy_reviews:
        message = (
            f"이전 운용정책 점검 {excluded_policy_reviews}회는 보관만 하고 현재 정책 기록으로 "
            "인정하지 않아요. 현재 정책의 시작 기준점을 먼저 기록하세요."
        )
    elif not policy_history:
        message = "현재 정책의 시작 기준점을 기록한 뒤 한 분기씩 규칙을 지킨 증거를 쌓으세요."
    elif not history and baseline_recorded_at:
        message = (
            f"정책 시작 기준점 {baseline_recorded_at}을 기록했어요. "
            "최소 한 분기를 지킨 뒤 첫 준수 점검을 기록할 수 있어요."
        )
    elif not history:
        message = "아직 완료된 분기 점검이 없어요. 수익률이 아니라 규칙을 지킨 기록을 쌓아가세요."
    elif quarterly_streak:
        message = (
            f"최근 {quarterly_streak}개 연속 분기에서 운용 규칙을 지켰어요. "
            "이 기록이 예측보다 믿을 만한 근거예요."
        )
    else:
        message = "최근 분기 점검에서 규칙 이탈이 있었어요. 투자금 확대보다 원인을 먼저 기록하세요."
    return {
        "completed_reviews": len(history), "followed_reviews": followed,
        "current_streak": streak,
        "quarterly_streak": quarterly_streak,
        "latest_reviewed_at": (
            str(policy_history[-1].get("reviewed_at")) if policy_history else None
        ),
        "policy_records": len(policy_history),
        "baseline_recorded_at": baseline_recorded_at,
        "stored_reviews": len(raw_history),
        "usable_reviews": len(stored_history),
        "excluded_policy_reviews": excluded_policy_reviews,
        "record_integrity_required": integrity_required,
        "record_integrity_version": OPERATING_REVIEW_INTEGRITY_VERSION,
        "record_schema_version": OPERATING_REVIEW_SCHEMA_VERSION,
        "record_integrity_checked_records": integrity_checked,
        "record_integrity_verified_records": integrity_verified,
        "record_integrity_error_records": integrity_errors,
        "record_integrity_boundary": (
            "각 점검의 전체 내용 체크섬으로 API 밖 수정과 우발적 손상을 탐지해요. "
            "비밀키 전자서명이 아니므로 작성자 신원이나 수익·안전성을 인증하지는 않아요."
        ),
        "policy_fingerprint": current_policy_fingerprint,
        "message": message,
    }


def assess_profile_freshness(
    updated_at: str | None,
    *,
    as_of: date | None = None,
    valid_months: int = PROFILE_RECONFIRMATION_MONTHS,
) -> dict[str, Any]:
    """큰 비중 판단에 쓰는 재무상태 설문이 최근에 다시 확인됐는지 검사한다.

    같은 설문을 다시 저장하는 것은 운용정책 지문을 바꾸지 않는다. 실제 답변이 바뀌면
    기존 지문 규칙에 따라 전진 관찰과 분기 준수 기록이 새 정책으로 분리된다.
    """
    if valid_months < 1 or valid_months > 24:
        raise ValueError("프로필 재확인 주기는 1~24개월이어야 해요.")

    today = as_of or date.today()
    common = {
        "updated_at": str(updated_at).strip() if updated_at else None,
        "updated_date": None,
        "next_confirmation_date": None,
        "age_days": None,
        "valid_months": valid_months,
        "is_current": False,
    }
    if not updated_at or not str(updated_at).strip():
        return {
            **common,
            "status": "missing",
            "message": (
                "재무상태 설문을 언제 확인했는지 기록이 없어요. 프로필 다시 평가에서 현재 "
                "비상금·소득·부채·손실 감내도를 확인하세요."
            ),
        }

    try:
        updated_date = date.fromisoformat(str(updated_at).strip()[:10])
    except (TypeError, ValueError):
        return {
            **common,
            "status": "invalid",
            "message": "프로필 확인 날짜를 읽을 수 없어요. 프로필을 다시 저장하세요.",
        }

    if updated_date > today:
        return {
            **common,
            "status": "invalid",
            "updated_date": updated_date.isoformat(),
            "age_days": (today - updated_date).days,
            "message": "프로필 확인 날짜가 미래예요. 기기 날짜를 확인한 뒤 프로필을 다시 저장하세요.",
        }

    month_index = updated_date.year * 12 + updated_date.month - 1 + valid_months
    due_year, due_zero_based_month = divmod(month_index, 12)
    due_month = due_zero_based_month + 1
    next_confirmation = date(
        due_year,
        due_month,
        min(updated_date.day, monthrange(due_year, due_month)[1]),
    )
    age_days = (today - updated_date).days
    is_current = today < next_confirmation
    if is_current:
        message = (
            f"재무상태를 {updated_date.isoformat()}에 확인했어요. "
            f"{next_confirmation.isoformat()} 전에 다시 확인하세요."
        )
        status = "current"
    else:
        message = (
            f"재무상태를 마지막으로 확인한 날이 {updated_date.isoformat()}예요. "
            f"재확인일 {next_confirmation.isoformat()}이 지나 큰 비중 투입과 금액 제안을 잠갔어요. "
            "프로필 다시 평가에서 현재 상황을 확인하세요."
        )
        status = "stale"
    return {
        **common,
        "status": status,
        "updated_date": updated_date.isoformat(),
        "next_confirmation_date": next_confirmation.isoformat(),
        "age_days": age_days,
        "is_current": is_current,
        "message": message,
    }


def _account_pilot_datetime(value: Any) -> datetime:
    """저장된 관찰 시각을 UTC로 정규화한다."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("관찰 시각이 없어요.")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("관찰 시각 형식이 올바르지 않아요.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _account_pilot_local_date(value: Any) -> date:
    """현금흐름일 대조에 쓸 기록지의 현지 날짜를 보존한다."""
    raw = str(value or "").strip()
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise ValueError("관찰 시각 형식이 올바르지 않아요.") from exc


def _account_pilot_loss_ceiling_snapshot(
    observation: dict[str, Any],
) -> dict[str, Any]:
    """관찰 당시 서버가 저장한 손실 기준 스냅샷을 검증한다.

    스키마 3부터 세 필드를 모두 요구한다. 이전 스키마로 직접 만든 관찰은
    현재 기준으로만 재판정하는 호환 경로를 유지하되, 일부만 있거나 값이
    변조된 스냅샷은 손실 위반을 지우는 데 쓰이지 않도록 오류로 처리한다.
    """
    fields = (
        "declared_loss_ceiling_pct",
        "loss_budget_ceiling_pct",
        "effective_loss_ceiling_pct",
    )
    try:
        schema_version = int(observation.get("schema_version") or 1)
    except (TypeError, ValueError):
        return {
            "declared": None, "budget": None, "effective": None,
            "error": "관찰의 스키마 버전이 올바르지 않아요.",
        }
    present = [field in observation for field in fields]
    if not any(present) and schema_version < 3:
        return {"declared": None, "budget": None, "effective": None, "error": None}
    if not all(present):
        return {
            "declared": None, "budget": None, "effective": None,
            "error": "관찰 당시 서버가 저장한 손실 기준 스냅샷이 완전하지 않아요.",
        }

    normalized: dict[str, float | None] = {}
    for field in fields:
        raw = observation.get(field)
        if raw is None:
            normalized[field] = None
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return {
                "declared": None, "budget": None, "effective": None,
                "error": "관찰 당시 손실 기준은 유한한 0 초과 100 이하 비율이어야 해요.",
            }
        if not math.isfinite(value) or value <= 0 or value > 100:
            return {
                "declared": None, "budget": None, "effective": None,
                "error": "관찰 당시 손실 기준은 유한한 0 초과 100 이하 비율이어야 해요.",
            }
        normalized[field] = value

    candidates = [
        value for value in (
            normalized["declared_loss_ceiling_pct"],
            normalized["loss_budget_ceiling_pct"],
        )
        if value is not None
    ]
    expected_effective = min(candidates) if candidates else None
    effective = normalized["effective_loss_ceiling_pct"]
    if (
        (expected_effective is None) != (effective is None)
        or (
            expected_effective is not None and effective is not None
            and abs(expected_effective - effective) > 1e-6
        )
    ):
        return {
            "declared": None, "budget": None, "effective": None,
            "error": "관찰 당시 적용 손실 기준이 선언 한도와 원화 예산 기준에 맞지 않아요.",
        }
    return {
        "declared": normalized["declared_loss_ceiling_pct"],
        "budget": normalized["loss_budget_ceiling_pct"],
        "effective": effective,
        "error": None,
    }


def _account_pilot_allocation_check(
    observation: dict[str, Any], maximum_deviation_pct: float,
) -> dict[str, Any]:
    """서버가 저장한 현재·목표 비중과 최대 이탈값의 일관성을 확인한다."""
    weights = observation.get("weights_pct")
    targets = observation.get("target_weights_pct")
    if not isinstance(weights, dict) or not isinstance(targets, dict):
        return {
            "max_deviation_pct": None, "within_policy": False,
            "error": "관찰의 현재·목표 자산군 비중이 없어요.",
        }
    normalized_weights: dict[str, float] = {}
    normalized_targets: dict[str, float] = {}
    try:
        for asset in ASSET_CLASSES:
            current = float(weights[asset])
            target = float(targets[asset])
            if (
                not math.isfinite(current) or not math.isfinite(target)
                or current < 0 or target < 0 or current > 100 or target > 100
            ):
                raise ValueError
            normalized_weights[asset] = current
            normalized_targets[asset] = target
    except (KeyError, TypeError, ValueError):
        return {
            "max_deviation_pct": None, "within_policy": False,
            "error": "관찰의 네 자산군 현재·목표 비중을 확인하세요.",
        }
    if (
        abs(sum(normalized_weights.values()) - 100) > 0.01
        or abs(sum(normalized_targets.values()) - 100) > 0.01
    ):
        return {
            "max_deviation_pct": None, "within_policy": False,
            "error": "관찰의 현재·목표 자산군 비중 합이 100%가 아니에요.",
        }
    computed = max(
        abs(normalized_weights[asset] - normalized_targets[asset])
        for asset in ASSET_CLASSES
    )
    try:
        stored = float(observation.get("max_deviation_pct"))
        if not math.isfinite(stored) or stored < 0:
            raise ValueError
    except (TypeError, ValueError):
        return {
            "max_deviation_pct": None, "within_policy": False,
            "error": "관찰의 목표비중 최대 이탈값이 올바르지 않아요.",
        }
    if abs(stored - computed) > 0.001:
        return {
            "max_deviation_pct": round(computed, 6), "within_policy": False,
            "error": "저장된 목표비중 이탈값이 자산군 비중과 일치하지 않아요.",
        }
    return {
        "max_deviation_pct": round(computed, 6),
        # 5%p 이상일 때 리밸런싱을 제안하므로 정확히 경계인 관찰도 제외한다.
        "within_policy": computed + 1e-9 < maximum_deviation_pct,
        "error": None,
    }


def _account_pilot_instrument_eligibility_check(
    observation: dict[str, Any], *, required: bool,
) -> dict[str, Any]:
    """관찰 시점의 상품 적격성 스냅샷을 검증한다.

    현재 방법 지문부터는 부적격 보유상품이 있던 구간을 정책 준수 성과로 세지
    않는다. 평가액 수익률 자체는 별도 손실감시에 계속 쓸 수 있도록 ``False``는
    유효한 관찰로 보존하고, 필드 누락이나 모순만 기록 오류로 처리한다.
    """
    if not required:
        return {
            "within_policy": True, "restricted_instruments": [],
            "snapshot_required": False, "error": None,
        }
    within_policy = observation.get("instrument_eligibility_within_limit")
    restricted = observation.get("restricted_instruments")
    if type(within_policy) is not bool or not isinstance(restricted, list):
        return {
            "within_policy": False, "restricted_instruments": [],
            "snapshot_required": True,
            "error": "관찰 시점의 보유상품 적격성 스냅샷이 없거나 형식이 올바르지 않아요.",
        }
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in restricted:
        if not isinstance(row, dict):
            return {
                "within_policy": False, "restricted_instruments": [],
                "snapshot_required": True,
                "error": "관찰의 부적격 보유상품 목록 형식이 올바르지 않아요.",
            }
        symbol = str(row.get("symbol") or "").strip().upper()
        reason = str(row.get("reason") or "").strip()
        if not symbol or not reason or symbol in seen:
            return {
                "within_policy": False, "restricted_instruments": [],
                "snapshot_required": True,
                "error": "관찰의 부적격 보유상품 코드·사유가 누락되거나 중복됐어요.",
            }
        seen.add(symbol)
        normalized.append({**row, "symbol": symbol, "reason": reason})
    if (within_policy and normalized) or (not within_policy and not normalized):
        return {
            "within_policy": False, "restricted_instruments": normalized,
            "snapshot_required": True,
            "error": "관찰의 상품 적격성 결과와 부적격 상품 목록이 서로 맞지 않아요.",
        }
    return {
        "within_policy": within_policy,
        "restricted_instruments": normalized,
        "snapshot_required": True,
        "error": None,
    }


def _account_pilot_cash_flow_time_return(
    flows: list[dict[str, Any]],
    beginning_value: float,
    ending_value: float,
    start_at: datetime,
    end_at: datetime,
    current_policy_fingerprint: str,
) -> dict[str, Any]:
    """모든 외부 현금흐름 직전의 서버 평가액으로 하위기간 수익률을 연결한다.

    현금흐름은 평가 직후 발생한다고 가정한다. 각 흐름 직전 평가액까지의 수익률을
    계산하고, 흐름을 더한 값을 다음 하위기간의 시작값으로 삼아 기하 연결한다.
    사용자가 임의로 보낸 평가액은 인정하지 않고 토스 계좌 조회에서 붙인 메타데이터를
    모두 검증한다.
    """
    if not flows:
        return {
            "qualified": False, "return_pct": None, "valuation_count": 0,
            "error": "현금흐름 시점 평가에 연결할 외부 입·출금이 없어요.",
        }
    valued_flows: list[tuple[datetime, float, float]] = []
    valuation_ids: set[str] = set()
    for flow in flows:
        if not isinstance(flow, dict):
            return {
                "qualified": False, "return_pct": None,
                "valuation_count": len(valued_flows),
                "error": "외부 입·출금 항목 형식이 올바르지 않아요.",
            }
        valuation_id = str(flow.get("valuation_id") or "").strip()
        valuation_source = str(flow.get("valuation_source") or "").strip()
        valuation_policy = str(flow.get("valuation_policy_fingerprint") or "").strip()
        try:
            amount = float(flow.get("amount_krw"))
            expected_amount = float(flow.get("valuation_expected_amount_krw"))
            valuation_before = float(flow.get("valuation_before_krw"))
            occurred_on = date.fromisoformat(str(flow.get("occurred_on") or ""))
            valuation_at = _account_pilot_datetime(flow.get("valuation_recorded_at"))
            valuation_local_date = _account_pilot_local_date(
                flow.get("valuation_recorded_at"),
            )
            if (
                not math.isfinite(amount) or amount == 0
                or not math.isfinite(expected_amount)
                or not math.isfinite(valuation_before) or valuation_before <= 0
            ):
                raise ValueError
        except (TypeError, ValueError):
            return {
                "qualified": False, "return_pct": None,
                "valuation_count": len(valued_flows),
                "error": "현금흐름 직전 계좌 평가 기록의 날짜·금액을 확인하세요.",
            }
        if (
            not valuation_id
            or valuation_id in valuation_ids
            or valuation_source != "toss_account_query"
            or valuation_policy != current_policy_fingerprint
            or abs(expected_amount - amount) > 1e-9
            or occurred_on != valuation_local_date
            or not start_at < valuation_at <= end_at
        ):
            return {
                "qualified": False, "return_pct": None,
                "valuation_count": len(valued_flows),
                "error": (
                    "모든 외부 입·출금과 같은 날·같은 금액으로 돈을 옮기기 직전에 "
                    "서버가 조회한 계좌 평가액이 필요해요."
                ),
            }
        valuation_ids.add(valuation_id)
        valued_flows.append((valuation_at, valuation_before, amount))

    valued_flows.sort(key=lambda item: item[0])
    wealth_factor = 1.0
    subperiod_beginning = beginning_value
    for _valuation_at, valuation_before, amount in valued_flows:
        if subperiod_beginning <= 0:
            return {
                "qualified": False, "return_pct": None,
                "valuation_count": len(valued_flows),
                "error": "현금흐름 뒤 하위기간 시작 평가액이 0 이하예요.",
            }
        wealth_factor *= valuation_before / subperiod_beginning
        subperiod_beginning = valuation_before + amount
        if subperiod_beginning <= 0 or not math.isfinite(wealth_factor):
            return {
                "qualified": False, "return_pct": None,
                "valuation_count": len(valued_flows),
                "error": "출금 뒤 계좌 평가액이 0 이하이거나 하위기간 수익률이 유효하지 않아요.",
            }
    wealth_factor *= ending_value / subperiod_beginning
    linked_return = wealth_factor - 1
    if not math.isfinite(linked_return) or linked_return < -1:
        return {
            "qualified": False, "return_pct": None,
            "valuation_count": len(valued_flows),
            "error": "현금흐름 시점 평가액으로 유효한 시간가중 수익률을 계산할 수 없어요.",
        }
    return {
        "qualified": True,
        "return_pct": round(linked_return * 100, 6),
        "valuation_count": len(valued_flows),
        "error": None,
    }


def analyze_account_pilot(
    observations: list[dict[str, Any]] | None,
    current_policy_fingerprint: str,
    *,
    declared_loss_ceiling_pct: float | None = None,
    loss_budget_ceiling_pct: float | None = None,
    required_intervals: int = ACCOUNT_PILOT_REQUIRED_INTERVALS,
    maximum_target_deviation_pct: float = PORTFOLIO_REBALANCE_THRESHOLD_PCT,
    large_cash_flow_pct: float = ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
    as_of: date | None = None,
) -> dict[str, Any]:
    """외부 현금흐름을 분리한 실계좌 월 관찰을 분석한다.

    관찰 사이의 수익률은 현금흐름 발생일에 가중치를 두는 Modified Dietz
    추정치다. 입·출금 시점마다 정확한 평가액을 남긴 TWR이 아니며 GIPS
    준수·감사 성과로 표현하지 않는다. 정책 지문이 다른 기록은 현재 파일럿에
    섞지 않는다.
    """
    if not str(current_policy_fingerprint or "").strip():
        raise ValueError("현재 운용정책 지문이 필요해요.")
    if required_intervals < 1:
        raise ValueError("required_intervals는 1 이상이어야 해요.")
    if (
        not math.isfinite(float(maximum_target_deviation_pct))
        or float(maximum_target_deviation_pct) <= 0
    ):
        raise ValueError("목표비중 최대 이탈 기준은 유한한 0 초과 비율이어야 해요.")
    maximum_target_deviation_pct = float(maximum_target_deviation_pct)
    if not math.isfinite(float(large_cash_flow_pct)) or float(large_cash_flow_pct) <= 0:
        raise ValueError("큰 외부 현금흐름 기준은 유한한 0 초과 비율이어야 해요.")
    large_cash_flow_pct = float(large_cash_flow_pct)
    ceilings: list[float] = []
    declared_ceiling = None
    budget_ceiling = None
    for raw_ceiling, label in (
        (declared_loss_ceiling_pct, "선언 손실 한도"),
        (loss_budget_ceiling_pct, "원화 손실예산 비율"),
    ):
        if raw_ceiling is None:
            continue
        normalized = float(raw_ceiling)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError(f"{label}는 유한한 0 초과 비율이어야 해요.")
        ceilings.append(normalized)
        if label == "선언 손실 한도":
            declared_ceiling = normalized
        else:
            budget_ceiling = normalized
    ceiling = min(ceilings) if ceilings else None

    stored = observations if isinstance(observations, list) else []
    matching: list[tuple[datetime, date, dict[str, Any]]] = []
    invalid_records = 0
    for item in stored:
        if not isinstance(item, dict):
            invalid_records += 1
            continue
        if str(item.get("policy_fingerprint") or "") != current_policy_fingerprint:
            continue
        try:
            matching.append((
                _account_pilot_datetime(item.get("recorded_at")),
                _account_pilot_local_date(item.get("recorded_at")),
                item,
            ))
        except ValueError:
            invalid_records += 1
    matching.sort(key=lambda row: row[0])
    instrument_eligibility_snapshot_required = str(
        current_policy_fingerprint
    ).startswith(f"p{ACCOUNT_PILOT_POLICY_VERSION}-")
    record_integrity_required = instrument_eligibility_snapshot_required
    integrity_candidate_items = [
        item for item in stored
        if isinstance(item, dict)
        and (
            item.get("schema_version") == ACCOUNT_OBSERVATION_SCHEMA_VERSION
            or item.get("record_integrity_version")
            == ACCOUNT_OBSERVATION_INTEGRITY_VERSION
            or str(item.get("policy_fingerprint") or "").startswith(
                f"p{ACCOUNT_PILOT_POLICY_VERSION}-"
            )
        )
    ]
    all_record_integrity_checks = {
        id(item): verify_account_observation_record(item, required=True)
        for item in integrity_candidate_items
    }
    record_integrity_checks = {
        id(item): (
            all_record_integrity_checks[id(item)]
            if id(item) in all_record_integrity_checks else
            verify_account_observation_record(
                item, required=record_integrity_required,
            )
        )
        for _recorded_at, _local_date, item in matching
    }
    record_integrity_errors = [
        str(check["error"])
        for check in all_record_integrity_checks.values()
        if check["error"]
    ]
    allocation_checks = {
        id(item): _account_pilot_allocation_check(item, maximum_target_deviation_pct)
        for _recorded_at, _local_date, item in matching
    }
    instrument_eligibility_checks = {
        id(item): _account_pilot_instrument_eligibility_check(
            item, required=instrument_eligibility_snapshot_required,
        )
        for _recorded_at, _local_date, item in matching
    }
    loss_ceiling_snapshot_checks = {
        id(item): _account_pilot_loss_ceiling_snapshot(item)
        for _recorded_at, _local_date, item in matching
    }
    loss_ceiling_snapshot_errors = [
        str(check["error"])
        for check in loss_ceiling_snapshot_checks.values()
        if check["error"]
    ]
    instrument_eligibility_snapshot_errors = [
        str(check["error"])
        for check in instrument_eligibility_checks.values()
        if check["error"]
    ]
    invalid_records += (
        len(loss_ceiling_snapshot_errors)
        + len(instrument_eligibility_snapshot_errors)
        + len(record_integrity_errors)
    )
    today = as_of or date.today()
    common = {
        "policy_fingerprint": current_policy_fingerprint,
        "required_intervals": required_intervals,
        "required_observations": required_intervals + 1,
        "minimum_interval_days": ACCOUNT_PILOT_MIN_INTERVAL_DAYS,
        "maximum_interval_days": ACCOUNT_PILOT_MAX_INTERVAL_DAYS,
        "maximum_target_deviation_pct": maximum_target_deviation_pct,
        "large_cash_flow_pct": large_cash_flow_pct,
        "instrument_eligibility_snapshot_required": (
            instrument_eligibility_snapshot_required
        ),
        "record_integrity_required": record_integrity_required,
        "record_integrity_version": ACCOUNT_OBSERVATION_INTEGRITY_VERSION,
        "observation_schema_version": ACCOUNT_OBSERVATION_SCHEMA_VERSION,
        "record_integrity_checked_records": len(all_record_integrity_checks),
        "record_integrity_verified_records": sum(
            1 for check in all_record_integrity_checks.values() if check["valid"]
        ),
        "record_integrity_error_records": len(record_integrity_errors),
        "record_integrity_boundary": (
            "SHA-256 체크섬은 저장 뒤 우발적 손상과 정상 API 밖 변경을 탐지하지만, "
            "비밀키 전자서명이나 토스가 발급한 거래 증명은 아니에요."
        ),
        "stored_observations": len(stored),
        "excluded_policy_observations": sum(
            1 for item in stored
            if isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "") != current_policy_fingerprint
        ),
        "invalid_records": invalid_records,
        "return_method": "modified_dietz_or_cash_flow_time_twr",
        "research_url": (
            "https://www.gipsstandards.org/standards/gips-standards-for-firms/"
            "gips-standards-handbook-for-firms/"
        ),
        "methodology_note": (
            "외부 입·출금의 금액과 날짜를 분리한 Modified Dietz 월간 추정치예요. "
            f"절대액 합계가 시작 평가액의 {large_cash_flow_pct:.1f}% 이상이면 모든 입·출금 "
            "직전에 서버가 토스 계좌를 조회한 평가액이 있을 때만 하위기간을 기하 연결한 "
            "시간가중 수익률로 바꿔 계산해요. 정확한 평가액이 있어도 큰 자본을 새로 투입한 "
            "뒤의 행동을 아직 관찰한 것은 아니므로 큰 비중 준비용 연속 횟수는 다시 시작하고, "
            "계산된 수익률은 성과 기록과 손실감시에만 보존해요. "
            "브로커 미실현 손익률이나 단순 평가액 증감을 성과로 사용하지 않아요. "
            f"구간 시작·종료 비중이 목표에서 {maximum_target_deviation_pct:.1f}%p "
            f"미만이어야 큰 비중용 연속 관찰로 셉니다. 최소 {ACCOUNT_PILOT_MIN_INTERVAL_DAYS}일 "
            "전이라도 명시적인 조기 손실 체크포인트는 남길 수 있지만 월간 성과로 세지 않고 그 값에서 "
            f"다시 {ACCOUNT_PILOT_MIN_INTERVAL_DAYS}일을 기다려요. {ACCOUNT_PILOT_MAX_INTERVAL_DAYS}일을 "
            "넘겨 놓친 구간은 월간 성과와 연속 횟수에서 제외하고 새 기준점으로 복구해요. 다만 "
            "확인된 입·출금으로 끝점 수익률을 계산할 수 있으면 손실감시에만 보존하고, 큰 입·출금의 "
            "직전 서버 평가가 없으면 보존하지 않아요. 현금흐름을 신뢰할 수 있게 계산한 모든 구간은 목표비중 "
            "준수 여부와 별도로 실제 손실 감시에 포함해요. 그 구간 묶음에서 확인된 최대낙폭 중 "
            "최악값은 계속 보존해 손실 위반이 비중 이탈이나 공백으로 사라지지 않게 해요. "
            "각 구간은 시작·종료 관찰 당시 "
            "서버가 저장한 손실 기준과 현재 기준 중 가장 엄격한 값으로 판정하므로, 이후 허용손실이나 "
            "손실예산을 높여도 이미 확인된 위반은 지워지지 않아요. 최대낙폭은 기록한 계좌 평가 "
            "끝점만 연결한 값이라 두 기록 사이의 장중·일중 저점은 포착하지 못하며 실제 낙폭은 더 "
            "클 수 있어요. 각 관찰 시점의 공식 상품 적격성도 함께 고정하며, 시작·종료 중 한쪽이라도 "
            "부적격이면 그 구간은 준수 성과에서 제외하되 계산 가능한 손실은 감시에 남겨요."
        ),
        "guarantee_boundary": (
            "이 기록은 내 계좌에서 정책을 실제로 관찰하기 위한 개인 파일럿이며 GIPS 준수·감사 "
            "성과가 아니에요. 12개월을 채우거나 과거 수익이 나도 미래 수익·원금·최대손실은 보장되지 않아요."
        ),
        "drawdown_observation_boundary": "recorded_endpoints_only",
        "intraperiod_troughs_captured": False,
    }
    if not matching:
        return {
            **common,
            "status": "invalid" if record_integrity_errors else "baseline_needed",
            "meets_large_allocation_standard": False,
            "current_policy_observations": 0,
            "valid_intervals": 0,
            "allocation_adherent_intervals": 0,
            "measurement_qualified_intervals": 0,
            "loss_surveillance_intervals": 0,
            "current_interval_streak": 0,
            "latest_recorded_at": None,
            "latest_total_value_krw": None,
            "latest_cash_value_krw": None,
            "latest_recorded_effective_loss_ceiling_pct": None,
            "earliest_next_observation_date": None,
            "observation_due_date": None,
            "is_stale": False,
            "cumulative_return_pct": None,
            "max_drawdown_pct": None,
            "current_streak_max_drawdown_pct": None,
            "qualified_policy_segments": 0,
            "loss_surveillance_segments": 0,
            "current_policy_loss_breach": False,
            "loss_breach_drawdown_pct": None,
            "loss_breach_ceiling_pct": None,
            "loss_breach_period_from": None,
            "loss_breach_period_to": None,
            "max_drawdown_period_from": None,
            "max_drawdown_period_to": None,
            "declared_loss_ceiling_pct": declared_ceiling,
            "loss_budget_ceiling_pct": budget_ceiling,
            "effective_loss_ceiling_pct": ceiling,
            "latest_max_deviation_pct": None,
            "latest_allocation_within_policy": None,
            "latest_instrument_eligibility_within_policy": None,
            "latest_restricted_instruments": [],
            "latest_external_cash_flows": [],
            "latest_amendment_count": 0,
            "latest_gross_cash_flow_pct": None,
            "latest_large_cash_flow_requires_revaluation": False,
            "latest_cash_flow_time_valued": False,
            "latest_cash_flow_valuation_count": 0,
            "intervals": [],
            "latest_interval_status": (
                "invalid" if record_integrity_errors else "baseline_needed"
            ),
            "message": (
                record_integrity_errors[0]
                if record_integrity_errors else
                "토스 계좌의 첫 기준점을 기록하세요. 첫 기록은 수익률이 아니며, 이후 월별 "
                "평가액과 그 사이의 외부 입·출금을 대조하는 시작점이에요."
            ),
        }

    interval_rows: list[dict[str, Any]] = []
    baseline_errors: list[str] = []
    first_item = matching[0][2]
    first_integrity = record_integrity_checks[id(first_item)]
    if first_integrity["error"]:
        baseline_errors.append(str(first_integrity["error"]))
    if first_item.get("cash_flows_confirmed") is not True:
        baseline_errors.append("첫 기준점의 외부 현금흐름 확인이 필요해요.")
    if first_item.get("external_cash_flows") not in (None, []):
        baseline_errors.append("첫 기준점에는 이전 구간의 입·출금을 넣을 수 없어요.")
    try:
        baseline_value = float(first_item.get("total_value_krw"))
        if not math.isfinite(baseline_value) or baseline_value <= 0:
            raise ValueError
    except (TypeError, ValueError):
        baseline_errors.append("첫 기준점 계좌 평가액이 0보다 큰 유한한 금액이어야 해요.")
    first_allocation = allocation_checks[id(first_item)]
    if first_allocation["error"]:
        baseline_errors.append(str(first_allocation["error"]))
    first_instrument_eligibility = instrument_eligibility_checks[id(first_item)]
    if first_instrument_eligibility["error"]:
        baseline_errors.append(str(first_instrument_eligibility["error"]))
    first_ceiling_snapshot = loss_ceiling_snapshot_checks[id(first_item)]
    if first_ceiling_snapshot["error"]:
        baseline_errors.append(str(first_ceiling_snapshot["error"]))

    for (start_at, start_on, start), (end_at, end_on, end) in zip(
        matching, matching[1:],
    ):
        errors: list[str] = []
        start_allocation = allocation_checks[id(start)]
        end_allocation = allocation_checks[id(end)]
        start_instrument_eligibility = instrument_eligibility_checks[id(start)]
        end_instrument_eligibility = instrument_eligibility_checks[id(end)]
        start_ceiling_snapshot = loss_ceiling_snapshot_checks[id(start)]
        end_ceiling_snapshot = loss_ceiling_snapshot_checks[id(end)]
        start_integrity = record_integrity_checks[id(start)]
        end_integrity = record_integrity_checks[id(end)]
        for integrity in (start_integrity, end_integrity):
            if integrity["error"]:
                errors.append(str(integrity["error"]))
        for allocation in (start_allocation, end_allocation):
            if allocation["error"]:
                errors.append(str(allocation["error"]))
        for instrument_eligibility in (
            start_instrument_eligibility, end_instrument_eligibility,
        ):
            if instrument_eligibility["error"]:
                errors.append(str(instrument_eligibility["error"]))
        for snapshot in (start_ceiling_snapshot, end_ceiling_snapshot):
            if snapshot["error"]:
                errors.append(str(snapshot["error"]))
        interval_ceiling_candidates = [
            value for value in (
                ceiling,
                start_ceiling_snapshot["effective"],
                end_ceiling_snapshot["effective"],
            )
            if value is not None
        ]
        applied_interval_ceiling = (
            min(interval_ceiling_candidates) if interval_ceiling_candidates else None
        )
        duration_days = (end_on - start_on).days
        loss_checkpoint = str(end.get("observation_role") or "") == "loss_checkpoint"
        gap_restart = duration_days > ACCOUNT_PILOT_MAX_INTERVAL_DAYS
        if duration_days <= 0:
            errors.append("새 관찰은 이전 관찰보다 뒤 날짜여야 해요.")
        elif duration_days < ACCOUNT_PILOT_MIN_INTERVAL_DAYS and not loss_checkpoint:
            errors.append(
                f"관찰 간격 {duration_days}일은 최소 {ACCOUNT_PILOT_MIN_INTERVAL_DAYS}일보다 짧아요."
            )
        if end.get("cash_flows_confirmed") is not True:
            errors.append("구간의 모든 외부 입·출금을 확인해야 해요.")
        try:
            beginning_value = float(start.get("total_value_krw"))
            ending_value = float(end.get("total_value_krw"))
            if (
                not math.isfinite(beginning_value) or beginning_value <= 0
                or not math.isfinite(ending_value) or ending_value < 0
            ):
                raise ValueError
        except (TypeError, ValueError):
            beginning_value = 0.0
            ending_value = 0.0
            errors.append("구간 시작·종료 계좌 평가액이 올바르지 않아요.")

        flows = end.get("external_cash_flows") or []
        if not isinstance(flows, list):
            flows = []
            errors.append("외부 입·출금 목록 형식이 올바르지 않아요.")
        cash_flow_total = 0.0
        gross_cash_flow = 0.0
        weighted_cash_flow = 0.0
        cash_flow_inputs_valid = isinstance(end.get("external_cash_flows") or [], list)
        for flow in flows:
            if not isinstance(flow, dict):
                errors.append("외부 입·출금 항목 형식이 올바르지 않아요.")
                cash_flow_inputs_valid = False
                continue
            try:
                occurred_on = date.fromisoformat(str(flow.get("occurred_on") or ""))
                amount = float(flow.get("amount_krw"))
                if not math.isfinite(amount) or amount == 0:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append("입·출금 날짜와 0이 아닌 유한한 금액을 확인하세요.")
                cash_flow_inputs_valid = False
                continue
            if not start_on < occurred_on <= end_on:
                errors.append("입·출금일은 이전 관찰일 다음부터 현재 관찰일까지여야 해요.")
                cash_flow_inputs_valid = False
                continue
            cash_flow_total += amount
            gross_cash_flow += abs(amount)
            if duration_days > 0:
                remaining_days = (end_on - occurred_on).days
                weighted_cash_flow += amount * remaining_days / duration_days

        return_pct: float | None = None
        if not errors:
            denominator = beginning_value + weighted_cash_flow
            if denominator <= 0:
                errors.append("현금흐름 가중 후 시작 자본이 0 이하라 수익률을 계산할 수 없어요.")
            else:
                interval_return = (
                    ending_value - beginning_value - cash_flow_total
                ) / denominator
                if not math.isfinite(interval_return) or interval_return < -1:
                    errors.append("계좌 가치와 현금흐름을 재확인하세요. 유효한 수익률을 계산할 수 없어요.")
                else:
                    return_pct = round(interval_return * 100, 6)
        gross_cash_flow_pct = (
            gross_cash_flow / beginning_value * 100
            if cash_flow_inputs_valid and beginning_value > 0 else None
        )
        large_cash_flow_detected = bool(
            gross_cash_flow_pct is not None
            and gross_cash_flow_pct + 1e-9 >= large_cash_flow_pct
        )
        cash_flow_time_result = {
            "qualified": False, "return_pct": None,
            "valuation_count": 0, "error": None,
        }
        if large_cash_flow_detected and not errors:
            cash_flow_time_result = _account_pilot_cash_flow_time_return(
                flows, beginning_value, ending_value, start_at, end_at,
                current_policy_fingerprint,
            )
            if cash_flow_time_result["qualified"]:
                return_pct = cash_flow_time_result["return_pct"]
        cash_flow_time_valued = bool(cash_flow_time_result["qualified"])
        large_cash_flow_requires_revaluation = bool(
            large_cash_flow_detected and not cash_flow_time_valued
        )
        loss_surveillance_return_pct = (
            return_pct if not errors and not large_cash_flow_requires_revaluation else None
        )
        loss_surveillance_qualified = loss_surveillance_return_pct is not None
        loss_surveillance_return_method = (
            "cash_flow_time_twr" if cash_flow_time_valued else
            "modified_dietz_estimate" if loss_surveillance_qualified else None
        )
        if gap_restart or loss_checkpoint:
            return_pct = None
        policy_adherent = (
            not start_allocation["error"] and not end_allocation["error"]
            and bool(start_allocation["within_policy"])
            and bool(end_allocation["within_policy"])
            and not start_instrument_eligibility["error"]
            and not end_instrument_eligibility["error"]
            and bool(start_instrument_eligibility["within_policy"])
            and bool(end_instrument_eligibility["within_policy"])
        )
        adherence_error = None
        if (
            not policy_adherent
            and not start_allocation["error"] and not end_allocation["error"]
            and not start_instrument_eligibility["error"]
            and not end_instrument_eligibility["error"]
        ):
            if not start_allocation["within_policy"]:
                adherence_error = (
                    f"구간 시작 계좌가 목표에서 {start_allocation['max_deviation_pct']:.1f}%p "
                    f"벗어나 {maximum_target_deviation_pct:.1f}%p 미만 기준을 넘었어요."
                )
            elif not end_allocation["within_policy"]:
                adherence_error = (
                    f"구간 종료 계좌가 목표에서 {end_allocation['max_deviation_pct']:.1f}%p "
                    f"벗어나 {maximum_target_deviation_pct:.1f}%p 미만 기준을 넘었어요."
                )
            elif not start_instrument_eligibility["within_policy"]:
                adherence_error = "구간 시작 계좌에 부적격 보유상품이 있었어요."
            else:
                adherence_error = "구간 종료 계좌에 부적격 보유상품이 있었어요."
        interval_rows.append({
            "period_from": start_on.isoformat(),
            "period_to": end_on.isoformat(),
            "duration_days": duration_days,
            "status": (
                "invalid" if errors else
                "gap_restart" if gap_restart else
                "loss_checkpoint" if loss_checkpoint else
                "valid"
            ),
            "return_pct": return_pct,
            "loss_surveillance_return_pct": loss_surveillance_return_pct,
            "loss_surveillance_qualified": loss_surveillance_qualified,
            "loss_surveillance_return_method": loss_surveillance_return_method,
            "beginning_value_krw": int(round(beginning_value)),
            "ending_value_krw": int(round(ending_value)),
            "external_cash_flow_krw": int(round(cash_flow_total)),
            "gross_external_cash_flow_krw": int(round(gross_cash_flow)),
            "gross_cash_flow_pct": (
                round(gross_cash_flow_pct, 6)
                if gross_cash_flow_pct is not None else None
            ),
            "large_cash_flow_detected": large_cash_flow_detected,
            "large_cash_flow_requires_revaluation": large_cash_flow_requires_revaluation,
            "cash_flow_time_valued": cash_flow_time_valued,
            "cash_flow_valuation_count": int(cash_flow_time_result["valuation_count"]),
            "return_method": (
                "not_calculated" if gap_restart or loss_checkpoint else
                "cash_flow_time_twr" if cash_flow_time_valued else
                "modified_dietz_estimate"
            ),
            "revaluation_error": cash_flow_time_result["error"],
            "error": errors[0] if errors else None,
            "measurement_break_reason": (
                f"관찰 간격 {duration_days}일이 최대 {ACCOUNT_PILOT_MAX_INTERVAL_DAYS}일을 "
                + (
                    "넘고 큰 외부 입·출금의 직전 서버 평가액도 없어 월간 성과와 손실감시를 "
                    "모두 연결하지 못했어요. 종료 계좌값을 새 기준점으로 사용해요."
                    if large_cash_flow_requires_revaluation else
                    "넘어 월간 성과와 연속 횟수에서는 제외해요. 다만 확인된 입·출금을 조정한 "
                    f"끝점 수익률 {loss_surveillance_return_pct:+.1f}%는 손실감시에만 보존하고, "
                    "종료 계좌값을 새 기준점으로 사용해요."
                    if loss_surveillance_return_pct is not None else
                    "넘어 이번 구간 수익률을 제외하고 종료 계좌값을 새 기준점으로 사용해요."
                )
                if gap_restart else
                (
                    "요청한 조기 손실 체크포인트예요. 끝점 수익률은 손실감시에만 보존하고 "
                    f"월간 성과와 연속 횟수는 세지 않아요. 이 값에서 {ACCOUNT_PILOT_MIN_INTERVAL_DAYS}일 "
                    "이후의 표준 관찰부터 새 연속 구간을 시작해요."
                    if loss_checkpoint else None
                )
            ),
            "policy_adherent": policy_adherent,
            "start_max_deviation_pct": start_allocation["max_deviation_pct"],
            "end_max_deviation_pct": end_allocation["max_deviation_pct"],
            "start_instrument_eligibility_within_policy": (
                start_instrument_eligibility["within_policy"]
            ),
            "end_instrument_eligibility_within_policy": (
                end_instrument_eligibility["within_policy"]
            ),
            "start_restricted_instruments": (
                start_instrument_eligibility["restricted_instruments"]
            ),
            "end_restricted_instruments": (
                end_instrument_eligibility["restricted_instruments"]
            ),
            "adherence_error": adherence_error,
            "recorded_loss_ceiling_pct_start": start_ceiling_snapshot["effective"],
            "recorded_loss_ceiling_pct_end": end_ceiling_snapshot["effective"],
            "applied_loss_ceiling_pct": applied_interval_ceiling,
        })

    qualified_segments: list[list[dict[str, Any]]] = []
    active_segment: list[dict[str, Any]] = []
    for row in interval_rows:
        if (
            row["status"] == "valid" and row["policy_adherent"]
            and not row["large_cash_flow_detected"]
        ):
            active_segment.append(row)
        else:
            if active_segment:
                qualified_segments.append(active_segment)
                active_segment = []
    latest_interval_is_qualified = bool(active_segment)
    if active_segment:
        qualified_segments.append(active_segment)
    trailing_valid = (
        qualified_segments[-1]
        if qualified_segments and latest_interval_is_qualified else []
    )
    loss_surveillance_segments: list[list[dict[str, Any]]] = []
    active_loss_surveillance_segment: list[dict[str, Any]] = []
    for row in interval_rows:
        if row["loss_surveillance_qualified"]:
            active_loss_surveillance_segment.append(row)
        else:
            if active_loss_surveillance_segment:
                loss_surveillance_segments.append(active_loss_surveillance_segment)
                active_loss_surveillance_segment = []
    if active_loss_surveillance_segment:
        loss_surveillance_segments.append(active_loss_surveillance_segment)

    def segment_metrics(
        rows: list[dict[str, Any]], *, return_key: str = "return_pct",
    ) -> dict[str, Any]:
        wealth = 1.0
        peak = 1.0
        peak_on = str(rows[0]["period_from"]) if rows else None
        max_drawdown = 0.0
        drawdown_from = None
        drawdown_to = None
        worst_loss_breach = None
        for row in rows:
            wealth *= 1 + float(row[return_key]) / 100
            if wealth > peak:
                peak = wealth
                peak_on = str(row["period_to"])
            elif peak > 0:
                drawdown = (peak - wealth) / peak * 100
                if drawdown > max_drawdown:
                    max_drawdown = drawdown
                    drawdown_from = peak_on
                    drawdown_to = str(row["period_to"])
                applied_ceiling = row["applied_loss_ceiling_pct"]
                if (
                    applied_ceiling is not None
                    and drawdown > float(applied_ceiling) + 1e-9
                ):
                    breach = {
                        "drawdown_pct": drawdown,
                        "ceiling_pct": float(applied_ceiling),
                        "period_from": peak_on,
                        "period_to": str(row["period_to"]),
                        "exceedance_pct": drawdown - float(applied_ceiling),
                    }
                    if (
                        worst_loss_breach is None
                        or breach["exceedance_pct"]
                        > worst_loss_breach["exceedance_pct"] + 1e-9
                    ):
                        worst_loss_breach = breach
        return {
            "ending_wealth": wealth,
            "max_drawdown_pct": max_drawdown,
            "max_drawdown_period_from": drawdown_from,
            "max_drawdown_period_to": drawdown_to,
            "worst_loss_breach": worst_loss_breach,
        }

    segment_results = [segment_metrics(rows) for rows in qualified_segments]
    loss_surveillance_results = [
        segment_metrics(rows, return_key="loss_surveillance_return_pct")
        for rows in loss_surveillance_segments
    ]
    trailing_result = (
        segment_results[-1] if segment_results and latest_interval_is_qualified else {
            "ending_wealth": 1.0,
            "max_drawdown_pct": 0.0,
            "max_drawdown_period_from": None,
            "max_drawdown_period_to": None,
            "worst_loss_breach": None,
        }
    )
    worst_loss_surveillance_result = (
        max(loss_surveillance_results, key=lambda row: row["max_drawdown_pct"])
        if loss_surveillance_results else None
    )
    wealth = float(trailing_result["ending_wealth"])
    current_streak_max_drawdown_pct = float(trailing_result["max_drawdown_pct"])
    policy_max_drawdown_pct = (
        float(worst_loss_surveillance_result["max_drawdown_pct"])
        if worst_loss_surveillance_result is not None else None
    )
    policy_loss_breaches = [
        result["worst_loss_breach"] for result in loss_surveillance_results
        if result["worst_loss_breach"] is not None
    ]
    worst_loss_breach = (
        max(
            policy_loss_breaches,
            key=lambda row: (row["exceedance_pct"], row["drawdown_pct"]),
        )
        if policy_loss_breaches else None
    )

    _latest_at, latest_on, latest_item = matching[-1]
    latest_allocation = allocation_checks[id(latest_item)]
    latest_instrument_eligibility = instrument_eligibility_checks[id(latest_item)]
    latest_flows = latest_item.get("external_cash_flows") or []
    latest_amendments = latest_item.get("amendment_history") or []
    latest_interval = interval_rows[-1] if interval_rows else None
    latest_age_days = (today - latest_on).days
    stale = latest_age_days > ACCOUNT_PILOT_MAX_INTERVAL_DAYS
    future_dated = latest_age_days < 0
    current_streak = len(trailing_valid)
    loss_exceeded = worst_loss_breach is not None
    enough = current_streak >= required_intervals and not stale and not future_dated
    try:
        latest_total_value = float(latest_item.get("total_value_krw"))
        if not math.isfinite(latest_total_value) or latest_total_value <= 0:
            latest_total_value = None
    except (TypeError, ValueError):
        latest_total_value = None
    latest_cash_value = None
    latest_weights = latest_item.get("weights_pct")
    if (
        latest_total_value is not None
        and latest_allocation["error"] is None
        and isinstance(latest_weights, dict)
    ):
        latest_cash_value = latest_total_value * float(latest_weights["cash"]) / 100
    latest_loss_ceiling_snapshot = loss_ceiling_snapshot_checks[id(latest_item)]
    latest_recorded_effective_loss_ceiling = latest_loss_ceiling_snapshot["effective"]
    latest_interval_status = (
        "baseline" if len(matching) == 1 else str(interval_rows[-1]["status"])
    )
    if baseline_errors or invalid_records or future_dated or latest_interval_status == "invalid":
        status = "invalid"
        if baseline_errors:
            message = baseline_errors[0]
        elif loss_ceiling_snapshot_errors:
            message = loss_ceiling_snapshot_errors[0]
        elif instrument_eligibility_snapshot_errors:
            message = instrument_eligibility_snapshot_errors[0]
        elif record_integrity_errors:
            message = record_integrity_errors[0]
        elif invalid_records:
            message = "저장된 관찰에 시각 형식 오류가 있어요."
        elif future_dated:
            message = "관찰일이 미래입니다. 시스템 날짜를 확인하세요."
        else:
            message = str(
                interval_rows[-1].get("error") or "최신 관찰 구간을 재확인하세요."
            )
    elif stale:
        status = "stale"
        message = (
            f"마지막 관찰 후 {latest_age_days}일이 지났어요. 현재 계좌 가치와 "
            "그 사이 외부 입·출금을 확인해 새 관찰을 남기세요."
        )
    elif not latest_instrument_eligibility["within_policy"]:
        restricted_symbols = ", ".join(
            str(row["symbol"])
            for row in latest_instrument_eligibility["restricted_instruments"]
        )
        status = "instrument_ineligible"
        message = (
            f"현재 계좌에 장기 자산배분 적격성을 통과하지 못한 보유상품이 있어요"
            f"({restricted_symbols}). 평가액과 손실은 계속 기록하지만 큰 비중용 연속 관찰은 "
            "다시 시작해요."
        )
    elif not latest_allocation["within_policy"]:
        status = "allocation_deviation"
        message = (
            f"현재 계좌가 목표비중에서 최대 {latest_allocation['max_deviation_pct']:.1f}%p "
            f"벗어나 {maximum_target_deviation_pct:.1f}%p 미만 기준을 넘었어요. 기록은 "
            "보존하지만 큰 비중용 연속 관찰은 다시 시작해요. 다만 계산 가능한 실제 계좌 "
            "손실은 별도 감시에 계속 남아요."
        )
    elif latest_interval_status == "gap_restart":
        status = "observing"
        message = str(
            latest_interval.get("measurement_break_reason")
            or "놓친 관찰 구간을 제외하고 현재 계좌값에서 새로 시작해요."
        )
    elif latest_interval and latest_interval["large_cash_flow_requires_revaluation"]:
        status = "large_cash_flow_unvalued"
        message = (
            "이번 구간의 외부 입·출금 절대액 합계가 시작 평가액의 "
            f"{latest_interval['gross_cash_flow_pct']:.1f}%로 내부 큰 현금흐름 기준 "
            f"{large_cash_flow_pct:.1f}% 이상이에요. 모든 입·출금 직전의 서버 계좌 평가액이 "
            "없어 Modified Dietz 추정치는 참고로만 남기고 큰 비중용 연속 관찰은 다시 시작해요."
        )
    elif latest_interval and latest_interval["large_cash_flow_detected"]:
        status = "observing"
        message = (
            "이번 구간의 큰 외부 입·출금은 직전 서버 평가액으로 시간가중 수익률과 "
            "손실감시에 정확히 연결했어요. 다만 새로 커진 자본으로 정책을 지킨 기간은 아직 "
            f"관찰하지 않았으므로 큰 비중 준비용 {required_intervals}개 연속 횟수는 오늘 "
            "계좌값부터 다시 시작해요."
        )
    elif latest_interval_status == "loss_checkpoint":
        status = "observing"
        message = str(
            latest_interval.get("measurement_break_reason")
            or "조기 손실 체크포인트를 손실감시에만 보존했어요."
        )
    elif loss_exceeded:
        status = "loss_limit_exceeded"
        message = (
            f"현재 정책의 계산 가능한 실계좌 손실감시 구간에서 이미 관찰된 낙폭 "
            f"{worst_loss_breach['drawdown_pct']:.1f}%가 당시와 현재 기준 중 더 엄격한 "
            f"손실 기준 {worst_loss_breach['ceiling_pct']:.1f}%를 넘었어요. 관찰 공백이나 "
            "비중 이탈은 이 위반을 지우지 않고, 이후 허용손실·손실예산 상향도 마찬가지예요. "
            "비중 확대를 멈추고 프로필과 위험등급을 재평가하세요."
        )
    elif enough:
        status = "sufficient"
        message = (
            f"현재 정책으로 연속 {current_streak}개 월간 구간을 관찰했어요. "
            "이는 실제 운용 기록이지 미래 안정성 인증은 아니에요."
        )
    elif (
        interval_rows and interval_rows[-1]["status"] == "valid"
        and not interval_rows[-1]["policy_adherent"]
    ):
        status = "observing"
        message = (
            f"{interval_rows[-1].get('adherence_error') or '이번 구간이 정책 준수 조건을 벗어났어요.'} "
            "현재 계좌가 모든 조건으로 돌아왔더라도 이번 구간은 준수 기록에서 제외해요. "
            f"다음 관찰까지 모든 조건을 유지하면 {required_intervals}개 연속 관찰의 첫 구간이 됩니다."
        )
    else:
        status = "observing"
        message = (
            f"현재 정책의 유효한 월간 구간은 연속 {current_streak}/{required_intervals}개예요. "
            "수익의 크기로 판단하지 말고 같은 방법으로 관찰을 이어가세요."
        )

    return {
        **common,
        "status": status,
        "meets_large_allocation_standard": status == "sufficient",
        "current_policy_observations": len(matching),
        "valid_intervals": sum(1 for row in interval_rows if row["status"] == "valid"),
        "allocation_adherent_intervals": sum(
            1 for row in interval_rows
            if row["status"] == "valid" and row["policy_adherent"]
        ),
        "measurement_qualified_intervals": sum(
            1 for row in interval_rows
            if row["status"] == "valid" and row["policy_adherent"]
            and not row["large_cash_flow_detected"]
        ),
        "loss_surveillance_intervals": sum(
            1 for row in interval_rows
            if row["loss_surveillance_qualified"]
        ),
        "current_interval_streak": current_streak,
        "latest_recorded_at": str(latest_item.get("recorded_at")),
        "latest_total_value_krw": (
            int(round(latest_total_value)) if latest_total_value is not None else None
        ),
        "latest_cash_value_krw": (
            int(round(latest_cash_value)) if latest_cash_value is not None else None
        ),
        "latest_recorded_effective_loss_ceiling_pct": (
            round(float(latest_recorded_effective_loss_ceiling), 6)
            if latest_recorded_effective_loss_ceiling is not None else None
        ),
        "earliest_next_observation_date": (
            latest_on + timedelta(days=ACCOUNT_PILOT_MIN_INTERVAL_DAYS)
        ).isoformat(),
        "observation_due_date": (
            latest_on + timedelta(days=ACCOUNT_PILOT_MAX_INTERVAL_DAYS)
        ).isoformat(),
        "is_stale": stale,
        "cumulative_return_pct": (
            round((wealth - 1) * 100, 6) if current_streak else None
        ),
        "max_drawdown_pct": (
            round(policy_max_drawdown_pct, 6)
            if policy_max_drawdown_pct is not None else None
        ),
        "current_streak_max_drawdown_pct": (
            round(current_streak_max_drawdown_pct, 6) if current_streak else None
        ),
        "qualified_policy_segments": len(qualified_segments),
        "loss_surveillance_segments": len(loss_surveillance_segments),
        "current_policy_loss_breach": loss_exceeded,
        "loss_breach_drawdown_pct": (
            round(float(worst_loss_breach["drawdown_pct"]), 6)
            if worst_loss_breach is not None else None
        ),
        "loss_breach_ceiling_pct": (
            round(float(worst_loss_breach["ceiling_pct"]), 6)
            if worst_loss_breach is not None else None
        ),
        "loss_breach_period_from": (
            worst_loss_breach["period_from"] if worst_loss_breach is not None else None
        ),
        "loss_breach_period_to": (
            worst_loss_breach["period_to"] if worst_loss_breach is not None else None
        ),
        "max_drawdown_period_from": (
            worst_loss_surveillance_result["max_drawdown_period_from"]
            if worst_loss_surveillance_result is not None else None
        ),
        "max_drawdown_period_to": (
            worst_loss_surveillance_result["max_drawdown_period_to"]
            if worst_loss_surveillance_result is not None else None
        ),
        "declared_loss_ceiling_pct": declared_ceiling,
        "loss_budget_ceiling_pct": budget_ceiling,
        "effective_loss_ceiling_pct": ceiling,
        "latest_max_deviation_pct": latest_allocation["max_deviation_pct"],
        "latest_allocation_within_policy": latest_allocation["within_policy"],
        "latest_instrument_eligibility_within_policy": (
            latest_instrument_eligibility["within_policy"]
        ),
        "latest_restricted_instruments": (
            latest_instrument_eligibility["restricted_instruments"]
        ),
        "latest_external_cash_flows": latest_flows if isinstance(latest_flows, list) else [],
        "latest_amendment_count": (
            len(latest_amendments) if isinstance(latest_amendments, list) else 0
        ),
        "latest_gross_cash_flow_pct": (
            latest_interval["gross_cash_flow_pct"] if latest_interval else None
        ),
        "latest_large_cash_flow_requires_revaluation": bool(
            latest_interval and latest_interval["large_cash_flow_requires_revaluation"]
        ),
        "latest_cash_flow_time_valued": bool(
            latest_interval and latest_interval["cash_flow_time_valued"]
        ),
        "latest_cash_flow_valuation_count": int(
            latest_interval["cash_flow_valuation_count"] if latest_interval else 0
        ),
        "intervals": interval_rows,
        "latest_interval_status": latest_interval_status,
        "message": message,
    }


def summarize_prior_account_loss_experience(
    observations: list[dict[str, Any]] | None,
    current_policy_fingerprint: str,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """이전 정책별 손실 기준 초과를 수익률 연결 없이 별도 보존한다.

    위험등급이나 자산 분류가 바뀌면 현재 정책 성과는 새 기준점부터 다시
    측정해야 한다. 다만 이전 정책에서 서버가 저장한 손실 기준을 실제 관찰
    끝점 낙폭이 넘은 사실까지 숨기면 개인의 손실 경험을 과소평가할 수 있다.
    따라서 정책 지문별로 독립 분석하고, 초과 이력만 현재 파일럿과 분리해
    경고한다. 서로 다른 정책 사이의 수익률이나 평가액은 절대 연결하지 않는다.
    """
    current = str(current_policy_fingerprint or "").strip()
    if not current:
        raise ValueError("현재 운용정책 지문이 필요해요.")
    stored = observations if isinstance(observations, list) else []
    groups: dict[str, list[dict[str, Any]]] = {}
    prior_observations = 0
    for item in stored:
        if not isinstance(item, dict):
            continue
        fingerprint = str(item.get("policy_fingerprint") or "").strip()
        if not fingerprint or fingerprint == current:
            continue
        groups.setdefault(fingerprint, []).append(item)
        prior_observations += 1

    assessable_groups = 0
    unassessable_observations = 0
    breaches: list[dict[str, Any]] = []
    for fingerprint in sorted(groups):
        items = groups[fingerprint]
        has_server_ceiling = False
        for item in items:
            snapshot = _account_pilot_loss_ceiling_snapshot(item)
            if snapshot["error"] or snapshot["effective"] is None:
                unassessable_observations += 1
            else:
                has_server_ceiling = True
        if not has_server_ceiling:
            continue
        assessable_groups += 1
        analysis = analyze_account_pilot(
            items,
            fingerprint,
            required_intervals=1,
            as_of=as_of,
        )
        if not analysis["current_policy_loss_breach"]:
            continue
        drawdown = float(analysis["loss_breach_drawdown_pct"])
        ceiling = float(analysis["loss_breach_ceiling_pct"])
        breaches.append({
            "policy_fingerprint": fingerprint,
            "drawdown_pct": drawdown,
            "ceiling_pct": ceiling,
            "exceedance_pct": drawdown - ceiling,
            "period_from": analysis["loss_breach_period_from"],
            "period_to": analysis["loss_breach_period_to"],
            "end_observation": max(
                (
                    item for item in items
                    if str(item.get("recorded_at") or "")[:10]
                    == analysis["loss_breach_period_to"]
                ),
                key=lambda item: str(item.get("recorded_at") or ""),
                default=None,
            ),
        })

    worst = (
        max(
            breaches,
            key=lambda row: (row["exceedance_pct"], row["drawdown_pct"]),
        )
        if breaches else None
    )
    if worst is not None:
        note = (
            f"이전 정책 {len(breaches)}개에서 손실 기준 초과가 남아 있어요. 가장 큰 초과 기록은 "
            f"관찰 끝점 낙폭 {worst['drawdown_pct']:.1f}%가 당시 서버 기준 "
            f"{worst['ceiling_pct']:.1f}%를 넘은 {worst['period_from']}–{worst['period_to']} "
            "구간이에요. 다른 정책의 수익률과 연결하거나 현재 정책 성과로 판정하지 않지만, 큰 비중 "
            "결정 전 실제 손실 경험으로 다시 확인하세요."
        )
    else:
        note = (
            "이전 정책에서 서버가 저장한 손실 기준과 대조 가능한 초과 기록은 확인되지 않았어요. "
            "관찰 기록이 없거나 끝점 사이 저점을 놓친 경우까지 손실이 없었다는 뜻은 아니에요."
        )
    return {
        "prior_policy_observations": prior_observations,
        "prior_policy_groups": len(groups),
        "prior_policy_assessable_groups": assessable_groups,
        "prior_policy_unassessable_observations": unassessable_observations,
        "prior_policy_loss_breach": worst is not None,
        "prior_policy_loss_breach_count": len(breaches),
        "prior_policy_worst_breach_drawdown_pct": (
            round(float(worst["drawdown_pct"]), 6) if worst is not None else None
        ),
        "prior_policy_worst_breach_ceiling_pct": (
            round(float(worst["ceiling_pct"]), 6) if worst is not None else None
        ),
        "prior_policy_worst_breach_period_from": (
            worst["period_from"] if worst is not None else None
        ),
        "prior_policy_worst_breach_period_to": (
            worst["period_to"] if worst is not None else None
        ),
        "prior_policy_worst_breach_fingerprint": (
            worst["policy_fingerprint"] if worst is not None else None
        ),
        "prior_policy_worst_breach_recorded_at": (
            str(worst["end_observation"].get("recorded_at") or "")
            if worst is not None and isinstance(worst["end_observation"], dict) else None
        ),
        "prior_policy_worst_breach_external_cash_flows": (
            list(worst["end_observation"].get("external_cash_flows") or [])
            if worst is not None and isinstance(worst["end_observation"], dict) else []
        ),
        "prior_policy_worst_breach_amendment_count": (
            len(worst["end_observation"].get("amendment_history") or [])
            if worst is not None and isinstance(worst["end_observation"], dict) else 0
        ),
        "prior_policy_returns_linked": False,
        "prior_policy_loss_experience_effect": (
            "warning_only_not_current_policy_performance"
        ),
        "prior_policy_loss_experience_note": note,
    }


def summarize_account_loss_amendment_audit(
    observations: list[dict[str, Any]] | None,
    current_policy_fingerprint: str,
    *,
    declared_loss_ceiling_pct: float | None = None,
    loss_budget_ceiling_pct: float | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """정정 전 입력이 만들었던 손실 초과 계산을 별도 감사 알림으로 남긴다.

    현재 정정값이 정책별 활성 손실 판정의 입력이다. 다만 정정 전 값으로 손실
    기준 초과가 계산됐다가 정정으로 해소된 경우에는 그 계산이 있었다는 사실과
    정정 사유를 숨기지 않는다. 이전 정책의 정정은 감사 알림으로만 남기고, 현재
    정책의 정정은 정정 뒤 서버가 다시 조회한 정규 관찰이 생길 때까지 별도 행동
    가드가 금액 제안을 잠글 수 있도록 재확인 상태를 함께 반환한다.
    """
    current = str(current_policy_fingerprint or "").strip()
    if not current:
        raise ValueError("현재 운용정책 지문이 필요해요.")
    stored = observations if isinstance(observations, list) else []
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in stored:
        if not isinstance(item, dict):
            continue
        fingerprint = str(item.get("policy_fingerprint") or "").strip()
        if fingerprint:
            groups.setdefault(fingerprint, []).append(item)

    amendment_records = 0
    invalid_amendment_records = 0
    current_policy_invalid_amendment_records = 0
    superseded: list[dict[str, Any]] = []
    for fingerprint in sorted(groups):
        items = groups[fingerprint]
        amendments_present = any(item.get("amendment_history") for item in items)
        if not amendments_present:
            continue
        current_analysis = analyze_account_pilot(
            items,
            fingerprint,
            declared_loss_ceiling_pct=(
                declared_loss_ceiling_pct if fingerprint == current else None
            ),
            loss_budget_ceiling_pct=(
                loss_budget_ceiling_pct if fingerprint == current else None
            ),
            required_intervals=1,
            as_of=as_of,
        )
        active_policy_breach = bool(current_analysis["current_policy_loss_breach"])
        for item_index, item in enumerate(items):
            history = item.get("amendment_history") or []
            if not isinstance(history, list):
                invalid_amendment_records += 1
                if fingerprint == current:
                    current_policy_invalid_amendment_records += 1
                continue
            for amendment in history:
                amendment_records += 1
                if not isinstance(amendment, dict):
                    invalid_amendment_records += 1
                    if fingerprint == current:
                        current_policy_invalid_amendment_records += 1
                    continue
                previous_flows = amendment.get("previous_external_cash_flows")
                replacement_flows = amendment.get("replacement_external_cash_flows")
                amended_at = str(amendment.get("amended_at") or "").strip()
                reason = str(amendment.get("reason") or "").strip()
                try:
                    amended_datetime = _account_pilot_datetime(amended_at)
                except (TypeError, ValueError):
                    amended_datetime = None
                if (
                    not isinstance(previous_flows, list)
                    or not isinstance(replacement_flows, list)
                    or previous_flows == replacement_flows
                    or amended_datetime is None
                    or not reason
                ):
                    invalid_amendment_records += 1
                    if fingerprint == current:
                        current_policy_invalid_amendment_records += 1
                    continue
                if active_policy_breach:
                    # 현재 값에도 초과가 남아 있으면 기존 활성 경고가 더 강한 신호다.
                    continue
                variant_items = list(items)
                variant_items[item_index] = {
                    **item,
                    "external_cash_flows": previous_flows,
                }
                previous_analysis = analyze_account_pilot(
                    variant_items,
                    fingerprint,
                    declared_loss_ceiling_pct=(
                        declared_loss_ceiling_pct if fingerprint == current else None
                    ),
                    loss_budget_ceiling_pct=(
                        loss_budget_ceiling_pct if fingerprint == current else None
                    ),
                    required_intervals=1,
                    as_of=as_of,
                )
                if not previous_analysis["current_policy_loss_breach"]:
                    continue
                drawdown = float(previous_analysis["loss_breach_drawdown_pct"])
                ceiling = float(previous_analysis["loss_breach_ceiling_pct"])
                superseded.append({
                    "policy_fingerprint": fingerprint,
                    "target_recorded_at": str(item.get("recorded_at") or ""),
                    "amended_at": amended_at,
                    "reason": reason,
                    "drawdown_pct": drawdown,
                    "ceiling_pct": ceiling,
                    "exceedance_pct": drawdown - ceiling,
                    "period_from": previous_analysis["loss_breach_period_from"],
                    "period_to": previous_analysis["loss_breach_period_to"],
                })

    worst = (
        max(
            superseded,
            key=lambda row: (row["exceedance_pct"], row["drawdown_pct"]),
        )
        if superseded else None
    )
    current_superseded = [
        row for row in superseded if row["policy_fingerprint"] == current
    ]
    latest_current_amendment = (
        max(
            current_superseded,
            key=lambda row: _account_pilot_datetime(row["amended_at"]),
        )
        if current_superseded else None
    )
    latest_current_amendment_at = (
        str(latest_current_amendment["amended_at"])
        if latest_current_amendment is not None else None
    )
    post_amendment_observations: list[tuple[datetime, str]] = []
    if latest_current_amendment_at is not None:
        amendment_at = _account_pilot_datetime(latest_current_amendment_at)
        for item in groups.get(current, []):
            role = str(item.get("observation_role") or "")
            if role not in {"monthly_observation", "restart_baseline"}:
                continue
            try:
                recorded_at = _account_pilot_datetime(item.get("recorded_at"))
            except (TypeError, ValueError):
                continue
            if recorded_at > amendment_at:
                post_amendment_observations.append(
                    (recorded_at, str(item["recorded_at"])),
                )
    latest_post_amendment_observation_at = (
        max(post_amendment_observations, key=lambda row: row[0])[1]
        if post_amendment_observations else None
    )
    current_policy_recheck_required = bool(
        current_superseded and latest_post_amendment_observation_at is None
    )
    current_policy_amendment_integrity_blocked = (
        current_policy_invalid_amendment_records > 0
    )
    if current_policy_amendment_integrity_blocked:
        current_policy_amendment_note = (
            "현재 정책의 입·출금 정정 감사이력을 완전하게 검증할 수 없어 월 적립과 "
            "신규 금액 판단을 잠가요. 원본 내보내기로 기록을 확인하세요."
        )
    elif current_policy_recheck_required:
        current_policy_amendment_note = (
            f"현재 정책에서 정정 전 손실 기준 초과 계산 {len(current_superseded)}건이 "
            "입·출금 정정으로 해소됐어요. 정정만으로 금액 판단을 즉시 다시 열지 않고, "
            "정정 뒤 서버 계좌값으로 표준 월 관찰 또는 재시작 기준점을 한 번 기록할 "
            "때까지 월 적립·리밸런싱 참고금액·신규 진입 비교를 잠가요. 조기 손실 "
            "체크포인트만으로는 이 재확인을 끝내지 않아요."
        )
    elif current_superseded:
        current_policy_amendment_note = (
            "현재 정책의 손실 계산 정정 뒤 서버 계좌값으로 정규 관찰을 다시 기록했어요. "
            "정정 전 계산은 감사이력에 계속 남아요."
        )
    else:
        current_policy_amendment_note = (
            "현재 정책에서 손실 기준 초과 계산을 해소한 입·출금 정정은 없어요."
        )
    note = (
        (
            f"정정 전 입력으로 손실 기준 초과가 계산된 감사이력 {len(superseded)}건이 있어요. "
            f"가장 큰 기록은 끝점 낙폭 {worst['drawdown_pct']:.1f}%와 당시 기준 "
            f"{worst['ceiling_pct']:.1f}%였고, {worst['amended_at']}에 ‘{worst['reason']}’ "
            "사유로 대체됐어요. 현재 정정값에서는 활성 손실 초과가 아니며 실제 손실을 확정하는 "
            "표시도 아니지만, 원본 내보내기에서 전후 값을 검토할 수 있어요."
        )
        if worst is not None else
        "정정으로 해소된 손실 기준 초과 계산 이력은 확인되지 않았어요."
    )
    return {
        "loss_breach_amendment_records": amendment_records,
        "invalid_loss_breach_amendment_records": invalid_amendment_records,
        "current_policy_invalid_loss_breach_amendment_records": (
            current_policy_invalid_amendment_records
        ),
        "superseded_loss_breach": worst is not None,
        "superseded_loss_breach_count": len(superseded),
        "current_policy_superseded_loss_breach": bool(current_superseded),
        "current_policy_superseded_loss_breach_count": len(current_superseded),
        "current_policy_loss_amendment_recheck_required": (
            current_policy_recheck_required
        ),
        "current_policy_loss_amendment_integrity_blocked": (
            current_policy_amendment_integrity_blocked
        ),
        "current_policy_latest_superseded_breach_amended_at": (
            latest_current_amendment_at
        ),
        "current_policy_post_amendment_observation_at": (
            latest_post_amendment_observation_at
        ),
        "current_policy_loss_amendment_note": current_policy_amendment_note,
        "superseded_worst_breach_drawdown_pct": (
            round(float(worst["drawdown_pct"]), 6) if worst is not None else None
        ),
        "superseded_worst_breach_ceiling_pct": (
            round(float(worst["ceiling_pct"]), 6) if worst is not None else None
        ),
        "superseded_worst_breach_period_from": (
            worst["period_from"] if worst is not None else None
        ),
        "superseded_worst_breach_period_to": (
            worst["period_to"] if worst is not None else None
        ),
        "superseded_worst_breach_policy_fingerprint": (
            worst["policy_fingerprint"] if worst is not None else None
        ),
        "superseded_worst_breach_target_recorded_at": (
            worst["target_recorded_at"] if worst is not None else None
        ),
        "superseded_worst_breach_amended_at": (
            worst["amended_at"] if worst is not None else None
        ),
        "superseded_worst_breach_reason": (
            worst["reason"] if worst is not None else None
        ),
        "superseded_loss_breach_effect": "audit_notice_only_not_active_breach",
        "superseded_loss_breach_note": note,
    }


def build_large_allocation_readiness(
    assessment: dict[str, Any],
    stress_test: dict[str, Any],
    historical_evidence: dict[str, Any],
    adherence: dict[str, Any],
    review_schedule: dict[str, Any] | None = None,
    market_regime: dict[str, Any] | None = None,
    profile_freshness: dict[str, Any] | None = None,
    protected_capital_guard: dict[str, Any] | None = None,
    instrument_registry_guard: dict[str, Any] | None = None,
    *,
    required_review_streak: int = REQUIRED_REVIEW_STREAK,
) -> dict[str, Any]:
    """큰 비중 투입을 '안전'으로 판정하지 않고 사전 검토 조건만 고정한다.

    특정 수익률을 예측하지 않으며, 한 해의 사용자 자체 점검 기록을 요구하는
    `required_review_streak=4`는 제품 내부의 보수적 운용 정책이지 수익 보장 근거가 아니다.
    """
    if required_review_streak < 1:
        raise ValueError("required_review_streak 는 1 이상이어야 해요.")

    assessment_ready = assessment.get("status") == "ready"
    assessment_detail = (
        "비상금·3년 내 사용 자금·고금리 부채·투자기간 조건을 통과했어요."
        if assessment_ready else
        "투자 준비 항목을 먼저 해결해야 해요."
    )
    protected_guard_required = protected_capital_guard is not None
    protected_amounts_ready = (
        not protected_guard_required
        or bool(protected_capital_guard.get("meets_large_allocation_standard"))
    )
    protected_ready = assessment_ready and protected_amounts_ready
    protected_detail = (
        assessment_detail
        if not assessment_ready else
        str(
            protected_capital_guard.get("message")
            if protected_capital_guard is not None else assessment_detail
        )
    )
    profile_freshness_required = profile_freshness is not None
    profile_freshness_ready = (
        not profile_freshness_required or bool(profile_freshness.get("is_current"))
    )
    profile_freshness_detail = str(
        profile_freshness.get("message")
        if profile_freshness is not None else
        "이 호출에서는 프로필 확인 시점 검사를 생략했어요."
    )
    registry_guard_required = instrument_registry_guard is not None
    registry_ready = (
        not registry_guard_required or bool(instrument_registry_guard.get("is_current"))
    )
    registry_detail = str(
        instrument_registry_guard.get("message")
        if instrument_registry_guard is not None else
        "이 호출에서는 고정 상품 예시의 확인 시점 검사를 생략했어요."
    )
    stress_status = stress_test.get("capital_guard", {}).get("status")
    stress_ready = stress_status == "within_limits"
    stress_blocked = stress_status in {"blocked", "over_limits"}
    stress_detail = str(stress_test.get("capital_guard", {}).get("message") or "손실 기준을 확인하세요.")

    quality_ready = historical_evidence.get("data_quality") == "sufficient"
    months = int(historical_evidence.get("observation_months") or 0)
    quality_issues = historical_evidence.get("quality_issues") or []
    quality_detail = (
        f"원화 기준 월별 총수익률 {months}개월을 검증했어요."
        if quality_ready else
        str(quality_issues[0] if quality_issues else "기간과 원화 기준을 확인해야 해요.")
    )
    market_data_required = market_regime is not None
    market_regime_name = (
        str(market_regime.get("regime") or "unavailable")
        if market_regime is not None else "unavailable"
    )
    market_data_as_of = (
        str(market_regime.get("data_as_of") or "").strip()
        if market_regime is not None else ""
    )
    market_data_ready = (
        not market_data_required
        or (
            market_regime_name in {"risk_on", "neutral", "risk_off"}
            and not bool(market_regime.get("is_stale"))
            and bool(market_data_as_of)
        )
    )
    if market_data_ready and market_data_required:
        market_data_detail = (
            f"VT 최신 완료월 데이터({market_data_as_of})로 현재 목표비중을 계산했어요."
        )
    elif market_regime is not None:
        market_data_detail = str(
            market_regime.get("reason")
            or "VT 최신 완료월 데이터가 없어 큰 비중 진입 검토를 잠갔어요. 시장 데이터를 업데이트하세요."
        )
    else:
        market_data_detail = "현재 시장 데이터 검사는 이 호출에서 생략됐어요."
    evidence_integrity = historical_evidence.get("evidence_integrity", {})
    integrity_status = evidence_integrity.get("status", "missing")
    integrity_ready = integrity_status == "source_matched_observed"
    integrity_blocked = integrity_status in {
        "hypothetical", "suspicious", "profile_revision_mismatch",
        "fingerprint_mismatch", "source_snapshot_mismatch", "market_signal_mismatch",
        "provenance_manifest_mismatch", "record_integrity_mismatch",
    }
    integrity_detail = str(
        evidence_integrity.get("message")
        or "실제 관측 자료 여부와 추적 가능한 웹 출처를 확인해야 해요."
    )
    stress_coverage = historical_evidence.get("stress_coverage", {})
    stress_coverage_ready = stress_coverage.get("status") == "sufficient"
    stress_coverage_detail = str(
        stress_coverage.get("message")
        or "주식 대형 낙폭·채권 손실·주식·채권 동반 하락 구간을 확인해야 해요."
    )
    history_guard = historical_evidence.get("historical_guard", {})
    history_status = history_guard.get("status")
    history_ready = history_status == "within_observed_history"
    history_blocked = history_status == "over_observed_limits"
    history_detail = str(history_guard.get("message") or "과거 손실과 내 손실 기준을 비교해야 해요.")

    overlay_history = historical_evidence.get("market_overlay_history", {})
    overlay_guard = overlay_history.get("policy_guard", {})
    overlay_relative_guard = overlay_history.get("relative_policy_guard", {})
    overlay_status = overlay_history.get("status")
    overlay_guard_status = overlay_guard.get("status")
    overlay_relative_status = overlay_relative_guard.get("status")
    overlay_ready = (
        overlay_status == "evaluated"
        and overlay_guard_status == "within_observed_history"
        and overlay_relative_status == "tradeoff_or_better"
    )
    overlay_blocked = (
        overlay_guard_status == "over_observed_limits"
        or overlay_relative_status == "dominated_by_strategic"
    )
    overlay_detail = str(
        (
            overlay_relative_guard.get("message")
            if overlay_relative_status == "dominated_by_strategic"
            else overlay_guard.get("message")
        )
        or "시장 조정 규칙을 과거 다자산 총수익 경로에서 순서대로 재생해야 해요."
    )
    forward_observation = historical_evidence.get("forward_observation", {})
    forward_required = bool(
        isinstance(forward_observation, dict)
        and forward_observation.get("required_for_large_allocation")
    )
    forward_guard = (
        forward_observation.get("policy_guard", {})
        if isinstance(forward_observation, dict) else {}
    )
    forward_guard_status = forward_guard.get("status")
    forward_ready = (
        not forward_required
        or bool(forward_observation.get("meets_large_allocation_standard"))
    )
    forward_blocked = forward_required and forward_guard_status in {
        "over_forward_limits", "dominated_by_strategic",
    }
    forward_detail = str(
        forward_guard.get("message")
        or "현재 정책 시작 뒤 최소 12개 완료월의 전진 관찰 결과가 필요해요."
    )
    path_uncertainty = historical_evidence.get("path_uncertainty", {})
    path_guard = path_uncertainty.get("policy_guard", {})
    path_relative_guard = path_uncertainty.get("relative_policy_guard", {})
    path_goal_guard = path_uncertainty.get("goal_guard", {})
    path_guard_status = path_guard.get("status")
    path_relative_status = path_relative_guard.get("status")
    path_goal_status = path_goal_guard.get("status")
    path_ready = (
        path_uncertainty.get("status") == "evaluated"
        and path_guard_status == "within_resampled_range"
        and path_relative_status == "not_dominated_across_resamples"
        and path_goal_status == "within_resampled_goal"
    )
    path_blocked = (
        path_guard_status == "over_resampled_limits"
        or path_relative_status == "dominated_across_resamples"
        or path_goal_status == "below_resampled_goal"
    )
    path_detail = str(
        (
            path_goal_guard.get("message")
            if path_goal_status == "below_resampled_goal"
            else path_guard.get("message")
            if path_guard_status != "within_resampled_range"
            else path_relative_guard.get("message")
            if path_relative_status != "not_dominated_across_resamples"
            else path_goal_guard.get("message")
        )
        or "12개월 블록 재표본 경로에서 손실 기준과 목표 종료금액을 확인해야 해요."
    )

    goal_history = historical_evidence.get("goal_history", {})
    goal_history_status = goal_history.get("status")
    goal_paths_evaluated = goal_history_status == "evaluated"
    goal_ready = (
        goal_paths_evaluated
        and bool(goal_history.get("all_observed_paths_hit"))
        and bool(goal_history.get("cost_headroom_passed"))
    )
    goal_blocked = goal_paths_evaluated and not goal_ready
    goal_detail = str(
        goal_history.get("message")
        or "목표금액·기간·월 적립금을 과거의 서로 다른 시작월 경로에 놓아 검사해야 해요."
    )

    current_streak = int(adherence.get("quarterly_streak", adherence.get("current_streak")) or 0)
    review_fresh = not bool(review_schedule and review_schedule.get("is_due"))
    baseline_pending = int(adherence.get("policy_records") or 0) == 0
    behavior_integrity_ready = int(
        adherence.get("record_integrity_error_records") or 0
    ) == 0
    behavior_ready = (
        behavior_integrity_ready
        and not baseline_pending
        and current_streak >= required_review_streak
        and review_fresh
    )
    excluded_policy_reviews = int(adherence.get("excluded_policy_reviews") or 0)
    policy_reset_note = (
        f" 이전 정책 점검 {excluded_policy_reviews}회는 연속 기록에서 제외했어요."
        if excluded_policy_reviews else ""
    )
    if not behavior_integrity_ready:
        behavior_detail = str(
            adherence.get("message")
            or "분기 점검 기록 무결성을 확인하기 전에는 큰 비중 검토를 잠가요."
        )
    elif baseline_pending:
        behavior_detail = (
            "현재 운용정책의 시작 기준점을 먼저 기록하세요. 오늘 기록은 분기 준수 횟수에 "
            "포함하지 않고 다음 점검일을 정하는 기준으로만 사용해요."
            + policy_reset_note
        )
    elif behavior_ready:
        behavior_detail = f"최근 {current_streak}회 연속 분기 점검에서 운용 규칙을 지켰어요."
    elif not review_fresh:
        behavior_detail = (
            "예정된 분기 점검일이 지났어요. 최신 점검을 먼저 기록하세요."
            + policy_reset_note
        )
    else:
        behavior_detail = (
            f"서로 다른 연속 분기에서 현재 운용정책의 규칙을 {required_review_streak}회 지켜야 해요. "
            f"현재 연속 {current_streak}회예요."
            + policy_reset_note
        )

    criteria = [
        {
            "id": "protected_capital", "label": "생활·단기자금 정량 분리",
            "status": "passed" if protected_ready else "blocked",
            "detail": protected_detail,
        },
        *([{
            "id": "profile_freshness", "label": "최근 재무상태 재확인",
            "status": "passed" if profile_freshness_ready else "blocked",
            "detail": profile_freshness_detail,
        }] if profile_freshness_required else []),
        *([{
            "id": "instrument_registry", "label": "상품 예시 최근 확인",
            "status": "passed" if registry_ready else "blocked",
            "detail": registry_detail,
        }] if registry_guard_required else []),
        {
            "id": "fixed_shock", "label": "고정 충격과 손실예산",
            "status": "passed" if stress_ready else ("blocked" if stress_blocked else "pending"),
            "detail": stress_detail,
        },
        {
            "id": "history_quality", "label": "과거 총수익 자료",
            "status": "passed" if quality_ready else "pending",
            "detail": quality_detail,
        },
        *([{
            "id": "current_market_data", "label": "현재 VT 완료월 데이터",
            "status": "passed" if market_data_ready else "pending",
            "detail": market_data_detail,
        }] if market_data_required else []),
        {
            "id": "evidence_integrity", "label": "실측 출처·원본·VT 신호 대조",
            "status": "passed" if integrity_ready else ("blocked" if integrity_blocked else "pending"),
            "detail": integrity_detail,
        },
        {
            "id": "history_stress_coverage", "label": "하락·분산 실패 구간 포함",
            "status": "passed" if stress_coverage_ready else "pending",
            "detail": stress_coverage_detail,
        },
        {
            "id": "historical_loss", "label": "관측 손실 한도",
            "status": "passed" if history_ready else ("blocked" if history_blocked else "pending"),
            "detail": history_detail,
        },
        {
            "id": "market_overlay_history", "label": "시장 조정·비용 정책 재생",
            "status": "passed" if overlay_ready else ("blocked" if overlay_blocked else "pending"),
            "detail": overlay_detail,
        },
        *([{
            "id": "forward_observation", "label": "정책 시작 뒤 전진 관찰",
            "status": "passed" if forward_ready else ("blocked" if forward_blocked else "pending"),
            "detail": forward_detail,
        }] if forward_required else []),
        {
            "id": "path_uncertainty", "label": "경로 순서 불확실성",
            "status": "passed" if path_ready else ("blocked" if path_blocked else "pending"),
            "detail": path_detail,
        },
        {
            "id": "goal_paths", "label": "목표기간 전체 경로",
            "status": "passed" if goal_ready else ("blocked" if goal_blocked else "pending"),
            "detail": goal_detail,
        },
        {
            "id": "behavior_record", "label": "분기 규칙 준수 기록",
            "status": (
                "passed" if behavior_ready
                else "blocked" if not behavior_integrity_ready
                else "pending"
            ),
            "detail": behavior_detail,
        },
    ]
    checks_passed = sum(1 for criterion in criteria if criterion["status"] == "passed")

    if (
        not protected_ready or not profile_freshness_ready or not registry_ready
        or not stress_ready or integrity_blocked
        or history_blocked or overlay_blocked or forward_blocked or path_blocked or goal_blocked
        or not behavior_integrity_ready
    ):
        status = "blocked"
        headline = "큰 비중 투입을 검토할 단계가 아니에요"
        next_action = next(
            criterion["detail"] for criterion in criteria if criterion["status"] != "passed"
        )
    elif (
        not quality_ready or not integrity_ready or not stress_coverage_ready or not history_ready
        or not overlay_ready or not path_ready or not goal_ready or not market_data_ready
    ):
        status = "evidence_needed"
        headline = "큰 비중 판단에 필요한 최신 근거가 부족해요"
        next_action = next(
            criterion["detail"] for criterion in criteria if criterion["status"] == "pending"
        )
    elif not behavior_ready:
        status = "practice_period"
        headline = "금액보다 먼저 규칙을 지킨 기록을 쌓으세요"
        next_action = behavior_detail
    elif not forward_ready:
        status = "evidence_needed"
        headline = "현재 정책의 전진 관찰 근거가 더 필요해요"
        next_action = forward_detail
    else:
        status = "eligible_for_review"
        headline = "큰 비중 투입을 별도로 검토할 사전 조건을 충족했어요"
        next_action = (
            "투입 직전에 프로필·보호자금·손실예산을 다시 확인하고, "
            "필요하면 독립적인 자격을 갖춘 전문가와 상담하세요."
        )

    return {
        "status": status,
        "can_consider_large_allocation": status == "eligible_for_review",
        "headline": headline,
        "checks_passed": checks_passed,
        "checks_total": len(criteria),
        "required_review_streak": required_review_streak,
        "current_review_streak": current_streak,
        "criteria": criteria,
        "next_action": next_action,
        "guarantee_boundary": (
            "이 게이트는 큰 비중이 안전하다는 판정이 아니며, 원금·수익률·미래 최대손실을 "
            "보장하지 않아요. 사전 검토 조건을 누락하지 않게 하는 절차 가드예요."
        ),
    }


def _portfolio_reference_loss_inputs(
    stress_test: dict[str, Any],
    historical_evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    """큰 비중의 원화 손실 환산에 쓰는 사전 고정 비율만 추린다."""
    capital_guard = stress_test.get("capital_guard")
    capital_guard = capital_guard if isinstance(capital_guard, dict) else {}
    metrics = historical_evidence.get("metrics")
    metrics = metrics if isinstance(metrics, dict) else {}
    path_uncertainty = historical_evidence.get("path_uncertainty")
    path_uncertainty = path_uncertainty if isinstance(path_uncertainty, dict) else {}
    dynamic_cost_stressed = path_uncertainty.get("dynamic_cost_stressed")
    dynamic_cost_stressed = (
        dynamic_cost_stressed if isinstance(dynamic_cost_stressed, dict) else {}
    )
    path_drawdown = dynamic_cost_stressed.get("max_drawdown_pct")
    path_drawdown = path_drawdown if isinstance(path_drawdown, dict) else {}
    candidates = [
        ("fixed_shock", "고정 충격", capital_guard.get("worst_loss_pct")),
        ("observed_drawdown", "관측 최대낙폭", metrics.get("max_drawdown_pct")),
        ("resampled_p90", "재표본 MDD 90백분위", path_drawdown.get("p90")),
    ]
    references: list[dict[str, Any]] = []
    for reference_id, label, raw_value in candidates:
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            references.append({
                "id": reference_id,
                "label": label,
                "loss_pct": round(value, 4),
            })
    return references


def build_account_reference_loss_guard(
    account_total_value_krw: float,
    max_loss_budget_krw: float,
    stress_test: dict[str, Any],
    historical_evidence: dict[str, Any],
) -> dict[str, Any]:
    """모든 큰 비중 손실 비율을 현재 연결 계좌 총액에 다시 적용한다.

    설문 원금과 연결 계좌는 허용오차 안에서도 금액이 다를 수 있다. 고정 충격뿐 아니라
    관측 최대낙폭과 재표본 90백분위도 실제 계좌 총액으로 다시 환산해 그 차이로
    손실예산을 우회하지 못하게 한다.
    """
    principal_value = float(account_total_value_krw)
    budget_value = float(max_loss_budget_krw)
    if not all(
        math.isfinite(value) and value >= 0
        for value in (principal_value, budget_value)
    ):
        raise ValueError("연결 계좌 총액과 손실예산은 유한한 0 이상의 값이어야 해요.")
    principal = int(round(principal_value))
    budget = int(round(budget_value))
    references = _portfolio_reference_loss_inputs(stress_test, historical_evidence)
    complete = len(references) == 3
    worst = max(references, key=lambda row: row["loss_pct"]) if references else None
    reference_loss_pct = float(worst["loss_pct"]) if worst else None
    reference_loss_amount = (
        int(round(principal * reference_loss_pct / 100))
        if reference_loss_pct is not None else None
    )
    common = {
        "account_total_value_krw": principal,
        "loss_budget_krw": budget,
        "reference_inputs": references,
        "reference_inputs_complete": complete,
        "reference_loss_source": str(worst["label"]) if worst else None,
        "reference_loss_pct": reference_loss_pct,
        "reference_loss_amount_krw": reference_loss_amount,
        "method_boundary": (
            "고정 충격·관측 최대낙폭·12개월 묶음 재표본 MDD 90백분위 중 가장 큰 비율을 "
            "현재 연결 계좌 총액에 단순 환산해요. 미래 손실 예측·발생확률·손실 상한이 아니에요."
        ),
    }
    if principal <= 0 or budget <= 0 or not complete:
        missing_labels = [
            label for reference_id, label in (
                ("fixed_shock", "고정 충격"),
                ("observed_drawdown", "관측 최대낙폭"),
                ("resampled_p90", "재표본 MDD 90백분위"),
            )
            if not any(row["id"] == reference_id for row in references)
        ]
        missing_detail = (
            f" 누락: {', '.join(missing_labels)}." if missing_labels else ""
        )
        return {
            **common,
            "status": "needs_evidence",
            "within_limit": False,
            "message": (
                "연결 계좌 총액·원화 손실예산과 세 손실 기준이 모두 있어야 실제 계좌 금액으로 "
                f"큰 비중 손실을 다시 검사할 수 있어요.{missing_detail}"
            ),
        }
    within_limit = bool(reference_loss_amount <= budget)
    if within_limit:
        message = (
            f"가장 큰 기준인 {worst['label']} {reference_loss_pct:.1f}%를 연결 계좌 총액에 "
            f"환산한 {reference_loss_amount:,}원이 손실예산 {budget:,}원 안에 있어요."
        )
    else:
        message = (
            f"가장 큰 기준인 {worst['label']} {reference_loss_pct:.1f}%를 연결 계좌 총액에 "
            f"환산한 {reference_loss_amount:,}원이 손실예산 {budget:,}원을 초과해 큰 비중과 "
            "신규 금액 제안을 잠가요."
        )
    return {
        **common,
        "status": "within_limits" if within_limit else "over_limits",
        "within_limit": within_limit,
        "message": message,
    }


def _account_pilot_gate_state(
    account_pilot: dict[str, Any] | None,
) -> tuple[bool, bool, str]:
    """실계좌 파일럿의 통과·즉시차단·설명을 하나의 규칙으로 만든다."""
    pilot_status = (
        str(account_pilot.get("status") or "baseline_needed")
        if account_pilot else "baseline_needed"
    )
    pilot_loss_guard = build_account_pilot_loss_guard(account_pilot)
    current_policy_observations = int(
        account_pilot.get("current_policy_observations") or 0
    ) if account_pilot else 0
    stored_observations = int(
        account_pilot.get("stored_observations") or 0
    ) if account_pilot else 0
    store_integrity = (
        account_pilot.get("observation_store_integrity")
        if account_pilot else None
    )
    store_ready = bool(
        isinstance(store_integrity, dict)
        and store_integrity.get("status") == "sealed"
        and store_integrity.get("data_source")
        == ACCOUNT_OBSERVATION_FILE_DATA_SOURCE
        and store_integrity.get("record_count") == stored_observations
        and len(str(store_integrity.get("observations_sha256") or "")) == 64
        and len(str(store_integrity.get("record_sha256") or "")) == 64
    )
    store_integrity_blocked = current_policy_observations > 0 and not store_ready
    stored_cash_flow_valuations = int(
        account_pilot.get("stored_cash_flow_valuations") or 0
    ) if account_pilot else 0
    current_policy_cash_flow_valuations = int(
        account_pilot.get("cash_flow_valuation_records") or 0
    ) if account_pilot else 0
    cash_flow_store_integrity = (
        account_pilot.get("cash_flow_valuation_store_integrity")
        if account_pilot else None
    )
    cash_flow_store_ready = bool(
        isinstance(cash_flow_store_integrity, dict)
        and cash_flow_store_integrity.get("status") == "sealed"
        and cash_flow_store_integrity.get("data_source")
        == ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE
        and cash_flow_store_integrity.get("record_count")
        == stored_cash_flow_valuations
        and len(str(
            cash_flow_store_integrity.get("valuations_sha256") or ""
        )) == 64
        and len(str(cash_flow_store_integrity.get("record_sha256") or "")) == 64
    )
    cash_flow_store_integrity_blocked = bool(
        current_policy_cash_flow_valuations > 0 and not cash_flow_store_ready
    )
    pilot_ready = bool(
        account_pilot and pilot_status == "sufficient"
        and account_pilot.get("meets_large_allocation_standard")
        and store_ready
        and not cash_flow_store_integrity_blocked
        and not pilot_loss_guard["blocks_amounts"]
    )
    pilot_blocked = (
        bool(pilot_loss_guard["blocks_amounts"])
        or store_integrity_blocked
        or cash_flow_store_integrity_blocked
        or pilot_status in {
            "invalid", "allocation_deviation", "large_cash_flow_unvalued",
            "loss_limit_exceeded",
        }
    )
    if store_integrity_blocked:
        detail = (
            "현재 정책의 실계좌 관찰이 있지만 목록 전체의 개수·순서·내용 봉인을 "
            "확인할 수 없어요. 원본을 확인하고 새 기준점부터 다시 관찰하세요."
        )
    elif cash_flow_store_integrity_blocked:
        detail = (
            "현재 정책의 입·출금 직전 계좌 평가가 있지만 목록 전체의 "
            "개수·순서·내용 봉인을 확인할 수 없어요. 원본을 확인하고 "
            "새 기준점부터 다시 관찰하세요."
        )
    elif pilot_loss_guard["blocks_amounts"]:
        detail = str(pilot_loss_guard["message"])
    else:
        detail = str(
            account_pilot.get("message")
            if account_pilot else
            "실계좌 기준점과 외부 입·출금을 분리한 12개월 관찰이 필요해요."
        )
    return pilot_ready, pilot_blocked, detail


def build_account_cash_continuity_guard(
    account_pilot: dict[str, Any] | None,
    current_cash_value_krw: float | None,
    *,
    maximum_increase_pct: float = ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
) -> dict[str, Any]:
    """마지막 관찰 뒤 확인되지 않은 큰 현금 증가가 금액 판단을 우회하지 못하게 한다.

    파일럿이 아직 충분하지 않을 때는 기존 준비 절차가 이미 큰 비중을 잠그므로 이
    검사를 별도 차단으로 중복 적용하지 않는다. 충분 상태일 때만 마지막 관찰의 현금
    자산군과 새로 조회한 현금 자산군을 서버 값으로 대조한다. 증가는 마지막 관찰 총액
    대비 큰 현금흐름 경계보다 엄격히 작아야 한다.
    """
    try:
        threshold_pct = float(maximum_increase_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("미관찰 현금 증가 한도는 유한한 0 초과 비율이어야 해요.") from exc
    if not math.isfinite(threshold_pct) or threshold_pct <= 0:
        raise ValueError("미관찰 현금 증가 한도는 유한한 0 초과 비율이어야 해요.")

    pilot_ready = bool(
        account_pilot
        and account_pilot.get("status") == "sufficient"
        and account_pilot.get("meets_large_allocation_standard")
    )
    common = {
        "maximum_increase_pct": threshold_pct,
        "latest_total_value_krw": None,
        "latest_cash_value_krw": None,
        "current_cash_value_krw": None,
        "unobserved_cash_increase_krw": None,
        "unobserved_cash_increase_pct": None,
        "maximum_continuity_preserving_increase_krw": None,
    }
    if not pilot_ready:
        return {
            **common,
            "status": "pending",
            "within_limit": False,
            "blocks_amounts": False,
            "message": (
                "실계좌 파일럿이 충분 상태가 되면 마지막 관찰 뒤 현금 자산군 증가를 "
                "새 계좌 조회와 대조해요."
            ),
        }

    try:
        latest_total = float(account_pilot.get("latest_total_value_krw"))
        latest_cash = float(account_pilot.get("latest_cash_value_krw"))
        current_cash = float(current_cash_value_krw)
        if (
            not math.isfinite(latest_total) or latest_total <= 0
            or not math.isfinite(latest_cash) or latest_cash < 0
            or not math.isfinite(current_cash) or current_cash < 0
            or latest_cash > latest_total + 1e-9
        ):
            raise ValueError
    except (TypeError, ValueError):
        return {
            **common,
            "status": "incomplete",
            "within_limit": False,
            "blocks_amounts": True,
            "message": (
                "마지막 실계좌 관찰과 현재 계좌의 현금 자산군 평가액을 같은 기준으로 "
                "대조할 수 없어 신규 투입·리밸런싱 금액과 큰 비중 검토를 잠갔어요."
            ),
        }

    cash_increase = max(current_cash - latest_cash, 0.0)
    increase_pct = cash_increase / latest_total * 100
    threshold_amount = latest_total * threshold_pct / 100
    maximum_increase = max(int(math.ceil(threshold_amount) - 1), 0)
    within_limit = increase_pct + 1e-9 < threshold_pct
    normalized = {
        **common,
        "latest_total_value_krw": int(round(latest_total)),
        "latest_cash_value_krw": int(round(latest_cash)),
        "current_cash_value_krw": int(round(current_cash)),
        "unobserved_cash_increase_krw": int(round(cash_increase)),
        "unobserved_cash_increase_pct": round(increase_pct, 6),
        "maximum_continuity_preserving_increase_krw": maximum_increase,
    }
    if within_limit:
        return {
            **normalized,
            "status": "within_limit",
            "within_limit": True,
            "blocks_amounts": False,
            "message": (
                f"마지막 관찰 뒤 현금 자산군 순증가 {cash_increase:,.0f}원이 당시 계좌 총액의 "
                f"{increase_pct:.1f}%로 {threshold_pct:g}% 미만이에요. 실제 외부 입·출금은 "
                "다음 월 관찰에서 별도로 확인해야 해요."
            ),
        }
    return {
        **normalized,
        "status": "over_limit",
        "within_limit": False,
        "blocks_amounts": True,
        "message": (
            f"마지막 관찰 뒤 현재 현금 자산군이 {cash_increase:,.0f}원 늘어 당시 계좌 총액의 "
            f"{increase_pct:.1f}%예요. 내부 큰 현금흐름 경계 {threshold_pct:g}% 이상이므로, "
            "이 증가분의 입·출금을 새 월 관찰에 확인하기 전에는 신규 투입·리밸런싱 금액과 "
            "큰 비중 검토를 잠가요. 자산 매도로 늘어난 현금이어도 같은 방식으로 다시 확인해요."
        ),
    }


def build_account_scale_continuity_guard(
    account_pilot: dict[str, Any] | None,
    current_total_value_krw: float | None,
    *,
    maximum_increase_pct: float = ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
) -> dict[str, Any]:
    """이미 매수된 신규 자금도 마지막 관찰의 작은 계좌 규모를 재사용하지 못하게 한다.

    계좌 총액 증가는 시장 수익과 외부 입금이 섞여 있어 원인을 자동 확정할 수 없다. 큰
    자금 투입의 안전 게이트에서는 오탐보다 작은 파일럿 재사용이 더 위험하므로, 충분 상태의
    마지막 관찰 총액보다 새 조회 총액이 경계 이상 커지면 새 월 관찰 전까지 금액을 잠근다.
    """
    try:
        threshold_pct = float(maximum_increase_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("미관찰 계좌 규모 증가 한도는 유한한 0 초과 비율이어야 해요.") from exc
    if not math.isfinite(threshold_pct) or threshold_pct <= 0:
        raise ValueError("미관찰 계좌 규모 증가 한도는 유한한 0 초과 비율이어야 해요.")

    pilot_ready = bool(
        account_pilot
        and account_pilot.get("status") == "sufficient"
        and account_pilot.get("meets_large_allocation_standard")
    )
    common = {
        "maximum_increase_pct": threshold_pct,
        "latest_total_value_krw": None,
        "current_total_value_krw": None,
        "unobserved_total_increase_krw": None,
        "unobserved_total_increase_pct": None,
        "maximum_continuity_preserving_total_increase_krw": None,
    }
    if not pilot_ready:
        return {
            **common,
            "status": "pending",
            "within_limit": False,
            "blocks_amounts": False,
            "message": (
                "실계좌 파일럿이 충분 상태가 되면 마지막 관찰의 계좌 총액을 새 계좌 "
                "조회와 대조해요."
            ),
        }

    try:
        latest_total = float(account_pilot.get("latest_total_value_krw"))
        current_total = float(current_total_value_krw)
        if (
            not math.isfinite(latest_total) or latest_total <= 0
            or not math.isfinite(current_total) or current_total < 0
        ):
            raise ValueError
    except (TypeError, ValueError):
        return {
            **common,
            "status": "incomplete",
            "within_limit": False,
            "blocks_amounts": True,
            "message": (
                "마지막 실계좌 관찰과 현재 계좌의 총액을 같은 기준으로 대조할 수 없어 "
                "신규 투입·리밸런싱 금액과 큰 비중 검토를 잠갔어요."
            ),
        }

    total_increase = max(current_total - latest_total, 0.0)
    increase_pct = total_increase / latest_total * 100
    threshold_amount = latest_total * threshold_pct / 100
    maximum_increase = max(int(math.ceil(threshold_amount) - 1), 0)
    within_limit = increase_pct + 1e-9 < threshold_pct
    normalized = {
        **common,
        "latest_total_value_krw": int(round(latest_total)),
        "current_total_value_krw": int(round(current_total)),
        "unobserved_total_increase_krw": int(round(total_increase)),
        "unobserved_total_increase_pct": round(increase_pct, 6),
        "maximum_continuity_preserving_total_increase_krw": maximum_increase,
    }
    if within_limit:
        return {
            **normalized,
            "status": "within_limit",
            "within_limit": True,
            "blocks_amounts": False,
            "message": (
                f"마지막 관찰 뒤 계좌 총액 순증가 {total_increase:,.0f}원이 당시 총액의 "
                f"{increase_pct:.1f}%로 {threshold_pct:g}% 미만이에요. 외부 입·출금은 다음 "
                "월 관찰에서 별도로 확인해야 해요."
            ),
        }
    return {
        **normalized,
        "status": "over_limit",
        "within_limit": False,
        "blocks_amounts": True,
        "message": (
            f"현재 계좌 총액이 마지막 관찰보다 {total_increase:,.0f}원 늘어 당시 총액의 "
            f"{increase_pct:.1f}%예요. 내부 계좌 규모 경계 {threshold_pct:g}% 이상이므로 새 "
            "월 관찰 전에는 신규 투입·리밸런싱 금액과 큰 비중 검토를 잠가요. 이미 ETF를 "
            "매수했거나 시장 상승으로 늘어난 금액도 자동으로 구분할 수 없어 보수적으로 "
            "같은 절차를 적용해요."
        ),
    }


def build_account_interim_loss_guard(
    account_pilot: dict[str, Any] | None,
    current_total_value_krw: float | None,
    max_loss_budget_krw: float,
) -> dict[str, Any]:
    """월 관찰 사이의 계좌 총액 급감을 손실 또는 미확인 출금으로 즉시 차단한다.

    최신 관찰 이후의 외부 입·출금은 이 조회만으로 확정할 수 없다. 따라서 감소 원인을
    수익률로 단정하지 않고, 감소액이 당시·현재 비율 한도나 현재 원화 손실예산을 넘으면
    입·출금을 포함한 조기 손실 체크포인트를 기록하기 전까지 금액 판단만 잠근다.
    """
    common = {
        "latest_total_value_krw": None,
        "current_total_value_krw": None,
        "interim_decrease_krw": None,
        "interim_decrease_pct": None,
        "current_effective_loss_ceiling_pct": None,
        "latest_recorded_loss_ceiling_pct": None,
        "applied_loss_ceiling_pct": None,
        "loss_budget_krw": None,
        "percentage_limit_exceeded": False,
        "krw_budget_exceeded": False,
    }
    latest_raw = account_pilot.get("latest_total_value_krw") if account_pilot else None
    if latest_raw is None:
        return {
            **common,
            "status": "pending",
            "within_limit": False,
            "blocks_amounts": False,
            "message": (
                "첫 실계좌 기준점을 기록하면 월 관찰 사이의 계좌 총액 감소를 현재 "
                "손실한도와 대조해요."
            ),
        }

    try:
        latest_total = float(latest_raw)
        current_total = float(current_total_value_krw)
        budget = float(max_loss_budget_krw)
        current_ceiling = float(account_pilot.get("effective_loss_ceiling_pct"))
        recorded_raw = account_pilot.get(
            "latest_recorded_effective_loss_ceiling_pct"
        )
        recorded_ceiling = (
            float(recorded_raw) if recorded_raw is not None else None
        )
        values = [latest_total, current_total, budget, current_ceiling]
        if recorded_ceiling is not None:
            values.append(recorded_ceiling)
        if (
            any(not math.isfinite(value) for value in values)
            or latest_total <= 0 or current_total < 0 or budget <= 0
            or current_ceiling <= 0 or current_ceiling > 100
            or (
                recorded_ceiling is not None
                and (recorded_ceiling <= 0 or recorded_ceiling > 100)
            )
        ):
            raise ValueError
    except (TypeError, ValueError):
        return {
            **common,
            "status": "incomplete",
            "within_limit": False,
            "blocks_amounts": True,
            "message": (
                "마지막 실계좌 총액과 당시·현재 손실한도 또는 원화 손실예산을 완전하게 "
                "대조할 수 없어 신규 투입·리밸런싱 금액과 큰 비중 검토를 잠갔어요."
            ),
        }

    applied_ceiling = min(
        value for value in (current_ceiling, recorded_ceiling) if value is not None
    )
    decrease = max(latest_total - current_total, 0.0)
    decrease_pct = decrease / latest_total * 100
    percentage_exceeded = decrease_pct > applied_ceiling + 1e-9
    budget_exceeded = decrease > budget + 1e-9
    blocked = percentage_exceeded or budget_exceeded
    normalized = {
        **common,
        "latest_total_value_krw": int(round(latest_total)),
        "current_total_value_krw": int(round(current_total)),
        "interim_decrease_krw": int(round(decrease)),
        "interim_decrease_pct": round(decrease_pct, 6),
        "current_effective_loss_ceiling_pct": round(current_ceiling, 6),
        "latest_recorded_loss_ceiling_pct": (
            round(recorded_ceiling, 6) if recorded_ceiling is not None else None
        ),
        "applied_loss_ceiling_pct": round(applied_ceiling, 6),
        "loss_budget_krw": int(round(budget)),
        "percentage_limit_exceeded": percentage_exceeded,
        "krw_budget_exceeded": budget_exceeded,
    }
    if not blocked:
        return {
            **normalized,
            "status": "within_limits",
            "within_limit": True,
            "blocks_amounts": False,
            "message": (
                f"마지막 관찰 대비 계좌 총액 감소 {decrease:,.0f}원({decrease_pct:.1f}%)이 "
                f"적용 비율 {applied_ceiling:g}%와 원화 손실예산 {budget:,.0f}원 안에 있어요. "
                "이 조회만으로 손실과 출금을 구분한 것은 아니에요."
            ),
        }
    exceeded_labels = []
    if percentage_exceeded:
        exceeded_labels.append(f"적용 비율 {applied_ceiling:g}%")
    if budget_exceeded:
        exceeded_labels.append(f"원화 손실예산 {budget:,.0f}원")
    return {
        **normalized,
        "status": "over_limits",
        "within_limit": False,
        "blocks_amounts": True,
        "message": (
            f"마지막 관찰 대비 현재 계좌 총액이 {decrease:,.0f}원({decrease_pct:.1f}%) "
            f"감소해 {'과 '.join(exceeded_labels)}을 넘었어요. 손실인지 출금인지 자동 확정할 "
            "수 없으므로 외부 입·출금을 확인해 지금 손실 체크포인트를 기록하기 전에는 신규 "
            "투입·리밸런싱 금액과 큰 비중 검토를 잠가요."
        ),
    }


def build_account_pilot_loss_guard(
    account_pilot: dict[str, Any] | None,
) -> dict[str, Any]:
    """현재 실계좌 파일럿 정책에서 확인된 손실 위반을 모든 금액 판단에 적용한다."""
    pilot = account_pilot if isinstance(account_pilot, dict) else {}
    status = str(pilot.get("status") or "")
    active_breach = bool(pilot.get("current_policy_loss_breach")) or status == (
        "loss_limit_exceeded"
    )
    amendment_recheck_required = bool(
        pilot.get("current_policy_loss_amendment_recheck_required")
    )
    amendment_integrity_blocked = bool(
        pilot.get("current_policy_loss_amendment_integrity_blocked")
    )
    record_integrity_error_records = int(
        pilot.get("record_integrity_error_records") or 0
    )
    cash_flow_valuation_integrity_error_records = int(
        pilot.get("cash_flow_valuation_integrity_error_records") or 0
    )
    record_integrity_blocked = bool(
        (
            pilot.get("record_integrity_required")
            and record_integrity_error_records > 0
        )
        or (
            pilot.get("cash_flow_valuation_integrity_required")
            and cash_flow_valuation_integrity_error_records > 0
        )
    )
    drawdown_raw = pilot.get("loss_breach_drawdown_pct")
    ceiling_raw = pilot.get("loss_breach_ceiling_pct")
    try:
        drawdown = float(drawdown_raw) if drawdown_raw is not None else None
        ceiling = float(ceiling_raw) if ceiling_raw is not None else None
        if drawdown is not None and (not math.isfinite(drawdown) or drawdown < 0):
            raise ValueError
        if ceiling is not None and (
            not math.isfinite(ceiling) or ceiling <= 0 or ceiling > 100
        ):
            raise ValueError
    except (TypeError, ValueError):
        drawdown = None
        ceiling = None

    common = {
        "active_policy_status": status or None,
        "current_policy_loss_breach": active_breach,
        "loss_breach_drawdown_pct": round(drawdown, 6) if drawdown is not None else None,
        "loss_breach_ceiling_pct": round(ceiling, 6) if ceiling is not None else None,
        "prior_policy_loss_breach": bool(pilot.get("prior_policy_loss_breach")),
        "current_policy_loss_amendment_recheck_required": amendment_recheck_required,
        "current_policy_loss_amendment_integrity_blocked": amendment_integrity_blocked,
        "current_policy_latest_superseded_breach_amended_at": pilot.get(
            "current_policy_latest_superseded_breach_amended_at"
        ),
        "current_policy_post_amendment_observation_at": pilot.get(
            "current_policy_post_amendment_observation_at"
        ),
        "record_integrity_blocked": record_integrity_blocked,
        "record_integrity_error_records": record_integrity_error_records,
        "cash_flow_valuation_integrity_error_records": (
            cash_flow_valuation_integrity_error_records
        ),
    }
    if active_breach:
        breach_detail = (
            f"관찰 낙폭 {drawdown:.1f}%가 적용 기준 {ceiling:.1f}%를 넘었어요. "
            if drawdown is not None and ceiling is not None else
            "현재 실계좌 파일럿에서 적용 손실 기준 초과가 확인됐어요. "
        )
        return {
            **common,
            "status": "over_limits",
            "within_limit": False,
            "blocks_amounts": True,
            "message": (
                breach_detail
                + "위험등급·손실예산·보호자금을 재평가하기 전에는 월 적립, 리밸런싱 "
                "참고금액, 신규 진입 비교와 큰 비중 검토를 모두 잠가요."
            ),
        }
    if amendment_recheck_required or amendment_integrity_blocked:
        return {
            **common,
            "status": "amendment_recheck_required",
            "within_limit": False,
            "blocks_amounts": True,
            "message": str(
                pilot.get("current_policy_loss_amendment_note")
                or "현재 정책의 손실 계산 정정 뒤 정규 계좌 관찰을 다시 확인해야 해요."
            ),
        }
    if record_integrity_blocked:
        return {
            **common,
            "status": "record_integrity_failed",
            "within_limit": False,
            "blocks_amounts": True,
            "message": (
                f"저장된 실계좌 관찰 {record_integrity_error_records}건, 입·출금 직전 "
                f"평가 {cash_flow_valuation_integrity_error_records}건의 서버 기록 체크섬을 "
                "확인할 수 없어요. 손상된 기록을 금액 판단에 사용하지 않고, 원본을 "
                f"내보내 확인한 뒤 새 p{ACCOUNT_PILOT_POLICY_VERSION} 기준점부터 "
                "다시 관찰하기 전에는 월 적립·"
                "리밸런싱 참고금액·신규 진입 비교와 큰 비중 검토를 잠가요."
            ),
        }
    if not pilot or pilot.get("latest_total_value_krw") is None:
        return {
            **common,
            "status": "pending",
            "within_limit": False,
            "blocks_amounts": False,
            "message": "실계좌 관찰을 시작하면 현재 정책의 손실 위반을 함께 검사해요.",
        }
    return {
        **common,
        "status": "within_limits",
        "within_limit": True,
        "blocks_amounts": False,
        "message": (
            "현재 실계좌 파일럿 정책에서 확인되어 계속 보존 중인 손실한도 위반은 없어요. "
            "과거 정책 경고는 별도로 표시해요."
        ),
    }


def add_unavailable_account_checks_to_large_allocation_readiness(
    readiness: dict[str, Any],
    account_pilot: dict[str, Any] | None,
    *,
    reason: str,
) -> dict[str, Any]:
    """현재 계좌를 조회하지 못해도 큰 비중 필수 검사를 삭제하지 않는다."""
    pilot_ready, pilot_blocked, pilot_detail = _account_pilot_gate_state(account_pilot)
    account_criteria = [
        {
            "id": "account_connection",
            "label": "현재 토스 계좌 검증",
            "status": "pending",
            "detail": reason,
        },
        {
            "id": "account_pilot",
            "label": "실계좌 12개월 파일럿",
            "status": "passed" if pilot_ready else ("blocked" if pilot_blocked else "pending"),
            "detail": pilot_detail,
        },
    ]
    criteria = [*readiness.get("criteria", []), *account_criteria]
    result = {
        **readiness,
        "criteria": criteria,
        "checks_passed": sum(
            1 for criterion in criteria if criterion.get("status") == "passed"
        ),
        "checks_total": len(criteria),
        "can_consider_large_allocation": False,
    }
    if readiness.get("status") == "blocked":
        return result
    if pilot_blocked:
        result.update({
            "status": "blocked",
            "headline": "실계좌 파일럿의 손실 기록을 먼저 재확인하세요",
            "next_action": pilot_detail,
        })
    elif readiness.get("status") == "eligible_for_review":
        result.update({
            "status": "evidence_needed",
            "headline": "큰 비중 전에 현재 계좌 검증이 필요해요",
            "next_action": reason,
        })
    return result


def add_account_checks_to_large_allocation_readiness(
    readiness: dict[str, Any],
    scope_guard: dict[str, Any],
    account_loss_guard: dict[str, Any],
    current_loss_guard: dict[str, Any],
    account_analysis: dict[str, Any],
    account_pilot: dict[str, Any] | None = None,
    *,
    account_reference_loss_guard: dict[str, Any] | None = None,
    holdings_api_scope_confirmed: bool = False,
) -> dict[str, Any]:
    """계좌를 조회한 경우 큰 비중 게이트에 실제 보유구조 검사를 붙인다."""
    scope_ready = bool(scope_guard.get("can_use_account_amounts"))
    loss_ready = account_loss_guard.get("status") == "within_limits"
    current_loss_ready = current_loss_guard.get("status") == "within_limits"
    reference_loss_required = account_reference_loss_guard is not None
    reference_loss_status = str(
        account_reference_loss_guard.get("status")
        if account_reference_loss_guard is not None else "not_required"
    )
    reference_loss_ready = (
        not reference_loss_required or reference_loss_status == "within_limits"
    )
    reference_loss_blocked = reference_loss_status == "over_limits"
    reference_loss_detail = str(
        account_reference_loss_guard.get("message")
        if account_reference_loss_guard is not None else
        "이 호출에서는 실제 계좌 총액의 복합 손실 환산을 생략했어요."
    )
    unclassified = account_analysis.get("unclassified") or []
    excluded_symbols = account_analysis.get("excluded_symbols") or []
    classification_ready = bool(
        account_analysis.get("account_complete")
        and not unclassified
        and not excluded_symbols
    )
    if classification_ready:
        classification_detail = (
            "연결 계좌의 모든 보유자산을 자산군에 포함했고 환율 누락이 없어요."
        )
    elif unclassified:
        symbols = ", ".join(str(row.get("symbol") or "알 수 없음") for row in unclassified)
        classification_detail = (
            f"미분류 보유자산({symbols})의 자산군을 먼저 확인하세요. 전체 계좌를 같은 기준으로 "
            "집계하기 전에는 큰 비중 투입을 검토하지 않아요."
        )
    elif excluded_symbols:
        classification_detail = (
            f"환율 누락으로 {', '.join(str(symbol) for symbol in excluded_symbols)} 평가금액이 "
            "제외됐어요. 전체 계좌를 집계하기 전에는 큰 비중 투입을 검토하지 않아요."
        )
    else:
        classification_detail = (
            "연결 계좌의 모든 보유자산과 현금을 같은 기준으로 분류할 수 있는지 확인하세요."
        )

    concentration_guard = account_analysis.get("concentration_guard") or {}
    concentration_ready = concentration_guard.get("status") == "within_limit"
    concentration_detail = str(
        concentration_guard.get("message")
        or "개별 종목이 전체 투자 가능 자산의 10%를 넘는지 확인해야 해요."
    )
    instrument_guard = account_analysis.get("instrument_eligibility_guard") or {}
    instrument_ready = instrument_guard.get("status") == "within_limit"
    instrument_detail = str(
        instrument_guard.get("message")
        or "상장·거래 상태와 레버리지 배수를 현재 공식 종목정보로 확인해야 해요."
    )
    pilot_ready, pilot_blocked, pilot_detail = _account_pilot_gate_state(account_pilot)
    scale_continuity_guard = account_analysis.get("scale_continuity_guard")
    if not isinstance(scale_continuity_guard, dict):
        scale_continuity_guard = build_account_scale_continuity_guard(
            account_pilot, account_analysis.get("total_value_krw"),
        )
    scale_continuity_ready = scale_continuity_guard.get("status") == "within_limit"
    scale_continuity_blocked = scale_continuity_guard.get("blocks_amounts") is True
    scale_continuity_detail = str(
        scale_continuity_guard.get("message")
        or "마지막 관찰 뒤 현재 계좌 총액 증가를 확인해야 해요."
    )
    interim_loss_guard = account_analysis.get("interim_loss_guard")
    if not isinstance(interim_loss_guard, dict):
        interim_loss_guard = build_account_interim_loss_guard(
            account_pilot,
            account_analysis.get("total_value_krw"),
            account_loss_guard.get("loss_budget_krw", 0),
        )
    interim_loss_ready = interim_loss_guard.get("status") == "within_limits"
    interim_loss_blocked = interim_loss_guard.get("blocks_amounts") is True
    interim_loss_detail = str(
        interim_loss_guard.get("message")
        or "마지막 관찰 뒤 현재 계좌 총액 감소를 확인해야 해요."
    )
    cash_continuity_guard = account_analysis.get("cash_continuity_guard")
    if not isinstance(cash_continuity_guard, dict):
        account_values = account_analysis.get("values_krw")
        current_cash_value = (
            account_values.get("cash") if isinstance(account_values, dict) else None
        )
        cash_continuity_guard = build_account_cash_continuity_guard(
            account_pilot, current_cash_value,
        )
    cash_continuity_ready = cash_continuity_guard.get("status") == "within_limit"
    cash_continuity_blocked = cash_continuity_guard.get("blocks_amounts") is True
    cash_continuity_detail = str(
        cash_continuity_guard.get("message")
        or "마지막 관찰 뒤 현재 현금 자산군 증가를 확인해야 해요."
    )
    holdings_scope_ready = holdings_api_scope_confirmed is True
    holdings_scope_detail = (
        "토스 API에서 제외되는 해외 옵션·직접 채권이 연결 계좌에 없음을 "
        "최근 프로필에서 확인했어요."
        if holdings_scope_ready else TOSS_HOLDINGS_API_SCOPE_NOTE
    )
    account_criteria = [
        {
            "id": "account_connection",
            "label": "현재 토스 계좌 검증",
            "status": "passed",
            "detail": "이 응답에서 토스 계좌를 새로 조회했어요.",
        },
        {
            "id": "account_product_scope",
            "label": "API 미포함 상품 확인",
            "status": "passed" if holdings_scope_ready else "blocked",
            "detail": holdings_scope_detail,
        },
        {
            "id": "account_scope",
            "label": "연결 계좌 분석 범위",
            "status": "passed" if scope_ready else "blocked",
            "detail": str(scope_guard.get("message") or "연결 계좌 분석 범위를 확인해야 해요."),
        },
        {
            "id": "account_cash_continuity",
            "label": "마지막 관찰 뒤 현금 증가",
            "status": (
                "passed" if cash_continuity_ready else
                "blocked" if cash_continuity_blocked else "pending"
            ),
            "detail": cash_continuity_detail,
        },
        {
            "id": "account_scale_continuity",
            "label": "마지막 관찰 뒤 계좌 규모",
            "status": (
                "passed" if scale_continuity_ready else
                "blocked" if scale_continuity_blocked else "pending"
            ),
            "detail": scale_continuity_detail,
        },
        {
            "id": "account_interim_loss",
            "label": "월 관찰 사이 계좌 감소",
            "status": (
                "passed" if interim_loss_ready else
                "blocked" if interim_loss_blocked else "pending"
            ),
            "detail": interim_loss_detail,
        },
        {
            "id": "account_loss",
            "label": "연결 계좌 고정 충격",
            "status": "passed" if loss_ready else "blocked",
            "detail": str(
                account_loss_guard.get("message")
                or "연결 계좌 실제 총액으로 손실예산을 다시 검사해야 해요."
            ),
        },
        *([{
            "id": "account_reference_loss",
            "label": "연결 계좌 복합 손실 환산",
            "status": (
                "passed" if reference_loss_ready else
                "blocked" if reference_loss_blocked else "pending"
            ),
            "detail": reference_loss_detail,
        }] if reference_loss_required else []),
        {
            "id": "account_current_loss",
            "label": "현재 미실현 손실",
            "status": "passed" if current_loss_ready else "blocked",
            "detail": str(
                current_loss_guard.get("message")
                or "현재 보유분의 미실현 손실을 손실예산과 비교해야 해요."
            ),
        },
        {
            "id": "account_classification",
            "label": "연결 계좌 전체 분류",
            "status": "passed" if classification_ready else "blocked",
            "detail": classification_detail,
        },
        {
            "id": "account_instrument_eligibility",
            "label": "보유상품 적격성",
            "status": "passed" if instrument_ready else "blocked",
            "detail": instrument_detail,
        },
        {
            "id": "account_concentration",
            "label": "개별 종목 집중도",
            "status": "passed" if concentration_ready else "blocked",
            "detail": concentration_detail,
        },
        {
            "id": "account_pilot",
            "label": "실계좌 12개월 파일럿",
            "status": "passed" if pilot_ready else ("blocked" if pilot_blocked else "pending"),
            "detail": pilot_detail,
        },
    ]
    criteria = [*readiness.get("criteria", []), *account_criteria]
    result = {
        **readiness,
        "criteria": criteria,
        "checks_passed": sum(1 for criterion in criteria if criterion.get("status") == "passed"),
        "checks_total": len(criteria),
    }
    if (
        not holdings_scope_ready or not scope_ready
        or cash_continuity_blocked or scale_continuity_blocked
        or interim_loss_blocked
        or not loss_ready or not current_loss_ready
        or reference_loss_blocked or not classification_ready or not instrument_ready
        or not concentration_ready
    ):
        result.update({
            "status": "blocked",
            "can_consider_large_allocation": False,
            "headline": "연결 계좌의 현금 증가·분류·집중도·손실 기준을 먼저 맞추세요",
            "next_action": next(
                criterion["detail"] for criterion in account_criteria
                if criterion["status"] == "blocked"
            ),
        })
    elif pilot_blocked:
        result.update({
            "status": "blocked",
            "can_consider_large_allocation": False,
            "headline": "실계좌 파일럿의 비중·현금흐름·손실 기록을 먼저 재확인하세요",
            "next_action": pilot_detail,
        })
    elif not pilot_ready and readiness.get("status") == "eligible_for_review":
        result.update({
            "status": "evidence_needed",
            "can_consider_large_allocation": False,
            "headline": "큰 비중 전에 실계좌 파일럿을 완료하세요",
            "next_action": pilot_detail,
        })
    elif (
        reference_loss_required and not reference_loss_ready
        and readiness.get("status") == "eligible_for_review"
    ):
        result.update({
            "status": "evidence_needed",
            "can_consider_large_allocation": False,
            "headline": "연결 계좌 총액으로 세 손실 기준을 다시 확인하세요",
            "next_action": reference_loss_detail,
        })
    return result


def build_entry_plan_comparison(
    readiness: dict[str, Any],
    stress_test: dict[str, Any],
    historical_evidence: dict[str, Any],
    investable_assets_krw: float,
    *,
    planned_lump_sum_krw: float | None = None,
    account_cash_krw: float | None = None,
    account_buying_power_krw: float | None = None,
    required_cash_reserve_krw: float | None = None,
    account_reference_loss_guard: dict[str, Any] | None = None,
    account_pilot_latest_value_krw: float | None = None,
    maximum_new_cash_step_pct: float = ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT,
    as_of: date | None = None,
) -> dict[str, Any]:
    """큰 비중 게이트 뒤 신규 현금의 일시·3개월 분할 절충만 비교한다.

    `investable_assets_krw`는 전체 투자 범위이고 `planned_lump_sum_krw`는 그중 아직
    투자하지 않은 신규 투입 검토액이다. 후자를 생략하면 전체 투자 범위를 검토액으로
    해석하지만, 구체적 금액 일정은 연결 계좌의 현금 자산군 초과분과 실제
    매수가능금액을 모두 확인한 경우에만 제공한다. 또한 소액 파일럿을 마친 뒤
    큰 현금을 한 번에 넣어 같은 준비도를 재사용하지 않도록, 신규 검토액은 마지막
    실계좌 관찰 평가액의 큰 현금흐름 경계보다 엄격히 작아야 한다. 제품 API는 이
    값들을 항상 분리해 전달한다.
    """
    scope_value = float(investable_assets_krw)
    requested_value = (
        scope_value if planned_lump_sum_krw is None else float(planned_lump_sum_krw)
    )
    if not math.isfinite(scope_value) or scope_value < 0:
        raise ValueError("investable_assets_krw 는 유한한 0 이상의 값이어야 해요.")
    if not math.isfinite(requested_value) or requested_value < 0:
        raise ValueError("planned_lump_sum_krw 는 유한한 0 이상의 값이어야 해요.")
    portfolio_scope = int(round(scope_value))
    requested = int(round(requested_value))
    if requested > portfolio_scope:
        raise ValueError("신규 투입 검토액은 전체 투자 가능 자산보다 클 수 없어요.")
    try:
        scale_step_pct = float(maximum_new_cash_step_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("신규 자금 단계 한도는 유한한 0 초과 비율이어야 해요.") from exc
    if not math.isfinite(scale_step_pct) or scale_step_pct <= 0:
        raise ValueError("신규 자금 단계 한도는 유한한 0 초과 비율이어야 해요.")
    if (account_cash_krw is None) != (required_cash_reserve_krw is None):
        raise ValueError("계좌 현금과 목표 현금 유지액은 함께 제공해야 해요.")
    if account_cash_krw is None and account_buying_power_krw is not None:
        raise ValueError("매수가능금액은 계좌 현금 자산군과 함께 제공해야 해요.")

    account_cash: int | None = None
    account_buying_power: int | None = None
    cash_reserve: int | None = None
    cash_class_excess: int | None = None
    available_excess_cash: int | None = None
    if account_cash_krw is not None and required_cash_reserve_krw is not None:
        cash_value = float(account_cash_krw)
        buying_power_value = float(
            cash_value
            if account_buying_power_krw is None else account_buying_power_krw
        )
        reserve_value = float(required_cash_reserve_krw)
        if not all(math.isfinite(value) and value >= 0 for value in (cash_value, reserve_value)):
            raise ValueError("계좌 현금과 목표 현금 유지액은 유한한 0 이상의 값이어야 해요.")
        if not math.isfinite(buying_power_value) or buying_power_value < 0:
            raise ValueError("매수가능금액은 유한한 0 이상의 값이어야 해요.")
        if buying_power_value > cash_value + 1e-6:
            raise ValueError("매수가능금액은 계좌 현금 자산군 총액보다 클 수 없어요.")
        account_cash = int(round(cash_value))
        account_buying_power = int(round(buying_power_value))
        cash_reserve = int(round(reserve_value))
        cash_class_excess = max(account_cash - cash_reserve, 0)
        available_excess_cash = min(cash_class_excess, account_buying_power)

    principal = requested

    pilot_reference_value: int | None = None
    maximum_scale_step: int | None = None
    if account_pilot_latest_value_krw is not None:
        try:
            raw_pilot_reference = float(account_pilot_latest_value_krw)
        except (TypeError, ValueError) as exc:
            raise ValueError("마지막 실계좌 관찰 평가액은 유한한 0 초과 금액이어야 해요.") from exc
        if not math.isfinite(raw_pilot_reference) or raw_pilot_reference <= 0:
            raise ValueError("마지막 실계좌 관찰 평가액은 유한한 0 초과 금액이어야 해요.")
        pilot_reference_value = int(round(raw_pilot_reference))
        threshold_amount = raw_pilot_reference * scale_step_pct / 100
        maximum_scale_step = max(int(math.ceil(threshold_amount) - 1), 0)

    valid_references = _portfolio_reference_loss_inputs(
        stress_test, historical_evidence,
    )
    reference_loss_pct = (
        max(row["loss_pct"] for row in valid_references)
        if valid_references else None
    )
    full_account_reference_loss_amount: int | None = None
    full_account_loss_budget: int | None = None
    full_account_reference_loss_source: str | None = None
    if (
        account_reference_loss_guard is not None
        and account_reference_loss_guard.get("status") == "within_limits"
    ):
        try:
            guard_loss = float(
                account_reference_loss_guard.get("reference_loss_amount_krw")
            )
            guard_budget = float(account_reference_loss_guard.get("loss_budget_krw"))
            if not all(
                math.isfinite(value) and value >= 0
                for value in (guard_loss, guard_budget)
            ):
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("연결 계좌 복합 손실 재검사 금액을 확인하세요.") from None
        full_account_reference_loss_amount = int(round(guard_loss))
        full_account_loss_budget = int(round(guard_budget))
        full_account_reference_loss_source = str(
            account_reference_loss_guard.get("reference_loss_source") or ""
        ).strip() or None
    step_recheck_items = [
        "프로필·보호자금·원화 손실예산이 최신 상태인지 다시 확인",
        "VT 최신 완료월 데이터와 현재 목표비중을 다시 계산",
        "연결 계좌 전체 분류·집중도·현재 손실·복합 손실을 다시 검사",
        "이번 검토액이 목표 현금 유지 후 실제 매수가능금액 안인지 다시 확인",
    ]
    today = as_of or date.today()
    common = {
        "portfolio_scope_amount_krw": portfolio_scope,
        "total_amount_krw": principal,
        "account_cash_krw": account_cash,
        "account_buying_power_krw": account_buying_power,
        "required_cash_reserve_krw": cash_reserve,
        "cash_class_excess_krw": cash_class_excess,
        "available_excess_cash_krw": available_excess_cash,
        "pilot_scale_reference_value_krw": pilot_reference_value,
        "pilot_scale_step_pct": scale_step_pct,
        "maximum_continuity_preserving_inflow_krw": maximum_scale_step,
        "pilot_scale_check_status": "not_checked",
        "reference_loss_pct": reference_loss_pct,
        "reference_inputs": valid_references,
        "full_account_reference_loss_amount_krw": full_account_reference_loss_amount,
        "full_account_loss_budget_krw": full_account_loss_budget,
        "full_account_reference_loss_source": full_account_reference_loss_source,
        "step_recheck_required": True,
        "step_recheck_items": step_recheck_items,
        "schedule_as_of": today.isoformat(),
        "schedule_kind": "rolling_example",
        "schedule_boundary": (
            f"표의 날짜는 {today.isoformat()} 기준 비교 예시이며 저장된 계획·자동 실행일·사전 승인이 "
            "아니에요. 화면을 다시 불러오면 기준일도 바뀝니다. 실제 각 차수 직전에 모든 게이트와 "
            "여유 현금을 새로 확인하세요."
        ),
        "research_url": (
            "https://corporate.vanguard.com/content/dam/corp/research/pdf/"
            "cost_averaging_invest_now_or_temporarily_hold_your_cash.pdf"
        ),
        "guarantee_boundary": (
            "두 진입 방식은 수익률 순위나 권고가 아니며 실제 주문을 만들지 않아요. 참고 손실은 과거·"
            "고정 충격을 같은 비율로 단순 환산한 값이지 미래 손실 예측이나 상한이 아니에요."
        ),
    }
    if readiness.get("status") != "eligible_for_review":
        return {
            **common,
            "status": "locked",
            "cash_check_status": "not_checked",
            "options": [],
            "message": str(
                readiness.get("next_action")
                or "큰 비중 사전 조건을 모두 확인한 뒤 진입 방식을 비교할 수 있어요."
            ),
        }
    if principal <= 0:
        return {
            **common,
            "status": "locked",
            "cash_check_status": "setup_needed",
            "options": [],
            "message": (
                "이미 투자된 자산을 제외하고, 앞으로 새로 투입할 현금 검토액을 "
                "프로필에 입력하세요."
            ),
        }
    if available_excess_cash is None:
        return {
            **common,
            "status": "locked",
            "cash_check_status": "account_check_required",
            "options": [],
            "message": (
                "큰 비중의 구체적인 투입 금액과 일정을 보려면 토스 계좌를 연결해 현재 현금과 "
                "목표 현금 유지액을 확인하세요. 미연결 상태에서는 목표비중과 상품 예시만 제공해요."
            ),
        }
    if principal > available_excess_cash:
        return {
            **common,
            "status": "locked",
            "cash_check_status": "over_available_excess",
            "options": [],
            "message": (
                f"신규 투입 검토액 {principal:,}원이 현금 자산군 초과분 "
                f"{cash_class_excess:,}원과 실제 매수가능금액 {account_buying_power:,}원 중 작은 값인 "
                f"매도 없는 사용 가능액 {available_excess_cash:,}원보다 커요. 현금성 ETF를 이미 "
                "현금처럼 다시 투입하는 것으로 계산하지 않도록 검토액을 낮추세요."
            ),
        }
    if pilot_reference_value is None or maximum_scale_step is None:
        return {
            **common,
            "status": "locked",
            "cash_check_status": "within_available_excess",
            "pilot_scale_check_status": "reference_required",
            "options": [],
            "message": (
                "큰 비중 신규 자금의 단계 한도를 계산할 마지막 실계좌 관찰 평가액이 없어요. "
                "현재 정책의 계좌 기준점을 다시 기록한 뒤 검토하세요."
            ),
        }
    if principal > maximum_scale_step:
        return {
            **common,
            "status": "locked",
            "cash_check_status": "within_available_excess",
            "pilot_scale_check_status": "over_step",
            "options": [],
            "message": (
                f"신규 투입 검토액 {principal:,}원은 마지막 실계좌 관찰 평가액 "
                f"{pilot_reference_value:,}원의 {scale_step_pct:g}% 미만 한도인 "
                f"{maximum_scale_step:,}원을 넘어요. 소액 파일럿의 준비도를 큰 현금 투입 뒤에도 "
                "그대로 재사용하지 않도록 이번 검토액을 낮추거나, 새 계좌 규모에서 월 관찰을 "
                "다시 쌓으세요."
            ),
        }

    def add_months(day: date, months: int) -> date:
        month_index = day.year * 12 + day.month - 1 + months
        year, zero_based_month = divmod(month_index, 12)
        month = zero_based_month + 1
        return date(year, month, min(day.day, monthrange(year, month)[1]))

    def split_amount(total: int, parts: int) -> list[int]:
        boundaries = [round(total * index / parts) for index in range(parts + 1)]
        return [boundaries[index + 1] - boundaries[index] for index in range(parts)]

    def build_steps(amounts: list[int]) -> list[dict[str, Any]]:
        cumulative = 0
        steps = []
        for index, amount in enumerate(amounts):
            cumulative += amount
            incremental_loss = (
                int(round(cumulative * reference_loss_pct / 100))
                if reference_loss_pct is not None else None
            )
            steps.append({
                "step": index + 1,
                "review_date": add_months(today, index).isoformat(),
                "review_offset_months": index,
                "amount_krw": amount,
                "cumulative_amount_krw": cumulative,
                "cumulative_pct": round(cumulative / principal * 100, 4),
                "incremental_reference_loss_amount_krw": incremental_loss,
                # 기존 API 소비자를 위해 같은 신규 투입분 값을 유지한다.
                "reference_loss_amount_krw": incremental_loss,
                "requires_live_recheck": True,
                "automatic": False,
            })
        return steps

    immediate_steps = build_steps([principal])
    phased_steps = build_steps(split_amount(principal, 3))
    return {
        **common,
        "status": "review_options",
        "cash_check_status": "within_available_excess",
        "pilot_scale_check_status": "within_step",
        "options": [
            {
                "id": "immediate",
                "label": "일시 투입 검토",
                "installment_count": 1,
                "steps": immediate_steps,
                "tradeoff": (
                    "투자 대기 현금을 줄여 시장에 머무는 시간을 늘리지만, 시작 직후 하락하면 전체 "
                    "금액이 즉시 영향을 받아요."
                ),
            },
            {
                "id": "three_month_cost_averaging",
                "label": "3개월 균등 분할 검토",
                "installment_count": 3,
                "steps": phased_steps,
                "tradeoff": (
                    "초기 노출과 진입 직후 후회를 나눌 수 있지만, 대기 현금 때문에 상승장에서 기대 "
                    "종료금액이 낮아질 수 있어요."
                ),
            },
        ],
        "message": (
            "역사적으로 일시 투입이 평균적으로 더 자주 높은 종료금액을 보였지만, 분할 투입은 "
            "손실회피 성향이 큰 사람이 계획을 지키는 데 도움이 될 수 있어요. 어느 방식도 미래 "
            "성과를 보장하지 않으며 이 화면은 선택을 자동 결정하지 않아요. 계좌 현금에서 목표 "
            "현금 유지액을 뺀 초과분과 실제 매수가능금액 중 더 작은 범위를 확인했어요. 현금성 ETF는 "
            "매도 전 매수가능금액으로 세지 않아요. 분할안의 다음 차수도 자동 승인되지 않으며 "
            "매번 최신 조건으로 다시 검사해요."
        ),
    }


def build_operating_policy(profile: dict[str, Any], risk_level: str) -> dict[str, Any]:
    """단기 수익률이 아니라 반복 가능한 행동을 믿도록 개인 운용 규칙을 고정한다."""
    amount = int(round(float(profile.get("monthly_contribution_krw", 0))))
    day = int(profile.get("monthly_contribution_day", 25))
    loss_label = {
        "up_to_10": "10% 이내", "up_to_25": "25% 이내", "over_25": "25% 초과",
    }.get(str(profile.get("max_loss_tolerance")), "설문에서 정한 범위")
    loss_budget = int(round(float(profile.get("max_loss_budget_krw", 0))))
    if loss_budget > 0:
        loss_label = f"{loss_label} · 원화 손실예산 {loss_budget:,}원"
    cost_assumptions = resolve_cost_assumptions(profile)
    return {
        "policy_version": OPERATING_POLICY_VERSION,
        "policy_fingerprint": operating_policy_fingerprint(profile, risk_level),
        "account_pilot_policy_fingerprint": account_pilot_policy_fingerprint(
            profile, risk_level,
        ),
        "methodology_fingerprint": operating_policy_methodology_fingerprint(),
        "core_methodology_fingerprint": operating_policy_core_methodology_fingerprint(),
        "account_pilot_methodology_fingerprint": account_pilot_methodology_fingerprint(),
        "title": "내가 믿을 것은 수익률이 아니라 이 운용 규칙이에요",
        "investable_asset_boundary": (
            "큰 비중을 투자한다는 뜻은 총자산 전부가 아니라, 비상금과 3년 안에 쓸 돈을 뺀 "
            "투자 가능 자산 안에서 목표비중을 지킨다는 뜻이에요."
        ),
        "guarantee_boundary": (
            "주식·채권·금 포트폴리오는 원금이나 연평균 수익률을 보장하지 않아요. "
            "이 계획이 보장하는 것은 판단 시점과 행동 기준뿐이에요."
        ),
        "loss_contract": {
            "declared_tolerance": loss_label,
            "within_tolerance": "가격 하락만으로 즉시 전량 매도하지 않고 다음 정기 점검까지 규칙을 유지해요.",
            "beyond_tolerance": (
                "실제 손실이 내가 정한 한도를 넘으면 신규 투입을 멈추고, 전량 매도보다 먼저 "
                "위험등급과 생활자금 상황을 다시 평가해요."
            ),
        },
        "rules": [
            {
                "id": "protect", "title": "생활 기반을 투자와 분리",
                "when": "항상",
                "action": "비상금·3년 내 사용 자금·부채 상환금은 포트폴리오 밖에 둬요.",
            },
            {
                "id": "contribute", "title": "같은 날, 같은 금액을 적립",
                "when": f"매월 {day}일",
                "action": (
                    f"{amount:,}원을 목표보다 부족한 자산군부터 채워요."
                    if amount > 0 else "지속 가능한 월 적립금을 정한 뒤 부족 자산군부터 채워요."
                ),
            },
            {
                "id": "rebalance", "title": "매매는 정해진 조건에서만",
                "when": (
                    "분기 점검일이면서 목표에서 "
                    f"{PORTFOLIO_REBALANCE_THRESHOLD_PCT:g}%p 이상 이탈"
                ),
                "action": "새 투자금과 초과 현금을 먼저 쓰고, 그래도 부족할 때만 매도를 검토해요.",
            },
            {
                "id": "market", "title": (
                    f"시장 의견은 ±{abs(REGIME_TILTS['risk_on']['equity']):g}%p로 제한"
                ),
                "when": (
                    f"완료된 {MARKET_TREND_CONFIRMATION_MONTHS}개 월의 VT 추세가 "
                    "같은 방향일 때"
                ),
                "action": (
                    f"주식 비중만 ±{abs(REGIME_TILTS['risk_on']['equity']):g}%p 범위에서 조정하고 "
                    "진행 중인 달에는 반응하지 않아요. "
                    f"과거 재생에는 추가 연 {cost_assumptions['additional_annual_cost_pct']:.2f}%와 "
                    f"거래 {cost_assumptions['rebalance_cost_bps']:.1f}bp를 차감해요."
                ),
            },
            {
                "id": "concentration", "title": "한 번의 실패가 계획을 깨지 않게",
                "when": "개별 종목이 투자 가능 자산의 10%를 넘을 때",
                "action": "추가 매수를 멈추고 분산 자산군으로 새 돈을 배분해요.",
            },
            {
                "id": "change", "title": "최근 수익률로 규칙을 바꾸지 않기",
                "when": "목표·투자기간·소득·부채·손실 감내도가 실제로 바뀔 때만",
                "action": f"{RISK_LABELS[risk_level]} 위험등급을 다시 평가하고 새 계획을 저장해요.",
            },
        ],
        "ignore_signals": [
            "하루나 한 달의 급등락", "뉴스·커뮤니티의 확신", "다른 사람의 단기 수익률",
            "손실을 빨리 만회하고 싶은 감정",
        ],
        "confidence_note": (
            "투자 비중을 늘릴 근거는 최근 수익이 아니라 생활자금 분리, 감당 가능한 손실 한도, "
            "그리고 여러 분기에 걸쳐 규칙을 실제로 지킨 기록이에요."
        ),
    }


def build_stress_test(
    investable_assets_krw: float,
    target_weights: dict[str, float],
    *,
    max_loss_budget_krw: float = 0,
    declared_loss_tolerance: str | None = None,
    can_invest: bool = True,
) -> dict[str, Any]:
    """예측 확률 없이 고정 충격을 적용해 포트폴리오 손실을 원화로 체감하게 한다."""
    if set(target_weights) != set(ASSET_CLASSES) or abs(sum(target_weights.values()) - 100.0) > 1e-6:
        raise ValueError("target_weights 는 주식·채권·금·현금 합이 100이어야 해요.")
    principal = int(round(float(investable_assets_krw)))
    loss_budget = int(round(float(max_loss_budget_krw)))
    if principal < 0:
        raise ValueError("investable_assets_krw 는 0 이상이어야 해요.")
    if loss_budget < 0:
        raise ValueError("max_loss_budget_krw 는 0 이상이어야 해요.")
    tolerance_ceilings = {"up_to_10": 10.0, "up_to_25": 25.0, "over_25": None}
    if declared_loss_tolerance not in (None, *tolerance_ceilings):
        raise ValueError("declared_loss_tolerance 값이 올바르지 않아요.")
    tolerance_ceiling = tolerance_ceilings.get(declared_loss_tolerance)

    scenarios = []
    for definition in FIXED_STRESS_SCENARIOS:
        portfolio_return = sum(
            target_weights[asset] / 100 * definition["shocks_pct"][asset]
            for asset in ASSET_CLASSES
        )
        loss_amount = int(round(principal * abs(min(portfolio_return, 0.0)) / 100)) if principal else None
        scenarios.append({
            "id": definition["id"],
            "name": definition["name"],
            "description": definition["description"],
            "shocks_pct": dict(definition["shocks_pct"]),
            "portfolio_return_pct": portfolio_return,
            "loss_amount_krw": loss_amount,
            "remaining_amount_krw": principal - loss_amount if loss_amount is not None else None,
        })
    worst = min(scenarios, key=lambda row: row["portfolio_return_pct"])
    worst_loss_pct = abs(min(float(worst["portfolio_return_pct"]), 0.0))
    worst_loss_amount = worst["loss_amount_krw"]
    reference_principal = (
        int(loss_budget / (worst_loss_pct / 100))
        if loss_budget > 0 and worst_loss_pct > 0 else None
    )
    tolerance_exceeded = tolerance_ceiling is not None and worst_loss_pct > tolerance_ceiling
    budget_exceeded = (
        principal > 0 and loss_budget > 0
        and worst_loss_amount is not None and worst_loss_amount > loss_budget
    )
    if not can_invest:
        guard_status = "blocked"
        full_amount_within_budget = False
        full_amount_within_tolerance = False
        guard_message = "투자 준비 항목을 먼저 해결하기 전에는 투자 가능 자산 전체 투입을 검토하지 않아요."
    elif tolerance_exceeded:
        guard_status = "over_limits"
        full_amount_within_budget = None if principal <= 0 or loss_budget <= 0 else not budget_exceeded
        full_amount_within_tolerance = False
        tolerance_message = (
            f"강한 고정 충격 {worst_loss_pct:.1f}%가 설문에서 정한 {tolerance_ceiling:.0f}% 범위를 넘어요."
        )
        if budget_exceeded:
            shortfall = int(worst_loss_amount or 0) - loss_budget
            guard_message = (
                f"{tolerance_message} 원화 평가손실도 예산보다 {shortfall:,}원 커서 전체 금액 투입을 보류해요. "
                "더 낮은 위험 구성의 가능 여부와 투자 가능 자산 범위 축소를 먼저 검토하세요."
            )
        else:
            guard_message = (
                f"{tolerance_message} 원금을 줄여도 투자된 포트폴리오의 손실률은 같으므로, "
                "더 낮은 위험 구성이 없다면 큰 비중 투자 전제를 보류하세요."
            )
    elif principal <= 0 or loss_budget <= 0:
        guard_status = "needs_inputs"
        full_amount_within_budget = None
        full_amount_within_tolerance = True if tolerance_ceiling is not None else None
        if principal <= 0 and loss_budget <= 0:
            guard_message = "투자 가능 자산과 계획을 깨지 않고 견딜 원화 손실예산을 입력하세요."
        elif principal <= 0:
            guard_message = "비상금과 3년 내 사용할 돈을 뺀 투자 가능 자산을 입력하세요."
        else:
            guard_message = "가장 강한 고정 충격에서도 계획을 깨지 않고 견딜 원화 손실예산을 입력하세요."
    elif not budget_exceeded:
        guard_status = "within_limits"
        full_amount_within_budget = True
        full_amount_within_tolerance = True if tolerance_ceiling is not None else None
        guard_message = (
            f"고정 충격 평가손실 {worst_loss_amount:,}원이 손실예산 {loss_budget:,}원 안에 있어요. "
            "실제 최대손실 보장이나 전체 금액 투입 권고는 아니에요."
        )
    else:
        guard_status = "over_limits"
        full_amount_within_budget = False
        full_amount_within_tolerance = True if tolerance_ceiling is not None else None
        shortfall = int(worst_loss_amount or 0) - loss_budget
        guard_message = (
            f"고정 충격 평가손실이 손실예산보다 {shortfall:,}원 커요. 전체 금액 투입은 보류하고 "
            "위험등급 하향 또는 투자 원금 축소를 먼저 검토하세요."
        )
    if principal:
        decision_prompt = (
            f"가장 강한 고정 충격에서는 약 {worst['loss_amount_krw']:,}원의 평가손실이 생겨요. "
            "이 금액을 생활비로 꺼내지 않고 계획 기간 동안 유지할 수 있을 때만 투자 비중 확대를 검토하세요."
        )
    else:
        decision_prompt = (
            "비상금과 3년 내 사용할 돈을 뺀 투자 가능 자산을 입력하면, "
            "같은 충격이 원화로 얼마인지 계산해요."
        )
    return {
        "investable_assets_krw": principal,
        "scenarios": scenarios,
        "worst_scenario_id": worst["id"],
        "capital_guard": {
            "status": guard_status,
            "loss_budget_krw": loss_budget,
            "worst_loss_pct": worst_loss_pct,
            "worst_loss_amount_krw": worst_loss_amount,
            "declared_tolerance_ceiling_pct": tolerance_ceiling,
            "full_amount_within_declared_tolerance": full_amount_within_tolerance,
            "full_amount_within_fixed_shock_budget": full_amount_within_budget,
            "fixed_shock_reference_principal_krw": reference_principal,
            "principal_over_reference_krw": (
                max(principal - reference_principal, 0)
                if reference_principal is not None else None
            ),
            "message": guard_message,
        },
        "decision_prompt": decision_prompt,
        "method_note": (
            "세 시나리오는 미래 예측·발생확률·최대손실 보장이 아닌 고정 충격 검사예요. "
            "실제 손실은 더 클 수 있고 배당·세금·수수료·환율은 포함하지 않아요. "
            "손실예산으로 역산한 원금도 추천금액이나 안전한도가 아니에요."
        ),
    }


def missing_total_return_evidence() -> dict[str, Any]:
    """총수익 데이터가 아직 없을 때도 API가 고정된 응답 형태를 유지하게 한다."""
    return {
        "status": "missing",
        "data_quality": "missing",
        "source_name": None,
        "source_url": None,
        "asset_sources": {},
        "market_signal_source": None,
        "dataset_sha256": None,
        "stored_dataset_sha256": None,
        "provenance_manifest": None,
        "evidence_kind": "unverified",
        "evaluation_basis": "unavailable",
        "evaluated_weights": None,
        "saved_at": None,
        "record_integrity_status": "missing",
        "record_integrity_error": None,
        "record_schema_version": EVIDENCE_RECORD_SCHEMA_VERSION,
        "record_integrity_version": EVIDENCE_RECORD_INTEGRITY_VERSION,
        "record_integrity_boundary": EVIDENCE_RECORD_INTEGRITY_BOUNDARY,
        "profile_binding_status": "missing",
        "profile_evidence_revision": None,
        "stored_evidence_revision": None,
        "return_currency": None,
        "includes_distributions": None,
        "period_from": None,
        "period_to": None,
        "latest_completed_month": None,
        "data_lag_months": None,
        "maximum_data_lag_months": MAX_EVIDENCE_LAG_MONTHS,
        "is_stale": False,
        "observation_months": 0,
        "minimum_months": MIN_TOTAL_RETURN_EVIDENCE_MONTHS,
        "quality_issues": [
            "배당·분배금 재투자를 포함한 월별 총수익률 CSV가 없어 장기 변동성과 낙폭을 검증하지 않았어요."
        ],
        "evidence_integrity": {
            "status": "missing",
            "meets_large_allocation_standard": False,
            "source_url_valid": False,
            "asset_sources_complete": False,
            "asset_source_issues": [
                "주식·채권·금·현금 각각의 시계열 이름과 공개 HTTPS 출처가 필요해요."
            ],
            "source_snapshots_complete": False,
            "source_values_match": False,
            "source_snapshot_issues": [
                "주식·채권·금·현금 각각의 month,total_return 원본 스냅샷 CSV가 필요해요."
            ],
            "market_signal_complete": False,
            "market_signal_issues": [
                "실제 운용과 같은 VT 월말 가격 신호 CSV가 필요해요."
            ],
            "fingerprint_status": "missing",
            "stored_dataset_sha256": None,
            "provenance_manifest_status": "missing",
            "provenance_manifest_sha256": None,
            "stored_provenance_manifest_sha256": None,
            "provenance_schema_version": EVIDENCE_PROVENANCE_SCHEMA_VERSION,
            "unique_return_counts": {asset: 0 for asset in ASSET_CLASSES},
            "all_asset_series_identical": False,
            "message": "실제 관측 자료 여부와 추적 가능한 웹 출처를 아직 확인하지 않았어요.",
        },
        "metrics": None,
        "historical_guard": {
            "status": "unavailable",
            "observed_loss_amount_krw": None,
            "message": "과거 총수익 증거가 없으므로 큰 비중 투자 근거로 사용하지 않아요.",
        },
        "stress_coverage": {
            "status": "unavailable",
            "meets_large_allocation_standard": False,
            "equity_max_drawdown_pct": None,
            "equity_worst_month_pct": None,
            "bond_worst_12m_pct": None,
            "joint_equity_bond_down_months": 0,
            "criteria": [],
            "message": "과거 자료에 실제 하락·분산 실패 구간이 포함됐는지 확인하지 못했어요.",
            "methodology_note": (
                "주식 20% 낙폭·채권 12개월 손실·주식과 채권의 동반 하락은 "
                "편안한 구간만 선택한 자료를 걸러내기 위한 제품 내부 문턱이에요."
            ),
        },
        "market_overlay_history": {
            "status": "unavailable",
            "observation_months": 0,
            "signal_observation_months": 0,
            "data_from": None,
            "data_to": None,
            "signal_basis": "unavailable",
            "strategic": None,
            "dynamic_overlay": None,
            "difference": None,
            "cost_assumptions": {
                "additional_annual_cost_pct": None,
                "rebalance_cost_bps": None,
                "initial_allocation_cost_included": False,
            },
            "cost_stressed": {
                "strategic": None,
                "dynamic_overlay": None,
                "difference": None,
            },
            "cost_impact": {
                "strategic_cagr_drag_pct": None,
                "dynamic_cagr_drag_pct": None,
                "dynamic_ending_value_reduction_pct": None,
            },
            "regime_months": {"risk_on": 0, "neutral": 0, "risk_off": 0},
            "quarterly_decisions": [],
            "policy_guard": {
                "status": "unavailable",
                "observed_loss_amount_krw": None,
                "message": "과거 다자산 총수익 자료가 있어야 시장 조정 규칙을 순서대로 재생할 수 있어요.",
            },
            "relative_policy_guard": {
                "status": "unavailable",
                "dominated_by_strategic": None,
                "cost_stressed_cagr_difference_pct": None,
                "cost_stressed_max_drawdown_difference_pct": None,
                "message": "비용 후 기본비중과 시장 조정 경로를 함께 계산해야 상대 열위를 확인할 수 있어요.",
            },
            "methodology_note": (
                "과거 순서대로 직전 두 달과 10개월선을 계산하고 다음 분기 점검부터 적용하는 "
                "동적 정책 재생이며 미래 수익이나 안정성을 보장하지 않아요."
            ),
        },
        "forward_observation": {
            "status": "baseline_needed",
            "required_for_large_allocation": False,
            "meets_large_allocation_standard": False,
            "baseline_recorded_at": None,
            "latest_completed_month": None,
            "data_lag_months": None,
            "period_from": None,
            "period_to": None,
            "observation_months": 0,
            "minimum_months": MIN_FORWARD_OBSERVATION_MONTHS,
            "signal_basis": "unavailable",
            "strategic": None,
            "dynamic_overlay": None,
            "difference": None,
            "policy_guard": {
                "status": "baseline_needed",
                "observed_loss_amount_krw": None,
                "dominated_by_strategic": None,
                "message": (
                    "현재 운용정책의 시작 기준점을 기록한 뒤, 그 다음 완료월부터 "
                    "앞으로 나온 결과를 모으세요."
                ),
            },
            "methodology_note": (
                "정책 시작 당시에 알 수 없었던 이후 완료월만 따로 분리해 고정한 "
                "시장 조정·비용·리밸런싱 규칙을 관찰하는 전진 확인이에요. 미래 재현이나 "
                "수익을 보장하지 않아요."
            ),
        },
        "path_uncertainty": {
            "status": "unavailable",
            "path_count": 0,
            "block_months": PATH_RESAMPLE_BLOCK_MONTHS,
            "horizon_months": 0,
            "seed": PATH_RESAMPLE_SEED,
            "signal_basis": "unavailable",
            "dynamic_cost_stressed": None,
            "comparison": None,
            "policy_guard": {
                "status": "unavailable",
                "p90_observed_loss_amount_krw": None,
                "message": "충분한 하락·분산 실패 구간이 있는 총수익 자료가 필요해요.",
            },
            "relative_policy_guard": {
                "status": "unavailable",
                "dominance_limit_pct": PATH_DOMINANCE_BLOCK_PCT,
                "message": "재표본 경로에서 기본비중과 시장 조정의 비용 후 수익·낙폭을 함께 비교해야 해요.",
            },
            "goal_guard": {
                "status": "unavailable",
                "target_amount_krw": 0,
                "starting_amount_krw": 0,
                "monthly_contribution_krw": 0,
                "goal_horizon_months": 0,
                "threshold_percentile": PATH_RESAMPLE_GOAL_PERCENTILE,
                "target_hit_paths": 0,
                "target_hit_paths_pct": None,
                "p10_final_amount_krw": None,
                "median_final_amount_krw": None,
                "worst_final_amount_krw": None,
                "worst_shortfall_krw": None,
                "message": "목표금액·기간·월 적립금을 입력해야 재표본 목표 경로를 검사할 수 있어요.",
            },
            "methodology_note": (
                "12개월 블록을 복원 추출해 경로 순서 민감도를 보는 합성 진단이며 "
                "미래 확률·수익·최대손실을 예측하거나 보장하지 않아요."
            ),
        },
        "goal_history": {
            "status": "unavailable",
            "goal_target_krw": 0,
            "starting_amount_krw": 0,
            "monthly_contribution_krw": 0,
            "goal_horizon_months": 0,
            "available_months": 0,
            "minimum_windows": 12,
            "window_count": 0,
            "target_hit_windows": 0,
            "missed_windows": 0,
            "target_hit_windows_pct": None,
            "all_observed_paths_hit": False,
            "cost_stress_annual_pct": GOAL_COST_STRESS_PCT,
            "cost_stress_target_hit_windows": 0,
            "cost_stress_missed_windows": 0,
            "cost_stress_worst_final_amount_krw": None,
            "max_annual_cost_drag_pct": None,
            "cost_headroom_capped": False,
            "cost_headroom_passed": False,
            "worst_final_amount_krw": None,
            "p10_final_amount_krw": None,
            "median_final_amount_krw": None,
            "best_final_amount_krw": None,
            "worst_shortfall_krw": None,
            "first_window_from": None,
            "first_window_to": None,
            "last_window_from": None,
            "last_window_to": None,
            "message": "과거 총수익 자료가 있어야 목표기간 전체 경로를 검사할 수 있어요.",
            "methodology_note": (
                "관측 경로는 미래 달성확률이나 수익 보장이 아니며, 미달 시 위험등급보다 "
                "적립금·기간·목표금액을 먼저 조정해요."
            ),
        },
        "allocation_comparison": [],
        "comparison_note": ALLOCATION_COMPARISON_NOTE,
        "methodology_note": (
            "토스 원시 종가는 분배금을 빠뜨릴 수 있어 대신 사용하지 않아요. "
            "과거 성과는 미래 수익이나 최대손실을 보장하지 않아요."
        ),
    }


def _parse_month(value: Any) -> tuple[int, int]:
    raw = str(value or "")
    if len(raw) != 7 or raw[4] != "-":
        raise ValueError(f"month 는 YYYY-MM 형식이어야 해요: {raw or '빈 값'}")
    try:
        parsed = date.fromisoformat(f"{raw}-01")
    except ValueError as exc:
        raise ValueError(f"month 값이 올바르지 않아요: {raw}") from exc
    return parsed.year, parsed.month


def _is_public_https_url(value: Any) -> bool:
    """문서화용 URL이 명백한 로컬·사설·예시 주소가 아닌 공개 HTTPS 형태인지 본다.

    DNS나 원문을 조회하지 않으므로 주소의 실제 존재나 원자료의 정확성을 인증하지 않는다.
    """
    raw = str(value or "").strip()
    try:
        parsed = urlparse(raw)
        hostname = (parsed.hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    if parsed.scheme != "https" or not hostname or parsed.username or parsed.password:
        return False
    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname in PLACEHOLDER_SOURCE_HOSTS
        or any(hostname.endswith(f".{host}") for host in PLACEHOLDER_SOURCE_HOSTS)
    ):
        return False
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return "." in hostname
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_unspecified
        or address.is_multicast
    )


def _normalize_asset_sources(
    asset_sources: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, str]], list[str]]:
    """자산군별 시계열 문서를 정규화하고 큰 비중 근거에 필요한 누락을 설명한다."""
    raw_sources = asset_sources if isinstance(asset_sources, dict) else {}
    normalized: dict[str, dict[str, str]] = {}
    issues: list[str] = []
    for asset in ASSET_CLASSES:
        raw = raw_sources.get(asset)
        if not isinstance(raw, dict):
            issues.append(f"{ASSET_LABELS[asset]} 시계열 이름과 출처가 없어요.")
            continue
        series_name = str(raw.get("series_name") or "").strip()
        source_url = str(raw.get("source_url") or "").strip()
        if not series_name:
            issues.append(f"{ASSET_LABELS[asset]} 시계열 이름이 없어요.")
        if not _is_public_https_url(source_url):
            issues.append(
                f"{ASSET_LABELS[asset]} 출처는 예시·로컬·사설 주소가 아닌 공개 HTTPS URL이어야 해요."
            )
        if series_name or source_url:
            normalized[asset] = {
                "series_name": series_name,
                "source_url": source_url,
            }
    return normalized, issues


def _dataset_sha256(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
) -> str:
    """월과 자산군 수익률만 정규화해 동일 자료를 재현 비교할 데이터 지문을 만든다."""
    canonical_rows = [
        {
            "month": f"{month_key[0]:04d}-{month_key[1]:02d}",
            **{asset: asset_returns[asset] for asset in ASSET_CLASSES},
        }
        for month_key, asset_returns in parsed_rows
    ]
    encoded = json.dumps(
        canonical_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _source_snapshot_sha256(
    parsed_rows: list[tuple[tuple[int, int], float]],
) -> str:
    canonical_rows = [
        {
            "month": f"{month_key[0]:04d}-{month_key[1]:02d}",
            "total_return": value,
        }
        for month_key, value in parsed_rows
    ]
    encoded = json.dumps(
        canonical_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _market_signal_snapshot_sha256(
    parsed_rows: list[tuple[tuple[int, int], float]],
) -> str:
    canonical_rows = [
        {
            "month": f"{month_key[0]:04d}-{month_key[1]:02d}",
            "close": value,
        }
        for month_key, value in parsed_rows
    ]
    encoded = json.dumps(
        canonical_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _assess_market_signal_source(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    market_signal_source: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[str], bool, list[float] | None]:
    """실제 운용과 같은 VT 월말 가격 신호의 출처·월·값을 검증한다."""
    if not isinstance(market_signal_source, dict):
        return None, ["VT 월말 가격 신호의 시계열 이름·출처·month,close CSV가 없어요."], False, None

    symbol = str(market_signal_source.get("symbol") or "").strip().upper()
    series_name = str(market_signal_source.get("series_name") or "").strip()
    source_url = str(market_signal_source.get("source_url") or "").strip()
    raw_rows = market_signal_source.get("rows")
    issues: list[str] = []
    if symbol != "VT":
        issues.append("시장 신호 종목은 실제 운용 규칙과 같은 VT여야 해요.")
    if not series_name:
        issues.append("VT 월말 가격 시계열 이름이 없어요.")
    if not _is_public_https_url(source_url):
        issues.append("VT 월말 가격 출처는 예시·로컬·사설 주소가 아닌 공개 HTTPS URL이어야 해요.")
    if not isinstance(raw_rows, list) or not raw_rows:
        issues.append("VT 월말 가격 month,close CSV가 없어요.")
        return {
            "symbol": symbol,
            "series_name": series_name,
            "source_url": source_url,
            "observation_months": 0,
            "period_from": None,
            "period_to": None,
            "snapshot_sha256": None,
            "matches_return_months": False,
        }, issues, False, None
    if len(raw_rows) > 1200:
        issues.append("VT 월말 가격 CSV는 최대 1200개월까지 저장할 수 있어요.")
        return {
            "symbol": symbol,
            "series_name": series_name,
            "source_url": source_url,
            "observation_months": len(raw_rows),
            "period_from": None,
            "period_to": None,
            "snapshot_sha256": None,
            "matches_return_months": False,
        }, issues, False, None

    signal_rows: list[tuple[tuple[int, int], float]] = []
    for row in raw_rows:
        try:
            month_key = _parse_month(row.get("month") if isinstance(row, dict) else None)
            close = float(row["close"])
        except (KeyError, TypeError, ValueError) as error:
            issues.append(f"VT 월말 가격 CSV를 읽을 수 없어요: {error}")
            return None, issues, False, None
        if not math.isfinite(close) or close <= 0:
            issues.append(f"{month_key[0]:04d}-{month_key[1]:02d} VT 월말 가격은 0보다 커야 해요.")
            return None, issues, False, None
        signal_rows.append((month_key, close))
    signal_rows.sort(key=lambda item: item[0])
    signal_months = [month_key for month_key, _ in signal_rows]
    expected_months = [month_key for month_key, _ in parsed_rows]
    duplicate_months = len(signal_months) != len(set(signal_months))
    matches_return_months = signal_months == expected_months and not duplicate_months
    if not matches_return_months:
        issues.append("VT 월말 가격 CSV의 월 목록이 결합 총수익 CSV와 정확히 같아야 해요.")
    summary = {
        "symbol": symbol,
        "series_name": series_name,
        "source_url": source_url,
        "observation_months": len(signal_rows),
        "period_from": f"{signal_rows[0][0][0]:04d}-{signal_rows[0][0][1]:02d}",
        "period_to": f"{signal_rows[-1][0][0]:04d}-{signal_rows[-1][0][1]:02d}",
        "snapshot_sha256": _market_signal_snapshot_sha256(signal_rows),
        "matches_return_months": matches_return_months,
    }
    values = [close for _, close in signal_rows] if matches_return_months else None
    return summary, issues, not issues and matches_return_months, values


def _assess_source_snapshots(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    asset_sources: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], list[str], bool, bool]:
    """자산군별 정규화 스냅샷의 월·값이 결합 데이터의 해당 열과 같은지 대조한다."""
    raw_sources = asset_sources if isinstance(asset_sources, dict) else {}
    expected_months = [month_key for month_key, _ in parsed_rows]
    expected_values = {
        asset: {month_key: values[asset] for month_key, values in parsed_rows}
        for asset in ASSET_CLASSES
    }
    summaries: dict[str, dict[str, Any]] = {}
    issues: list[str] = []
    snapshots_complete = True
    values_match = True
    for asset in ASSET_CLASSES:
        raw_source = raw_sources.get(asset)
        raw_snapshot = raw_source.get("rows") if isinstance(raw_source, dict) else None
        if not isinstance(raw_snapshot, list) or not raw_snapshot:
            snapshots_complete = False
            values_match = False
            issues.append(
                f"{ASSET_LABELS[asset]} month,total_return 원본 스냅샷 CSV가 없어요."
            )
            summaries[asset] = {
                "observation_months": 0,
                "period_from": None,
                "period_to": None,
                "snapshot_sha256": None,
                "matches_dataset": False,
                "mismatch_count": None,
            }
            continue
        if len(raw_snapshot) > 1200:
            snapshots_complete = False
            values_match = False
            issues.append(
                f"{ASSET_LABELS[asset]} 원본 스냅샷은 최대 1200개월까지 저장할 수 있어요."
            )
            summaries[asset] = {
                "observation_months": len(raw_snapshot),
                "period_from": None,
                "period_to": None,
                "snapshot_sha256": None,
                "matches_dataset": False,
                "mismatch_count": None,
            }
            continue
        snapshot_rows: list[tuple[tuple[int, int], float]] = []
        snapshot_error: str | None = None
        for row in raw_snapshot:
            try:
                month_key = _parse_month(row.get("month") if isinstance(row, dict) else None)
                value = float(row["total_return"])
                if not math.isfinite(value) or value <= -100.0:
                    raise ValueError("총수익률 값이 올바르지 않아요.")
            except (KeyError, TypeError, ValueError) as error:
                snapshot_error = str(error)
                break
            snapshot_rows.append((month_key, value))
        snapshot_rows.sort(key=lambda item: item[0])
        month_keys = [month_key for month_key, _ in snapshot_rows]
        duplicate_months = len(month_keys) != len(set(month_keys))
        exact_months = month_keys == expected_months and not duplicate_months
        mismatch_count = sum(
            1
            for month_key, value in snapshot_rows
            if month_key in expected_values[asset]
            and not math.isclose(value, expected_values[asset][month_key], abs_tol=1e-8)
        )
        matches_dataset = snapshot_error is None and exact_months and mismatch_count == 0
        if snapshot_error is not None:
            snapshots_complete = False
            values_match = False
            issues.append(f"{ASSET_LABELS[asset]} 원본 스냅샷을 읽을 수 없어요: {snapshot_error}")
        elif not exact_months:
            values_match = False
            issues.append(
                f"{ASSET_LABELS[asset]} 원본 스냅샷의 월 목록이 결합 CSV와 정확히 같아야 해요."
            )
        elif mismatch_count:
            values_match = False
            issues.append(
                f"{ASSET_LABELS[asset]} 원본 스냅샷과 결합 CSV 값이 {mismatch_count}개월 달라요."
            )
        summaries[asset] = {
            "observation_months": len(snapshot_rows),
            "period_from": (
                f"{snapshot_rows[0][0][0]:04d}-{snapshot_rows[0][0][1]:02d}"
                if snapshot_rows else None
            ),
            "period_to": (
                f"{snapshot_rows[-1][0][0]:04d}-{snapshot_rows[-1][0][1]:02d}"
                if snapshot_rows else None
            ),
            "snapshot_sha256": _source_snapshot_sha256(snapshot_rows) if snapshot_rows else None,
            "matches_dataset": matches_dataset,
            "mismatch_count": mismatch_count if snapshot_error is None else None,
        }
    return summaries, issues, snapshots_complete, values_match


def total_return_dataset_sha256(rows: list[dict[str, Any]]) -> str:
    """API 저장 전에 월별 수익률 행을 분석기와 같은 방식으로 정규화해 지문을 만든다."""
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]] = []
    for row in rows:
        month_key = _parse_month(row.get("month"))
        returns: dict[str, float] = {}
        for asset in ASSET_CLASSES:
            try:
                value = float(row[asset])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 필요해요."
                ) from exc
            if not math.isfinite(value) or value <= -100.0:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 올바르지 않아요."
                )
            returns[asset] = value
        parsed_rows.append((month_key, returns))
    parsed_rows.sort(key=lambda item: item[0])
    return _dataset_sha256(parsed_rows)


def _build_total_return_provenance_manifest(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    *,
    source_name: str,
    source_url: str,
    evidence_kind: str,
    return_currency: str,
    includes_distributions: bool,
    asset_sources: dict[str, Any] | None,
    market_signal_source: dict[str, Any] | None,
) -> dict[str, Any]:
    """결합 수익률뿐 아니라 출처 메타데이터와 원본 스냅샷까지 한 지문으로 묶는다."""
    raw_sources = asset_sources if isinstance(asset_sources, dict) else {}
    asset_manifest: dict[str, dict[str, Any]] = {}
    for asset in ASSET_CLASSES:
        raw_source = raw_sources.get(asset)
        source = raw_source if isinstance(raw_source, dict) else {}
        raw_snapshot = source.get("rows")
        snapshot_rows: list[tuple[tuple[int, int], float]] = []
        if isinstance(raw_snapshot, list):
            for row in raw_snapshot:
                try:
                    month_key = _parse_month(row.get("month") if isinstance(row, dict) else None)
                    value = float(row["total_return"])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(
                        f"{ASSET_LABELS[asset]} 원본 스냅샷으로 출처 묶음 지문을 만들 수 없어요."
                    ) from error
                if not math.isfinite(value) or value <= -100.0:
                    raise ValueError(
                        f"{ASSET_LABELS[asset]} 원본 스냅샷 총수익률이 올바르지 않아요."
                    )
                snapshot_rows.append((month_key, value))
            snapshot_rows.sort(key=lambda item: item[0])
        asset_manifest[asset] = {
            "series_name": str(source.get("series_name") or "").strip(),
            "source_url": str(source.get("source_url") or "").strip(),
            "snapshot_sha256": (
                _source_snapshot_sha256(snapshot_rows) if snapshot_rows else None
            ),
        }

    signal_summary, _, _, _ = _assess_market_signal_source(
        parsed_rows, market_signal_source,
    )
    signal_source = market_signal_source if isinstance(market_signal_source, dict) else {}
    market_signal_manifest = {
        "symbol": str(signal_source.get("symbol") or "").strip().upper(),
        "series_name": str(signal_source.get("series_name") or "").strip(),
        "source_url": str(signal_source.get("source_url") or "").strip(),
        "snapshot_sha256": (
            signal_summary.get("snapshot_sha256") if signal_summary else None
        ),
    }

    canonical = {
        "schema_version": EVIDENCE_PROVENANCE_SCHEMA_VERSION,
        "source_name": str(source_name or "").strip(),
        "source_url": str(source_url or "").strip(),
        "evidence_kind": str(evidence_kind or "unverified").strip().lower(),
        "return_currency": str(return_currency or "").strip().upper(),
        "includes_distributions": includes_distributions is True,
        "dataset_sha256": _dataset_sha256(parsed_rows),
        "asset_sources": asset_manifest,
        "market_signal_source": market_signal_manifest,
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return {
        "schema_version": EVIDENCE_PROVENANCE_SCHEMA_VERSION,
        "dataset_sha256": canonical["dataset_sha256"],
        "asset_snapshot_sha256": {
            asset: asset_manifest[asset]["snapshot_sha256"] for asset in ASSET_CLASSES
        },
        "market_signal_snapshot_sha256": market_signal_manifest["snapshot_sha256"],
        "manifest_sha256": hashlib.sha256(encoded).hexdigest(),
    }


def build_total_return_provenance_manifest(evidence: dict[str, Any]) -> dict[str, Any]:
    """저장·내보내기용 총수익 증거 묶음 지문을 분석기와 같은 정규화 규칙으로 만든다."""
    rows = evidence.get("rows")
    if not isinstance(rows, list):
        raise ValueError("총수익 증거 rows가 필요해요.")
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]] = []
    for row in rows:
        month_key = _parse_month(row.get("month") if isinstance(row, dict) else None)
        returns: dict[str, float] = {}
        for asset in ASSET_CLASSES:
            try:
                value = float(row[asset])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 필요해요."
                ) from error
            if not math.isfinite(value) or value <= -100.0:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 올바르지 않아요."
                )
            returns[asset] = value
        parsed_rows.append((month_key, returns))
    parsed_rows.sort(key=lambda item: item[0])
    return _build_total_return_provenance_manifest(
        parsed_rows,
        source_name=str(evidence.get("source_name") or ""),
        source_url=str(evidence.get("source_url") or ""),
        evidence_kind=str(evidence.get("evidence_kind") or "unverified"),
        return_currency=str(evidence.get("return_currency") or ""),
        includes_distributions=evidence.get("includes_distributions") is True,
        asset_sources=evidence.get("asset_sources"),
        market_signal_source=evidence.get("market_signal_source"),
    )


def _normalized_evidence_revision_payload(evidence: dict[str, Any]) -> dict[str, Any]:
    """증거 교체와 월별 단순 추가를 구분할 비교용 정규형을 만든다."""
    if not isinstance(evidence, dict):
        raise ValueError("총수익 증거 형식이 올바르지 않아요.")
    manifest = build_total_return_provenance_manifest(evidence)

    rows: list[tuple[str, tuple[float, ...]]] = []
    raw_rows = evidence.get("rows")
    if not isinstance(raw_rows, list):
        raise ValueError("총수익 증거 rows가 필요해요.")
    for row in raw_rows:
        if not isinstance(row, dict):
            raise ValueError("총수익 증거의 월별 행 형식이 올바르지 않아요.")
        month_key = _parse_month(row.get("month"))
        values = tuple(float(row[asset]) for asset in ASSET_CLASSES)
        if any(not math.isfinite(value) or value <= -100.0 for value in values):
            raise ValueError("총수익 증거에 올바르지 않은 월수익률이 있어요.")
        rows.append((f"{month_key[0]:04d}-{month_key[1]:02d}", values))
    rows.sort(key=lambda row: row[0])

    raw_sources = evidence.get("asset_sources")
    sources = raw_sources if isinstance(raw_sources, dict) else {}
    asset_identity: dict[str, dict[str, str]] = {}
    asset_rows: dict[str, list[tuple[str, float]]] = {}
    for asset in ASSET_CLASSES:
        raw_source = sources.get(asset)
        source = raw_source if isinstance(raw_source, dict) else {}
        asset_identity[asset] = {
            "series_name": str(source.get("series_name") or "").strip(),
            "source_url": str(source.get("source_url") or "").strip(),
        }
        normalized_rows: list[tuple[str, float]] = []
        source_rows = source.get("rows")
        if isinstance(source_rows, list):
            for row in source_rows:
                if not isinstance(row, dict):
                    raise ValueError("자산군 원본 스냅샷 행 형식이 올바르지 않아요.")
                month_key = _parse_month(row.get("month"))
                value = float(row["total_return"])
                if not math.isfinite(value) or value <= -100.0:
                    raise ValueError("자산군 원본 스냅샷 수익률이 올바르지 않아요.")
                normalized_rows.append((f"{month_key[0]:04d}-{month_key[1]:02d}", value))
        normalized_rows.sort(key=lambda row: row[0])
        asset_rows[asset] = normalized_rows

    raw_signal = evidence.get("market_signal_source")
    signal = raw_signal if isinstance(raw_signal, dict) else {}
    signal_rows: list[tuple[str, float]] = []
    raw_signal_rows = signal.get("rows")
    if isinstance(raw_signal_rows, list):
        for row in raw_signal_rows:
            if not isinstance(row, dict):
                raise ValueError("VT 월말 가격 신호 행 형식이 올바르지 않아요.")
            month_key = _parse_month(row.get("month"))
            value = float(row["close"])
            if not math.isfinite(value) or value <= 0:
                raise ValueError("VT 월말 가격 신호는 0보다 큰 유한한 값이어야 해요.")
            signal_rows.append((f"{month_key[0]:04d}-{month_key[1]:02d}", value))
    signal_rows.sort(key=lambda row: row[0])

    return {
        "source_identity": {
            "source_name": str(evidence.get("source_name") or "").strip(),
            "source_url": str(evidence.get("source_url") or "").strip(),
            "evidence_kind": str(evidence.get("evidence_kind") or "unverified").strip().lower(),
            "return_currency": str(evidence.get("return_currency") or "").strip().upper(),
            "includes_distributions": evidence.get("includes_distributions") is True,
            "asset_sources": asset_identity,
            "market_signal_source": {
                "symbol": str(signal.get("symbol") or "").strip().upper(),
                "series_name": str(signal.get("series_name") or "").strip(),
                "source_url": str(signal.get("source_url") or "").strip(),
            },
        },
        "rows": rows,
        "asset_rows": asset_rows,
        "signal_rows": signal_rows,
        "manifest": manifest,
    }


def assess_total_return_evidence_update(
    previous: dict[str, Any] | None,
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """저장 증거가 그대로인지, 월말 행만 추가됐는지, 교체됐는지 판정한다.

    시작 기준점 이후에도 같은 원자료를 관찰했다는 의미를 지키기 위해 기존 행과 출처가
    보존된 단순 후행 월 추가만 같은 정책으로 인정한다. 교체는 허용하되 정책 기록을 새로
    시작해야 한다고 표시한다.
    """
    current = _normalized_evidence_revision_payload(candidate)
    if previous is None:
        return {
            "mode": "initial",
            "requires_policy_reset": True,
            "reason": "처음 총수익 증거를 연결해 현재 정책의 검증 자료가 바뀌었어요.",
        }
    try:
        prior = _normalized_evidence_revision_payload(previous)
    except (KeyError, TypeError, ValueError):
        return {
            "mode": "replacement",
            "requires_policy_reset": True,
            "reason": "이전 저장 증거를 재현할 수 없어 새 검증 자료로 취급해요.",
        }

    stored_dataset = str(previous.get("dataset_sha256") or "").strip().lower()
    stored_manifest = previous.get("provenance_manifest")
    previous_was_sealed = (
        stored_dataset == prior["manifest"]["dataset_sha256"]
        and isinstance(stored_manifest, dict)
        and stored_manifest == prior["manifest"]
    )
    if not previous_was_sealed:
        return {
            "mode": "replacement",
            "requires_policy_reset": True,
            "reason": "이전 저장 증거의 데이터·출처 지문을 확인할 수 없어 새 자료로 취급해요.",
        }
    if prior["source_identity"] != current["source_identity"]:
        return {
            "mode": "replacement",
            "requires_policy_reset": True,
            "reason": "총수익 자료의 출처·통화·시계열 정의가 바뀌어 새 검증 자료로 취급해요.",
        }

    def is_prefix(old: list[Any], new: list[Any]) -> bool:
        return len(new) >= len(old) and new[:len(old)] == old

    preserves_history = (
        is_prefix(prior["rows"], current["rows"])
        and all(
            is_prefix(prior["asset_rows"][asset], current["asset_rows"][asset])
            for asset in ASSET_CLASSES
        )
        and is_prefix(prior["signal_rows"], current["signal_rows"])
    )
    if not preserves_history:
        return {
            "mode": "replacement",
            "requires_policy_reset": True,
            "reason": "기존 월별 수익률·원본 스냅샷·VT 신호가 수정되거나 삭제돼 새 자료로 취급해요.",
        }
    if len(current["rows"]) == len(prior["rows"]):
        return {
            "mode": "unchanged",
            "requires_policy_reset": False,
            "reason": "기존 총수익 증거와 같은 자료예요.",
        }
    return {
        "mode": "append_only",
        "requires_policy_reset": False,
        "reason": "기존 행과 출처를 유지한 채 뒤의 완료 월만 추가했어요.",
    }


def _assess_evidence_integrity(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    *,
    source_name: str,
    evidence_kind: str,
    source_url: str,
    return_currency: str,
    includes_distributions: bool,
    asset_sources: dict[str, Any] | None,
    market_signal_source: dict[str, Any] | None,
    stored_dataset_sha256: str | None,
    stored_provenance_manifest: dict[str, Any] | None,
    require_stored_fingerprint: bool,
    require_source_snapshots: bool,
    require_market_signal_source: bool,
    require_provenance_manifest: bool,
) -> dict[str, Any]:
    """수익률 자료가 큰 비중 판단에 쓸 최소한의 출처·형태 조건을 갖췄는지 본다.

    이 검사는 원자료의 진위를 인증하지 않는다. 사용자가 실제 관측 자료라고 명시했고,
    자산군별 출처를 다시 찾을 수 있으며, 명백히 상수이거나 모든 자산군이 복제된 입력이
    아닌지만 확인한다. 결합 데이터와 전체 출처 묶음 지문은 동일한 입력인지 재현할 수 있게
    하지만 전자서명이나 원자료 인증은 아니다.
    """
    normalized_kind = str(evidence_kind or "unverified").strip().lower()
    if normalized_kind not in {"unverified", "observed", "hypothetical"}:
        raise ValueError("evidence_kind 는 observed 또는 hypothetical 이어야 해요.")

    normalized_url = str(source_url or "").strip()
    source_url_valid = _is_public_https_url(normalized_url)
    normalized_asset_sources, asset_source_issues = _normalize_asset_sources(asset_sources)
    asset_sources_complete = not asset_source_issues
    snapshot_summaries, source_snapshot_issues, source_snapshots_complete, source_values_match = (
        _assess_source_snapshots(parsed_rows, asset_sources)
    )
    for asset, summary in snapshot_summaries.items():
        if asset in normalized_asset_sources:
            normalized_asset_sources[asset]["source_snapshot"] = summary
    (
        normalized_market_signal_source,
        market_signal_issues,
        market_signal_complete,
        market_signal_values,
    ) = _assess_market_signal_source(parsed_rows, market_signal_source)
    dataset_sha256 = _dataset_sha256(parsed_rows)
    normalized_stored_fingerprint = str(stored_dataset_sha256 or "").strip().lower()
    stored_fingerprint_valid = (
        len(normalized_stored_fingerprint) == 64
        and all(character in "0123456789abcdef" for character in normalized_stored_fingerprint)
    )
    if not normalized_stored_fingerprint:
        fingerprint_status = "missing" if require_stored_fingerprint else "not_required"
    elif not stored_fingerprint_valid or normalized_stored_fingerprint != dataset_sha256:
        fingerprint_status = "mismatch"
    else:
        fingerprint_status = "match"
    provenance_manifest = _build_total_return_provenance_manifest(
        parsed_rows,
        source_name=source_name,
        source_url=source_url,
        evidence_kind=normalized_kind,
        return_currency=return_currency,
        includes_distributions=includes_distributions,
        asset_sources=asset_sources,
        market_signal_source=market_signal_source,
    )
    raw_stored_manifest = (
        stored_provenance_manifest if isinstance(stored_provenance_manifest, dict) else {}
    )
    stored_manifest_sha256 = str(raw_stored_manifest.get("manifest_sha256") or "").lower()
    stored_manifest_schema = raw_stored_manifest.get("schema_version")
    stored_manifest_hash_valid = (
        len(stored_manifest_sha256) == 64
        and all(character in "0123456789abcdef" for character in stored_manifest_sha256)
    )
    if not raw_stored_manifest:
        provenance_manifest_status = (
            "missing" if require_provenance_manifest else "not_required"
        )
    elif (
        stored_manifest_schema != EVIDENCE_PROVENANCE_SCHEMA_VERSION
        or not stored_manifest_hash_valid
        or stored_manifest_sha256 != provenance_manifest["manifest_sha256"]
        or raw_stored_manifest.get("dataset_sha256") != provenance_manifest["dataset_sha256"]
        or raw_stored_manifest.get("asset_snapshot_sha256")
        != provenance_manifest["asset_snapshot_sha256"]
        or raw_stored_manifest.get("market_signal_snapshot_sha256")
        != provenance_manifest["market_signal_snapshot_sha256"]
    ):
        provenance_manifest_status = "mismatch"
    else:
        provenance_manifest_status = "match"
    unique_return_counts = {
        asset: len({round(asset_returns[asset], 8) for _, asset_returns in parsed_rows})
        for asset in ASSET_CLASSES
    }
    all_asset_series_identical = all(
        all(
            math.isclose(asset_returns[asset], asset_returns["equity"], abs_tol=1e-12)
            for asset in ASSET_CLASSES[1:]
        )
        for _, asset_returns in parsed_rows
    )
    risky_series_vary = all(
        unique_return_counts[asset] >= MIN_DISTINCT_RISKY_RETURNS
        for asset in ("equity", "bond", "gold")
    )

    if normalized_kind == "hypothetical":
        status = "hypothetical"
        message = (
            "합성·가정·모델 자료는 분석 연습에는 사용할 수 있지만 실제 관측 손실 증거가 아니므로 "
            "큰 비중 판단에는 사용하지 않아요."
        )
    elif normalized_kind != "observed" or not asset_sources_complete:
        status = "unverified"
        message = (
            (asset_source_issues[0] + " " if asset_source_issues else "")
            + "실제 관측 자료는 주식·채권·금·현금 각각의 시계열 이름과 공개 HTTPS 출처를 "
            "기록해야 큰 비중 판단 근거로 검토할 수 있어요."
        )
    elif require_stored_fingerprint and fingerprint_status == "missing":
        status = "unsealed_observed"
        message = (
            "저장 당시 데이터 지문이 없는 기존 관측자료예요. 같은 CSV를 다시 검증·저장해 "
            "현재 행과 지문을 함께 봉인하기 전에는 큰 비중 판단에 사용하지 않아요."
        )
    elif fingerprint_status == "mismatch":
        status = "fingerprint_mismatch"
        message = (
            "현재 월별 수익률에서 다시 계산한 지문이 저장 당시 지문과 달라요. 앱 밖 편집·손상 또는 "
            "자료 교체 가능성이 있으므로 원본 CSV를 다시 확인하고 저장하세요."
        )
    elif require_source_snapshots and not source_snapshots_complete:
        status = "source_snapshot_missing"
        message = (
            (source_snapshot_issues[0] + " " if source_snapshot_issues else "")
            + "네 자산군의 정규화 원본 스냅샷이 모두 있어야 결합 CSV의 값을 대조할 수 있어요."
        )
    elif require_source_snapshots and not source_values_match:
        status = "source_snapshot_mismatch"
        message = (
            (source_snapshot_issues[0] + " " if source_snapshot_issues else "")
            + "원본 스냅샷과 결합 CSV가 일치하기 전에는 큰 비중 판단에 사용하지 않아요."
        )
    elif require_market_signal_source and not market_signal_complete:
        signal_was_supplied = isinstance(market_signal_source, dict) and bool(
            market_signal_source
        )
        status = "market_signal_mismatch" if signal_was_supplied else "market_signal_missing"
        message = (
            (market_signal_issues[0] + " " if market_signal_issues else "")
            + "실제 운용과 같은 VT 월말 가격으로 과거 시장 조정 신호를 재생하기 전에는 "
            "큰 비중 판단에 사용하지 않아요."
        )
    elif require_provenance_manifest and provenance_manifest_status == "missing":
        status = "provenance_manifest_missing"
        message = (
            "결합 CSV, 네 자산군 원본 스냅샷, 출처 이름·URL을 함께 묶은 저장 당시 지문이 없는 "
            "기존 자료예요. 같은 자료를 다시 검증·저장하기 전에는 큰 비중 판단에 사용하지 않아요."
        )
    elif provenance_manifest_status == "mismatch":
        status = "provenance_manifest_mismatch"
        message = (
            "현재 출처 이름·URL·원본 스냅샷·결합 CSV의 묶음 지문이 저장 당시 값과 달라요. "
            "출처 메타데이터 변경이나 파일 교체 가능성이 있으므로 검증 묶음을 다시 확인하세요."
        )
    elif all_asset_series_identical or not risky_series_vary:
        status = "suspicious"
        reasons = []
        if all_asset_series_identical:
            reasons.append("모든 자산군의 월별 수익률이 서로 동일")
        if not risky_series_vary:
            reasons.append(
                f"주식·채권·금 중 고유 월수익률이 {MIN_DISTINCT_RISKY_RETURNS}개 미만"
            )
        message = (
            ", ".join(reasons)
            + "해 실제 시장 관측 자료 형태로 보기 어려워요. 원자료 열과 단위를 다시 확인하세요."
        )
    else:
        status = "source_matched_observed" if source_values_match else "documented_observed"
        message = (
            "네 자산군 원본 스냅샷의 모든 월·값이 결합 CSV와 일치하고 결합 데이터·전체 출처 묶음 "
            "지문을 기록했어요. "
            + (
                "VT 월말 가격 신호도 실제 운용 입력과 같은 형식으로 분리해 기록했어요. "
                if market_signal_complete else ""
            )
            + "출처 웹사이트에서 직접 내려받았는지와 원자료의 진위·정확성을 인증한 것은 아니에요."
            if source_values_match else
            "주식·채권·금·현금 각각의 시계열 이름과 공개 HTTPS 출처, 데이터 지문을 기록했어요. "
            "원본 스냅샷을 대조하지 않아 큰 비중 판단에는 아직 사용하지 않아요."
        )

    return {
        "status": status,
        "meets_large_allocation_standard": status == "source_matched_observed",
        "source_url_valid": source_url_valid,
        "asset_sources_complete": asset_sources_complete,
        "asset_source_issues": asset_source_issues,
        "asset_sources": normalized_asset_sources,
        "source_snapshots_complete": source_snapshots_complete,
        "source_values_match": source_values_match,
        "source_snapshot_issues": source_snapshot_issues,
        "market_signal_complete": market_signal_complete,
        "market_signal_source": normalized_market_signal_source,
        "market_signal_issues": market_signal_issues,
        "_market_signal_values": market_signal_values,
        "dataset_sha256": dataset_sha256,
        "fingerprint_status": fingerprint_status,
        "stored_dataset_sha256": (
            normalized_stored_fingerprint or None
        ),
        "provenance_manifest_status": provenance_manifest_status,
        "provenance_manifest": provenance_manifest,
        "provenance_manifest_sha256": provenance_manifest["manifest_sha256"],
        "stored_provenance_manifest_sha256": stored_manifest_sha256 or None,
        "provenance_schema_version": EVIDENCE_PROVENANCE_SCHEMA_VERSION,
        "unique_return_counts": unique_return_counts,
        "all_asset_series_identical": all_asset_series_identical,
        "message": message,
    }


def _next_month_key(value: tuple[int, int]) -> tuple[int, int]:
    year, month = value
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _percentile(values: list[float], percentile: float) -> float:
    """정렬된 표본 사이를 선형 보간해 기술 통계용 백분위수를 계산한다."""
    if not values:
        raise ValueError("백분위수를 계산할 값이 필요해요.")
    if not 0 <= percentile <= 100:
        raise ValueError("percentile 은 0~100 사이여야 해요.")
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def _historical_curve_summary(
    curve: list[float], monthly_returns: list[float], turnover_pct: float, rebalance_events: int,
) -> dict[str, Any]:
    years = len(monthly_returns) / 12
    rolling_12m = [
        (curve[index] / curve[index - 12] - 1) * 100
        for index in range(12, len(curve))
    ]
    return {
        "total_return_pct": round((curve[-1] - 1) * 100, 4),
        "cagr_pct": round((curve[-1] ** (1 / years) - 1) * 100, 4),
        "annualized_volatility_pct": round(
            pstdev(monthly_returns) * math.sqrt(12) * 100 if len(monthly_returns) > 1 else 0.0,
            4,
        ),
        "max_drawdown_pct": round(_max_drawdown_pct(curve), 4),
        "worst_12m_pct": round(min(rolling_12m), 4) if rolling_12m else None,
        "turnover_pct": round(turnover_pct, 4),
        "rebalance_events": rebalance_events,
    }


def _analyze_historical_stress_coverage(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    *,
    evidence_status: str,
) -> dict[str, Any]:
    """편안한 구간만 골라 올린 자료가 큰 비중 근거로 쓰이지 않게 한다.

    자산군 원본에 주식 자체의 의미 있는 낙폭, 채권 12개월 손실, 주식·채권
    동반 약세가 모두 존재하는지 본다. 임계값은 안전성을 인증하는 통계 기준이 아니다.
    """
    equity_curve = [1.0]
    for _, asset_returns in parsed_rows:
        equity_curve.append(equity_curve[-1] * (1 + asset_returns["equity"] / 100))
    equity_max_drawdown = _max_drawdown_pct(equity_curve)
    equity_worst_month = min(row[1]["equity"] for row in parsed_rows)

    bond_rolling_12m: list[float] = []
    for end_index in range(11, len(parsed_rows)):
        value = 1.0
        for _, asset_returns in parsed_rows[end_index - 11:end_index + 1]:
            value *= 1 + asset_returns["bond"] / 100
        bond_rolling_12m.append((value - 1) * 100)
    bond_worst_12m = min(bond_rolling_12m) if bond_rolling_12m else None
    joint_down_months = sum(
        1 for _, asset_returns in parsed_rows
        if asset_returns["equity"] < 0 and asset_returns["bond"] < 0
    )

    criteria = [
        {
            "id": "material_equity_drawdown",
            "label": "주식의 의미 있는 하락",
            "passed": equity_max_drawdown + 1e-9 >= MATERIAL_EQUITY_DRAWDOWN_PCT,
            "observed": f"최대낙폭 {equity_max_drawdown:.1f}%",
            "required": f"원본 자료의 주식 낙폭 {MATERIAL_EQUITY_DRAWDOWN_PCT:.0f}% 이상",
        },
        {
            "id": "bond_loss_window",
            "label": "채권 약세 구간",
            "passed": bond_worst_12m is not None and bond_worst_12m < 0,
            "observed": (
                f"최악 12개월 {bond_worst_12m:.1f}%"
                if bond_worst_12m is not None else "12개월 구간 없음"
            ),
            "required": "채권 12개월 총수익률 0% 미만 구간 1개 이상",
        },
        {
            "id": "joint_equity_bond_decline",
            "label": "주식·채권 동반 하락",
            "passed": joint_down_months >= 1,
            "observed": f"{joint_down_months}개월",
            "required": "동시 음수인 월 1개 이상",
        },
    ]
    all_passed = all(criterion["passed"] for criterion in criteria)
    if evidence_status != "analyzed":
        status = "insufficient_data"
        message = "기간·통화·최신성 기준을 먼저 충족해야 스트레스 구간 포함 여부를 근거로 쓸 수 있어요."
    elif all_passed:
        status = "sufficient"
        message = (
            "주식 대형 낙폭, 채권 12개월 손실, 주식·채권 동반 하락이 모두 포함됐어요. "
            "더 큰 미래 위기를 포함한다는 뜻은 아니에요."
        )
    else:
        status = "insufficient_stress"
        missing = ", ".join(
            criterion["label"] for criterion in criteria if not criterion["passed"]
        )
        message = (
            f"자료에서 다음 스트레스를 확인하지 못했어요: {missing}. "
            "성과가 좋아도 큰 비중 판단에는 스트레스 구간을 포함한 더 넓은 자료가 필요해요."
        )
    return {
        "status": status,
        "meets_large_allocation_standard": status == "sufficient",
        "equity_max_drawdown_pct": round(equity_max_drawdown, 4),
        "equity_worst_month_pct": round(equity_worst_month, 4),
        "bond_worst_12m_pct": round(bond_worst_12m, 4) if bond_worst_12m is not None else None,
        "joint_equity_bond_down_months": joint_down_months,
        "criteria": criteria,
        "message": message,
        "methodology_note": (
            f"주식 총수익지수의 고점 대비 {MATERIAL_EQUITY_DRAWDOWN_PCT:.0f}% 이상 낙폭, "
            "채권의 음수 12개월 총수익, 주식·채권이 같이 하락한 월을 모두 요구하는 "
            "제품 내부 자료 커버리지 문턱이에요. 각 사건의 독립성·발생확률·미래 최대손실을 "
            "인증하지 않고, 전체 포트폴리오의 안전성이나 수익을 보장하지 않아요."
        ),
    }


def _historical_market_regimes(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    signal_prices: list[float] | None,
) -> tuple[list[str], list[list[dict[str, Any]]], str]:
    """과거 재생과 전진 관찰이 같은 VT 추세 규칙을 쓰게 한다."""
    if signal_prices is not None:
        if len(signal_prices) != len(parsed_rows):
            raise ValueError("VT 월말 가격 신호와 총수익 자료의 월 개수가 같아야 해요.")
        if any(not math.isfinite(float(value)) or float(value) <= 0 for value in signal_prices):
            raise ValueError("VT 월말 가격 신호는 모두 0보다 큰 유한한 값이어야 해요.")
        equity_index = [float(value) for value in signal_prices]
        signal_basis = "vt_month_end_price"
    else:
        equity_index = []
        equity_value = 100.0
        for _, asset_returns in parsed_rows:
            equity_value *= 1 + asset_returns["equity"] / 100
            equity_index.append(equity_value)
        signal_basis = "equity_total_return_fallback"

    regimes: list[str] = []
    signal_evidence_by_index: list[list[dict[str, Any]]] = []
    warmup_months = MARKET_TREND_LOOKBACK_MONTHS + MARKET_TREND_CONFIRMATION_MONTHS - 1
    for index in range(len(parsed_rows)):
        if index < warmup_months:
            regimes.append("neutral")
            signal_evidence_by_index.append([])
            continue
        states = []
        signal_evidence: list[dict[str, Any]] = []
        for completed_index in range(
            index - MARKET_TREND_CONFIRMATION_MONTHS,
            index,
        ):
            average = sum(equity_index[
                completed_index - MARKET_TREND_LOOKBACK_MONTHS + 1:completed_index + 1
            ]) / MARKET_TREND_LOOKBACK_MONTHS
            position = _trend_position(equity_index[completed_index], average)
            states.append(position)
            month_key = parsed_rows[completed_index][0]
            signal_evidence.append({
                "month": f"{month_key[0]:04d}-{month_key[1]:02d}",
                "close": round(equity_index[completed_index], 8),
                "sma_10m": round(average, 8),
                "position": position,
            })
        regimes.append(
            "risk_on" if all(state == "above" for state in states) else
            "risk_off" if all(state == "below" for state in states) else
            "neutral"
        )
        signal_evidence_by_index.append(signal_evidence)
    return regimes, signal_evidence_by_index, signal_basis


def _evaluate_total_return_market_overlay(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    strategic_weights: dict[str, float] | None,
    *,
    evidence_status: str,
    investable_assets_krw: int,
    max_loss_budget_krw: int,
    tolerance_ceiling_pct: float | None,
    threshold_pct: float,
    additional_annual_cost_pct: float,
    rebalance_cost_bps: float,
    signal_prices: list[float] | None = None,
    include_monthly_returns: bool = False,
) -> dict[str, Any]:
    """다자산 총수익 경로에서 시장 조정 정책을 월 순서대로 재생한다.

    i월 목표 신호는 i-1월까지의 주식 총수익지수만 사용한다. 실제 금액 조정은 기존 운용
    규칙과 같이 직전 월이 분기 말이고 5%p 이상 이탈했을 때만 i월 시작에 적용한다.
    """
    if strategic_weights is None:
        result = missing_total_return_evidence()["market_overlay_history"]
        result["policy_guard"]["message"] = "위험등급의 기본비중이 있어야 시장 조정 규칙을 재생할 수 있어요."
        return result
    if (
        set(strategic_weights) != set(ASSET_CLASSES)
        or abs(sum(float(value) for value in strategic_weights.values()) - 100.0) > 1e-6
        or any(float(value) < 0 for value in strategic_weights.values())
    ):
        raise ValueError("strategic_weights 는 주식·채권·금·현금 합이 100인 비음수 비중이어야 해요.")

    regimes, signal_evidence_by_index, signal_basis = _historical_market_regimes(
        parsed_rows, signal_prices,
    )

    strategic = {asset: float(strategic_weights[asset]) for asset in ASSET_CLASSES}
    baseline_balances = {asset: strategic[asset] / 100 for asset in ASSET_CLASSES}
    overlay_balances = dict(baseline_balances)
    cost_baseline_balances = dict(baseline_balances)
    cost_overlay_balances = dict(overlay_balances)
    baseline_curve = [1.0]
    overlay_curve = [1.0]
    cost_baseline_curve = [1.0]
    cost_overlay_curve = [1.0]
    baseline_returns: list[float] = []
    overlay_returns: list[float] = []
    cost_baseline_returns: list[float] = []
    cost_overlay_returns: list[float] = []
    baseline_turnover = 0.0
    overlay_turnover = 0.0
    baseline_events = 0
    overlay_events = 0
    quarterly_decisions: list[dict[str, Any]] = []
    monthly_cost_multiplier = (1 - additional_annual_cost_pct / 100) ** (1 / 12)
    rebalance_cost_rate = rebalance_cost_bps / 10_000

    def rebalance_if_due(
        balances: dict[str, float], target: dict[str, float], due: bool,
    ) -> tuple[dict[str, float], float, bool]:
        total = sum(balances.values())
        current = {asset: balances[asset] / total * 100 for asset in ASSET_CLASSES}
        if not due or not any(
            abs(current[asset] - target[asset]) + 1e-9 >= threshold_pct
            for asset in ASSET_CLASSES
        ):
            return balances, 0.0, False
        turnover = sum(abs(current[asset] - target[asset]) for asset in ASSET_CLASSES) / 2
        return (
            {asset: total * target[asset] / 100 for asset in ASSET_CLASSES},
            turnover,
            True,
        )

    for index, (_, asset_returns) in enumerate(parsed_rows):
        previous_month_is_quarter_end = index > 0 and parsed_rows[index - 1][0][1] in {3, 6, 9, 12}
        overlay_target = {
            asset: strategic[asset] + REGIME_TILTS[regimes[index]][asset]
            for asset in ASSET_CLASSES
        }
        baseline_balances, turnover, rebalanced = rebalance_if_due(
            baseline_balances, strategic, previous_month_is_quarter_end,
        )
        baseline_turnover += turnover
        baseline_events += int(rebalanced)
        overlay_total_before_rebalance = sum(overlay_balances.values())
        overlay_current_before = {
            asset: overlay_balances[asset] / overlay_total_before_rebalance * 100
            for asset in ASSET_CLASSES
        }
        overlay_deviations = {
            asset: abs(overlay_current_before[asset] - overlay_target[asset])
            for asset in ASSET_CLASSES
        }
        threshold_triggered = any(
            deviation + 1e-9 >= threshold_pct
            for deviation in overlay_deviations.values()
        )
        overlay_balances, turnover, rebalanced = rebalance_if_due(
            overlay_balances, overlay_target, previous_month_is_quarter_end,
        )
        overlay_turnover += turnover
        overlay_events += int(rebalanced)
        if previous_month_is_quarter_end:
            applied_month_key = parsed_rows[index][0]
            cutoff_month_key = parsed_rows[index - 1][0]
            quarterly_decisions.append({
                "applied_month": (
                    f"{applied_month_key[0]:04d}-{applied_month_key[1]:02d}"
                ),
                "signal_cutoff_month": (
                    f"{cutoff_month_key[0]:04d}-{cutoff_month_key[1]:02d}"
                ),
                "signal_status": (
                    "evaluated" if signal_evidence_by_index[index]
                    else "warmup_neutral"
                ),
                "signal_evidence": signal_evidence_by_index[index],
                "regime": regimes[index],
                "current_weights_before": {
                    asset: round(overlay_current_before[asset], 6)
                    for asset in ASSET_CLASSES
                },
                "target_weights": {
                    asset: round(overlay_target[asset], 6)
                    for asset in ASSET_CLASSES
                },
                "max_deviation_pct": round(max(overlay_deviations.values()), 6),
                "threshold_pct": round(threshold_pct, 6),
                "threshold_triggered": threshold_triggered,
                "rebalanced": rebalanced,
                "turnover_pct": round(turnover, 6),
            })

        cost_baseline_before = sum(cost_baseline_balances.values())
        cost_overlay_before = sum(cost_overlay_balances.values())
        cost_baseline_balances, cost_baseline_turnover, _ = rebalance_if_due(
            cost_baseline_balances, strategic, previous_month_is_quarter_end,
        )
        cost_overlay_balances, cost_overlay_turnover, _ = rebalance_if_due(
            cost_overlay_balances, overlay_target, previous_month_is_quarter_end,
        )
        for asset in ASSET_CLASSES:
            cost_baseline_balances[asset] *= (
                1 - cost_baseline_turnover / 100 * rebalance_cost_rate
            )
            cost_overlay_balances[asset] *= (
                1 - cost_overlay_turnover / 100 * rebalance_cost_rate
            )

        baseline_before = sum(baseline_balances.values())
        overlay_before = sum(overlay_balances.values())
        for asset in ASSET_CLASSES:
            growth = 1 + asset_returns[asset] / 100
            baseline_balances[asset] *= growth
            overlay_balances[asset] *= growth
            cost_growth = growth * monthly_cost_multiplier
            cost_baseline_balances[asset] *= cost_growth
            cost_overlay_balances[asset] *= cost_growth
        baseline_after = sum(baseline_balances.values())
        overlay_after = sum(overlay_balances.values())
        cost_baseline_after = sum(cost_baseline_balances.values())
        cost_overlay_after = sum(cost_overlay_balances.values())
        if min(baseline_after, overlay_after, cost_baseline_after, cost_overlay_after) <= 0:
            raise ValueError("시장 조정 정책 재생 중 포트폴리오 가치가 0 이하가 됐어요.")
        baseline_returns.append(baseline_after / baseline_before - 1)
        overlay_returns.append(overlay_after / overlay_before - 1)
        cost_baseline_returns.append(cost_baseline_after / cost_baseline_before - 1)
        cost_overlay_returns.append(cost_overlay_after / cost_overlay_before - 1)
        baseline_curve.append(baseline_after)
        overlay_curve.append(overlay_after)
        cost_baseline_curve.append(cost_baseline_after)
        cost_overlay_curve.append(cost_overlay_after)

    baseline = _historical_curve_summary(
        baseline_curve, baseline_returns, baseline_turnover, baseline_events,
    )
    overlay = _historical_curve_summary(
        overlay_curve, overlay_returns, overlay_turnover, overlay_events,
    )
    cost_baseline = _historical_curve_summary(
        cost_baseline_curve, cost_baseline_returns, baseline_turnover, baseline_events,
    )
    cost_overlay = _historical_curve_summary(
        cost_overlay_curve, cost_overlay_returns, overlay_turnover, overlay_events,
    )
    observed_loss_amount = (
        int(round(investable_assets_krw * cost_overlay["max_drawdown_pct"] / 100))
        if investable_assets_krw > 0 else None
    )
    tolerance_exceeded = (
        tolerance_ceiling_pct is not None
        and cost_overlay["max_drawdown_pct"] > tolerance_ceiling_pct
    )
    budget_exceeded = (
        observed_loss_amount is not None
        and max_loss_budget_krw > 0
        and observed_loss_amount > max_loss_budget_krw
    )
    if evidence_status != "analyzed":
        guard_status = "insufficient_evidence"
        guard_message = "기간·통화 또는 최신성 기준이 부족해 동적 시장 조정을 큰 비중 판단에 사용하지 않아요."
    elif investable_assets_krw <= 0 or max_loss_budget_krw <= 0:
        guard_status = "needs_inputs"
        guard_message = "투자 가능 자산과 원화 손실예산이 있어야 동적 시장 조정의 낙폭을 비교할 수 있어요."
    elif tolerance_exceeded or budget_exceeded:
        reasons = []
        if tolerance_exceeded:
            reasons.append(
                f"비용 차감 동적 경로 최대낙폭 {cost_overlay['max_drawdown_pct']:.1f}%가 설문 범위 "
                f"{tolerance_ceiling_pct:.0f}%를 초과"
            )
        if budget_exceeded:
            reasons.append(
                f"비용 차감 동적 경로 평가손실 {observed_loss_amount:,}원이 손실예산 "
                f"{max_loss_budget_krw:,}원을 초과"
            )
        guard_status = "over_observed_limits"
        guard_message = ", ".join(reasons) + "했어요. 시장 조정 정책을 포함한 큰 비중 투입을 보류해요."
    else:
        guard_status = "within_observed_history"
        guard_message = (
            "입력한 추가 비용을 차감해 과거 순서대로 재생한 시장 조정 경로는 "
            "손실 기준 안이었어요. "
            "미래에도 같은 결과가 난다는 뜻은 아니에요."
        )

    cost_cagr_difference = cost_overlay["cagr_pct"] - cost_baseline["cagr_pct"]
    cost_drawdown_difference = (
        cost_overlay["max_drawdown_pct"] - cost_baseline["max_drawdown_pct"]
    )
    dominated_by_strategic = (
        cost_cagr_difference < -1e-9 and cost_drawdown_difference > 1e-9
    )
    if evidence_status != "analyzed":
        relative_guard_status = "insufficient_evidence"
        relative_guard_message = "충분한 총수익 자료가 있어야 기본비중과 시장 조정의 비용 후 상대 성과를 비교해요."
    elif dominated_by_strategic:
        relative_guard_status = "dominated_by_strategic"
        relative_guard_message = (
            f"비용 후 시장 조정 CAGR가 기본비중보다 {abs(cost_cagr_difference):.2f}%p 낮고 "
            f"최대낙폭은 {cost_drawdown_difference:.2f}%p 더 컸어요. 수익과 낙폭이 동시에 열위라 "
            "이 정책을 포함한 큰 비중 투입을 보류해요."
        )
    else:
        relative_guard_status = "tradeoff_or_better"
        relative_guard_message = (
            f"비용 후 기본비중 대비 CAGR 변화 {cost_cagr_difference:+.2f}%p, 최대낙폭 변화 "
            f"{cost_drawdown_difference:+.2f}%p로 두 지표가 동시에 열위는 아니었어요. "
            "상대 우월성이나 미래 재현을 입증한 것은 아니에요."
        )

    signal_warmup_months = (
        MARKET_TREND_LOOKBACK_MONTHS + MARKET_TREND_CONFIRMATION_MONTHS - 1
    )
    regime_months = {
        regime: sum(1 for value in regimes[signal_warmup_months:] if value == regime)
        for regime in ("risk_on", "neutral", "risk_off")
    }
    signal_description = (
        "별도 입력한 VT 월말 가격"
        if signal_basis == "vt_month_end_price"
        else "별도 VT 가격이 없어 대신 사용한 주식 총수익지수"
    )
    result = {
        "status": "evaluated" if evidence_status == "analyzed" else "limited",
        "observation_months": len(parsed_rows),
        "signal_observation_months": max(len(parsed_rows) - signal_warmup_months, 0),
        "data_from": f"{parsed_rows[0][0][0]:04d}-{parsed_rows[0][0][1]:02d}",
        "data_to": f"{parsed_rows[-1][0][0]:04d}-{parsed_rows[-1][0][1]:02d}",
        "signal_basis": signal_basis,
        "strategic": baseline,
        "dynamic_overlay": overlay,
        "difference": {
            "cagr_pct": round(overlay["cagr_pct"] - baseline["cagr_pct"], 4),
            "max_drawdown_pct": round(overlay["max_drawdown_pct"] - baseline["max_drawdown_pct"], 4),
            "annualized_volatility_pct": round(
                overlay["annualized_volatility_pct"] - baseline["annualized_volatility_pct"], 4,
            ),
            "turnover_pct": round(overlay["turnover_pct"] - baseline["turnover_pct"], 4),
        },
        "cost_assumptions": {
            "additional_annual_cost_pct": round(additional_annual_cost_pct, 4),
            "rebalance_cost_bps": round(rebalance_cost_bps, 4),
            "initial_allocation_cost_included": False,
        },
        "cost_stressed": {
            "strategic": cost_baseline,
            "dynamic_overlay": cost_overlay,
            "difference": {
                "cagr_pct": round(cost_overlay["cagr_pct"] - cost_baseline["cagr_pct"], 4),
                "max_drawdown_pct": round(
                    cost_overlay["max_drawdown_pct"] - cost_baseline["max_drawdown_pct"], 4,
                ),
                "annualized_volatility_pct": round(
                    cost_overlay["annualized_volatility_pct"]
                    - cost_baseline["annualized_volatility_pct"], 4,
                ),
                "turnover_pct": round(
                    cost_overlay["turnover_pct"] - cost_baseline["turnover_pct"], 4,
                ),
            },
        },
        "cost_impact": {
            "strategic_cagr_drag_pct": round(baseline["cagr_pct"] - cost_baseline["cagr_pct"], 4),
            "dynamic_cagr_drag_pct": round(overlay["cagr_pct"] - cost_overlay["cagr_pct"], 4),
            "dynamic_ending_value_reduction_pct": round(
                (overlay_curve[-1] - cost_overlay_curve[-1]) / overlay_curve[-1] * 100, 4,
            ),
        },
        "regime_months": regime_months,
        "quarterly_decisions": quarterly_decisions,
        "policy_guard": {
            "status": guard_status,
            "observed_loss_amount_krw": observed_loss_amount,
            "message": guard_message,
        },
        "relative_policy_guard": {
            "status": relative_guard_status,
            "dominated_by_strategic": dominated_by_strategic,
            "cost_stressed_cagr_difference_pct": round(cost_cagr_difference, 4),
            "cost_stressed_max_drawdown_difference_pct": round(
                cost_drawdown_difference, 4,
            ),
            "message": relative_guard_message,
        },
        "methodology_note": (
            f"{signal_description}를 직전 두 완료 월의 각 10개월 평균과 비교해 다음 달 신호를 만들고, "
            "실제 비중 변경은 직전 월이 분기 말이면서 목표에서 5%p 이상 벗어났을 때만 적용했어요. "
            f"자료에 이미 반영된 비용 외에 연 {additional_annual_cost_pct:.2f}%와 거래금액의 "
            f"{rebalance_cost_bps:.1f}bp를 추가 차감한 경로도 같이 계산했고, 최초 매수 비용과 세금은 "
            "포함하지 않았어요. 별도 VT 가격이 없는 계산 연습의 총수익지수 대체 신호는 실제 운용 "
            "신호와 다를 수 있어 큰 비중 근거로 쓰지 않아요. 이 비교로 조정 폭을 최적화하지 않으며 "
            "미래 성과를 보장하지 않아요."
        ),
    }
    if include_monthly_returns:
        result["_cost_stressed_dynamic_monthly_returns"] = cost_overlay_returns
    return result


def _analyze_forward_observation(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    strategic_weights: dict[str, float] | None,
    *,
    baseline_recorded_at: str | None,
    evidence_status: str,
    latest_completed_month: str,
    data_lag_months: int,
    signal_prices: list[float] | None,
    investable_assets_krw: int,
    max_loss_budget_krw: int,
    tolerance_ceiling_pct: float | None,
    threshold_pct: float,
    additional_annual_cost_pct: float,
    rebalance_cost_bps: float,
    minimum_months: int = MIN_FORWARD_OBSERVATION_MONTHS,
) -> dict[str, Any]:
    """현재 정책을 시작한 뒤 새로 완료된 월만 분리해 전진 경로를 재생한다."""
    if minimum_months < 1:
        raise ValueError("minimum_months 는 1 이상이어야 해요.")
    if data_lag_months < 0:
        raise ValueError("data_lag_months 는 0 이상이어야 해요.")

    methodology_note = (
        "현재 운용정책을 기록한 달의 다음 완료월부터만 별도 관찰했어요. 관찰 첫 달은 당시 "
        "목표비중에서 시작하고, 그 뒤에는 같은 VT 10개월선·분기·5%p·비용 규칙을 고정해 "
        "재생해요. 이 구간도 실제 계좌 수익률이 아닌 정책 모형이고, 미래 재현이나 수익을 "
        "보장하지 않아요."
    )

    def empty_result(
        status: str,
        guard_status: str,
        message: str,
        *,
        baseline: str | None,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "meets_large_allocation_standard": False,
            "baseline_recorded_at": baseline,
            "latest_completed_month": latest_completed_month,
            "data_lag_months": data_lag_months,
            "period_from": None,
            "period_to": None,
            "observation_months": 0,
            "minimum_months": minimum_months,
            "signal_basis": (
                "vt_month_end_price" if signal_prices is not None else "unavailable"
            ),
            "strategic": None,
            "dynamic_overlay": None,
            "difference": None,
            "policy_guard": {
                "status": guard_status,
                "observed_loss_amount_krw": None,
                "dominated_by_strategic": None,
                "message": message,
            },
            "methodology_note": methodology_note,
        }

    if not baseline_recorded_at:
        return empty_result(
            "baseline_needed",
            "baseline_needed",
            "현재 운용정책의 시작 기준점을 먼저 기록하세요. 그 다음 완료월부터 새 결과를 모아요.",
            baseline=None,
        )
    try:
        baseline_day = date.fromisoformat(str(baseline_recorded_at)[:10])
    except ValueError as exc:
        raise ValueError("정책 시작 기준점 날짜 형식이 올바르지 않아요.") from exc
    baseline_label = baseline_day.isoformat()
    if evidence_status != "analyzed" or strategic_weights is None or signal_prices is None:
        return empty_result(
            "insufficient_evidence",
            "insufficient_evidence",
            "최신 KRW 총수익 자료와 실제 VT 월말 가격 신호가 있어야 전진 관찰을 계산할 수 있어요.",
            baseline=baseline_label,
        )

    regimes, _, signal_basis = _historical_market_regimes(parsed_rows, signal_prices)
    baseline_month = (baseline_day.year, baseline_day.month)
    forward_indices = [
        index for index, (month_key, _) in enumerate(parsed_rows)
        if month_key > baseline_month
    ]
    if not forward_indices:
        return empty_result(
            "collecting",
            "collecting",
            f"정책 기준점({baseline_label}) 뒤에 새로 완료된 총수익 월이 아직 없어요.",
            baseline=baseline_label,
        )

    strategic = {asset: float(strategic_weights[asset]) for asset in ASSET_CLASSES}
    monthly_cost_multiplier = (1 - additional_annual_cost_pct / 100) ** (1 / 12)
    rebalance_cost_rate = rebalance_cost_bps / 10_000

    def simulate(dynamic: bool) -> dict[str, Any]:
        first_index = forward_indices[0]
        first_target = {
            asset: strategic[asset] + (
                REGIME_TILTS[regimes[first_index]][asset] if dynamic else 0
            )
            for asset in ASSET_CLASSES
        }
        balances = {asset: first_target[asset] / 100 for asset in ASSET_CLASSES}
        curve = [1.0]
        returns: list[float] = []
        turnover_total = 0.0
        rebalance_events = 0
        for offset, index in enumerate(forward_indices):
            target = {
                asset: strategic[asset] + (
                    REGIME_TILTS[regimes[index]][asset] if dynamic else 0
                )
                for asset in ASSET_CLASSES
            }
            before = sum(balances.values())
            if offset > 0 and parsed_rows[index - 1][0][1] in {3, 6, 9, 12}:
                current = {
                    asset: balances[asset] / before * 100 for asset in ASSET_CLASSES
                }
                if any(
                    abs(current[asset] - target[asset]) + 1e-9 >= threshold_pct
                    for asset in ASSET_CLASSES
                ):
                    turnover = sum(
                        abs(current[asset] - target[asset]) for asset in ASSET_CLASSES
                    ) / 2
                    balances = {
                        asset: before * target[asset] / 100 for asset in ASSET_CLASSES
                    }
                    cost_multiplier = 1 - turnover / 100 * rebalance_cost_rate
                    balances = {
                        asset: value * cost_multiplier for asset, value in balances.items()
                    }
                    turnover_total += turnover
                    rebalance_events += 1
            asset_returns = parsed_rows[index][1]
            for asset in ASSET_CLASSES:
                balances[asset] *= (
                    (1 + asset_returns[asset] / 100) * monthly_cost_multiplier
                )
            after = sum(balances.values())
            if after <= 0:
                raise ValueError("전진 관찰 재생 중 포트폴리오 가치가 0 이하가 됐어요.")
            returns.append(after / before - 1)
            curve.append(curve[-1] * (after / before))
        return _historical_curve_summary(
            curve, returns, turnover_total, rebalance_events,
        )

    strategic_summary = simulate(False)
    dynamic_summary = simulate(True)
    observed_loss_amount = (
        int(round(investable_assets_krw * dynamic_summary["max_drawdown_pct"] / 100))
        if investable_assets_krw > 0 else None
    )
    tolerance_exceeded = (
        tolerance_ceiling_pct is not None
        and dynamic_summary["max_drawdown_pct"] > tolerance_ceiling_pct
    )
    budget_exceeded = (
        observed_loss_amount is not None
        and max_loss_budget_krw > 0
        and observed_loss_amount > max_loss_budget_krw
    )
    dominated = (
        dynamic_summary["total_return_pct"] < strategic_summary["total_return_pct"] - 1e-9
        and dynamic_summary["max_drawdown_pct"] > strategic_summary["max_drawdown_pct"] + 1e-9
    )
    observation_months = len(forward_indices)
    first_key = parsed_rows[forward_indices[0]][0]
    last_key = parsed_rows[forward_indices[-1]][0]

    if tolerance_exceeded or budget_exceeded:
        reasons = []
        if tolerance_exceeded:
            reasons.append(
                f"전진 관찰 최대낙폭 {dynamic_summary['max_drawdown_pct']:.1f}%가 설문 범위 "
                f"{tolerance_ceiling_pct:.0f}%를 초과"
            )
        if budget_exceeded:
            reasons.append(
                f"전진 관찰 평가손실 {observed_loss_amount:,}원이 손실예산 "
                f"{max_loss_budget_krw:,}원을 초과"
            )
        guard_status = "over_forward_limits"
        message = ", ".join(reasons) + "했어요. 관찰기간이 짧더라도 신규 큰 비중 투입을 보류해요."
        meets_standard = False
    elif data_lag_months > 0:
        guard_status = "stale_forward_data"
        message = (
            f"전진 관찰 자료가 {last_key[0]:04d}-{last_key[1]:02d}에서 끝나 최신 완료월 "
            f"{latest_completed_month}보다 {data_lag_months}개월 늦어요. 최근 채권·금·현금 "
            "수익까지 추가하기 전에는 큰 비중 투입 근거로 사용하지 않아요."
        )
        meets_standard = False
    elif observation_months < minimum_months:
        guard_status = "collecting"
        message = (
            f"정책 이후 전진 관찰이 {observation_months}개월이에요. 최소 {minimum_months}개 "
            "완료월이 쌓일 때까지 큰 비중 투입보다 기존 계획을 관찰하세요."
        )
        meets_standard = False
    elif dominated:
        guard_status = "dominated_by_strategic"
        message = (
            "전진 관찰에서 시장 조정 경로가 기본비중보다 누적수익은 낮고 최대낙폭은 더 컸어요. "
            "한 구간만으로 정책 실패를 확정하지 않지만 큰 비중 투입 근거로는 사용하지 않아요."
        )
        meets_standard = False
    else:
        guard_status = "within_forward_limits"
        message = (
            f"정책 뒤 {observation_months}개 완료월에서 비용 후 최대낙폭과 원화 손실이 입력 기준 "
            "안이었고, 기본비중보다 수익·낙폭이 동시에 열위는 아니었어요. 미래 안전 판정은 아니에요."
        )
        meets_standard = True

    return {
        "status": (
            "stale" if data_lag_months > 0
            else "evaluated" if observation_months >= minimum_months
            else "collecting"
        ),
        "meets_large_allocation_standard": meets_standard,
        "baseline_recorded_at": baseline_label,
        "latest_completed_month": latest_completed_month,
        "data_lag_months": data_lag_months,
        "period_from": f"{first_key[0]:04d}-{first_key[1]:02d}",
        "period_to": f"{last_key[0]:04d}-{last_key[1]:02d}",
        "observation_months": observation_months,
        "minimum_months": minimum_months,
        "signal_basis": signal_basis,
        "strategic": strategic_summary,
        "dynamic_overlay": dynamic_summary,
        "difference": {
            "total_return_pct": round(
                dynamic_summary["total_return_pct"] - strategic_summary["total_return_pct"], 4,
            ),
            "max_drawdown_pct": round(
                dynamic_summary["max_drawdown_pct"] - strategic_summary["max_drawdown_pct"], 4,
            ),
        },
        "policy_guard": {
            "status": guard_status,
            "observed_loss_amount_krw": observed_loss_amount,
            "dominated_by_strategic": dominated,
            "message": message,
        },
        "methodology_note": methodology_note,
    }


def _analyze_resampled_path_uncertainty(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    strategic_weights: dict[str, float] | None,
    *,
    evidence_status: str,
    stress_coverage_status: str,
    investable_assets_krw: int,
    max_loss_budget_krw: int,
    tolerance_ceiling_pct: float | None,
    threshold_pct: float,
    additional_annual_cost_pct: float,
    rebalance_cost_bps: float,
    signal_prices: list[float] | None,
    goal_target_krw: int,
    goal_monthly_contribution_krw: int,
    goal_horizon_months: int,
) -> dict[str, Any]:
    """12개월 동시 자산 블록을 복원 추출해 월 순서 민감도를 본다."""
    goal_guard_common = {
        "target_amount_krw": goal_target_krw,
        "starting_amount_krw": investable_assets_krw,
        "monthly_contribution_krw": goal_monthly_contribution_krw,
        "goal_horizon_months": goal_horizon_months,
        "threshold_percentile": PATH_RESAMPLE_GOAL_PERCENTILE,
        "target_hit_paths": 0,
        "target_hit_paths_pct": None,
        "p10_final_amount_krw": None,
        "median_final_amount_krw": None,
        "worst_final_amount_krw": None,
        "worst_shortfall_krw": None,
    }
    if strategic_weights is None:
        result = missing_total_return_evidence()["path_uncertainty"]
        result["horizon_months"] = len(parsed_rows)
        result["signal_basis"] = (
            "vt_month_end_price" if signal_prices is not None
            else "equity_total_return_fallback"
        )
        result["policy_guard"]["message"] = "위험등급의 기본비중이 있어야 경로 순서 민감도를 계산할 수 있어요."
        result["relative_policy_guard"]["message"] = "위험등급의 기본비중이 있어야 시장 조정의 상대 열위를 계산할 수 있어요."
        result["goal_guard"] = {
            **goal_guard_common,
            "status": "unavailable",
            "message": "위험등급의 기본비중이 있어야 재표본 목표 경로를 계산할 수 있어요.",
        }
        return result
    if evidence_status != "analyzed" or stress_coverage_status != "sufficient":
        result = missing_total_return_evidence()["path_uncertainty"]
        result.update({"status": "insufficient_evidence", "horizon_months": len(parsed_rows)})
        result["signal_basis"] = (
            "vt_month_end_price" if signal_prices is not None
            else "equity_total_return_fallback"
        )
        result["policy_guard"].update({
            "status": "insufficient_evidence",
            "message": (
                "120개월 이상의 최신 KRW 자료와 하락·분산 실패 구간이 모두 "
                "확인돼야 합성 경로 순서 진단을 큰 비중 근거로 사용해요."
            ),
        })
        result["relative_policy_guard"].update({
            "status": "insufficient_evidence",
            "message": "충분한 하락 구간이 있는 자료가 있어야 재표본 상대 열위를 큰 비중 근거로 사용해요.",
        })
        result["goal_guard"] = {
            **goal_guard_common,
            "status": "insufficient_evidence",
            "message": "충분한 관측자료가 있어야 재표본 경로의 목표 종료금액을 검사할 수 있어요.",
        }
        return result

    if goal_target_krw <= 0 or goal_horizon_months <= 0:
        goal_setup_status = "setup_needed"
        goal_setup_message = "목표금액과 투자기간을 입력해야 재표본 목표 경로를 검사할 수 있어요."
        goal_can_evaluate = False
    elif len(parsed_rows) < goal_horizon_months:
        goal_setup_status = "insufficient_horizon"
        goal_setup_message = (
            f"목표기간 {goal_horizon_months}개월보다 관측자료 {len(parsed_rows)}개월이 짧아 "
            "재표본 목표 경로를 계산하지 않았어요."
        )
        goal_can_evaluate = False
    else:
        goal_setup_status = "evaluated"
        goal_setup_message = ""
        goal_can_evaluate = True

    rng = random.Random(PATH_RESAMPLE_SEED)
    block_months = min(PATH_RESAMPLE_BLOCK_MONTHS, len(parsed_rows))
    start_month = parsed_rows[0][0]
    signal_returns: list[float] | None = None
    if signal_prices is not None:
        if len(signal_prices) != len(parsed_rows):
            raise ValueError("VT 월말 가격 신호와 총수익 자료의 월 개수가 같아야 해요.")
        signal_returns = [0.0]
        signal_returns.extend(
            float(signal_prices[index]) / float(signal_prices[index - 1]) - 1
            for index in range(1, len(signal_prices))
        )
    dynamic_cagrs: list[float] = []
    strategic_cagrs: list[float] = []
    dynamic_drawdowns: list[float] = []
    strategic_drawdowns: list[float] = []
    dynamic_worst_12m: list[float] = []
    goal_final_amounts: list[float] = []
    combined_limit_breaches = 0

    for _ in range(PATH_RESAMPLE_COUNT):
        sampled_returns: list[dict[str, float]] = []
        sampled_signal_returns: list[float] = []
        while len(sampled_returns) < len(parsed_rows):
            block_start = rng.randrange(0, len(parsed_rows) - block_months + 1)
            sampled_returns.extend(
                dict(asset_returns)
                for _, asset_returns in parsed_rows[block_start:block_start + block_months]
            )
            if signal_returns is not None:
                sampled_signal_returns.extend(
                    signal_returns[block_start:block_start + block_months]
                )
        sampled_returns = sampled_returns[:len(parsed_rows)]
        sampled_signal_returns = sampled_signal_returns[:len(parsed_rows)]
        synthetic_rows: list[tuple[tuple[int, int], dict[str, float]]] = []
        month_key = start_month
        for asset_returns in sampled_returns:
            synthetic_rows.append((month_key, asset_returns))
            month_key = _next_month_key(month_key)
        synthetic_signal_prices: list[float] | None = None
        if signal_returns is not None:
            synthetic_signal_prices = []
            signal_value = 100.0
            for signal_return in sampled_signal_returns:
                signal_value *= 1 + signal_return
                synthetic_signal_prices.append(signal_value)

        replay = _evaluate_total_return_market_overlay(
            synthetic_rows,
            strategic_weights,
            evidence_status="analyzed",
            investable_assets_krw=investable_assets_krw,
            max_loss_budget_krw=max_loss_budget_krw,
            tolerance_ceiling_pct=tolerance_ceiling_pct,
            threshold_pct=threshold_pct,
            additional_annual_cost_pct=additional_annual_cost_pct,
            rebalance_cost_bps=rebalance_cost_bps,
            signal_prices=synthetic_signal_prices,
            include_monthly_returns=goal_can_evaluate,
        )
        dynamic = replay["cost_stressed"]["dynamic_overlay"]
        strategic = replay["cost_stressed"]["strategic"]
        dynamic_cagrs.append(dynamic["cagr_pct"])
        strategic_cagrs.append(strategic["cagr_pct"])
        dynamic_drawdowns.append(dynamic["max_drawdown_pct"])
        strategic_drawdowns.append(strategic["max_drawdown_pct"])
        dynamic_worst_12m.append(dynamic["worst_12m_pct"])
        loss_amount = investable_assets_krw * dynamic["max_drawdown_pct"] / 100
        budget_exceeded = max_loss_budget_krw > 0 and loss_amount > max_loss_budget_krw
        tolerance_exceeded = (
            tolerance_ceiling_pct is not None
            and dynamic["max_drawdown_pct"] > tolerance_ceiling_pct
        )
        combined_limit_breaches += int(budget_exceeded or tolerance_exceeded)
        if goal_can_evaluate:
            goal_value = float(investable_assets_krw)
            dynamic_monthly_returns = replay["_cost_stressed_dynamic_monthly_returns"]
            for monthly_return in dynamic_monthly_returns[:goal_horizon_months]:
                goal_value *= 1 + monthly_return
                goal_value += goal_monthly_contribution_krw
            goal_final_amounts.append(goal_value)

    p90_drawdown = _percentile(dynamic_drawdowns, PATH_RESAMPLE_MDD_PERCENTILE)
    p90_loss_amount = (
        int(round(investable_assets_krw * p90_drawdown / 100))
        if investable_assets_krw > 0 else None
    )
    p90_tolerance_exceeded = (
        tolerance_ceiling_pct is not None and p90_drawdown > tolerance_ceiling_pct
    )
    p90_budget_exceeded = (
        p90_loss_amount is not None
        and max_loss_budget_krw > 0
        and p90_loss_amount > max_loss_budget_krw
    )
    if investable_assets_krw <= 0 or max_loss_budget_krw <= 0:
        guard_status = "needs_inputs"
        guard_message = "투자 가능 자산과 원화 손실예산이 있어야 합성 경로의 하위 위험을 비교할 수 있어요."
    elif p90_tolerance_exceeded or p90_budget_exceeded:
        reasons = []
        if p90_tolerance_exceeded:
            reasons.append(
                f"재표본 경로 MDD 90백분위 {p90_drawdown:.1f}%가 설문 범위 "
                f"{tolerance_ceiling_pct:.0f}%를 초과"
            )
        if p90_budget_exceeded:
            reasons.append(
                f"90백분위 평가손실 {p90_loss_amount:,}원이 손실예산 "
                f"{max_loss_budget_krw:,}원을 초과"
            )
        guard_status = "over_resampled_limits"
        guard_message = ", ".join(reasons) + "했어요. 큰 비중 투입 검토를 보류해요."
    else:
        guard_status = "within_resampled_range"
        guard_message = (
            f"고정 재표본 {PATH_RESAMPLE_COUNT}개 경로의 MDD 90백분위는 입력한 손실 기준 안이었어요. "
            "나머지 경로나 미래 손실의 한계를 보장하지 않아요."
        )

    negative_cagr_paths = sum(1 for value in dynamic_cagrs if value < 0)
    underperformed_paths = sum(
        1 for dynamic, strategic in zip(dynamic_cagrs, strategic_cagrs)
        if dynamic < strategic
    )
    worse_drawdown_paths = sum(
        1 for dynamic, strategic in zip(dynamic_drawdowns, strategic_drawdowns)
        if dynamic > strategic
    )
    dominated_paths = sum(
        1
        for dynamic_cagr, strategic_cagr, dynamic_drawdown, strategic_drawdown
        in zip(dynamic_cagrs, strategic_cagrs, dynamic_drawdowns, strategic_drawdowns)
        if dynamic_cagr < strategic_cagr and dynamic_drawdown > strategic_drawdown
    )
    dominated_paths_pct = dominated_paths / PATH_RESAMPLE_COUNT * 100
    if dominated_paths_pct + 1e-9 >= PATH_DOMINANCE_BLOCK_PCT:
        relative_guard_status = "dominated_across_resamples"
        relative_guard_message = (
            f"비용 후 시장 조정이 재표본 경로의 {dominated_paths_pct:.1f}%에서 기본비중보다 "
            "CAGR가 낮고 최대낙폭도 컸어요. 절반 이상 동시 열위라 이 정책을 포함한 큰 비중 "
            "투입을 보류해요."
        )
    else:
        relative_guard_status = "not_dominated_across_resamples"
        relative_guard_message = (
            f"비용 후 수익·최대낙폭이 동시에 기본비중보다 열위인 재표본 경로는 "
            f"{dominated_paths}/{PATH_RESAMPLE_COUNT}개({dominated_paths_pct:.1f}%)였어요. "
            "절반 미만이라는 제품 문턱일 뿐 상대 우월성이나 미래 재현을 입증하지 않아요."
        )
    if goal_can_evaluate:
        target_hit_paths = sum(
            1 for value in goal_final_amounts if value >= goal_target_krw
        )
        p10_goal_final = int(round(_percentile(
            goal_final_amounts, PATH_RESAMPLE_GOAL_PERCENTILE,
        )))
        median_goal_final = int(round(median(goal_final_amounts)))
        worst_goal_final = int(round(min(goal_final_amounts)))
        goal_threshold_passed = p10_goal_final >= goal_target_krw
        goal_guard_status = (
            "within_resampled_goal" if goal_threshold_passed
            else "below_resampled_goal"
        )
        if goal_threshold_passed:
            goal_guard_message = (
                f"비용 차감 재표본 종료금액 하위 {PATH_RESAMPLE_GOAL_PERCENTILE}% 값 "
                f"{p10_goal_final:,}원이 목표 {goal_target_krw:,}원 이상이었어요. "
                "고정 합성경로에 둔 제품 문턱이며 미래 달성확률이나 보장이 아니에요."
            )
        else:
            goal_guard_message = (
                f"비용 차감 재표본 종료금액 하위 {PATH_RESAMPLE_GOAL_PERCENTILE}% 값 "
                f"{p10_goal_final:,}원이 목표 {goal_target_krw:,}원보다 낮아요. "
                "위험을 높이기보다 적립금·기간·목표금액을 먼저 조정하세요."
            )
        goal_guard = {
            **goal_guard_common,
            "status": goal_guard_status,
            "target_hit_paths": target_hit_paths,
            "target_hit_paths_pct": round(
                target_hit_paths / PATH_RESAMPLE_COUNT * 100, 4,
            ),
            "p10_final_amount_krw": p10_goal_final,
            "median_final_amount_krw": median_goal_final,
            "worst_final_amount_krw": worst_goal_final,
            "worst_shortfall_krw": max(goal_target_krw - worst_goal_final, 0),
            "message": goal_guard_message,
        }
    else:
        goal_guard = {
            **goal_guard_common,
            "status": goal_setup_status,
            "message": goal_setup_message,
        }
    return {
        "status": "evaluated",
        "path_count": PATH_RESAMPLE_COUNT,
        "block_months": block_months,
        "horizon_months": len(parsed_rows),
        "seed": PATH_RESAMPLE_SEED,
        "signal_basis": (
            "vt_month_end_price" if signal_prices is not None
            else "equity_total_return_fallback"
        ),
        "dynamic_cost_stressed": {
            "cagr_pct": {
                "p10": round(_percentile(dynamic_cagrs, 10), 4),
                "median": round(_percentile(dynamic_cagrs, 50), 4),
                "p90": round(_percentile(dynamic_cagrs, 90), 4),
            },
            "max_drawdown_pct": {
                "median": round(_percentile(dynamic_drawdowns, 50), 4),
                "p90": round(p90_drawdown, 4),
                "worst": round(max(dynamic_drawdowns), 4),
            },
            "worst_12m_pct": {
                "p10": round(_percentile(dynamic_worst_12m, 10), 4),
                "median": round(_percentile(dynamic_worst_12m, 50), 4),
            },
            "negative_cagr_paths": negative_cagr_paths,
            "negative_cagr_paths_pct": round(
                negative_cagr_paths / PATH_RESAMPLE_COUNT * 100, 4,
            ),
            "combined_limit_breach_paths": combined_limit_breaches,
            "combined_limit_breach_paths_pct": round(
                combined_limit_breaches / PATH_RESAMPLE_COUNT * 100, 4,
            ),
        },
        "comparison": {
            "dynamic_underperformed_strategic_paths": underperformed_paths,
            "dynamic_underperformed_strategic_paths_pct": round(
                underperformed_paths / PATH_RESAMPLE_COUNT * 100, 4,
            ),
            "dynamic_worse_drawdown_paths": worse_drawdown_paths,
            "dynamic_worse_drawdown_paths_pct": round(
                worse_drawdown_paths / PATH_RESAMPLE_COUNT * 100, 4,
            ),
            "dynamic_dominated_paths": dominated_paths,
            "dynamic_dominated_paths_pct": round(dominated_paths_pct, 4),
            "median_cagr_difference_pct": round(
                _percentile(dynamic_cagrs, 50) - _percentile(strategic_cagrs, 50), 4,
            ),
            "p90_max_drawdown_difference_pct": round(
                _percentile(dynamic_drawdowns, 90)
                - _percentile(strategic_drawdowns, 90), 4,
            ),
        },
        "policy_guard": {
            "status": guard_status,
            "p90_observed_loss_amount_krw": p90_loss_amount,
            "message": guard_message,
        },
        "relative_policy_guard": {
            "status": relative_guard_status,
            "dominance_limit_pct": PATH_DOMINANCE_BLOCK_PCT,
            "message": relative_guard_message,
        },
        "goal_guard": goal_guard,
        "methodology_note": (
            f"원본의 주식·채권·금·현금 동시 월수익률을 {block_months}개월 블록으로 묶어 복원 추출한 "
            f"고정 난수시드 {PATH_RESAMPLE_SEED}의 {PATH_RESAMPLE_COUNT}개 합성 경로예요. 블록 안의 순서와 "
            "자산군 간 동시 움직임은 보존하지만 블록 경계는 실제 역사와 다를 수 있어요. "
            f"MDD {PATH_RESAMPLE_MDD_PERCENTILE}백분위는 평가용 제품 문턱이지 미래 손실 상한·발생확률·"
            f"수익 보장이 아니며, 비용 후 CAGR와 최대낙폭이 동시에 기본비중보다 나쁜 경로가 "
            f"{PATH_DOMINANCE_BLOCK_PCT:.0f}% 이상인지도 별도 제품 문턱으로 봐요. 이 결과로 블록 "
            f"길이·비중·시장 조정 폭을 최적화하지 않아요. 목표 경로는 같은 비용 후 동적 월수익에 "
            f"초기금과 월말 적립금을 적용하고 종료금액 하위 {PATH_RESAMPLE_GOAL_PERCENTILE}%를 보지만, "
            "적립금 자체의 매수비용·세금은 포함하지 않았고 경로 수 대비 목표 도달 개수를 "
            "달성확률로 해석하지 않아요."
        ),
    }


def _analyze_historical_goal_paths(
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]],
    target_weights: dict[str, float],
    *,
    return_currency: str,
    starting_amount_krw: int,
    monthly_contribution_krw: int,
    target_amount_krw: int,
    horizon_months: int,
    threshold_pct: float,
    minimum_windows: int,
) -> dict[str, Any]:
    """같은 목표 계획을 서로 다른 과거 시작월에 놓아 목표 미달 경로를 드러낸다."""
    common = {
        "goal_target_krw": target_amount_krw,
        "starting_amount_krw": starting_amount_krw,
        "monthly_contribution_krw": monthly_contribution_krw,
        "goal_horizon_months": horizon_months,
        "available_months": len(parsed_rows),
        "minimum_windows": minimum_windows,
        "window_count": 0,
        "target_hit_windows": 0,
        "missed_windows": 0,
        "target_hit_windows_pct": None,
        "all_observed_paths_hit": False,
        "cost_stress_annual_pct": GOAL_COST_STRESS_PCT,
        "cost_stress_target_hit_windows": 0,
        "cost_stress_missed_windows": 0,
        "cost_stress_worst_final_amount_krw": None,
        "max_annual_cost_drag_pct": None,
        "cost_headroom_capped": False,
        "cost_headroom_passed": False,
        "worst_final_amount_krw": None,
        "p10_final_amount_krw": None,
        "median_final_amount_krw": None,
        "best_final_amount_krw": None,
        "worst_shortfall_krw": None,
        "first_window_from": None,
        "first_window_to": None,
        "last_window_from": None,
        "last_window_to": None,
        "methodology_note": (
            "각 과거 시작월에 같은 초기금·월말 적립금·검증비중을 적용하고, 부족 자산군 우선 적립과 "
            "분기 5%p 리밸런싱을 가정한 명목 원화 경로예요. 서로 겹치는 경로는 독립 표본이 아니며 "
            "입력 또는 사전 환산된 명목 목표 외에 경로별 실제 물가 변동은 반영하지 않았고, "
            "세금·거래비용·과거 시점별 시장 조정 신호도 제외했어요. 연 1%는 실제 비용 추정치가 "
            "아니라 저장된 "
            "총수익률에서 매년 추가로 차감하는 제품 내부의 지속비용 충격이에요. 관측 비용 여유와 "
            "도달률은 미래 달성확률이나 수익 보장이 아니고, 미달 시 위험등급 상향보다 "
            "적립금·기간·목표금액과 실제 상품 비용을 먼저 조정해야 해요."
        ),
    }
    if target_amount_krw <= 0 or horizon_months <= 0:
        return {
            **common,
            "status": "setup_needed",
            "message": "목표금액과 투자기간을 정해야 과거 시작월별 목표 경로를 검사할 수 있어요.",
        }
    if return_currency != "KRW":
        return {
            **common,
            "status": "currency_mismatch",
            "message": "USD 수익률은 원화 목표금액과 직접 비교하지 않아요. 환율을 포함한 KRW 총수익 자료가 필요해요.",
        }
    available_windows = len(parsed_rows) - horizon_months + 1
    if available_windows <= 0:
        return {
            **common,
            "status": "insufficient_horizon",
            "message": (
                f"목표기간 {horizon_months}개월 전체를 포함한 과거 경로가 없어요. "
                f"현재 자료는 {len(parsed_rows)}개월이에요."
            ),
        }

    def simulate(annual_cost_drag_pct: float) -> list[float]:
        annual_keep_rate = 1 - annual_cost_drag_pct / 100
        monthly_cost_multiplier = annual_keep_rate ** (1 / 12)
        final_amounts: list[float] = []
        for start_index in range(available_windows):
            balances = {
                asset: starting_amount_krw * target_weights[asset] / 100
                for asset in ASSET_CLASSES
            }
            for month_key, asset_returns in parsed_rows[start_index:start_index + horizon_months]:
                for asset in ASSET_CLASSES:
                    balances[asset] *= (
                        (1 + asset_returns[asset] / 100) * monthly_cost_multiplier
                    )

                if monthly_contribution_krw > 0:
                    total_after_contribution = sum(balances.values()) + monthly_contribution_krw
                    deficits = {
                        asset: max(
                            total_after_contribution * target_weights[asset] / 100 - balances[asset],
                            0.0,
                        )
                        for asset in ASSET_CLASSES
                    }
                    total_deficit = sum(deficits.values())
                    allocation_basis = (
                        deficits if total_deficit > 0 else
                        {asset: target_weights[asset] for asset in ASSET_CLASSES}
                    )
                    basis_total = sum(allocation_basis.values())
                    for asset in ASSET_CLASSES:
                        balances[asset] += (
                            monthly_contribution_krw * allocation_basis[asset] / basis_total
                        )

                total = sum(balances.values())
                current_weights = {
                    asset: balances[asset] / total * 100 if total > 0 else target_weights[asset]
                    for asset in ASSET_CLASSES
                }
                if month_key[1] in {3, 6, 9, 12} and any(
                    abs(current_weights[asset] - target_weights[asset]) + 1e-9 >= threshold_pct
                    for asset in ASSET_CLASSES
                ):
                    balances = {
                        asset: total * target_weights[asset] / 100
                        for asset in ASSET_CLASSES
                    }
            final_amounts.append(sum(balances.values()))
        return final_amounts

    final_amounts = simulate(0.0)

    hit_windows = sum(1 for value in final_amounts if value >= target_amount_krw)
    missed_windows = len(final_amounts) - hit_windows
    rounded_finals = [int(round(value)) for value in final_amounts]
    status = "evaluated" if len(final_amounts) >= minimum_windows else "few_windows"
    cost_stress_finals: list[float] = []
    cost_stress_hit_windows = 0
    cost_stress_missed_windows = 0
    cost_stress_worst_final: int | None = None
    max_annual_cost_drag: float | None = None
    cost_headroom_capped = False
    cost_headroom_passed = False
    if status == "evaluated":
        cost_stress_finals = simulate(GOAL_COST_STRESS_PCT)
        cost_stress_hit_windows = sum(
            1 for value in cost_stress_finals if value >= target_amount_krw
        )
        cost_stress_missed_windows = len(cost_stress_finals) - cost_stress_hit_windows
        cost_stress_worst_final = int(round(min(cost_stress_finals)))
        cost_headroom_passed = cost_stress_missed_windows == 0
        if missed_windows:
            max_annual_cost_drag = 0.0
        else:
            low_drag = 0.0
            high_drag = GOAL_COST_HEADROOM_CAP_PCT
            if min(simulate(high_drag)) >= target_amount_krw:
                max_annual_cost_drag = high_drag
                cost_headroom_capped = True
            else:
                for _ in range(36):
                    midpoint = (low_drag + high_drag) / 2
                    if min(simulate(midpoint)) >= target_amount_krw:
                        low_drag = midpoint
                    else:
                        high_drag = midpoint
                max_annual_cost_drag = low_drag
    if status == "few_windows":
        message = (
            f"목표기간 전체 경로가 {len(final_amounts)}개뿐이에요. 큰 비중 검토에는 서로 다른 "
            f"시작월 경로가 최소 {minimum_windows}개 필요해요."
        )
    elif missed_windows:
        message = (
            f"과거 시작월 {len(final_amounts)}개 중 {missed_windows}개에서 목표금액에 미달했어요. "
            "위험을 높이기보다 적립금·기간·목표금액을 먼저 다시 정하세요."
        )
    elif cost_stress_missed_windows:
        message = (
            f"비용 차감 전에는 {len(final_amounts)}개 경로가 모두 목표에 도달했지만, 저장된 총수익률에서 "
            f"연 {GOAL_COST_STRESS_PCT:.0f}%를 추가 차감하면 {cost_stress_missed_windows}개가 미달해요. "
            "큰 비중 투입보다 실제 상품 비용과 적립 계획을 먼저 다시 확인하세요."
        )
    else:
        message = (
            f"과거 시작월 {len(final_amounts)}개는 연 {GOAL_COST_STRESS_PCT:.0f}% 추가 지속비용 충격에서도 "
            "모두 목표금액에 도달했어요. 겹치는 과거 경로일 뿐 미래 달성확률이나 보장은 아니에요."
        )
    first_end = horizon_months - 1
    last_start = len(parsed_rows) - horizon_months
    return {
        **common,
        "status": status,
        "window_count": len(final_amounts),
        "target_hit_windows": hit_windows,
        "missed_windows": missed_windows,
        "target_hit_windows_pct": round(hit_windows / len(final_amounts) * 100, 4),
        "all_observed_paths_hit": missed_windows == 0,
        "cost_stress_target_hit_windows": cost_stress_hit_windows,
        "cost_stress_missed_windows": cost_stress_missed_windows,
        "cost_stress_worst_final_amount_krw": cost_stress_worst_final,
        "max_annual_cost_drag_pct": (
            round(max_annual_cost_drag, 4) if max_annual_cost_drag is not None else None
        ),
        "cost_headroom_capped": cost_headroom_capped,
        "cost_headroom_passed": cost_headroom_passed,
        "worst_final_amount_krw": min(rounded_finals),
        "p10_final_amount_krw": int(round(_percentile(final_amounts, 10))),
        "median_final_amount_krw": int(round(median(final_amounts))),
        "best_final_amount_krw": max(rounded_finals),
        "worst_shortfall_krw": max(target_amount_krw - min(rounded_finals), 0),
        "first_window_from": f"{parsed_rows[0][0][0]:04d}-{parsed_rows[0][0][1]:02d}",
        "first_window_to": f"{parsed_rows[first_end][0][0]:04d}-{parsed_rows[first_end][0][1]:02d}",
        "last_window_from": f"{parsed_rows[last_start][0][0]:04d}-{parsed_rows[last_start][0][1]:02d}",
        "last_window_to": f"{parsed_rows[-1][0][0]:04d}-{parsed_rows[-1][0][1]:02d}",
        "message": message,
    }


def analyze_total_return_history(
    rows: list[dict[str, Any]],
    target_weights: dict[str, float],
    *,
    source_name: str,
    includes_distributions: bool,
    return_currency: str,
    evidence_kind: str = "unverified",
    source_url: str = "",
    asset_sources: dict[str, Any] | None = None,
    market_signal_source: dict[str, Any] | None = None,
    stored_dataset_sha256: str | None = None,
    stored_provenance_manifest: dict[str, Any] | None = None,
    require_stored_fingerprint: bool = False,
    require_source_snapshots: bool = False,
    require_market_signal_source: bool = False,
    require_provenance_manifest: bool = False,
    strategic_weights: dict[str, float] | None = None,
    evaluation_basis: str = "provided_target",
    investable_assets_krw: float = 0,
    max_loss_budget_krw: float = 0,
    declared_loss_tolerance: str | None = None,
    goal_target_krw: float = 0,
    goal_monthly_contribution_krw: float = 0,
    goal_horizon_months: int = 0,
    minimum_goal_windows: int = MIN_HISTORICAL_GOAL_WINDOWS,
    forward_baseline_recorded_at: str | None = None,
    require_forward_observation: bool = False,
    minimum_forward_months: int = MIN_FORWARD_OBSERVATION_MONTHS,
    minimum_months: int = MIN_TOTAL_RETURN_EVIDENCE_MONTHS,
    maximum_data_lag_months: int = MAX_EVIDENCE_LAG_MONTHS,
    threshold_pct: float = PORTFOLIO_REBALANCE_THRESHOLD_PCT,
    additional_annual_cost_pct: float = DEFAULT_ADDITIONAL_ANNUAL_COST_PCT,
    rebalance_cost_bps: float = DEFAULT_REBALANCE_COST_BPS,
    as_of: date | None = None,
) -> dict[str, Any]:
    """사용자 제공 월별 총수익률로 입력된 목표비중의 과거 위험만 기술한다.

    매월 자산별 총수익을 반영하고 분기 말에 5%p 이상 이탈했을 때만 목표비중으로
    되돌린다. 이 결과로 파라미터나 비중을 최적화하지 않는다.
    """
    if set(target_weights) != set(ASSET_CLASSES) or abs(sum(target_weights.values()) - 100.0) > 1e-6:
        raise ValueError("target_weights 는 주식·채권·금·현금 합이 100이어야 해요.")
    if any(float(value) < 0 for value in target_weights.values()):
        raise ValueError("target_weights 에 음수 비중을 사용할 수 없어요.")
    if not str(source_name).strip():
        raise ValueError("총수익 데이터 출처 이름을 입력하세요.")
    if includes_distributions is not True:
        raise ValueError("배당·이자·분배금 재투자를 포함한 총수익률 데이터만 사용할 수 있어요.")
    currency = str(return_currency).upper()
    if currency not in {"KRW", "USD"}:
        raise ValueError("return_currency 는 KRW 또는 USD 여야 해요.")
    if minimum_months < 12:
        raise ValueError("minimum_months 는 12 이상이어야 해요.")
    if not 0 <= maximum_data_lag_months <= 24:
        raise ValueError("maximum_data_lag_months 는 0~24 사이여야 해요.")
    if minimum_goal_windows < 1:
        raise ValueError("minimum_goal_windows 는 1 이상이어야 해요.")
    if minimum_forward_months < 1:
        raise ValueError("minimum_forward_months 는 1 이상이어야 해요.")
    if threshold_pct < 0:
        raise ValueError("threshold_pct 는 0 이상이어야 해요.")
    if not math.isfinite(float(additional_annual_cost_pct)) or not 0 <= float(additional_annual_cost_pct) <= 20:
        raise ValueError("additional_annual_cost_pct 는 0~20 사이여야 해요.")
    if not math.isfinite(float(rebalance_cost_bps)) or not 0 <= float(rebalance_cost_bps) <= 500:
        raise ValueError("rebalance_cost_bps 는 0~500 사이여야 해요.")
    if evaluation_basis not in {"provided_target", "strategic", "final_target"}:
        raise ValueError("evaluation_basis 값이 올바르지 않아요.")
    if len(rows) < 12:
        raise ValueError(f"월별 총수익률이 최소 12개 필요해요. 현재 {len(rows)}개예요.")
    if len(rows) > 1200:
        raise ValueError(f"월별 총수익률은 최대 1200개까지 저장해요. 현재 {len(rows)}개예요.")

    principal = int(round(float(investable_assets_krw)))
    loss_budget = int(round(float(max_loss_budget_krw)))
    goal_target = int(round(float(goal_target_krw)))
    goal_monthly = int(round(float(goal_monthly_contribution_krw)))
    goal_horizon = int(goal_horizon_months)
    if principal < 0 or loss_budget < 0 or goal_target < 0 or goal_monthly < 0 or goal_horizon < 0:
        raise ValueError("투자 가능 자산·손실예산·목표 계획 값은 0 이상이어야 해요.")
    tolerance_ceilings = {"up_to_10": 10.0, "up_to_25": 25.0, "over_25": None}
    if declared_loss_tolerance not in (None, *tolerance_ceilings):
        raise ValueError("declared_loss_tolerance 값이 올바르지 않아요.")
    tolerance_ceiling = tolerance_ceilings.get(declared_loss_tolerance)

    today = as_of or date.today()
    latest_completed = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    latest_completed_label = f"{latest_completed[0]:04d}-{latest_completed[1]:02d}"
    parsed_rows: list[tuple[tuple[int, int], dict[str, float]]] = []
    for row in rows:
        month_key = _parse_month(row.get("month"))
        if month_key > latest_completed:
            raise ValueError(
                f"완료되지 않은 현재 월이나 미래 월은 사용할 수 없어요: {month_key[0]:04d}-{month_key[1]:02d}"
            )
        returns: dict[str, float] = {}
        for asset in ASSET_CLASSES:
            try:
                value = float(row[asset])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 필요해요."
                ) from exc
            if not math.isfinite(value) or value <= -100.0:
                raise ValueError(
                    f"{month_key[0]:04d}-{month_key[1]:02d}의 {ASSET_LABELS[asset]} 총수익률이 올바르지 않아요."
                )
            returns[asset] = value
        parsed_rows.append((month_key, returns))
    parsed_rows.sort(key=lambda item: item[0])

    for index in range(1, len(parsed_rows)):
        previous = parsed_rows[index - 1][0]
        current = parsed_rows[index][0]
        if current == previous:
            raise ValueError(f"같은 월이 중복됐어요: {current[0]:04d}-{current[1]:02d}")
        expected = _next_month_key(previous)
        if current != expected:
            raise ValueError(
                f"월별 데이터가 연속적이지 않아요. {expected[0]:04d}-{expected[1]:02d} 데이터가 필요해요."
            )

    last_month_key = parsed_rows[-1][0]
    data_lag_months = (
        (latest_completed[0] - last_month_key[0]) * 12
        + latest_completed[1] - last_month_key[1]
    )
    is_stale = data_lag_months > maximum_data_lag_months

    evidence_integrity = _assess_evidence_integrity(
        parsed_rows,
        source_name=source_name,
        evidence_kind=evidence_kind,
        source_url=source_url,
        return_currency=currency,
        includes_distributions=includes_distributions,
        asset_sources=asset_sources,
        market_signal_source=market_signal_source,
        stored_dataset_sha256=stored_dataset_sha256,
        stored_provenance_manifest=stored_provenance_manifest,
        require_stored_fingerprint=require_stored_fingerprint,
        require_source_snapshots=require_source_snapshots,
        require_market_signal_source=require_market_signal_source,
        require_provenance_manifest=require_provenance_manifest,
    )
    market_signal_values = evidence_integrity.pop("_market_signal_values", None)

    balances = {asset: target_weights[asset] / 100 for asset in ASSET_CLASSES}
    curve = [1.0]
    monthly_returns: list[float] = []
    months: list[str] = []
    rebalance_events = 0
    for month_key, asset_returns in parsed_rows:
        before = sum(balances.values())
        for asset in ASSET_CLASSES:
            balances[asset] *= 1 + asset_returns[asset] / 100
        after = sum(balances.values())
        if after <= 0:
            raise ValueError("총수익률 조합으로 포트폴리오 가치가 0 이하가 됐어요.")
        monthly_returns.append(after / before - 1)
        curve.append(after)
        months.append(f"{month_key[0]:04d}-{month_key[1]:02d}")

        current_weights = {asset: balances[asset] / after * 100 for asset in ASSET_CLASSES}
        if month_key[1] in {3, 6, 9, 12} and any(
            abs(current_weights[asset] - target_weights[asset]) + 1e-9 >= threshold_pct
            for asset in ASSET_CLASSES
        ):
            balances = {asset: after * target_weights[asset] / 100 for asset in ASSET_CLASSES}
            rebalance_events += 1

    peak_value = curve[0]
    peak_index = 0
    max_drawdown = 0.0
    drawdown_peak_index = 0
    drawdown_trough_index = 0
    longest_underwater = 0
    underwater_peak_index: int | None = None
    for index, value in enumerate(curve[1:], start=1):
        if value >= peak_value:
            if underwater_peak_index is not None:
                longest_underwater = max(longest_underwater, index - underwater_peak_index)
            peak_value = value
            peak_index = index
            underwater_peak_index = None
        else:
            if underwater_peak_index is None:
                underwater_peak_index = peak_index
            drawdown = (peak_value - value) / peak_value
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                drawdown_peak_index = peak_index
                drawdown_trough_index = index
    current_underwater = (
        len(monthly_returns) - underwater_peak_index
        if underwater_peak_index is not None else 0
    )
    longest_underwater = max(longest_underwater, current_underwater)

    rolling_12m = [
        (curve[index] / curve[index - 12] - 1) * 100
        for index in range(12, len(curve))
    ]
    worst_12m = min(rolling_12m)
    worst_12m_end_index = rolling_12m.index(worst_12m) + 11
    negative_12m = sum(1 for value in rolling_12m if value < 0)
    years = len(monthly_returns) / 12
    total_return = (curve[-1] - 1) * 100
    cagr = ((curve[-1] ** (1 / years)) - 1) * 100
    volatility = pstdev(monthly_returns) * math.sqrt(12) * 100 if len(monthly_returns) > 1 else 0.0
    worst_month = min(monthly_returns) * 100
    rolling_horizons = []
    for horizon_months in (12, 36, 60, 120):
        annualized_returns = [
            (curve[index] / curve[index - horizon_months]) ** (12 / horizon_months) * 100 - 100
            for index in range(horizon_months, len(curve))
        ]
        window_count = len(annualized_returns)
        if not annualized_returns:
            rolling_horizons.append({
                "years": horizon_months // 12,
                "months": horizon_months,
                "window_count": 0,
                "worst_annualized_return_pct": None,
                "p10_annualized_return_pct": None,
                "median_annualized_return_pct": None,
                "p90_annualized_return_pct": None,
                "best_annualized_return_pct": None,
                "negative_windows": 0,
                "negative_windows_pct": None,
                "sample_quality": "unavailable",
            })
            continue
        negative_windows = sum(1 for value in annualized_returns if value < 0)
        rolling_horizons.append({
            "years": horizon_months // 12,
            "months": horizon_months,
            "window_count": window_count,
            "worst_annualized_return_pct": round(min(annualized_returns), 4),
            "p10_annualized_return_pct": round(_percentile(annualized_returns, 10), 4),
            "median_annualized_return_pct": round(median(annualized_returns), 4),
            "p90_annualized_return_pct": round(_percentile(annualized_returns, 90), 4),
            "best_annualized_return_pct": round(max(annualized_returns), 4),
            "negative_windows": negative_windows,
            "negative_windows_pct": round(negative_windows / window_count * 100, 4),
            "sample_quality": "repeated" if window_count >= 12 else "few_windows",
        })

    quality_issues: list[str] = []
    if len(monthly_returns) < minimum_months:
        quality_issues.append(
            f"정책상 최소 {minimum_months}개월이 필요하지만 현재 {len(monthly_returns)}개월이에요."
        )
    if currency != "KRW":
        quality_issues.append("USD 수익률은 원화 생활기준의 환율 변동을 포함하지 않아요.")
    if is_stale:
        quality_issues.append(
            f"자료가 {months[-1]}에서 끝나 최신 완료월 {latest_completed_label}보다 "
            f"{data_lag_months}개월 오래됐어요. 큰 비중 판단에는 최대 "
            f"{maximum_data_lag_months}개월 지연 자료만 사용해요."
        )
    status = "analyzed" if not quality_issues else "limited"
    stress_coverage = _analyze_historical_stress_coverage(
        parsed_rows, evidence_status=status,
    )

    observed_loss_amount = int(round(principal * max_drawdown)) if principal > 0 else None
    tolerance_exceeded = tolerance_ceiling is not None and max_drawdown * 100 > tolerance_ceiling
    budget_exceeded = (
        observed_loss_amount is not None and loss_budget > 0 and observed_loss_amount > loss_budget
    )
    if status != "analyzed":
        guard_status = "insufficient_evidence"
        guard_message = "기간·통화 또는 최신성 기준이 부족해 큰 비중 투자 판단에 사용하지 않아요."
    elif principal <= 0 or loss_budget <= 0:
        guard_status = "needs_inputs"
        guard_message = "투자 가능 자산과 원화 손실예산을 입력해야 과거 낙폭을 원화 기준과 비교할 수 있어요."
    elif tolerance_exceeded or budget_exceeded:
        guard_status = "over_observed_limits"
        reasons = []
        if tolerance_exceeded:
            reasons.append(f"관측 최대낙폭 {max_drawdown * 100:.1f}%가 설문 범위 {tolerance_ceiling:.0f}%를 초과")
        if budget_exceeded:
            reasons.append(f"관측 평가손실 {observed_loss_amount:,}원이 손실예산 {loss_budget:,}원을 초과")
        guard_message = ", ".join(reasons) + "했어요. 신규 투입과 금액 제안을 보류해요."
    else:
        guard_status = "within_observed_history"
        guard_message = (
            "입력한 과거 관측 구간에서는 손실 기준 안이었어요. "
            "앞으로도 같은 범위에 머문다는 뜻이나 투자 확대 권고는 아니에요."
        )

    market_overlay_history = _evaluate_total_return_market_overlay(
        parsed_rows,
        strategic_weights,
        evidence_status=status,
        investable_assets_krw=principal,
        max_loss_budget_krw=loss_budget,
        tolerance_ceiling_pct=tolerance_ceiling,
        threshold_pct=threshold_pct,
        additional_annual_cost_pct=float(additional_annual_cost_pct),
        rebalance_cost_bps=float(rebalance_cost_bps),
        signal_prices=market_signal_values,
    )
    forward_observation = _analyze_forward_observation(
        parsed_rows,
        strategic_weights,
        baseline_recorded_at=forward_baseline_recorded_at,
        evidence_status=status,
        latest_completed_month=latest_completed_label,
        data_lag_months=data_lag_months,
        signal_prices=market_signal_values,
        investable_assets_krw=principal,
        max_loss_budget_krw=loss_budget,
        tolerance_ceiling_pct=tolerance_ceiling,
        threshold_pct=threshold_pct,
        additional_annual_cost_pct=float(additional_annual_cost_pct),
        rebalance_cost_bps=float(rebalance_cost_bps),
        minimum_months=minimum_forward_months,
    )
    forward_observation["required_for_large_allocation"] = bool(
        require_forward_observation
    )
    path_uncertainty = _analyze_resampled_path_uncertainty(
        parsed_rows,
        strategic_weights,
        evidence_status=status,
        stress_coverage_status=stress_coverage["status"],
        investable_assets_krw=principal,
        max_loss_budget_krw=loss_budget,
        tolerance_ceiling_pct=tolerance_ceiling,
        threshold_pct=threshold_pct,
        additional_annual_cost_pct=float(additional_annual_cost_pct),
        rebalance_cost_bps=float(rebalance_cost_bps),
        signal_prices=market_signal_values,
        goal_target_krw=goal_target,
        goal_monthly_contribution_krw=goal_monthly,
        goal_horizon_months=goal_horizon,
    )

    peak_month = months[drawdown_peak_index - 1] if drawdown_peak_index > 0 else None
    trough_month = months[drawdown_trough_index - 1] if drawdown_trough_index > 0 else None
    goal_history = _analyze_historical_goal_paths(
        parsed_rows, target_weights,
        return_currency=currency,
        starting_amount_krw=principal,
        monthly_contribution_krw=goal_monthly,
        target_amount_krw=goal_target,
        horizon_months=goal_horizon,
        threshold_pct=threshold_pct,
        minimum_windows=minimum_goal_windows,
    )
    evaluation_intro = (
        "사용자가 총수익이라고 확인한 월별 자료에 현재 시장 조정을 포함한 최종 목표비중을 "
        if evaluation_basis == "final_target" else
        "사용자가 총수익이라고 확인한 월별 자료에 입력된 검증비중을 "
    )
    return {
        "status": status,
        "data_quality": "sufficient" if status == "analyzed" else "limited",
        "source_name": str(source_name).strip(),
        "source_url": str(source_url or "").strip() or None,
        "asset_sources": evidence_integrity["asset_sources"],
        "market_signal_source": evidence_integrity["market_signal_source"],
        "dataset_sha256": evidence_integrity["dataset_sha256"],
        "stored_dataset_sha256": evidence_integrity["stored_dataset_sha256"],
        "provenance_manifest": evidence_integrity["provenance_manifest"],
        "evidence_kind": str(evidence_kind or "unverified").strip().lower(),
        "evaluation_basis": evaluation_basis,
        "evaluated_weights": {
            asset: float(target_weights[asset]) for asset in ASSET_CLASSES
        },
        "return_currency": currency,
        "includes_distributions": True,
        "period_from": months[0],
        "period_to": months[-1],
        "latest_completed_month": latest_completed_label,
        "data_lag_months": data_lag_months,
        "maximum_data_lag_months": maximum_data_lag_months,
        "is_stale": is_stale,
        "observation_months": len(monthly_returns),
        "minimum_months": minimum_months,
        "quality_issues": quality_issues,
        "evidence_integrity": evidence_integrity,
        "metrics": {
            "total_return_pct": round(total_return, 4),
            "cagr_pct": round(cagr, 4),
            "annualized_volatility_pct": round(volatility, 4),
            "max_drawdown_pct": round(max_drawdown * 100, 4),
            "max_drawdown_peak_month": peak_month,
            "max_drawdown_trough_month": trough_month,
            "worst_month_pct": round(worst_month, 4),
            "worst_12m_pct": round(worst_12m, 4),
            "worst_12m_from": months[worst_12m_end_index - 11],
            "worst_12m_to": months[worst_12m_end_index],
            "negative_12m_windows": negative_12m,
            "rolling_12m_windows": len(rolling_12m),
            "negative_12m_windows_pct": round(negative_12m / len(rolling_12m) * 100, 4),
            "longest_underwater_months": longest_underwater,
            "current_underwater_months": current_underwater,
            "rebalance_events": rebalance_events,
            "rolling_horizons": rolling_horizons,
        },
        "historical_guard": {
            "status": guard_status,
            "observed_loss_amount_krw": observed_loss_amount,
            "message": guard_message,
        },
        "stress_coverage": stress_coverage,
        "market_overlay_history": market_overlay_history,
        "forward_observation": forward_observation,
        "path_uncertainty": path_uncertainty,
        "goal_history": goal_history,
        "methodology_note": (
            evaluation_intro
            + "적용해 분기 말 5%p 이탈 때만 "
            "리밸런싱한 고정비중 과거 경로예요. 별도 시장 조정 재생 항목은 과거 순서대로 신호를 "
            "계산한 동적 경로와 전략 기본비중 경로를 비교해요. 고정비중 기술 통계는 비용 전이고, "
            "동적 정책 재생은 비용 전·사용자 가정 차감 경로를 모두 보여줘요. "
            "1·3·5·10년 결과는 서로 겹치는 월별 구간이라 독립적인 시험 횟수가 아니에요. "
            f"큰 비중 근거에는 최신 완료월보다 최대 {maximum_data_lag_months}개월 늦은 자료까지만 "
            "사용하며 이 최신성 문턱은 수익 보장 기준이 아닌 갱신 누락 방지 규칙이에요. "
            "자산군별 원본 스냅샷의 월·값은 결합 CSV와 전수 대조하고 저장·조회 때 데이터 지문도 "
            "비교해요. 다만 출처 웹사이트에서 직접 내려받은 파일인지와 진위를 인증하지 않으며, "
            "과거 성과는 미래 수익이나 최대손실을 보장하지 않아요."
        ),
    }


def compare_base_allocation_history(
    rows: list[dict[str, Any]],
    *,
    selected_risk_level: str,
    source_name: str,
    includes_distributions: bool,
    return_currency: str,
    investable_assets_krw: float = 0,
    max_loss_budget_krw: float = 0,
    declared_loss_tolerance: str | None = None,
    minimum_months: int = MIN_TOTAL_RETURN_EVIDENCE_MONTHS,
    threshold_pct: float = PORTFOLIO_REBALANCE_THRESHOLD_PCT,
    as_of: date | None = None,
) -> list[dict[str, Any]]:
    """세 가지 고정 기본비중을 같은 과거 경로에서 비교하되 우열을 선정하지 않는다."""
    if selected_risk_level not in RISK_LEVELS:
        raise ValueError("선택한 위험등급이 올바르지 않아요.")
    comparison = []
    for risk_level in RISK_LEVELS:
        analysis = analyze_total_return_history(
            rows,
            BASE_ALLOCATIONS[risk_level],
            source_name=source_name,
            includes_distributions=includes_distributions,
            return_currency=return_currency,
            investable_assets_krw=investable_assets_krw,
            max_loss_budget_krw=max_loss_budget_krw,
            declared_loss_tolerance=declared_loss_tolerance,
            minimum_months=minimum_months,
            threshold_pct=threshold_pct,
            as_of=as_of,
        )
        metrics = analysis["metrics"]
        five_year = next(row for row in metrics["rolling_horizons"] if row["years"] == 5)
        comparison.append({
            "risk_level": risk_level,
            "selected": risk_level == selected_risk_level,
            "strategic_weights": dict(BASE_ALLOCATIONS[risk_level]),
            "cagr_pct": metrics["cagr_pct"],
            "annualized_volatility_pct": metrics["annualized_volatility_pct"],
            "max_drawdown_pct": metrics["max_drawdown_pct"],
            "worst_5y_annualized_return_pct": five_year["worst_annualized_return_pct"],
            "negative_5y_windows_pct": five_year["negative_windows_pct"],
            "historical_guard_status": analysis["historical_guard"]["status"],
        })
    return comparison


def build_security_type_map(stocks: list[dict[str, Any]]) -> dict[str, str]:
    return {
        str(item.get("symbol")).upper(): str(item.get("securityType") or "").upper()
        for item in stocks if item.get("symbol")
    }


def build_security_reference_map(
    stocks: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """종목유형과 큰 비중 판단에 필요한 공식 상품 상태를 함께 보존한다."""
    references: dict[str, dict[str, Any]] = {}
    for item in stocks:
        symbol = str(item.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        korean_detail = item.get("koreanMarketDetail")
        detail = korean_detail if isinstance(korean_detail, dict) else {}
        references[symbol] = {
            "security_type": str(item.get("securityType") or "").strip().upper(),
            "status": str(item.get("status") or "").strip().upper(),
            "market": str(item.get("market") or "").strip().upper(),
            "currency": str(item.get("currency") or "").strip().upper(),
            "leverage_factor": item.get("leverageFactor"),
            "korean_market_detail_present": isinstance(korean_detail, dict),
            "liquidation_trading": detail.get("liquidationTrading"),
            "krx_trading_suspended": detail.get("krxTradingSuspended"),
            "nxt_supported": detail.get("nxtSupported"),
            "nxt_trading_suspended": detail.get("nxtTradingSuspended"),
            "active_warnings_checked": item.get("activeWarningsChecked") is True,
            "active_warning_types": sorted({
                str(row.get("warningType") or "").strip().upper()
                for row in item.get("activeWarnings", [])
                if isinstance(row, dict) and str(row.get("warningType") or "").strip()
            }) if isinstance(item.get("activeWarnings"), list) else [],
        }
    return references


def build_account_scope_guard(
    declared_investable_assets_krw: float,
    account_total_value_krw: float,
    *,
    account_complete: bool = True,
    tolerance_pct: float = ACCOUNT_SCOPE_TOLERANCE_PCT,
) -> dict[str, Any]:
    """손실 검사의 원금과 계좌 리밸런싱 원금이 같은 범위인지 확인한다."""
    declared_value = float(declared_investable_assets_krw)
    observed_value = float(account_total_value_krw)
    if (not math.isfinite(declared_value) or not math.isfinite(observed_value)
            or declared_value < 0 or observed_value < 0):
        raise ValueError("투자 가능 자산과 계좌 분석 총액은 유한한 0 이상의 값이어야 해요.")
    declared = int(round(declared_value))
    observed = int(round(observed_value))
    if not math.isfinite(float(tolerance_pct)) or not 0 <= tolerance_pct <= 20:
        raise ValueError("계좌 범위 허용 오차는 0~20% 사이여야 해요.")

    lower = int(round(declared * (1 - tolerance_pct / 100)))
    upper = int(round(declared * (1 + tolerance_pct / 100)))
    common = {
        "declared_investable_assets_krw": declared,
        "account_total_value_krw": observed,
        "difference_krw": observed - declared,
        "tolerance_pct": float(tolerance_pct),
        "allowed_min_krw": max(lower, 0),
        "allowed_max_krw": upper,
    }
    if not account_complete:
        return {
            **common,
            "status": "incomplete",
            "can_use_account_amounts": False,
            "message": (
                "환율 누락 등으로 연결 계좌 총액이 완전하지 않아요. 전체 분석 범위를 확인하기 전에는 "
                "리밸런싱과 월 적립 참고금액을 만들지 않아요."
            ),
        }
    if declared == 0:
        return {
            **common,
            "status": "needs_input",
            "can_use_account_amounts": False,
            "message": (
                "프로필의 투자 가능 자산을 먼저 입력하세요. 연결 계좌 총액과 같은 원금으로 손실을 "
                "검사하기 전에는 금액 제안을 만들지 않아요."
            ),
        }
    if observed == 0:
        return {
            **common,
            "status": "empty",
            "can_use_account_amounts": False,
            "message": "연결 계좌에서 분석할 자산을 찾지 못해 금액 제안을 만들지 않아요.",
        }
    if observed < lower:
        return {
            **common,
            "status": "below_declared",
            "can_use_account_amounts": False,
            "message": (
                f"연결 계좌 분석 총액 {observed:,}원이 프로필의 투자 가능 자산 {declared:,}원보다 "
                f"허용 오차(±{tolerance_pct:g}%) 밖에서 작아요. 다른 계좌나 투자 대기자금이 빠졌는지 "
                "확인하고 분석 범위를 맞추기 전에는 금액 제안을 만들지 않아요."
            ),
        }
    if observed > upper:
        return {
            **common,
            "status": "above_declared",
            "can_use_account_amounts": False,
            "message": (
                f"연결 계좌 분석 총액 {observed:,}원이 프로필의 투자 가능 자산 {declared:,}원보다 "
                f"허용 오차(±{tolerance_pct:g}%) 밖에서 커요. 보호자금이 섞였는지 확인하고 분석 범위를 "
                "맞추기 전에는 금액 제안을 만들지 않아요."
            ),
        }
    return {
        **common,
        "status": "aligned",
        "can_use_account_amounts": True,
        "message": (
            f"연결 계좌 총액이 프로필의 투자 가능 자산과 ±{tolerance_pct:g}% 범위에서 맞아요. "
            "실제 계좌 총액으로 손실예산을 한 번 더 검사해요."
        ),
    }


def build_current_unrealized_loss_guard(
    holdings_items: list[dict[str, Any]],
    exchange_rate: float | None,
    max_loss_budget_krw: float,
    *,
    reported_profit_loss_values: dict[str, Any] | None = None,
    require_reported_profit_loss: bool = False,
) -> dict[str, Any]:
    """토스의 비용 후 미실현 손익을 원화로 합쳐 사용자 손실예산과 비교한다.

    실현손익·입출금·과거 고점 대비 낙폭은 포함하지 않는다. 한 종목이라도 필수
    손익 필드나 환율이 없거나 통화별 합계와 맞지 않으면 부분 합계로 통과시키지 않는다.
    """
    budget_value = float(max_loss_budget_krw or 0)
    if not math.isfinite(budget_value) or budget_value < 0:
        raise ValueError("원화 손실예산은 유한한 0 이상의 값이어야 해요.")
    if exchange_rate is not None:
        rate = float(exchange_rate)
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("환율은 유한한 0보다 큰 값이어야 해요.")
    else:
        rate = None

    missing_symbols: list[str] = []
    excluded_symbols: list[str] = []
    position_results: list[dict[str, Any]] = []
    total_profit_loss = 0.0
    valued_positions = 0
    item_profit_loss_totals = {"krw": 0.0, "usd": 0.0}
    official_positions = 0
    for item in holdings_items:
        symbol = str(item.get("symbol") or "알 수 없음").upper()
        try:
            quantity = float(item.get("quantity"))
            last_price = float(item.get("lastPrice"))
            average_price = float(item.get("averagePurchasePrice"))
        except (TypeError, ValueError):
            missing_symbols.append(symbol)
            continue
        if not all(math.isfinite(value) for value in (quantity, last_price, average_price)):
            missing_symbols.append(symbol)
            continue
        if quantity < 0 or last_price < 0 or average_price < 0:
            missing_symbols.append(symbol)
            continue
        if quantity == 0:
            continue

        currency = str(item.get("currency") or "").upper()
        if currency == "KRW":
            currency_rate = 1.0
        elif currency == "USD" and rate is not None:
            currency_rate = rate
        elif currency == "USD":
            excluded_symbols.append(symbol)
            continue
        else:
            missing_symbols.append(symbol)
            continue

        profit_loss = item.get("profitLoss")
        reported_item_profit_loss = (
            profit_loss.get("amountAfterCost")
            if isinstance(profit_loss, dict) else None
        )
        if reported_item_profit_loss is None:
            if require_reported_profit_loss:
                missing_symbols.append(symbol)
                continue
            profit_loss_native = quantity * (last_price - average_price)
            source = "quantity_price_average_fallback"
        else:
            try:
                profit_loss_native = float(reported_item_profit_loss)
            except (TypeError, ValueError):
                missing_symbols.append(symbol)
                continue
            if not math.isfinite(profit_loss_native):
                missing_symbols.append(symbol)
                continue
            official_positions += 1
            source = "toss_profit_loss_amount_after_cost"

        item_profit_loss_totals[currency.lower()] += profit_loss_native
        profit_loss_krw = profit_loss_native * currency_rate
        total_profit_loss += profit_loss_krw
        valued_positions += 1
        position_results.append({
            "symbol": symbol,
            "profit_loss_native": profit_loss_native,
            "profit_loss_krw": profit_loss_krw,
            "source": source,
        })

    reconciliation_status = "not_required"
    reconciliation_reported: dict[str, float] | None = None
    reconciliation_differences: dict[str, float] | None = None
    reconciliation_within_tolerance = not require_reported_profit_loss
    reconciliation_message = (
        "토스 비용 후 손익 합계 대조를 요청하지 않은 호환 분석이에요."
    )
    if reported_profit_loss_values is not None or require_reported_profit_loss:
        if (
            not isinstance(reported_profit_loss_values, dict)
            or "krw" not in reported_profit_loss_values
        ):
            reconciliation_status = "missing"
            reconciliation_within_tolerance = False
            reconciliation_message = (
                "토스 비용 후 손익의 필수 KRW 합계가 없어 현재 손실을 확정할 수 없어요."
            )
        else:
            parsed_reported: dict[str, float] = {}
            invalid_reported = False
            for currency in ("krw", "usd"):
                raw_value = reported_profit_loss_values.get(currency)
                if raw_value is None:
                    parsed_value = 0.0
                else:
                    try:
                        parsed_value = float(raw_value)
                    except (TypeError, ValueError):
                        parsed_value = float("nan")
                if not math.isfinite(parsed_value):
                    invalid_reported = True
                parsed_reported[currency] = parsed_value
            if invalid_reported:
                reconciliation_status = "invalid"
                reconciliation_within_tolerance = False
                reconciliation_message = (
                    "토스 비용 후 손익 합계가 유한한 숫자가 아니어서 현재 손실을 확정할 수 없어요."
                )
            else:
                reconciliation_reported = parsed_reported
                reconciliation_differences = {
                    currency: item_profit_loss_totals[currency] - parsed_reported[currency]
                    for currency in ("krw", "usd")
                }
                within_by_currency = {
                    currency: abs(reconciliation_differences[currency]) <= max(
                        1.0 if currency == "krw" else 0.01,
                        abs(parsed_reported[currency])
                        * ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT / 100,
                    ) + 1e-9
                    for currency in ("krw", "usd")
                }
                reconciliation_within_tolerance = all(within_by_currency.values())
                if reconciliation_within_tolerance:
                    reconciliation_status = "matched"
                    reconciliation_message = (
                        "토스 종목별 비용 후 손익 합계가 KRW·USD 계좌 합계와 "
                        "허용 오차 안에서 일치해요."
                    )
                else:
                    reconciliation_status = "mismatch"
                    mismatch_labels = ", ".join(
                        f"{currency.upper()} {reconciliation_differences[currency]:+,.2f}"
                        for currency in ("krw", "usd") if not within_by_currency[currency]
                    )
                    reconciliation_message = (
                        f"토스 종목별 비용 후 손익과 계좌 합계가 일치하지 않아요({mismatch_labels}). "
                        "새로 조회하기 전에는 신규 투입을 중지해요."
                    )

    profit_loss_reconciliation = {
        "status": reconciliation_status,
        "required": bool(require_reported_profit_loss),
        "tolerance_pct": ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT,
        "item_totals": item_profit_loss_totals,
        "reported_totals": reconciliation_reported,
        "differences": reconciliation_differences,
        "within_tolerance": reconciliation_within_tolerance,
        "message": reconciliation_message,
    }

    budget = int(round(budget_value))
    net_profit_loss = int(round(total_profit_loss))
    current_loss = max(-net_profit_loss, 0)
    if valued_positions == 0:
        profit_loss_source = "unavailable"
        method_boundary = (
            "평가할 보유분이 없어 현재 미실현 손익을 0으로 표시했어요. "
            "실현손익·입출금·과거 고점 대비 낙폭은 포함하지 않아요."
        )
    elif official_positions == valued_positions:
        profit_loss_source = "toss_profit_loss_amount_after_cost"
        method_boundary = (
            "토스가 계산한 현재 보유분의 세금·수수료 공제 후 미실현 손익을 사용했어요. "
            "실제 매도 비용은 달라질 수 있고, 실현손익·입출금·과거 고점 대비 낙폭은 포함하지 "
            "않아 전체 투자손실이나 미래 최대손실을 뜻하지 않아요."
        )
    elif official_positions == 0:
        profit_loss_source = "quantity_price_average_fallback"
        method_boundary = (
            "호환 분석으로 현재 보유분의 수량×(현재가-평단가)를 계산했어요. "
            "세금·수수료·실현손익·입출금·과거 고점 대비 낙폭은 포함하지 않아요."
        )
    else:
        profit_loss_source = "mixed"
        method_boundary = (
            "토스 비용 후 손익과 수량×(현재가-평단가) 호환 계산이 섞인 분석이에요. "
            "실계좌 신규 투입에는 이 혼합 방법을 허용하지 않아요."
        )
    common = {
        "loss_budget_krw": budget,
        "net_unrealized_profit_loss_krw": net_profit_loss,
        "current_unrealized_loss_krw": current_loss,
        "valued_positions": valued_positions,
        "position_results": position_results,
        "missing_symbols": sorted(set(missing_symbols)),
        "excluded_symbols": sorted(set(excluded_symbols)),
        "coverage_complete": (
            not missing_symbols
            and not excluded_symbols
            and reconciliation_within_tolerance
        ),
        "profit_loss_source": profit_loss_source,
        "profit_loss_reconciliation": profit_loss_reconciliation,
        "method_boundary": method_boundary,
    }
    if missing_symbols or excluded_symbols or not reconciliation_within_tolerance:
        reasons: list[str] = []
        if missing_symbols:
            reasons.append(
                f"수량·현재가·매입단가·비용 후 손익·통화 확인 필요: "
                f"{', '.join(sorted(set(missing_symbols)))}"
            )
        if excluded_symbols:
            reasons.append(f"원화 환산 환율 필요: {', '.join(sorted(set(excluded_symbols)))}")
        if not reconciliation_within_tolerance:
            reasons.append(reconciliation_message)
        return {
            **common,
            "status": "incomplete",
            "within_limit": False,
            "message": (
                f"현재 미실현 손실을 완전하게 계산할 수 없어요({'; '.join(reasons)}). "
                "누락을 해결하기 전에는 신규 투입과 큰 비중 검토를 중지해요."
            ),
        }
    if budget <= 0:
        return {
            **common,
            "status": "needs_inputs",
            "within_limit": False,
            "message": "원화 손실예산을 입력해야 현재 미실현 손실과 비교할 수 있어요.",
        }
    if current_loss > budget:
        return {
            **common,
            "status": "over_limits",
            "within_limit": False,
            "message": (
                f"현재 순미실현손실 {current_loss:,}원이 손실예산 {budget:,}원을 넘어요. 신규 투입과 "
                "금액 제안을 중지하고 생활자금·위험등급·보유 집중도를 먼저 다시 평가하세요."
            ),
        }
    return {
        **common,
        "status": "within_limits",
        "within_limit": True,
        "message": (
            f"현재 순미실현손실 {current_loss:,}원이 손실예산 {budget:,}원 안에 있어요. "
            "실현손익과 과거 고점 낙폭을 포함한 전체 손실 보장은 아니에요."
        ),
    }


def analyze_account(
    holdings_items: list[dict[str, Any]],
    buying_power_krw: float,
    buying_power_usd: float,
    exchange_rate: float | None,
    target_weights: dict[str, float],
    *,
    security_types: dict[str, Any] | None = None,
    classification_overrides: dict[str, str] | None = None,
    threshold_pct: float = PORTFOLIO_REBALANCE_THRESHOLD_PCT,
    can_rebalance: bool = True,
    blocked_reason: str | None = None,
    reported_market_values: dict[str, Any] | None = None,
    require_reported_market_values: bool = False,
    require_security_metadata: bool = False,
) -> dict[str, Any]:
    """보유자산을 자산군으로 합치고 목표 대비 차이와 참고금액을 계산한다."""
    if set(target_weights) != set(ASSET_CLASSES):
        raise ValueError("target_weights 는 주식·채권·금·현금 합이 100이어야 해요.")
    try:
        target_weights = {
            asset: float(target_weights[asset]) for asset in ASSET_CLASSES
        }
        threshold_pct = float(threshold_pct)
        buying_power_krw = float(buying_power_krw)
        buying_power_usd = float(buying_power_usd)
        normalized_exchange_rate = (
            float(exchange_rate) if exchange_rate is not None else None
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("계좌 분석의 비중·현금·환율 값은 숫자여야 해요.") from exc
    if (
        any(not math.isfinite(value) or value < 0 for value in target_weights.values())
        or abs(sum(target_weights.values()) - 100.0) > 1e-6
    ):
        raise ValueError("target_weights 는 유한한 0 이상이며 합이 100이어야 해요.")
    if not math.isfinite(threshold_pct) or threshold_pct < 0:
        raise ValueError("threshold_pct 는 0 이상이어야 해요.")
    if (
        not math.isfinite(buying_power_krw) or buying_power_krw < 0
        or not math.isfinite(buying_power_usd) or buying_power_usd < 0
    ):
        raise ValueError("원화·달러 매수가능금액은 유한한 0 이상이어야 해요.")
    if normalized_exchange_rate is not None and (
        not math.isfinite(normalized_exchange_rate) or normalized_exchange_rate <= 0
    ):
        raise ValueError("달러 환율은 유한한 0보다 큰 값이어야 해요.")
    exchange_rate = normalized_exchange_rate
    security_types = security_types or {}
    overrides = classification_overrides or {}
    invalid = {symbol: value for symbol, value in overrides.items() if value not in ASSET_CLASSES}
    if invalid:
        raise ValueError(f"자산군 분류 값이 올바르지 않아요: {invalid}")

    values = {asset: 0.0 for asset in ASSET_CLASSES}
    unclassified: list[dict[str, Any]] = []
    excluded_symbols: list[str] = []
    valuation_incomplete_symbols: list[str] = []
    currency_missing_symbols: list[str] = []
    fx_missing_symbols: list[str] = []
    unsupported_currency_symbols: list[str] = []
    positions_by_symbol: dict[str, dict[str, Any]] = {}
    ignored_overrides_by_symbol: dict[str, dict[str, str]] = {}
    restricted_by_symbol: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    total_known = 0.0
    item_market_value_totals = {"krw": 0.0, "usd": 0.0}

    for item in holdings_items:
        symbol = str(item.get("symbol") or "").upper()
        display_symbol = symbol or "알 수 없음"
        try:
            quantity = float(item.get("quantity"))
            last_price = float(item.get("lastPrice"))
        except (TypeError, ValueError):
            valuation_incomplete_symbols.append(display_symbol)
            unclassified.append({
                "symbol": display_symbol, "name": item.get("name"),
                "reason": "보유수량 또는 현재가를 숫자로 확인할 수 없어요.",
            })
            continue
        if not all(math.isfinite(value) and value >= 0 for value in (quantity, last_price)):
            valuation_incomplete_symbols.append(display_symbol)
            unclassified.append({
                "symbol": display_symbol, "name": item.get("name"),
                "reason": "보유수량과 현재가는 유한한 0 이상이어야 해요.",
            })
            continue
        if quantity == 0:
            continue
        currency = str(item.get("currency") or "").upper()
        item_market_value = item.get("marketValue")
        reported_item_amount = (
            item_market_value.get("amount")
            if isinstance(item_market_value, dict) else None
        )
        if reported_item_amount is None:
            if require_reported_market_values:
                valuation_incomplete_symbols.append(display_symbol)
                unclassified.append({
                    "symbol": display_symbol, "name": item.get("name"),
                    "reason": "토스 종목별 시장 평가금액을 확인할 수 없어요.",
                })
                continue
            native_value = quantity * last_price
        else:
            try:
                native_value = float(reported_item_amount)
            except (TypeError, ValueError):
                native_value = float("nan")
            if not math.isfinite(native_value) or native_value < 0:
                valuation_incomplete_symbols.append(display_symbol)
                unclassified.append({
                    "symbol": display_symbol, "name": item.get("name"),
                    "reason": "토스 종목별 시장 평가금액은 유한한 0 이상이어야 해요.",
                })
                continue
        if currency == "KRW":
            item_market_value_totals["krw"] += native_value
            value_krw = native_value
        elif currency == "USD" and exchange_rate is not None:
            item_market_value_totals["usd"] += native_value
            value_krw = native_value * exchange_rate
        elif currency == "USD":
            item_market_value_totals["usd"] += native_value
            excluded_symbols.append(display_symbol)
            fx_missing_symbols.append(display_symbol)
            continue
        elif not currency:
            excluded_symbols.append(display_symbol)
            currency_missing_symbols.append(display_symbol)
            continue
        else:
            excluded_symbols.append(display_symbol)
            unsupported_currency_symbols.append(display_symbol)
            continue
        total_known += value_krw
        registered_asset_class = INSTRUMENT_ASSET_CLASS.get(symbol)
        requested_override = overrides.get(symbol)
        raw_security_reference = security_types.get(symbol)
        security_reference = (
            raw_security_reference if isinstance(raw_security_reference, dict) else None
        )
        security_type = str(
            (security_reference.get("security_type") or "")
            if security_reference is not None else (raw_security_reference or "")
        ).upper()
        if require_security_metadata:
            restriction_reason: str | None = None
            status = ""
            market_name = ""
            leverage_factor: float | None = None
            active_warning_types: list[str] = []
            if security_reference is None:
                restriction_reason = "현재 공식 종목정보를 확인하지 못했어요."
            else:
                status = str(security_reference.get("status") or "").upper()
                market_name = str(security_reference.get("market") or "").upper()
                reference_currency = str(
                    security_reference.get("currency") or ""
                ).upper()
                if not security_type:
                    restriction_reason = "공식 종목유형이 누락됐어요."
                elif security_type not in SUPPORTED_PORTFOLIO_SECURITY_TYPES:
                    restriction_reason = f"지원하지 않는 공식 종목유형이에요: {security_type}"
                elif status != "ACTIVE":
                    restriction_reason = (
                        f"공식 상장 상태가 {status or '누락'}이라 정상 운용 대상으로 볼 수 없어요."
                    )
                elif market_name not in SUPPORTED_PORTFOLIO_MARKETS:
                    restriction_reason = (
                        f"공식 상장 시장이 {market_name or '누락'}이라 상품 상태를 확정할 수 없어요."
                    )
                elif reference_currency != currency:
                    restriction_reason = (
                        f"보유 통화({currency})와 공식 종목 통화({reference_currency or '누락'})가 달라요."
                    )
                elif security_type == "STOCK_WARRANTS":
                    restriction_reason = "주식워런트는 장기 자산배분의 일반 주식으로 취급하지 않아요."
                elif security_type in {"ETF", "FOREIGN_ETF", "ETN"}:
                    raw_leverage = security_reference.get("leverage_factor")
                    try:
                        leverage_factor = float(raw_leverage)
                    except (TypeError, ValueError):
                        leverage_factor = None
                    if (
                        leverage_factor is None
                        or not math.isfinite(leverage_factor)
                    ):
                        restriction_reason = "ETF·ETN의 공식 레버리지 배수를 확인하지 못했어요."
                    elif abs(leverage_factor - 1.0) > 1e-9:
                        restriction_reason = (
                            f"공식 레버리지 배수가 {leverage_factor:g}배인 상품은 "
                            "장기 기본비중에 포함하지 않아요."
                        )
                if restriction_reason is None and market_name in {
                    "KOSPI", "KOSDAQ", "KR_ETC",
                }:
                    detail_present = (
                        security_reference.get("korean_market_detail_present") is True
                    )
                    liquidation = security_reference.get("liquidation_trading")
                    krx_suspended = security_reference.get("krx_trading_suspended")
                    nxt_supported = security_reference.get("nxt_supported")
                    nxt_suspended = security_reference.get("nxt_trading_suspended")
                    if (
                        not detail_present
                        or type(liquidation) is not bool
                        or type(krx_suspended) is not bool
                        or type(nxt_supported) is not bool
                        or (nxt_supported and type(nxt_suspended) is not bool)
                    ):
                        restriction_reason = "국내 종목의 공식 거래상태 정보가 불완전해요."
                    elif liquidation:
                        restriction_reason = "정리매매 중인 종목은 장기 기본비중에 포함하지 않아요."
                    elif krx_suspended or nxt_suspended is True:
                        restriction_reason = "거래정지 상태가 확인돼 신규 금액 판단을 중지해요."
                    if restriction_reason is None:
                        warnings_checked = (
                            security_reference.get("active_warnings_checked") is True
                        )
                        raw_warning_types = security_reference.get("active_warning_types")
                        if not warnings_checked or not isinstance(raw_warning_types, list):
                            restriction_reason = "국내 종목의 활성 매수 유의사항을 확인하지 못했어요."
                        else:
                            active_warning_types = sorted({
                                str(value or "").strip().upper()
                                for value in raw_warning_types if str(value or "").strip()
                            })
                            blocking_warnings = [
                                value for value in active_warning_types
                                if value not in NON_BLOCKING_TRANSIENT_WARNING_TYPES
                            ]
                            if blocking_warnings:
                                restriction_reason = (
                                    "활성 매수 유의사항이 있어 큰 비중 운용 대상으로 볼 수 없어요: "
                                    + ", ".join(blocking_warnings)
                                )
            if restriction_reason is not None:
                restricted_by_symbol[symbol] = {
                    "symbol": symbol,
                    "name": item.get("name"),
                    "security_type": security_type or None,
                    "status": status or None,
                    "market": market_name or None,
                    "leverage_factor": leverage_factor,
                    "active_warning_types": active_warning_types,
                    "reason": restriction_reason,
                }
        if registered_asset_class is not None:
            asset_class = registered_asset_class
            if requested_override and requested_override != registered_asset_class:
                ignored_overrides_by_symbol[symbol] = {
                    "symbol": symbol,
                    "requested_asset_class": requested_override,
                    "effective_asset_class": registered_asset_class,
                    "reason": "registered_instrument",
                }
        elif security_type == "STOCK":
            asset_class = "equity"
            if requested_override and requested_override != "equity":
                ignored_overrides_by_symbol[symbol] = {
                    "symbol": symbol,
                    "requested_asset_class": requested_override,
                    "effective_asset_class": "equity",
                    "reason": "known_stock",
                }
        else:
            asset_class = requested_override
        if asset_class is None:
            unclassified.append({
                "symbol": symbol, "name": item.get("name"), "value_krw": value_krw,
                "security_type": security_type or None,
                "reason": "ETF 또는 종목의 자산군을 확인해야 해요.",
            })
        else:
            values[asset_class] += value_krw
        position = positions_by_symbol.setdefault(symbol, {
            "symbol": symbol,
            "name": item.get("name"),
            "value_krw": 0.0,
            "asset_class": asset_class,
            "security_type": security_type,
        })
        position["value_krw"] += value_krw
        if not position.get("name") and item.get("name"):
            position["name"] = item.get("name")
        if not position.get("security_type") and security_type:
            position["security_type"] = security_type

    ignored_classification_overrides = sorted(
        ignored_overrides_by_symbol.values(), key=lambda row: row["symbol"],
    )
    if ignored_classification_overrides:
        ignored_summary = ", ".join(
            f"{row['symbol']}({ASSET_LABELS[row['requested_asset_class']]}→"
            f"{ASSET_LABELS[row['effective_asset_class']]})"
            for row in ignored_classification_overrides
        )
        warnings.append(
            f"공식 분류와 충돌한 사용자 분류를 무시했어요: {ignored_summary}. "
            "분류 수정은 미등록 상품에만 적용해요."
        )

    reconciliation_status = "not_required"
    reconciliation_message = (
        "토스 보유자산 합계 대조를 요청하지 않은 호환 분석이에요."
    )
    reconciliation_reported: dict[str, float] | None = None
    reconciliation_differences: dict[str, float] | None = None
    reconciliation_within_tolerance = not require_reported_market_values
    if reported_market_values is not None or require_reported_market_values:
        if (
            not isinstance(reported_market_values, dict)
            or "krw" not in reported_market_values
        ):
            reconciliation_status = "missing"
            reconciliation_message = (
                "토스 보유자산의 필수 KRW 합계가 없어 계좌 평가액을 확정할 수 없어요."
            )
            reconciliation_within_tolerance = False
        else:
            parsed_reported: dict[str, float] = {}
            invalid_reported = False
            for currency in ("krw", "usd"):
                raw_value = reported_market_values.get(currency)
                if raw_value is None:
                    parsed_value = 0.0
                else:
                    try:
                        parsed_value = float(raw_value)
                    except (TypeError, ValueError):
                        parsed_value = float("nan")
                if not math.isfinite(parsed_value) or parsed_value < 0:
                    invalid_reported = True
                parsed_reported[currency] = parsed_value
            if invalid_reported:
                reconciliation_status = "invalid"
                reconciliation_message = (
                    "토스 보유자산 통화별 합계가 유한한 0 이상 숫자가 아니어서 계좌 평가액을 "
                    "확정할 수 없어요."
                )
                reconciliation_within_tolerance = False
            else:
                reconciliation_reported = parsed_reported
                reconciliation_differences = {
                    currency: item_market_value_totals[currency] - parsed_reported[currency]
                    for currency in ("krw", "usd")
                }
                within_by_currency = {
                    currency: abs(reconciliation_differences[currency]) <= max(
                        1.0 if currency == "krw" else 0.01,
                        parsed_reported[currency]
                        * ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT / 100,
                    ) + 1e-9
                    for currency in ("krw", "usd")
                }
                reconciliation_within_tolerance = all(within_by_currency.values())
                if reconciliation_within_tolerance:
                    reconciliation_status = "matched"
                    reconciliation_message = (
                        "토스 종목별 시장 평가금액 합계가 KRW·USD 계좌 합계와 허용 오차 안에서 "
                        "일치해요."
                    )
                else:
                    reconciliation_status = "mismatch"
                    mismatch_labels = ", ".join(
                        f"{currency.upper()} {reconciliation_differences[currency]:+,.2f}"
                        for currency in ("krw", "usd") if not within_by_currency[currency]
                    )
                    reconciliation_message = (
                        f"토스 종목별 평가금액 합계와 계좌 합계가 일치하지 않아요({mismatch_labels}). "
                        "새로 조회하기 전에는 금액 제안을 중지해요."
                    )

    valuation_reconciliation = {
        "status": reconciliation_status,
        "required": bool(require_reported_market_values),
        "tolerance_pct": ACCOUNT_VALUE_RECONCILIATION_TOLERANCE_PCT,
        "item_totals": item_market_value_totals,
        "reported_totals": reconciliation_reported,
        "differences": reconciliation_differences,
        "within_tolerance": reconciliation_within_tolerance,
        "message": reconciliation_message,
    }

    if buying_power_usd and exchange_rate is None:
        warnings.append("달러 매수가능금액은 환율을 알 수 없어 계좌 분석에서 제외했어요.")
        account_complete = False
    else:
        account_complete = (
            not excluded_symbols
            and not valuation_incomplete_symbols
            and reconciliation_within_tolerance
        )
    cash_value = buying_power_krw + buying_power_usd * float(exchange_rate or 0.0)
    cash_equivalent_holdings = values["cash"]
    buying_power_cash = cash_value
    values["cash"] += cash_value
    total_value = total_known + cash_value

    satellite_positions = []
    if total_value > 0:
        satellite_positions = [
            {
                "symbol": str(position["symbol"]),
                "name": position.get("name"),
                "security_type": str(position["security_type"] or "").upper() or None,
                "value_krw": position["value_krw"],
                "portfolio_pct": round(position["value_krw"] / total_value * 100, 6),
            }
            for position in positions_by_symbol.values()
            if position["symbol"] not in INSTRUMENT_ASSET_CLASS
        ]
        satellite_positions.sort(
            key=lambda row: (-float(row["portfolio_pct"]), str(row["symbol"])),
        )
    satellite_total_value = sum(
        float(row["value_krw"]) for row in satellite_positions
    )
    satellite_total_pct = (
        satellite_total_value / total_value * 100 if total_value > 0 else 0.0
    )
    satellite_over_limit = (
        satellite_total_pct > NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT + 1e-9
    )

    if require_security_metadata and satellite_over_limit:
        for satellite in satellite_positions:
            symbol = str(satellite["symbol"])
            if symbol in restricted_by_symbol:
                continue
            reference = security_types.get(symbol)
            reference = reference if isinstance(reference, dict) else {}
            raw_leverage = reference.get("leverage_factor")
            try:
                leverage_factor = (
                    float(raw_leverage) if raw_leverage is not None else None
                )
            except (TypeError, ValueError):
                leverage_factor = None
            restricted_by_symbol[symbol] = {
                "symbol": symbol,
                "name": satellite.get("name"),
                "security_type": satellite.get("security_type"),
                "status": str(reference.get("status") or "").upper() or None,
                "market": str(reference.get("market") or "").upper() or None,
                "leverage_factor": leverage_factor,
                "active_warning_types": list(
                    reference.get("active_warning_types") or []
                ),
                "portfolio_pct": satellite["portfolio_pct"],
                "reason": (
                    f"고정 검증 레지스트리 밖 위성자산 합계가 "
                    f"{satellite_total_pct:.1f}%로 {NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT:g}% "
                    f"한도를 넘었어요(이 상품 {float(satellite['portfolio_pct']):.1f}%)."
                ),
            }

    restricted_holdings = sorted(
        restricted_by_symbol.values(), key=lambda row: row["symbol"],
    )
    if not require_security_metadata:
        instrument_eligibility_guard = {
            "status": "not_required",
            "within_limit": True,
            "restricted_holdings": [],
            "satellite_total_pct": round(satellite_total_pct, 6),
            "satellite_limit_pct": NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT,
            "satellite_positions": satellite_positions,
            "message": "호환 분석에서는 현재 공식 상품상태 검사를 요청하지 않았어요.",
        }
    elif restricted_holdings:
        restricted_summary = ", ".join(
            f"{row['symbol']}({row['reason']})" for row in restricted_holdings
        )
        instrument_eligibility_guard = {
            "status": "blocked",
            "within_limit": False,
            "restricted_holdings": restricted_holdings,
            "satellite_total_pct": round(satellite_total_pct, 6),
            "satellite_limit_pct": NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT,
            "satellite_positions": satellite_positions,
            "message": (
                f"장기 자산배분에 바로 포함할 수 없는 보유상품이 있어요: {restricted_summary} "
                "평가액과 손실 기록은 보존하지만 신규 투입·리밸런싱 금액은 만들지 않아요."
            ),
        }
    else:
        instrument_eligibility_guard = {
            "status": "within_limit",
            "within_limit": True,
            "restricted_holdings": [],
            "satellite_total_pct": round(satellite_total_pct, 6),
            "satellite_limit_pct": NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT,
            "satellite_positions": satellite_positions,
            "message": (
                "현재 공식 종목정보에서 상장·거래 상태, 국내 활성 매수 유의사항, "
                f"ETF·ETN 레버리지 배수와 레지스트리 밖 위성자산 "
                f"합계 {NON_REGISTRY_SATELLITE_TOTAL_LIMIT_PCT:g}% 한도를 확인했어요. "
                "미국 종목의 장중 일시 거래중단과 ETF 내부 분산 변화는 이 정보만으로 "
                "확인할 수 없어요."
            ),
        }

    concentrated_positions: list[dict[str, Any]] = []
    for position in positions_by_symbol.values():
        security_type = str(position["security_type"] or "").upper()
        is_known_fund = (
            position["symbol"] in INSTRUMENT_ASSET_CLASS
            or security_type in {"ETF", "ETN", "FUND", "MUTUAL_FUND"}
        )
        is_individual_stock = not is_known_fund and (
            security_type == "STOCK"
            or (
                position["asset_class"] == "equity"
                and position["symbol"] in overrides
            )
        )
        if not is_individual_stock or total_value <= 0:
            continue
        pct = position["value_krw"] / total_value * 100
        if pct > SINGLE_SECURITY_LIMIT_PCT + 1e-9:
            concentrated_positions.append({
                "symbol": position["symbol"],
                "name": position["name"],
                "value_krw": position["value_krw"],
                "portfolio_pct": pct,
                "limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            })
    concentrated_positions.sort(key=lambda row: row["portfolio_pct"], reverse=True)

    if concentrated_positions:
        summary = ", ".join(
            f"{row['symbol']} {row['portfolio_pct']:.1f}%" for row in concentrated_positions
        )
        concentration_guard = {
            "status": "over_limit",
            "within_limit": False,
            "limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            "positions": concentrated_positions,
            "message": (
                f"개별 종목 집중도({summary})가 전체의 {SINGLE_SECURITY_LIMIT_PCT:g}% 한도를 넘어요. "
                "새 돈은 분산 자산군에 우선 배분하고 집중도를 낮추기 전에는 큰 비중 투입을 "
                "별도로 검토하지 않아요."
            ),
        }
        warnings.append(concentration_guard["message"])
    elif total_value <= 0:
        concentration_guard = {
            "status": "unavailable",
            "within_limit": False,
            "limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            "positions": [],
            "message": "연결 계좌에 분석할 자산이 없어 개별 종목 집중도를 확인할 수 없어요.",
        }
    elif unclassified or excluded_symbols or not account_complete:
        concentration_guard = {
            "status": "incomplete",
            "within_limit": False,
            "limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            "positions": [],
            "message": (
                "미분류 자산이나 평가·환율 누락이 있어 개별 종목 집중도를 완전하게 확인할 수 없어요. "
                "전체 계좌 분류를 먼저 완료하세요."
            ),
        }
    else:
        concentration_guard = {
            "status": "within_limit",
            "within_limit": True,
            "limit_pct": SINGLE_SECURITY_LIMIT_PCT,
            "positions": [],
            "message": (
                f"확인된 개별 종목 중 전체의 {SINGLE_SECURITY_LIMIT_PCT:g}%를 넘는 종목이 없어요. "
                "ETF 자체의 분산 품질은 별도로 확인해야 해요."
            ),
        }

    current_weights = {
        asset: (values[asset] / total_value * 100 if total_value > 0 else 0.0)
        for asset in ASSET_CLASSES
    }
    actionable = bool(
        can_rebalance
        and account_complete
        and not unclassified
        and instrument_eligibility_guard["within_limit"]
        and total_value > 0
    )
    if unclassified:
        warnings.append("미분류 보유자산의 자산군을 지정하기 전에는 리밸런싱 금액을 제안하지 않아요.")
    if valuation_incomplete_symbols:
        warnings.append(
            f"보유수량·현재가 또는 시장 평가금액이 올바르지 않아 "
            f"{', '.join(sorted(set(valuation_incomplete_symbols)))} 평가금액을 제외했어요."
        )
    if require_reported_market_values and not reconciliation_within_tolerance:
        warnings.append(reconciliation_message)
    if fx_missing_symbols:
        warnings.append(
            f"달러 환율을 알 수 없어 {', '.join(sorted(set(fx_missing_symbols)))} "
            "평가금액을 제외했어요."
        )
    if currency_missing_symbols:
        warnings.append(
            f"통화 정보가 없어 {', '.join(sorted(set(currency_missing_symbols)))} "
            "평가금액을 제외했어요."
        )
    if unsupported_currency_symbols:
        warnings.append(
            f"KRW·USD 외 통화는 지원하지 않아 "
            f"{', '.join(sorted(set(unsupported_currency_symbols)))} 평가금액을 제외했어요."
        )
    if not instrument_eligibility_guard["within_limit"]:
        warnings.append(instrument_eligibility_guard["message"])

    differences = {
        asset: current_weights[asset] - target_weights[asset]
        for asset in ASSET_CLASSES
    }
    triggered_assets = [
        asset for asset in ASSET_CLASSES
        if abs(differences[asset]) > 1e-9
        and abs(differences[asset]) + 1e-9 >= threshold_pct
    ] if total_value > 0 else []
    target_values = {
        asset: total_value * target_weights[asset] / 100
        for asset in ASSET_CLASSES
    }
    excess_cash = max(values["cash"] - target_values["cash"], 0.0)
    spendable_excess_cash = min(excess_cash, buying_power_cash)
    cash_equivalent_reduction_review = (
        max(excess_cash - spendable_excess_cash, 0.0)
        if actionable and triggered_assets else 0.0
    )
    cash_allocations = {asset: 0.0 for asset in ASSET_CLASSES}
    remaining_cash = spendable_excess_cash
    if actionable and triggered_assets:
        deficits = sorted(
            (
                (asset, target_values[asset] - values[asset])
                for asset in ASSET_CLASSES if asset != "cash"
                and target_values[asset] - values[asset] > 1e-9
            ),
            key=lambda row: (-row[1], ASSET_CLASSES.index(row[0])),
        )
        for asset, deficit in deficits:
            allocated = min(deficit, remaining_cash)
            cash_allocations[asset] = allocated
            remaining_cash -= allocated
            if remaining_cash <= 1e-9:
                break

    cash_deployment = spendable_excess_cash - remaining_cash
    noncash_reduction_review = sum(
        max(values[asset] - target_values[asset], 0.0)
        for asset in ASSET_CLASSES if asset != "cash"
    ) if actionable and triggered_assets else 0.0

    total_reduction_review = (
        noncash_reduction_review + cash_equivalent_reduction_review
    )
    if not actionable:
        sequence_status = "blocked"
        sequence_message = (
            blocked_reason
            or "분류·환율·점검 조건을 모두 확인하기 전에는 자금 이동 순서를 만들지 않아요."
        )
    elif not triggered_assets:
        sequence_status = "within_band"
        sequence_message = (
            f"모든 자산군이 목표에서 {threshold_pct:g}%p 미만이라 이번 분기에는 "
            "자금 이동을 제안하지 않아요."
        )
    elif cash_deployment > 0 and total_reduction_review > 0:
        sequence_status = "review"
        sequence_message = (
            f"1단계로 실제 매수가능금액 중 목표 현금 자산군을 침범하지 않는 "
            f"{cash_deployment:,.0f}원을 부족한 자산군부터 배분해요. 그래도 남는 목표 차이는 "
            f"2단계에서 현금성 상품 {cash_equivalent_reduction_review:,.0f}원과 그 밖의 과다 자산 "
            f"{noncash_reduction_review:,.0f}원 축소를 검토해요."
        )
    elif cash_deployment > 0:
        sequence_status = "review"
        sequence_message = (
            f"목표 현금 {target_values['cash']:,.0f}원을 남긴 초과 현금 "
            f"{cash_deployment:,.0f}원만 부족 자산군에 배분하면 돼요. 비현금 자산 매도 검토는 없어요."
        )
    else:
        sequence_status = "review"
        sequence_message = (
            f"매도 없이 사용할 매수가능금액이 없어 현금성 상품 "
            f"{cash_equivalent_reduction_review:,.0f}원과 그 밖의 과다 자산 "
            f"{noncash_reduction_review:,.0f}원 축소를 먼저 검토한 뒤 부족 자산군으로 옮겨요."
        )

    suggestions: list[dict[str, Any]] = []
    if actionable and triggered_assets:
        for asset in ASSET_CLASSES:
            diff = differences[asset]
            amount = abs(values[asset] - target_values[asset])
            if amount <= 1e-9:
                continue
            primary = next(
                (i for i in INSTRUMENTS if i["asset_class"] == asset and i["primary"]),
                None,
            )
            if asset == "cash" and diff > 0:
                cash_first_amount = cash_deployment
                after_cash_amount = cash_equivalent_reduction_review
                if cash_equivalent_reduction_review > 1e-9:
                    action = "DEPLOY_OR_REDUCE"
                    reason = (
                        f"목표 현금 자산군 {target_values['cash']:,.0f}원을 남겨요. 실제 "
                        f"매수가능금액 {cash_deployment:,.0f}원은 1단계로 배분하고, 현금성 상품 "
                        f"{cash_equivalent_reduction_review:,.0f}원은 매도·비용 검토 뒤에만 "
                        "2단계 재원으로 봐요."
                    )
                else:
                    action = "DEPLOY"
                    reason = (
                        f"목표 현금 {target_values['cash']:,.0f}원을 남기고 실제 매수가능금액의 "
                        "초과분을 1단계 부족 자산군 재원으로 사용해요."
                    )
            elif diff > 0:
                action = "REDUCE"
                cash_first_amount = 0.0
                after_cash_amount = amount
                reason = (
                    f"{ASSET_LABELS[asset]} 비중이 목표보다 {abs(diff):.1f}%p 높아요. "
                    "초과 현금을 먼저 배분한 뒤 2단계에서 축소를 검토해요."
                )
            else:
                action = "INCREASE"
                cash_first_amount = cash_allocations[asset]
                after_cash_amount = max(amount - cash_first_amount, 0.0)
                sources: list[str] = []
                if cash_first_amount > 1e-9:
                    sources.append(f"초과 현금 {cash_first_amount:,.0f}원")
                if after_cash_amount > 1e-9:
                    sources.append(f"과다 자산 축소 후 {after_cash_amount:,.0f}원")
                reason = (
                    f"{ASSET_LABELS[asset]} 비중이 목표보다 {abs(diff):.1f}%p 낮아요. "
                    + (" + ".join(sources) if sources else "부족분을 확인해요.")
                    + "을 참고해요."
                )
            suggestions.append({
                "asset_class": asset,
                "current_pct": current_weights[asset],
                "target_pct": target_weights[asset],
                "diff_pct": diff,
                "action": action,
                "amount_krw": amount,
                "cash_first_amount_krw": cash_first_amount,
                "after_cash_amount_krw": after_cash_amount,
                "threshold_triggered": asset in triggered_assets,
                "preferred_symbol": primary["symbol"] if primary and diff < 0 else None,
                "reason": reason,
            })
        suggestions.sort(key=lambda row: abs(row["diff_pct"]), reverse=True)

    rebalance_sequence = {
        "status": sequence_status,
        "threshold_pct": float(threshold_pct),
        "triggered_assets": triggered_assets,
        "full_target_rebalance_after_trigger": True,
        "target_cash_reserve_krw": target_values["cash"],
        "excess_cash_krw": excess_cash,
        "cash_deployment_krw": cash_deployment,
        "cash_equivalent_reduction_review_krw": cash_equivalent_reduction_review,
        "noncash_reduction_review_krw": noncash_reduction_review,
        "message": sequence_message,
    }

    return {
        "actionable": actionable,
        "account_complete": account_complete,
        "total_value_krw": total_value,
        "buying_power_cash_krw": buying_power_cash,
        "cash_equivalent_holdings_krw": cash_equivalent_holdings,
        "values_krw": values,
        "current_weights": current_weights,
        "target_weights": target_weights,
        "suggestions": suggestions,
        "rebalance_sequence": rebalance_sequence,
        "unclassified": unclassified,
        "ignored_classification_overrides": ignored_classification_overrides,
        "excluded_symbols": sorted(set(excluded_symbols)),
        "valuation_incomplete_symbols": sorted(set(valuation_incomplete_symbols)),
        "valuation_reconciliation": valuation_reconciliation,
        "currency_missing_symbols": sorted(set(currency_missing_symbols)),
        "unsupported_currency_symbols": sorted(set(unsupported_currency_symbols)),
        "concentration_guard": concentration_guard,
        "instrument_eligibility_guard": instrument_eligibility_guard,
        "warnings": warnings,
        "note": (
            blocked_reason
            if not can_rebalance and blocked_reason
            else sequence_message
        ),
    }


def next_quarterly_review(last_reviewed_at: str | None, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    if last_reviewed_at:
        try:
            last = date.fromisoformat(last_reviewed_at[:10])
        except ValueError as exc:
            raise ValueError("last_reviewed_at 날짜 형식이 올바르지 않아요.") from exc
        month = last.month + 3
        year = last.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        day = min(last.day, monthrange(year, month)[1])
        due = date(year, month, day)
    else:
        due = today
    return {"last_reviewed_at": last_reviewed_at, "next_review_date": due.isoformat(), "is_due": today >= due}
