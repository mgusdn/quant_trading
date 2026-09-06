"""오프라인 mock 테스트: 실제 API 없이 인증·재시도·파싱 로직 검증."""
from __future__ import annotations

import asyncio
import contextlib
import csv
import dataclasses
import io
import json
import math
import os
import random
import tempfile
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from toss import TossClient, market, account, backtest, cache, notify_telegram, order, portfolio, rebalance, screen, tax
from toss.client import LIVE_TRADING_CONFIRMATION, LIVE_TRADING_ENV, TossApiError
from toss.config import Credentials
from toss.ws import TossStream
from offline_evaluation import build_cases, evaluate
from main import (
    cmd_backtest, cmd_cancel, cmd_compare, cmd_optimize, cmd_screen,
    cmd_signal, cmd_stresstest, cmd_trade, cmd_validate,
)


class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}
        self.content = json.dumps(self._body).encode()
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


def make_client():
    return TossClient(creds=Credentials("id", "secret", "12345"))


def _pilot_store_gate_fields(record_count: int = 13) -> dict:
    return {
        "stored_observations": record_count,
        "current_policy_observations": record_count,
        "observation_store_integrity": {
            "status": "sealed",
            "data_source": portfolio.ACCOUNT_OBSERVATION_FILE_DATA_SOURCE,
            "record_count": record_count,
            "observations_sha256": "a" * 64,
            "record_sha256": "b" * 64,
        },
    }


def test_token_and_prices():
    c = make_client()
    calls = []

    def fake_request(method, url, **kw):
        calls.append((method, url))
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok123", "expires_in": 3600})
        assert kw["headers"]["Authorization"] == "Bearer tok123"
        return FakeResp(200, {"result": [
            {"symbol": "005930", "lastPrice": 79000, "currency": "KRW",
             "timestamp": "2026-08-21T10:00:00+09:00"}]})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        rows = market.get_prices(c, ["005930"])
    assert rows[0]["lastPrice"] == 79000
    # 토큰 캐시 확인: 두 번째 호출은 토큰 재발급 없이
    with mock.patch.object(c.session, "request", side_effect=fake_request):
        market.get_prices(c, ["005930"])
    token_calls = [u for _, u in calls if u.endswith("/oauth2/token")]
    assert len(token_calls) == 1, "토큰이 캐시되지 않았어요"
    print("✅ 토큰 발급/캐시 + 현재가 파싱 OK")


def test_429_retry_and_candles():
    c = make_client()
    state = {"n": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        state["n"] += 1
        if state["n"] == 1:
            return FakeResp(429, {"error": "rate"}, {"Retry-After": "0"})
        return FakeResp(200, {"result": [{
            "candles": [{"timestamp": "2026-08-21", "openPrice": 1, "highPrice": 2,
                         "lowPrice": 0.5, "closePrice": 1.5, "volume": 100,
                         "currency": "KRW"}],
            "nextBefore": None}]})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        page = market.get_candles(c, "005930", "1d", 10)
    assert page["candles"][0]["closePrice"] == 1.5
    assert state["n"] == 2, "429 후 재시도가 일어나지 않았어요"
    print("✅ 429 Retry-After 재시도 + 캔들 파싱 OK")


def test_401_reauth():
    c = make_client()
    state = {"tokens": 0, "api": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            state["tokens"] += 1
            return FakeResp(200, {"access_token": f"tok{state['tokens']}",
                                  "expires_in": 3600})
        state["api"] += 1
        if state["api"] == 1:
            return FakeResp(401, {"error": "expired"})
        assert kw["headers"]["Authorization"] == "Bearer tok2"
        return FakeResp(200, {"result": []})

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        market.get_prices(c, ["AAPL"])
    assert state["tokens"] == 2, "401 후 토큰 재발급이 일어나지 않았어요"
    print("✅ 401 → 토큰 재발급 → 재시도 OK")


def test_accounts_and_holdings():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/accounts"):
            assert "X-Tossinvest-Account" not in kw["headers"], \
                "accounts 조회에는 계좌 헤더가 필요 없어요"
            return FakeResp(200, {"result": [
                {"accountNo": "111-222", "accountSeq": 12345, "accountType": "BROKERAGE"}]})
        if url.endswith("/api/v1/holdings"):
            assert kw["headers"].get("X-Tossinvest-Account") == "12345"
            return FakeResp(200, {"result": {
                "marketValue": {"amount": 1000000},
                "profitLoss": {"amount": 50000, "rate": 0.05},
                "items": [{"symbol": "005930", "name": "삼성전자", "quantity": 10,
                           "lastPrice": 79000, "averagePurchasePrice": 75000,
                           "profitLoss": {"rate": 0.0533}}]}})
        raise AssertionError(f"예상치 못한 URL: {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        accts = account.get_accounts(c)
        assert accts[0]["accountSeq"] == 12345
        c.creds = Credentials("id", "secret", "12345")  # accounts 조회로 얻은 값 설정
        ov = account.get_holdings(c)
    assert ov["items"][0]["symbol"] == "005930"
    print("✅ 계좌 목록(헤더 없음) + 보유종목(헤더 있음) 조회 OK")


def test_get_exchange_rate_uses_official_currency_contract():
    """공식 요청 통화와 응답 통화·rate가 일치해야 한다."""
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/exchange-rate"):
            assert kw["params"] == {
                "baseCurrency": "USD", "quoteCurrency": "KRW",
            }
            return FakeResp(200, {"result": {
                "baseCurrency": "USD", "quoteCurrency": "KRW", "rate": "1350.5",
                "validFrom": "2026-09-05T12:00:00+09:00",
                "validUntil": "2026-09-05T12:01:00+09:00",
            }})
        raise AssertionError(f"예상치 못한 URL: {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request):
        rate = market.get_exchange_rate(
            c, " usd/krw ",
            now=datetime(2026, 9, 5, 3, 0, 30, tzinfo=timezone.utc),
        )
    assert rate == 1350.5
    print("✅ get_exchange_rate: 공식 base/quote 요청·응답 계약 OK")


def test_get_exchange_rate_rejects_invalid_request_and_response():
    class StubClient:
        def __init__(self, payload):
            self.payload = payload

        def get(self, _path, *, params):
            return self.payload

    for pair in ("EUR/KRW", "USD/USD", "USDKRW", ""):
        try:
            market.get_exchange_rate(StubClient({}), pair)
            raise AssertionError(f"지원하지 않는 통화쌍을 거부해야 해요: {pair}")
        except ValueError:
            pass

    invalid_payloads = [
        {"result": []},
        {"result": {"baseCurrency": "KRW", "quoteCurrency": "USD", "rate": 1400}},
        {"result": {"baseCurrency": "USD", "quoteCurrency": "KRW"}},
        {"result": {"baseCurrency": "USD", "quoteCurrency": "KRW", "rate": True}},
        {"result": {"baseCurrency": "USD", "quoteCurrency": "KRW", "rate": 0}},
        {"result": {"baseCurrency": "USD", "quoteCurrency": "KRW", "rate": -1}},
        {"result": {"baseCurrency": "USD", "quoteCurrency": "KRW", "rate": "nan"}},
    ]
    for payload in invalid_payloads:
        try:
            market.get_exchange_rate(StubClient(payload))
            raise AssertionError(f"잘못된 환율 응답을 거부해야 해요: {payload}")
        except RuntimeError:
            pass

    valid_base = {
        "baseCurrency": "USD", "quoteCurrency": "KRW", "rate": "1400",
        "validFrom": "2026-09-05T12:00:00+09:00",
        "validUntil": "2026-09-05T12:01:00+09:00",
    }
    invalid_time_payloads = [
        {**valid_base, "validFrom": None},
        {**valid_base, "validUntil": "2026-09-05T12:01:00"},
        {**valid_base, "validUntil": "2026-09-05T11:59:00+09:00"},
    ]
    for payload in invalid_time_payloads:
        try:
            market.get_exchange_rate(
                StubClient({"result": payload}),
                now=datetime(2026, 9, 5, 3, 0, 30, tzinfo=timezone.utc),
            )
            raise AssertionError(f"잘못된 환율 유효시간을 거부해야 해요: {payload}")
        except RuntimeError:
            pass
    for checked_at in (
        datetime(2026, 9, 5, 2, 59, 59, tzinfo=timezone.utc),
        datetime(2026, 9, 5, 3, 1, 0, tzinfo=timezone.utc),
    ):
        try:
            market.get_exchange_rate(
                StubClient({"result": valid_base}), now=checked_at,
            )
            raise AssertionError("유효시간 밖의 환율 응답을 거부해야 해요")
        except RuntimeError:
            pass
    try:
        market.get_exchange_rate(
            StubClient({"result": valid_base}), now=datetime(2026, 9, 5, 3, 0, 30),
        )
        raise AssertionError("시간대 없는 환율 확인 시각을 거부해야 해요")
    except ValueError:
        pass
    print("✅ get_exchange_rate: 통화쌍·값·공식 유효시간 검증 OK")


def test_tax_overseas_stock_deduction_status_within_over_and_loss_cases():
    within = tax.overseas_stock_deduction_status([1_000_000])
    assert within["total_realized_krw"] == 1_000_000
    assert within["deduction_limit_krw"] == tax.OVERSEAS_STOCK_ANNUAL_DEDUCTION_KRW
    assert within["remaining_deduction_krw"] == 1_500_000
    assert within["taxable_gain_krw"] == 0

    over = tax.overseas_stock_deduction_status([2_000_000, 1_500_000])
    assert over["total_realized_krw"] == 3_500_000
    assert over["remaining_deduction_krw"] == 0
    assert over["taxable_gain_krw"] == 1_000_000

    loss = tax.overseas_stock_deduction_status([-500_000, 200_000])
    assert loss["total_realized_krw"] == -300_000
    assert loss["remaining_deduction_krw"] == tax.OVERSEAS_STOCK_ANNUAL_DEDUCTION_KRW
    assert loss["taxable_gain_krw"] == 0
    print("✅ tax.overseas_stock_deduction_status: 한도 이내/초과/순손실 케이스 OK")


def test_tax_suggest_sell_for_tax_within_limit_says_no_extra_tax():
    result = tax.suggest_sell_for_tax([], 1_000_000)
    assert result["would_be_taxable"] is False
    assert result["additional_taxable_krw"] == 0
    assert "세금이 없을 것" in result["recommendation"]
    print("✅ tax.suggest_sell_for_tax: 공제 한도 이내 → 세금 없음 안내 OK")


def test_tax_suggest_sell_for_tax_over_limit_warns_additional_tax():
    result = tax.suggest_sell_for_tax([2_000_000], 1_000_000)
    assert result["would_be_taxable"] is True
    assert result["additional_taxable_krw"] == 500_000
    assert "과세 대상 이익" in result["recommendation"]
    print("✅ tax.suggest_sell_for_tax: 공제 한도 초과 → 추가 과세 경고 OK")


def test_tax_suggest_sell_for_tax_loss_position_suggests_offset():
    result = tax.suggest_sell_for_tax([2_000_000], -300_000)
    assert result["would_be_taxable"] is False
    assert "손실" in result["recommendation"]
    print("✅ tax.suggest_sell_for_tax: 미실현 손실 포지션 → 상쇄 안내 OK")


def test_tax_isa_loss_offset_summary_mixes_gains_and_losses():
    summary = tax.isa_loss_offset_summary([1_000_000, -400_000, 250_000, -100_000])
    assert summary["total_gains_krw"] == 1_250_000
    assert summary["total_losses_krw"] == -500_000
    assert summary["net_gain_krw"] == 750_000
    print("✅ tax.isa_loss_offset_summary: 이익/손실 섞인 리스트 순손익 계산 OK")


def test_rebalance_compute_plan_flags_over_and_underweight_symbols():
    # 총 100만원: 005930 90만원(90%) vs 목표 40% → 과다보유(SELL), 069500 10만원(10%) vs 목표 60% → 과소보유(BUY)
    plan = rebalance.compute_rebalance_plan(
        {"005930": 900_000, "069500": 100_000},
        {"005930": 0.4, "069500": 0.6},
        threshold_pct=5.0,
    )
    assert plan["total_value"] == 1_000_000
    assert plan["current_weights"]["005930"] == 90.0
    assert plan["current_weights"]["069500"] == 10.0
    assert plan["target_weights"]["005930"] == 40.0
    assert plan["target_weights"]["069500"] == 60.0

    by_symbol = {s["symbol"]: s for s in plan["suggestions"]}
    assert by_symbol["005930"]["action"] == "SELL"
    assert by_symbol["005930"]["diff_pct"] == 50.0
    assert by_symbol["005930"]["amount"] == 500_000
    assert by_symbol["069500"]["action"] == "BUY"
    assert by_symbol["069500"]["diff_pct"] == -50.0
    assert by_symbol["069500"]["amount"] == 500_000
    print("✅ rebalance.compute_rebalance_plan: 과다/과소 보유 종목 각각 SELL/BUY 방향 OK")


def test_rebalance_compute_plan_rejects_target_weights_not_summing_to_one():
    try:
        rebalance.compute_rebalance_plan({"005930": 100.0}, {"005930": 0.4, "069500": 0.5})
        raise AssertionError("ValueError 가 발생해야 해요")
    except ValueError as e:
        assert "1.0" in str(e)
    print("✅ rebalance.compute_rebalance_plan: target_weights 합이 1.0이 아니면 ValueError OK")


def test_rebalance_compute_plan_excludes_diffs_within_threshold():
    # 002:48%, 목표 50% → 차이 2%p, threshold 5%p 이내라 제안에서 제외돼야 함
    plan = rebalance.compute_rebalance_plan(
        {"005930": 480_000, "069500": 520_000},
        {"005930": 0.5, "069500": 0.5},
        threshold_pct=5.0,
    )
    assert plan["suggestions"] == []
    print("✅ rebalance.compute_rebalance_plan: threshold_pct 이내 차이는 제안 제외 OK")


def test_rebalance_compute_plan_treats_new_symbol_as_zero_current_weight():
    # 069500 은 아직 안 산 종목 — holdings 에 없음 → 현재 비중 0%로 취급, 목표 30%라 BUY 제안
    plan = rebalance.compute_rebalance_plan(
        {"005930": 1_000_000},
        {"005930": 0.7, "069500": 0.3},
        threshold_pct=5.0,
    )
    assert plan["current_weights"]["069500"] == 0.0
    by_symbol = {s["symbol"]: s for s in plan["suggestions"]}
    assert by_symbol["069500"]["action"] == "BUY"
    assert by_symbol["069500"]["current_pct"] == 0.0
    print("✅ rebalance.compute_rebalance_plan: holdings에 없는 신규 종목 현재비중 0% 취급 OK")


def _portfolio_profile(**overrides):
    value = {
        "schema_version": 1,
        "age": 23,
        "primary_goal": "장기 자산 형성",
        "horizon_years": 25,
        "near_term_funds_separated": True,
        "toss_holdings_scope_confirmed": True,
        "emergency_fund_months": 6,
        "income_stability": "stable",
        "debt_status": "none",
        "max_loss_tolerance": "over_25",
        "loss_reaction": "hold",
        "experience_level": "none",
        "target_amount_krw": 100_000_000,
        "target_amount_basis": "future_nominal",
        "inflation_assumption_pct": 0,
        "monthly_contribution_krw": 300_000,
        "monthly_contribution_day": 25,
        "investable_assets_krw": 10_000_000,
        "total_financial_assets_krw": 19_000_000,
        "monthly_essential_expenses_krw": 1_000_000,
        "monthly_net_income_krw": 3_000_000,
        "monthly_debt_payments_krw": 200_000,
        "emergency_reserve_krw": 6_000_000,
        "near_term_spending_krw": 2_000_000,
        "near_term_protected_funds_krw": 2_000_000,
        "planned_lump_sum_krw": 0,
        "max_loss_budget_krw": 2_000_000,
        "additional_annual_cost_pct": 1,
        "rebalance_cost_bps": 25,
        "confirmed_risk_level": None,
        "classification_overrides": {},
    }
    value.update(overrides)
    return value


def _signed_operating_review(review, policy_fingerprint):
    """현재 서버가 저장하는 분기 점검 보호 형식 테스트 도우미."""
    baseline_only = bool(review.get("baseline_only"))
    rules_followed = bool(review.get("rules_followed"))
    signed = {
        "schema_version": portfolio.OPERATING_REVIEW_SCHEMA_VERSION,
        "record_integrity_version": portfolio.OPERATING_REVIEW_INTEGRITY_VERSION,
        "data_source": "portfolio_review_endpoint",
        "reviewed_at": review["reviewed_at"],
        "no_impulse_trades": review.get(
            "no_impulse_trades", baseline_only or rules_followed,
        ),
        "protected_funds_untouched": review.get(
            "protected_funds_untouched", True,
        ),
        "allocation_based_decisions": review.get(
            "allocation_based_decisions", True,
        ),
        "rules_followed": rules_followed,
        "baseline_only": baseline_only,
        "policy_fingerprint": policy_fingerprint,
    }
    signed["record_sha256"] = portfolio.operating_review_record_sha256(signed)
    return signed


def _security_reference(
    security_type: str,
    *,
    status: str = "ACTIVE",
    market_name: str = "NASDAQ",
    currency: str = "KRW",
    leverage_factor: str | None = None,
    active_warning_types: tuple[str, ...] = (),
) -> dict:
    is_korean = market_name in {"KOSPI", "KOSDAQ", "KR_ETC"}
    return {
        "security_type": security_type,
        "status": status,
        "market": market_name,
        "currency": currency,
        "leverage_factor": leverage_factor,
        "korean_market_detail_present": is_korean,
        "liquidation_trading": False if is_korean else None,
        "krx_trading_suspended": False if is_korean else None,
        "nxt_supported": False if is_korean else None,
        "nxt_trading_suspended": None,
        "active_warnings_checked": is_korean,
        "active_warning_types": list(active_warning_types),
    }


def test_portfolio_assessment_uses_more_conservative_axis_and_blocks_upward_override():
    novice = portfolio.assess_profile(_portfolio_profile())
    assert novice["capacity_level"] == "aggressive"
    assert novice["willingness_level"] == "moderate"
    assert novice["recommended_risk_level"] == "moderate"

    experienced = portfolio.assess_profile(_portfolio_profile(experience_level="over_3y"))
    assert experienced["recommended_risk_level"] == "aggressive"

    try:
        portfolio.assess_profile(_portfolio_profile(confirmed_risk_level="aggressive"))
        raise AssertionError("추천보다 높은 등급은 거부해야 해요")
    except ValueError as e:
        assert "올릴 수 없" in str(e)
    print("✅ portfolio.assess_profile: 감내능력/성향 중 보수적 등급 + 상향 선택 거부 OK")


def test_portfolio_assessment_score_boundaries():
    capacity_cases = [
        (_portfolio_profile(age=60, horizon_years=4, emergency_fund_months=6), 0, "defensive"),
        (_portfolio_profile(age=45, horizon_years=4, emergency_fund_months=6), 1, "moderate"),
        (_portfolio_profile(age=30, horizon_years=20, emergency_fund_months=4,
                            income_stability="variable"), 4, "moderate"),
        (_portfolio_profile(age=30, horizon_years=20, emergency_fund_months=6,
                            income_stability="variable"), 5, "aggressive"),
    ]
    for profile_value, score, level in capacity_cases:
        result = portfolio.assess_profile(profile_value)
        assert result["capacity_score"] == score
        assert result["capacity_level"] == level

    willingness_cases = [
        ({"max_loss_tolerance": "up_to_10", "loss_reaction": "sell_all", "experience_level": "none"}, 0, "defensive"),
        ({"max_loss_tolerance": "over_25", "loss_reaction": "sell_all", "experience_level": "none"}, 2, "defensive"),
        ({"max_loss_tolerance": "up_to_25", "loss_reaction": "sell_some", "experience_level": "under_3y"}, 3, "moderate"),
        ({"max_loss_tolerance": "over_25", "loss_reaction": "hold", "experience_level": "none"}, 4, "moderate"),
        ({"max_loss_tolerance": "over_25", "loss_reaction": "hold", "experience_level": "under_3y"}, 5, "aggressive"),
    ]
    for overrides, score, level in willingness_cases:
        result = portfolio.assess_profile(_portfolio_profile(**overrides))
        assert result["willingness_score"] == score
        assert result["willingness_level"] == level
    print("✅ portfolio.assess_profile: 재무·심리 점수 모든 등급 경계값 OK")


def test_portfolio_assessment_preparation_blockers_disable_ready_status():
    result = portfolio.assess_profile(_portfolio_profile(
        horizon_years=2, emergency_fund_months=1,
        near_term_funds_separated=False, debt_status="high_interest",
    ))
    assert result["status"] == "action_required"
    assert len(result["blockers"]) == 4

    try:
        portfolio.assess_profile(_portfolio_profile(planned_lump_sum_krw=10_000_001))
        raise AssertionError("신규 투입 검토액이 투자 가능 자산을 넘으면 거부해야 해요")
    except ValueError as error:
        assert "투자 가능 자산보다" in str(error)

    for field in (
        "emergency_fund_months", "monthly_contribution_krw", "max_loss_budget_krw",
    ):
        for invalid_value in (float("inf"), float("nan")):
            try:
                portfolio.assess_profile(_portfolio_profile(**{field: invalid_value}))
                raise AssertionError(f"{field}의 유한하지 않은 값은 거부해야 해요")
            except ValueError as error:
                assert "유한한 0 이상" in str(error)
    print("✅ portfolio.assess_profile: 단기자금/기간/비상금/고금리부채 준비 단계 OK")


def test_portfolio_protected_capital_guard_reconciles_actual_amounts():
    stable = portfolio.build_protected_capital_guard(_portfolio_profile(
        emergency_fund_months=4,
        total_financial_assets_krw=15_000_000,
        monthly_essential_expenses_krw=1_000_000,
        emergency_reserve_krw=3_000_000,
        near_term_spending_krw=2_000_000,
        near_term_protected_funds_krw=2_000_000,
    ))
    assert stable["status"] == "ready"
    assert stable["required_emergency_months"] == 3
    assert stable["actual_emergency_months"] == 3
    assert stable["available_investable_assets_krw"] == 10_000_000
    assert stable["unallocated_financial_assets_krw"] == 0
    assert stable["monthly_surplus_before_investing_krw"] == 1_800_000
    assert stable["monthly_cashflow_after_contribution_krw"] == 1_500_000

    variable = portfolio.build_protected_capital_guard(_portfolio_profile(
        emergency_fund_months=4, income_stability="variable",
        emergency_reserve_krw=3_000_000,
    ))
    assert variable["status"] == "insufficient_emergency"
    assert variable["required_emergency_months"] == 6
    assert variable["meets_large_allocation_standard"] is False

    missing = portfolio.build_protected_capital_guard(_portfolio_profile(
        total_financial_assets_krw=0,
    ))
    assert missing["status"] == "needs_inputs"

    missing_income = portfolio.build_protected_capital_guard(_portfolio_profile(
        monthly_net_income_krw=0,
    ))
    assert missing_income["status"] == "needs_inputs"

    cashflow_shortfall = portfolio.build_protected_capital_guard(_portfolio_profile(
        monthly_net_income_krw=1_400_000,
        monthly_essential_expenses_krw=1_000_000,
        monthly_debt_payments_krw=200_000,
        monthly_contribution_krw=300_000,
    ))
    assert cashflow_shortfall["status"] == "cashflow_shortfall"
    assert cashflow_shortfall["available_monthly_contribution_krw"] == 200_000
    assert cashflow_shortfall["monthly_cashflow_after_contribution_krw"] == -100_000
    assert "100,000원 커요" in cashflow_shortfall["message"]

    near_term_shortfall = portfolio.build_protected_capital_guard(_portfolio_profile(
        near_term_spending_krw=3_000_000,
        near_term_protected_funds_krw=2_000_000,
    ))
    assert near_term_shortfall["status"] == "insufficient_near_term"
    assert "1,000,000원" in near_term_shortfall["message"]

    double_counted = portfolio.build_protected_capital_guard(_portfolio_profile(
        total_financial_assets_krw=17_999_999,
    ))
    assert double_counted["status"] == "overallocated"
    assert double_counted["unallocated_financial_assets_krw"] == -1

    for field, invalid in (("emergency_reserve_krw", -1), ("total_financial_assets_krw", float("nan"))):
        try:
            portfolio.build_protected_capital_guard(_portfolio_profile(**{field: invalid}))
            raise AssertionError("보호자금의 음수·비유한 입력은 거부해야 해요")
        except ValueError as error:
            assert "유한한 0 이상" in str(error)
    print("✅ portfolio.build_protected_capital_guard: 비상금·단기지출·총자산 금액 대조 OK")


def test_portfolio_allocations_sum_to_100_for_every_profile_and_regime():
    for risk in portfolio.RISK_LEVELS:
        for regime in portfolio.REGIME_TILTS:
            allocation = portfolio.target_allocation(risk, regime)
            assert abs(sum(allocation["final"].values()) - 100.0) < 1e-9
            assert all(value >= 0 for value in allocation["final"].values())
    aggressive_on = portfolio.target_allocation("aggressive", "risk_on")
    assert aggressive_on["final"] == {"equity": 85.0, "bond": 7.0, "gold": 3.0, "cash": 5.0}
    print("✅ portfolio.target_allocation: 모든 등급/국면 합 100% + 음수 없음 OK")


def test_portfolio_market_regime_uses_completed_months_and_ignores_current_month():
    months = [
        (2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2), (2026, 3),
        (2026, 4), (2026, 5), (2026, 6), (2026, 7), (2026, 8),
    ]
    candles = [
        {"timestamp": f"{year:04d}-{month:02d}-28T00:00:00+00:00", "closePrice": 100 + i * 10}
        for i, (year, month) in enumerate(months)
    ]
    # 진행 중인 9월의 급락은 판정에 들어가면 안 된다.
    candles.append({"timestamp": "2026-09-02T00:00:00+00:00", "closePrice": 1})
    result = portfolio.analyze_market_regime(candles, as_of=date(2026, 9, 4))
    assert result["regime"] == "risk_on"
    assert result["data_as_of"] == "2026-08-28"
    assert [row["month"] for row in result["evidence"]] == ["2026-07", "2026-08"]

    stale = portfolio.analyze_market_regime(candles[:-2], as_of=date(2026, 9, 4))
    assert stale["regime"] == "unavailable" and stale["is_stale"] is True

    # 마지막 두 달이 서로 다른 쪽이면 중립이며, 현재 달과 미래 데이터는 무시한다.
    mixed = [dict(row) for row in candles[:-1]]
    mixed[-1]["closePrice"] = 1
    mixed.extend([
        {"timestamp": "2026-09-30T00:00:00+00:00", "closePrice": 9999},
        {"timestamp": "2027-01-31T00:00:00+00:00", "closePrice": 9999},
    ])
    neutral = portfolio.analyze_market_regime(mixed, as_of=date(2026, 9, 4))
    assert neutral["regime"] == "neutral"
    assert [row["month"] for row in neutral["evidence"]] == ["2026-07", "2026-08"]

    flat = [{**row, "closePrice": 100} for row in candles[:-1]]
    equal = portfolio.analyze_market_regime(flat, as_of=date(2026, 9, 4))
    assert equal["regime"] == "neutral"
    assert [row["position"] for row in equal["evidence"]] == ["equal", "equal"]

    invalid = [dict(row) for row in flat]
    invalid[-1]["closePrice"] = float("nan")
    try:
        portfolio.analyze_market_regime(invalid, as_of=date(2026, 9, 4))
        raise AssertionError("유한하지 않은 VT 종가는 거부해야 해요")
    except ValueError as error:
        assert "유한한 값" in str(error)

    # 개수만 11개라고 충분하지 않다. 최근 11개 완료 월이 실제로 연속되어야 한다.
    gap_months = [(2025, 9), *months]
    gap = [
        {"timestamp": f"{year:04d}-{month:02d}-28T00:00:00+00:00", "closePrice": 100 + i}
        for i, (year, month) in enumerate(gap_months)
        if (year, month) != (2026, 3)
    ]
    gap_result = portfolio.analyze_market_regime(gap, as_of=date(2026, 9, 4))
    assert gap_result["regime"] == "unavailable"
    assert "연속되지 않아요" in gap_result["reason"]

    early_month_end = [dict(row) for row in candles[:-1]]
    early_month_end[5]["timestamp"] = "2026-03-10T00:00:00+00:00"
    early_result = portfolio.analyze_market_regime(early_month_end, as_of=date(2026, 9, 4))
    assert early_result["regime"] == "unavailable"
    assert "월말 종가로 확인할 수 없어요" in early_result["reason"]

    conflicting_duplicate = [*candles[:-1], {
        "timestamp": candles[-2]["timestamp"],
        "closePrice": candles[-2]["closePrice"] + 1,
    }]
    try:
        portfolio.analyze_market_regime(conflicting_duplicate, as_of=date(2026, 9, 4))
        raise AssertionError("같은 시각의 서로 다른 종가를 임의 선택하면 안 돼요")
    except ValueError as error:
        assert "같은 timestamp" in str(error)

    missing_timezone = [dict(row) for row in candles[:-1]]
    missing_timezone[0]["timestamp"] = "2025-10-28"
    try:
        portfolio.analyze_market_regime(missing_timezone, as_of=date(2026, 9, 4))
        raise AssertionError("시간대 없는 시장 시각을 자동 해석하면 안 돼요")
    except ValueError as error:
        assert "시간대" in str(error)
    print("✅ portfolio.analyze_market_regime: 연속 월·월말 근접·중복·시간대 검증 + 미래 데이터 차단 OK")


def test_portfolio_market_overlay_compares_drawdown_and_turnover_without_tuning():
    months = [
        (2025, 1), (2025, 2), (2025, 3), (2025, 4), (2025, 5), (2025, 6),
        (2025, 7), (2025, 8), (2025, 9), (2025, 10), (2025, 11), (2025, 12),
        (2026, 1), (2026, 2),
    ]
    closes = [100] * 9 + [110, 120, 80, 70, 75]
    candles = [
        {"timestamp": f"{year:04d}-{month:02d}-28T00:00:00+00:00", "closePrice": close}
        for (year, month), close in zip(months, closes)
    ]
    # 진행 중인 달 급등은 직전 신호와 성과 양쪽에서 빠져야 한다.
    candles.append({"timestamp": "2026-03-01T00:00:00+00:00", "closePrice": 9999})
    result = portfolio.evaluate_market_overlay(candles, "moderate", as_of=date(2026, 3, 4))
    assert result["observation_months"] == 3
    assert result["data_to"] == "2026-02"
    assert result["baseline"]["turnover_pct"] == 0
    assert result["overlay"]["turnover_pct"] > 0
    assert result["baseline"]["max_drawdown_pct"] >= 0
    assert result["overlay"]["max_drawdown_pct"] >= 0
    assert "최적화" in result["assumption"]

    incomplete = [
        row for row in candles
        if not str(row["timestamp"]).startswith("2025-06-")
    ]
    try:
        portfolio.evaluate_market_overlay(incomplete, "moderate", as_of=date(2026, 3, 4))
        raise AssertionError("월이 빠진 구간의 성과를 연속 수익률처럼 계산하면 안 돼요")
    except ValueError as error:
        assert "연속되지 않아요" in str(error)
    print("✅ portfolio.evaluate_market_overlay: 연속 월만 MDD·회전율 비교 + 미래참조 없음 OK")


def test_portfolio_contribution_policy_and_adherence_history():
    target = {"equity": 60.0, "bond": 25.0, "gold": 10.0, "cash": 5.0}
    split = portfolio.build_contribution_plan(300_001, 25, target)
    assert split["status"] == "ready"
    assert sum(split["allocations_krw"].values()) == 300_001
    assert split["allocations_krw"]["equity"] == 180_001

    underweight = portfolio.build_contribution_plan(
        10_000, 25, target,
        current_values_krw={"equity": 90_000, "bond": 0, "gold": 0, "cash": 10_000},
    )
    assert underweight["method"] == "underweight_first"
    assert underweight["allocations_krw"]["equity"] == 0
    assert sum(underweight["allocations_krw"].values()) == 10_000

    blocked = portfolio.build_contribution_plan(
        300_000, 25, target, can_invest=False, blocked_reason="손실 기준 확인 필요",
    )
    assert blocked["status"] == "blocked" and sum(blocked["allocations_krw"].values()) == 0
    assert blocked["reason"] == "손실 기준 확인 필요"

    profile = _portfolio_profile()
    protected_profile = portfolio.seal_profile_record({
        **profile,
        "updated_at": "2026-09-05T10:00:00+09:00",
    })
    assert portfolio.verify_profile_record(
        protected_profile, required=True,
    )["valid"] is True
    damaged_profile = json.loads(json.dumps(protected_profile))
    damaged_profile["max_loss_budget_krw"] += 1
    assert portfolio.verify_profile_record(
        damaged_profile, required=True,
    )["valid"] is False
    unknown_profile_version = dict(protected_profile)
    unknown_profile_version["profile_record_schema_version"] = 999
    unknown_profile_version.pop("profile_record_sha256")
    assert portfolio.profile_record_integrity_required(unknown_profile_version) is True
    assert portfolio.verify_profile_record(
        unknown_profile_version, required=True,
    )["valid"] is False
    methodology = portfolio.operating_policy_methodology()
    methodology_fingerprint = portfolio.operating_policy_methodology_fingerprint()
    core_methodology_fingerprint = portfolio.operating_policy_core_methodology_fingerprint()
    pilot_methodology_fingerprint = portfolio.account_pilot_methodology_fingerprint()
    policy_fingerprint = portfolio.operating_policy_fingerprint(profile, "moderate")
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, "moderate")
    assert methodology["policy_version"] == portfolio.OPERATING_POLICY_VERSION
    assert methodology["market_rule"]["cache"] == {
        "schema_version": 2,
        "record_integrity_version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_cache_record_except_record_sha256",
        "required_data_source": "toss_market_api",
        "completed_month_rollback_blocked": True,
        "invalid_or_legacy_treatment": "neutral_without_market_tilt",
        "checksum_is_signature": False,
    }
    assert methodology["rebalancing"]["threshold_pct"] == 5.0
    assert methodology["path_resampling"]["count"] == portfolio.PATH_RESAMPLE_COUNT
    assert methodology["rebalancing"]["trigger_scope"] == "any_asset_at_or_above_threshold"
    assert methodology["rebalancing"]["rebalance_scope_after_trigger"] == "all_nonzero_target_gaps"
    assert methodology["rebalancing"]["noncash_reduction_only_after_excess_cash"] is True
    assert methodology["account"]["pilot"]["large_cash_flow_pct"] == 10.0
    assert methodology["account"]["pilot"]["observation_schema_version"] == 5
    assert methodology["account"]["pilot"]["observation_integrity"] == {
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_observation_except_record_sha256",
        "required_for_current_policy": True,
        "mismatch_treatment": "invalid_and_block_all_amount_suggestions",
        "amount_treatment": (
            "block_contribution_rebalancing_entry_and_large_allocation"
        ),
        "checksum_is_signature": False,
    }
    assert methodology["account"]["pilot"]["observation_file_integrity"] == {
        "schema_version": 1,
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_observation_file_except_record_sha256",
        "source": "portfolio_observation_store",
        "record_count_and_order_bound": True,
        "required_for_current_policy": True,
        "legacy_treatment": "audit_only_and_migrate_on_next_write",
        "mismatch_treatment": "block_all_amount_suggestions",
        "checksum_is_signature": False,
    }
    assert methodology["account"]["pilot"]["cash_flow_valuation_schema_version"] == 2
    assert methodology["account"]["pilot"]["cash_flow_valuation_integrity"] == {
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_valuation_except_record_sha256",
        "required_for_current_policy": True,
        "mismatch_treatment": "exclude_from_linking_and_block_all_amount_suggestions",
        "checksum_is_signature": False,
    }
    assert methodology["account"]["pilot"]["cash_flow_valuation_file_integrity"] == {
        "schema_version": 1,
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_valuation_file_except_record_sha256",
        "source": "portfolio_cash_flow_valuation_store",
        "record_count_and_order_bound": True,
        "required_for_current_policy": True,
        "legacy_treatment": "audit_only_and_migrate_on_next_write",
        "mismatch_treatment": "block_all_amount_suggestions",
        "checksum_is_signature": False,
    }
    assert methodology["behavior"]["review_schema_version"] == 1
    assert methodology["behavior"]["review_integrity"] == {
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_review_except_record_sha256",
        "source": "portfolio_review_endpoint",
        "required_for_current_policy": True,
        "mismatch_treatment": "exclude_from_adherence_and_block_large_allocation",
        "checksum_is_signature": False,
    }
    assert methodology["account"]["pilot"]["subperiod_valuation_supported"] is True
    assert methodology["account"]["pilot"]["large_cash_flow_readiness_treatment"] == (
        "reset_streak_even_when_cash_flow_time_valued"
    )
    assert methodology["account"]["pilot"]["early_loss_checkpoint_supported"] is True
    assert methodology["account"]["pilot"]["early_loss_checkpoint_counts_as_monthly_return"] is False
    assert (
        methodology["account"]["pilot"]["observation_retention"]
        == "append_only_no_automatic_truncation"
    )
    assert (
        methodology["account"]["pilot"]["cash_flow_valuation_retention"]
        == "append_only_no_automatic_truncation"
    )
    assert (
        methodology["account"]["pilot"]["audit_write_serialization"]
        == "thread_lock_and_sidecar_flock"
    )
    assert (
        methodology["account"]["pilot"]["audit_write_durability"]
        == "file_fsync_atomic_replace_directory_fsync"
    )
    assert (
        methodology["account"]["pilot"]["long_gap_treatment"]
        == "preserve_as_restart_baseline_without_return"
    )
    assert methodology["account"]["pilot"]["long_gap_return_method"] == "not_calculated"
    assert (
        methodology["account"]["pilot"]["long_gap_loss_surveillance"]
        == "cash_flow_adjusted_endpoint_return_not_monthly_performance"
    )
    assert methodology["account"]["pilot"]["long_gap_erases_loss_breach"] is False
    assert methodology["account"]["pilot"]["measurement_breaks_erase_loss_breach"] is False
    assert (
        methodology["account"]["pilot"]["interval_loss_ceiling"]
        == "minimum_of_start_end_and_current"
    )
    assert methodology["account"]["pilot"]["later_ceiling_increase_erases_breach"] is False
    assert (
        methodology["account"]["pilot"]["loss_surveillance_scope"]
        == "all_valid_cash_flow_qualified_intervals_regardless_of_allocation_adherence"
    )
    assert methodology["account"]["pilot"]["allocation_deviation_erases_loss_breach"] is False
    assert (
        methodology["account"]["pilot"]["drawdown_observation_boundary"]
        == "recorded_endpoints_only"
    )
    assert methodology["account"]["pilot"]["intraperiod_troughs_captured"] is False
    assert (
        methodology["account"]["pilot"]["prior_policy_loss_experience"]
        == "analyze_each_policy_separately_without_linking_returns"
    )
    assert (
        methodology["account"]["pilot"]["cash_flow_correction_scope"]
        == "all_policy_observations_by_server_timestamp"
    )
    assert methodology["account"]["pilot"]["prior_policy_breach_correction_supported"] is True
    assert methodology["account"]["pilot"]["superseded_breach_calculation_retained"] is True
    assert (
        methodology["account"]["pilot"]["superseded_breach_effect"]
        == "audit_notice_only_not_active_breach"
    )
    assert (
        methodology["account"]["pilot"]["loss_breach_readiness_precedence"]
        == "blocked_regardless_of_operational_status"
    )
    assert (
        methodology["account"]["pilot"]["account_value_source"]
        == "toss_holdings_item_market_value_amount"
    )
    assert (
        methodology["account"]["pilot"]["holdings_summary_reconciliation"]
        == "per_currency_before_fx_required"
    )
    assert methodology["account"]["pilot"]["holdings_reconciliation_tolerance_pct"] == 0.01
    assert methodology["account"]["pilot"]["buying_power_added_after_holdings_reconciliation"] is True
    assert (
        methodology["account"]["pilot"]["buying_power_validation"]
        == "required_currency_match_finite_nonnegative_cash_buying_power"
    )
    assert (
        methodology["account"]["pilot"]["exchange_rate_validation"]
        == "official_pair_positive_finite_rate_and_current_validity_window"
    )
    assert methodology["account"]["pilot"]["holdings_api_scope_confirmation_required"] is True
    assert (
        methodology["account"]["pilot"]["security_type_source"]
        == "fresh_get_api_v1_stocks_for_all_current_holdings"
    )
    assert (
        methodology["account"]["classification"]["security_type_source"]
        == "fresh_get_api_v1_stocks_for_all_current_holdings"
    )
    assert (
        methodology["account"]["classification"]["missing_security_type_treatment"]
        == "unclassified_and_blocked"
    )
    assert (
        methodology["account"]["classification"]["active_warning_source"]
        == "fresh_get_api_v1_stocks_symbol_warnings_for_korean_current_holdings"
    )
    assert (
        methodology["account"]["classification"]["instrument_eligibility"]
        == (
            "active_non_suspended_non_liquidation_unleveraged_no_blocking_warning_and_"
            "registered_core_or_aggregate_satellite_limit_required"
        )
    )
    assert (
        methodology["account"]["classification"][
            "non_registry_satellite_total_limit_pct"
        ]
        == 10
    )
    assert methodology["instrument_registry"] == {
        "review_months": 3,
        "all_examples_required_for_amounts": True,
        "public_https_url_required": True,
        "automatic_network_verification": False,
        "stale_treatment": "block_amounts_and_large_allocation",
    }
    assert (
        methodology["account"]["pilot"]["ineligible_instrument_observation_treatment"]
        == "retain_loss_observations_but_block_amounts"
    )
    assert methodology["account"]["pilot"][
        "instrument_eligibility_snapshot_required_per_observation"
    ] is True
    assert methodology["account"]["pilot"]["ineligible_interval_treatment"] == (
        "exclude_from_adherence_but_retain_loss_surveillance"
    )
    assert methodology["account"]["buying_power"]["response_currency_must_match_request"] is True
    assert methodology["account"]["exchange_rate"]["response_pair_must_match_request"] is True
    assert methodology["account"]["exchange_rate"]["valid_from_and_valid_until_required"] is True
    assert (
        methodology["account"]["exchange_rate"][
            "current_time_must_be_inside_validity_window"
        ]
        is True
    )
    assert methodology["account"]["exchange_rate"]["reference_rate_not_execution_rate"] is True
    assert methodology["account"]["holdings_api_scope"]["user_confirmation_required"] is True
    assert (
        methodology["account"]["holdings_api_scope"][
            "unconfirmed_blocks_amounts_and_large_allocation"
        ]
        is True
    )
    assert (
        methodology["account"]["current_unrealized_loss_guard"]["source"]
        == "toss_holdings_item_profit_loss_amount_after_cost"
    )
    assert (
        methodology["account"]["current_unrealized_loss_guard"]["budget_basis"]
        == "negative_of_net_after_cost_profit_loss"
    )
    assert methodology["account"]["reference_loss_recheck"]["aggregation"] == "maximum_loss_pct"
    assert methodology["account"]["entry_comparison"]["each_step_live_recheck_required"] is True
    assert (
        methodology["account"]["entry_comparison"]["spendable_cash_source"]
        == "buying_power_capped_by_cash_class_excess"
    )
    assert (
        methodology["account"]["entry_comparison"]["maximum_new_cash_step_pct"]
        == 10
    )
    assert (
        methodology["account"]["entry_comparison"]["maximum_new_cash_step_boundary"]
        == "strictly_less_than"
    )
    assert (
        methodology["account"]["unobserved_cash_continuity"][
            "maximum_increase_pct"
        ]
        == 10
    )
    assert (
        methodology["account"]["unobserved_cash_continuity"][
            "boundary"
        ]
        == "strictly_less_than"
    )
    assert methodology["account"]["unobserved_account_scale"]["maximum_increase_pct"] == 10
    assert methodology["account"]["unobserved_account_scale"]["boundary"] == "strictly_less_than"
    assert methodology["account"]["interim_account_loss"]["boundary"] == "strictly_greater_than"
    assert (
        methodology["account"]["active_account_pilot_loss"]["active_breach_treatment"]
        == "block_contribution_rebalancing_entry_and_large_allocation"
    )
    assert methodology["account"]["active_account_pilot_loss"]["account_connection_required"] is False
    assert (
        methodology["account"]["active_account_pilot_loss"][
            "current_policy_superseded_breach_treatment"
        ]
        == "block_amounts_until_post_amendment_regular_observation"
    )
    assert methodology["account"]["active_account_pilot_loss"][
        "loss_checkpoint_clears_amendment_recheck"
    ] is False
    assert methodology["account"]["current_connected_account_required_for_large_allocation"] is True
    assert methodology["account"]["classification"]["registered_instrument_precedence"] is True
    assert methodology["account"]["classification"]["known_stock_forced_to_equity"] is True
    assert (
        methodology["account"]["pilot"]["classification_override_scope"]
        == "unregistered_non_stock_or_unknown_only"
    )
    assert methodology["historical_evidence"]["profile_binding_schema_version"] == 1
    assert methodology["historical_evidence"]["profile_evidence_revision_match_required"] is True
    assert methodology["historical_evidence"]["record_schema_version"] == 1
    assert methodology["historical_evidence"]["record_integrity"] == {
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_evidence_record_except_record_sha256",
        "source": "portfolio_evidence_endpoint",
        "required_for_current_policy": True,
        "mismatch_treatment": "block_historical_evidence_and_large_allocation",
        "checksum_is_signature": False,
    }
    assert methodology["profile"]["record_integrity"] == {
        "version": 1,
        "algorithm": "sha256_canonical_json",
        "scope": "entire_profile_except_profile_record_sha256",
        "source": "portfolio_profile_store",
        "required_for_current_policy": True,
        "mismatch_treatment": "block_all_portfolio_analysis_and_writes",
        "legacy_treatment": "require_explicit_profile_resave",
        "checksum_is_signature": False,
    }
    assert methodology_fingerprint.startswith("m42-")
    assert len(methodology_fingerprint.split("-", 1)[1]) == 64
    assert core_methodology_fingerprint.startswith("c42-")
    assert pilot_methodology_fingerprint.startswith("pm35-")
    assert policy_fingerprint.startswith("v42-")
    assert pilot_fingerprint.startswith("p35-")
    assert len(pilot_fingerprint.split("-", 1)[1]) == 64
    policy = portfolio.build_operating_policy(profile, "moderate")
    assert policy["policy_version"] == portfolio.OPERATING_POLICY_VERSION
    assert policy["policy_fingerprint"] == policy_fingerprint
    assert policy["account_pilot_policy_fingerprint"] == pilot_fingerprint
    assert policy["methodology_fingerprint"] == methodology_fingerprint
    assert policy["core_methodology_fingerprint"] == core_methodology_fingerprint
    assert policy["account_pilot_methodology_fingerprint"] == pilot_methodology_fingerprint
    assert "보장하지 않" in policy["guarantee_boundary"]
    assert "총자산 전부가 아니라" in policy["investable_asset_boundary"]
    assert len(policy["rules"]) == 6
    assert "2,000,000원" in policy["loss_contract"]["declared_tolerance"]
    unchanged_metadata = {
        **profile, "updated_at": "2026-09-04T00:00:00+09:00",
        "review_history": [{"reviewed_at": "2026-07-01", "rules_followed": True}],
    }
    assert portfolio.operating_policy_fingerprint(unchanged_metadata, "moderate") == policy_fingerprint
    assert portfolio.account_pilot_policy_fingerprint(
        unchanged_metadata, "moderate",
    ) == pilot_fingerprint
    # 적립·시장 변동·프로필 재확인으로 달라지는 현재 금액은 실계좌 수익 관찰을
    # 끊지 않는다. 최신 금액과 손실예산은 분석 시 전체 이력에 다시 적용한다.
    for changed_amounts in (
        {"investable_assets_krw": 12_000_000},
        {"total_financial_assets_krw": 25_000_000},
        {"max_loss_budget_krw": 1_500_000},
        {"target_amount_krw": 120_000_000},
    ):
        assert portfolio.account_pilot_policy_fingerprint(
            {**profile, **changed_amounts}, "moderate",
        ) == pilot_fingerprint
    assert portfolio.account_pilot_policy_fingerprint(
        profile, "defensive",
    ) != pilot_fingerprint
    assert portfolio.account_pilot_policy_fingerprint(
        {**profile, "classification_overrides": {"CUSTOM": "equity"}}, "moderate",
    ) != pilot_fingerprint
    assert portfolio.account_pilot_policy_fingerprint(
        {**profile, "evidence_revision": 1}, "moderate",
    ) != pilot_fingerprint
    for invalid_revision in (-1, True, "1"):
        try:
            portfolio.account_pilot_policy_fingerprint(
                {**profile, "evidence_revision": invalid_revision}, "moderate",
            )
            raise AssertionError("잘못된 증거 개정 번호는 거부해야 해요")
        except ValueError as error:
            assert "증거 개정 번호" in str(error)
    with mock.patch.object(
        portfolio, "BASE_ALLOCATIONS",
        {**portfolio.BASE_ALLOCATIONS, "moderate": {
            **portfolio.BASE_ALLOCATIONS["moderate"], "equity": (
                portfolio.BASE_ALLOCATIONS["moderate"]["equity"] + 1
            ),
            "bond": portfolio.BASE_ALLOCATIONS["moderate"]["bond"] - 1,
        }},
    ):
        assert portfolio.account_pilot_policy_fingerprint(
            profile, "moderate",
        ) != pilot_fingerprint
    with mock.patch.object(
        portfolio, "REGIME_TILTS",
        {**portfolio.REGIME_TILTS, "neutral": {
            **portfolio.REGIME_TILTS["neutral"], "equity": (
                portfolio.REGIME_TILTS["neutral"]["equity"] + 1
            ),
            "bond": portfolio.REGIME_TILTS["neutral"]["bond"] - 1,
        }},
    ):
        assert portfolio.account_pilot_policy_fingerprint(
            profile, "moderate",
        ) != pilot_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "max_loss_budget_krw": 2_500_000}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "target_amount_krw": 120_000_000}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "target_amount_basis": "today"}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "inflation_assumption_pct": 2}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "additional_annual_cost_pct": 1.5}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "rebalance_cost_bps": 30}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "emergency_reserve_krw": 6_500_000}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "monthly_debt_payments_krw": 300_000}, "moderate",
    ) != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(profile, "defensive") != policy_fingerprint
    assert portfolio.operating_policy_fingerprint(
        {**profile, "evidence_revision": 1}, "moderate",
    ) != policy_fingerprint
    for invalid_revision in (-1, True, "1"):
        try:
            portfolio.operating_policy_fingerprint(
                {**profile, "evidence_revision": invalid_revision}, "moderate",
            )
            raise AssertionError("잘못된 증거 개정 번호는 거부해야 해요")
        except ValueError as error:
            assert "증거 개정 번호" in str(error)
    with mock.patch.object(
        portfolio, "PATH_RESAMPLE_COUNT", portfolio.PATH_RESAMPLE_COUNT + 1,
    ):
        assert portfolio.operating_policy_methodology_fingerprint() != methodology_fingerprint
        assert portfolio.operating_policy_fingerprint(profile, "moderate") != policy_fingerprint
        assert portfolio.account_pilot_policy_fingerprint(
            profile, "moderate",
        ) == pilot_fingerprint
    with mock.patch.object(
        portfolio, "ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT",
        portfolio.ACCOUNT_PILOT_LARGE_CASH_FLOW_PCT + 1,
    ):
        assert portfolio.operating_policy_methodology_fingerprint() != methodology_fingerprint
        assert (
            portfolio.operating_policy_core_methodology_fingerprint()
            != core_methodology_fingerprint
        )
        assert portfolio.operating_policy_fingerprint(
            profile, "moderate",
        ) != policy_fingerprint
        assert portfolio.account_pilot_methodology_fingerprint() != pilot_methodology_fingerprint
        assert portfolio.account_pilot_policy_fingerprint(
            profile, "moderate",
        ) != pilot_fingerprint
    with mock.patch.object(
        portfolio, "OPERATING_POLICY_VERSION", portfolio.OPERATING_POLICY_VERSION + 1,
    ):
        assert portfolio.operating_policy_fingerprint(
            profile, "moderate",
        ) != policy_fingerprint
        assert portfolio.account_pilot_methodology_fingerprint() == pilot_methodology_fingerprint
        assert portfolio.account_pilot_policy_fingerprint(
            profile, "moderate",
        ) == pilot_fingerprint

    adherence = portfolio.summarize_adherence([
        {"reviewed_at": "2026-01-01", "rules_followed": True},
        {"reviewed_at": "2026-04-01", "rules_followed": False},
        {"reviewed_at": "2026-07-01", "rules_followed": True},
    ])
    assert adherence == {
        "completed_reviews": 3, "followed_reviews": 2, "current_streak": 1,
        "quarterly_streak": 1, "latest_reviewed_at": "2026-07-01",
        "policy_records": 3, "baseline_recorded_at": None,
        "stored_reviews": 3, "usable_reviews": 3, "excluded_policy_reviews": 0,
        "record_integrity_required": False,
        "record_integrity_version": 1, "record_schema_version": 1,
        "record_integrity_checked_records": 0,
        "record_integrity_verified_records": 0,
        "record_integrity_error_records": 0,
        "record_integrity_boundary": (
            "각 점검의 전체 내용 체크섬으로 API 밖 수정과 우발적 손상을 탐지해요. "
            "비밀키 전자서명이 아니므로 작성자 신원이나 수익·안전성을 인증하지는 않아요."
        ),
        "policy_fingerprint": None,
        "message": "최근 1개 연속 분기에서 운용 규칙을 지켰어요. 이 기록이 예측보다 믿을 만한 근거예요.",
    }
    scoped = portfolio.summarize_adherence([
        {"reviewed_at": "2026-01-01", "rules_followed": True},
        _signed_operating_review({
            "reviewed_at": "2026-04-01", "rules_followed": True,
        }, policy_fingerprint),
        _signed_operating_review({
            "reviewed_at": "2026-07-01", "rules_followed": True,
        }, policy_fingerprint),
    ], policy_fingerprint)
    assert scoped["completed_reviews"] == 2 and scoped["quarterly_streak"] == 2
    assert scoped["policy_records"] == 2 and scoped["baseline_recorded_at"] is None
    assert scoped["stored_reviews"] == 3 and scoped["excluded_policy_reviews"] == 1
    scoped_history = [
        _signed_operating_review({
            "reviewed_at": "2026-01-01", "rules_followed": True,
        }, policy_fingerprint),
    ]
    reset = portfolio.summarize_adherence(scoped_history, "v4-legacy-policy")
    assert len(scoped_history) == 1
    assert reset["completed_reviews"] == 0 and reset["latest_reviewed_at"] is None
    assert reset["policy_records"] == 0 and reset["baseline_recorded_at"] is None
    assert reset["excluded_policy_reviews"] == 1 and "인정하지 않" in reset["message"]
    baseline = portfolio.summarize_adherence([
        _signed_operating_review({
            "reviewed_at": "2026-09-04", "rules_followed": False,
            "baseline_only": True,
        }, policy_fingerprint),
    ], policy_fingerprint)
    assert baseline["policy_records"] == 1 and baseline["completed_reviews"] == 0
    assert baseline["quarterly_streak"] == 0
    assert baseline["latest_reviewed_at"] == "2026-09-04"
    assert baseline["baseline_recorded_at"] == "2026-09-04"
    assert "최소 한 분기" in baseline["message"]
    assert baseline["record_integrity_verified_records"] == 1

    damaged_review = _signed_operating_review({
        "reviewed_at": "2026-07-01", "rules_followed": True,
    }, policy_fingerprint)
    damaged_review["no_impulse_trades"] = False
    damaged = portfolio.summarize_adherence([damaged_review], policy_fingerprint)
    assert damaged["record_integrity_error_records"] == 1
    assert damaged["policy_records"] == 0
    assert "큰 비중 검토를 잠가" in damaged["message"]
    unsigned_current = portfolio.summarize_adherence([{
        "reviewed_at": "2026-07-01",
        "rules_followed": True,
        "policy_fingerprint": policy_fingerprint,
    }], policy_fingerprint)
    assert unsigned_current["record_integrity_error_records"] == 1
    assert unsigned_current["quarterly_streak"] == 0
    print("✅ portfolio: 월 적립·투자 가능 자산 경계·보장 불가·규칙 준수 이력 OK")


def test_portfolio_instrument_registry_fails_closed_when_manual_review_expires():
    current = portfolio.assess_instrument_registry(as_of=date(2026, 12, 3))
    assert current["status"] == "current"
    assert current["is_current"] is True
    assert current["next_review_date"] == "2026-12-04"
    assert len(current["reviewed_instruments"]) == len(portfolio.INSTRUMENTS)

    expired = portfolio.assess_instrument_registry(as_of=date(2026, 12, 4))
    assert expired["status"] == "blocked"
    assert expired["is_current"] is False
    assert len(expired["issues"]) == len(portfolio.INSTRUMENTS)
    assert "3개월이 지나" in expired["message"]

    bad_url = portfolio.assess_instrument_registry(
        as_of=date(2026, 9, 5),
        instruments=[{
            **portfolio.INSTRUMENTS[0],
            "url": "http://example.com/fake",
        }],
    )
    assert bad_url["status"] == "blocked"
    assert "공개 HTTPS" in bad_url["issues"][0]["reason"]

    invalid_date = portfolio.assess_instrument_registry(
        as_of=date(2026, 9, 5),
        instruments=[{
            **portfolio.INSTRUMENTS[0],
            "verified_at": "2026-99-99",
        }],
    )
    assert invalid_date["status"] == "blocked"
    assert "확인일을 읽을 수 없" in invalid_date["issues"][0]["reason"]

    profile = _portfolio_profile(experience_level="over_3y", max_loss_budget_krw=4_000_000)
    assessment = portfolio.assess_profile(profile)
    stress = portfolio.build_stress_test(
        10_000_000, portfolio.BASE_ALLOCATIONS["aggressive"],
        max_loss_budget_krw=4_000_000, declared_loss_tolerance="over_25",
    )
    readiness = portfolio.build_large_allocation_readiness(
        assessment, stress, portfolio.missing_total_return_evidence(),
        portfolio.summarize_adherence(None),
        instrument_registry_guard=expired,
    )
    criterion = next(
        row for row in readiness["criteria"] if row["id"] == "instrument_registry"
    )
    assert readiness["status"] == "blocked"
    assert readiness["can_consider_large_allocation"] is False
    assert criterion["status"] == "blocked"
    print("✅ portfolio 상품 레지스트리: 3개월 수동 재확인·공식 HTTPS·금액 차단 OK")


def test_portfolio_profile_freshness_requires_quarterly_reconfirmation():
    current = portfolio.assess_profile_freshness(
        "2026-06-05T09:00:00+09:00", as_of=date(2026, 9, 4),
    )
    assert current["status"] == "current" and current["is_current"] is True
    assert current["next_confirmation_date"] == "2026-09-05"
    assert current["age_days"] == 91

    due = portfolio.assess_profile_freshness(
        "2026-06-05T09:00:00+09:00", as_of=date(2026, 9, 5),
    )
    assert due["status"] == "stale" and due["is_current"] is False
    assert "금액 제안을 잠갔" in due["message"]

    month_end = portfolio.assess_profile_freshness(
        "2025-11-30", as_of=date(2026, 2, 27),
    )
    assert month_end["next_confirmation_date"] == "2026-02-28"
    assert month_end["status"] == "current"
    assert portfolio.assess_profile_freshness(None, as_of=date(2026, 9, 5))["status"] == "missing"
    assert portfolio.assess_profile_freshness("not-a-date", as_of=date(2026, 9, 5))["status"] == "invalid"
    assert portfolio.assess_profile_freshness("2026-09-06", as_of=date(2026, 9, 5))["status"] == "invalid"
    try:
        portfolio.assess_profile_freshness("2026-09-05", valid_months=0)
        raise AssertionError("0개월 재확인 주기는 거부해야 해요")
    except ValueError as error:
        assert "1~24개월" in str(error)
    print("✅ portfolio.assess_profile_freshness: 3개월 경계·누락·미래 날짜 검증 OK")


def test_portfolio_goal_funding_quantifies_required_return_without_recommending_it():
    profile = _portfolio_profile(horizon_years=20)
    result = portfolio.build_goal_funding_plan(profile)

    assert result["status"] == "return_required"
    assert result["target_amount_krw"] == 100_000_000
    assert result["zero_return_amount_krw"] == 82_000_000
    assert result["zero_return_gap_krw"] == 18_000_000
    assert result["required_monthly_at_zero_return_krw"] == 375_000
    assert result["additional_monthly_at_zero_return_krw"] == 75_000
    assert 0 < result["required_annual_return_pct"] < 10
    monthly_rate = (1 + result["required_annual_return_pct"] / 100) ** (1 / 12) - 1
    growth = (1 + monthly_rate) ** result["horizon_months"]
    reconstructed = (
        result["starting_amount_krw"] * growth
        + result["monthly_contribution_krw"] * (growth - 1) / monthly_rate
    )
    assert abs(reconstructed - result["target_amount_krw"]) < 100
    assert "예상" in result["method_note"]
    assert "위험등급" in result["method_note"]

    no_return = portfolio.build_goal_funding_plan({
        **profile, "target_amount_krw": 80_000_000,
    })
    assert no_return["status"] == "no_return_needed"
    assert no_return["required_annual_return_pct"] == 0
    assert "더 높은 위험등급" in no_return["action"]

    setup = portfolio.build_goal_funding_plan({**profile, "target_amount_krw": 0})
    assert setup["status"] == "setup_needed"
    no_funding = portfolio.build_goal_funding_plan({
        **profile, "investable_assets_krw": 0, "monthly_contribution_krw": 0,
    })
    assert no_funding["status"] == "funding_source_needed"
    outside = portfolio.build_goal_funding_plan({
        **profile, "target_amount_krw": 10 ** 30, "investable_assets_krw": 1,
        "monthly_contribution_krw": 0, "horizon_years": 1,
    })
    assert outside["status"] == "outside_model"

    try:
        portfolio.build_goal_funding_plan({**profile, "target_amount_krw": -1})
        raise AssertionError("negative target must be rejected")
    except ValueError as error:
        assert "0 이상" in str(error)

    unchanged_assessment = portfolio.assess_profile(profile)
    changed_target_assessment = portfolio.assess_profile({
        **profile, "target_amount_krw": 1_000_000_000,
    })
    assert (
        changed_target_assessment["recommended_risk_level"]
        == unchanged_assessment["recommended_risk_level"]
    )
    print("✅ portfolio.build_goal_funding_plan: 0% 경로 우선 + 필요수익률 경계 OK")


def test_portfolio_goal_target_distinguishes_purchasing_power_and_nominal_amounts():
    today_profile = _portfolio_profile(
        horizon_years=10,
        target_amount_krw=100_000_000,
        target_amount_basis="today",
        inflation_assumption_pct=2,
    )
    resolved = portfolio.resolve_goal_target(today_profile)
    assert resolved == {
        "input_target_amount_krw": 100_000_000,
        "target_amount_basis": "today",
        "inflation_assumption_pct": 2.0,
        "effective_target_amount_krw": 121_899_442,
        "inflation_adjustment_amount_krw": 21_899_442,
    }
    plan = portfolio.build_goal_funding_plan(today_profile)
    assert plan["target_amount_krw"] == 121_899_442
    assert plan["effective_target_amount_krw"] == 121_899_442
    assert plan["input_target_amount_krw"] == 100_000_000
    assert "계획 시나리오" in plan["method_note"]
    assert "물가 예측이나 보장" in plan["method_note"]

    nominal = portfolio.resolve_goal_target({
        **today_profile,
        "target_amount_basis": "future_nominal",
        "inflation_assumption_pct": 20,
    })
    assert nominal["effective_target_amount_krw"] == 100_000_000
    assert nominal["inflation_adjustment_amount_krw"] == 0
    legacy = dict(today_profile)
    legacy.pop("target_amount_basis")
    legacy.pop("inflation_assumption_pct")
    assert portfolio.resolve_goal_target(legacy)["effective_target_amount_krw"] == 100_000_000

    for invalid in (
        {"target_amount_basis": "unknown"},
        {"inflation_assumption_pct": -0.1},
        {"inflation_assumption_pct": 20.1},
    ):
        try:
            portfolio.resolve_goal_target({**today_profile, **invalid})
            raise AssertionError("invalid goal target assumption must be rejected")
        except ValueError as error:
            assert "target_amount_basis" in str(error) or "inflation_assumption_pct" in str(error)
    print("✅ portfolio.resolve_goal_target: 오늘 구매력·미래 명목·기존 프로필 호환 OK")


def test_portfolio_fixed_shock_stress_test_is_explanatory_not_a_guarantee():
    target = {"equity": 60.0, "bond": 25.0, "gold": 10.0, "cash": 5.0}
    result = portfolio.build_stress_test(
        10_000_000, target, max_loss_budget_krw=2_000_000,
    )
    scenarios = {row["id"]: row for row in result["scenarios"]}

    assert len(scenarios) == 3
    assert scenarios["equity_correction"]["portfolio_return_pct"] == -12.0
    assert scenarios["equity_correction"]["loss_amount_krw"] == 1_200_000
    assert scenarios["inflation_rate_shock"]["portfolio_return_pct"] == -11.2
    assert scenarios["inflation_rate_shock"]["loss_amount_krw"] == 1_120_000
    assert scenarios["diversification_failure"]["portfolio_return_pct"] == -25.75
    assert scenarios["diversification_failure"]["loss_amount_krw"] == 2_575_000
    assert scenarios["diversification_failure"]["remaining_amount_krw"] == 7_425_000
    assert result["worst_scenario_id"] == "diversification_failure"
    assert "발생확률" in result["method_note"] and "실제 손실은 더 클 수" in result["method_note"]
    guard = result["capital_guard"]
    assert guard["status"] == "over_limits"
    assert guard["full_amount_within_fixed_shock_budget"] is False
    assert guard["fixed_shock_reference_principal_krw"] == 7_766_990
    assert guard["principal_over_reference_krw"] == 2_233_010
    assert "575,000원" in guard["message"]

    within = portfolio.build_stress_test(
        10_000_000, target, max_loss_budget_krw=3_000_000,
    )
    assert within["capital_guard"]["status"] == "within_limits"
    assert within["capital_guard"]["full_amount_within_fixed_shock_budget"] is True
    assert "투입 권고는 아니" in within["capital_guard"]["message"]

    no_amount = portfolio.build_stress_test(0, target)
    assert all(row["loss_amount_krw"] is None for row in no_amount["scenarios"])
    assert "입력하면" in no_amount["decision_prompt"]
    assert no_amount["capital_guard"]["status"] == "needs_inputs"

    blocked = portfolio.build_stress_test(
        10_000_000, target, max_loss_budget_krw=3_000_000, can_invest=False,
    )
    assert blocked["capital_guard"]["status"] == "blocked"
    assert blocked["capital_guard"]["full_amount_within_fixed_shock_budget"] is False

    try:
        portfolio.build_stress_test(-1, target)
        raise AssertionError("음수 투자 가능 자산은 거부해야 해요")
    except ValueError as error:
        assert "0 이상" in str(error)

    try:
        portfolio.build_stress_test(1, target, max_loss_budget_krw=-1)
        raise AssertionError("음수 원화 손실예산은 거부해야 해요")
    except ValueError as error:
        assert "0 이상" in str(error)

    low_tolerance = portfolio.build_stress_test(
        10_000_000, portfolio.BASE_ALLOCATIONS["defensive"],
        max_loss_budget_krw=5_000_000, declared_loss_tolerance="up_to_10",
    )
    low_guard = low_tolerance["capital_guard"]
    assert low_guard["status"] == "over_limits"
    assert low_guard["full_amount_within_declared_tolerance"] is False
    assert low_guard["full_amount_within_fixed_shock_budget"] is True
    assert "원금을 줄여도" in low_guard["message"]

    try:
        portfolio.build_stress_test(1, target, declared_loss_tolerance="unknown")
        raise AssertionError("알 수 없는 설문 손실범위는 거부해야 해요")
    except ValueError as error:
        assert "올바르지" in str(error)

    for risk in portfolio.RISK_LEVELS:
        for regime in portfolio.REGIME_TILTS:
            allocation = portfolio.target_allocation(risk, regime)["final"]
            stress = portfolio.build_stress_test(1_000_000, allocation)
            assert all(row["loss_amount_krw"] >= 0 for row in stress["scenarios"])
            assert all(row["remaining_amount_krw"] >= 0 for row in stress["scenarios"])
    print("✅ portfolio.build_stress_test: 고정 충격·원화 손실·보장 불가 경계 OK")


def _portfolio_total_return_rows(count=120, *, start_year=2016, start_month=9, value=1.0):
    rows = []
    year, month = start_year, start_month
    for _ in range(count):
        rows.append({
            "month": f"{year:04d}-{month:02d}",
            "equity": value, "bond": value, "gold": value, "cash": value,
        })
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return rows


def _portfolio_observed_like_rows(count=132, *, start_year=2015, start_month=9):
    patterns = {
        "equity": [4, -2, 5, 1, 3, -1, 4, 0.5, 2, 3.5, -2.5, 2],
        "bond": [0.6, 0.2, -0.4, 0.5, 0.1, 0.3, -0.2, 0.4, 0.2, 0.5, -0.1, 0.3],
        "gold": [2, -1, 1.5, 0, 2.5, -2, 1, 3, -1.5, 1, 0.5, 2],
        "cash": [0.15, 0.18, 0.2, 0.22, 0.25, 0.23, 0.2, 0.18, 0.16, 0.17, 0.19, 0.21],
    }
    rows = []
    year, month = start_year, start_month
    for index in range(count):
        rows.append({
            "month": f"{year:04d}-{month:02d}",
            **{asset: values[index % 12] for asset, values in patterns.items()},
        })
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    if count > 54:
        rows[54].update({"equity": -20.0, "bond": -5.0, "gold": 8.0, "cash": 0.1})
    return rows


def _portfolio_asset_sources(rows=None):
    sources = {
        "equity": {
            "series_name": "VT 월별 총수익",
            "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/vt",
        },
        "bond": {
            "series_name": "BND 월별 총수익",
            "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/bnd",
        },
        "gold": {
            "series_name": "IAU 월별 총수익",
            "source_url": "https://www.ishares.com/us/products/239561/ishares-gold-trust-fund",
        },
        "cash": {
            "series_name": "SGOV 월별 총수익",
            "source_url": "https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf",
        },
    }
    if rows is not None:
        for asset in portfolio.ASSET_CLASSES:
            sources[asset]["rows"] = [
                {"month": row["month"], "total_return": row[asset]}
                for row in rows
            ]
    return sources


def _portfolio_market_signal_source(rows):
    value = 100.0
    signal_rows = []
    for row in rows:
        value *= 1 + float(row["equity"]) / 100
        signal_rows.append({"month": row["month"], "close": round(value, 8)})
    return {
        "symbol": "VT",
        "series_name": "VT 테스트 월말 종가",
        "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/vt",
        "rows": signal_rows,
    }


def test_portfolio_total_return_history_describes_observed_risk_and_guards_capital():
    rows = _portfolio_total_return_rows()
    for asset in portfolio.ASSET_CLASSES:
        rows[60][asset] = -20.0
    result = portfolio.analyze_total_return_history(
        rows, portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 월별 총수익률",
        includes_distributions=True,
        return_currency="KRW",
        strategic_weights=portfolio.BASE_ALLOCATIONS["moderate"],
        investable_assets_krw=10_000_000,
        max_loss_budget_krw=1_500_000,
        declared_loss_tolerance="up_to_25",
        as_of=date(2026, 9, 4),
    )
    metrics = result["metrics"]
    assert result["status"] == "analyzed" and result["data_quality"] == "sufficient"
    assert result["evaluation_basis"] == "provided_target"
    assert result["evaluated_weights"] == portfolio.BASE_ALLOCATIONS["moderate"]
    assert result["period_from"] == "2016-09" and result["period_to"] == "2026-08"
    assert result["latest_completed_month"] == "2026-08"
    assert result["data_lag_months"] == 0 and result["is_stale"] is False
    assert result["observation_months"] == 120
    assert metrics["max_drawdown_pct"] == 20.0
    assert metrics["max_drawdown_peak_month"] == "2021-08"
    assert metrics["max_drawdown_trough_month"] == "2021-09"
    assert metrics["worst_month_pct"] == -20.0
    assert metrics["rolling_12m_windows"] == 109
    assert metrics["negative_12m_windows"] > 0
    assert metrics["longest_underwater_months"] > 0
    assert metrics["rebalance_events"] == 0
    horizons = {row["years"]: row for row in metrics["rolling_horizons"]}
    assert {years: row["window_count"] for years, row in horizons.items()} == {
        1: 109, 3: 85, 5: 61, 10: 1,
    }
    assert horizons[1]["negative_windows"] > 0
    assert horizons[10]["sample_quality"] == "few_windows"
    assert horizons[10]["negative_windows_pct"] in {0.0, 100.0}
    assert result["historical_guard"]["status"] == "over_observed_limits"
    assert result["historical_guard"]["observed_loss_amount_krw"] == 2_000_000
    assert "손실예산 1,500,000원을 초과" in result["historical_guard"]["message"]
    assert result["stress_coverage"]["status"] == "sufficient"
    assert result["stress_coverage"]["meets_large_allocation_standard"] is True
    overlay = result["market_overlay_history"]
    assert overlay["status"] == "evaluated"
    assert overlay["signal_observation_months"] == 109
    assert sum(overlay["regime_months"].values()) == 109
    assert overlay["policy_guard"]["status"] == "over_observed_limits"
    assert overlay["policy_guard"]["observed_loss_amount_krw"] > 2_000_000
    assert overlay["cost_stressed"]["dynamic_overlay"]["cagr_pct"] < overlay["dynamic_overlay"]["cagr_pct"]
    assert overlay["cost_impact"]["dynamic_cagr_drag_pct"] > 1
    assert "미래 수익이나 최대손실을 보장하지 않" in result["methodology_note"]

    low_tolerance = portfolio.analyze_total_return_history(
        rows, portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 월별 총수익률", includes_distributions=True,
        return_currency="KRW", investable_assets_krw=10_000_000,
        max_loss_budget_krw=3_000_000, declared_loss_tolerance="up_to_10",
        as_of=date(2026, 9, 4),
    )
    assert low_tolerance["historical_guard"]["status"] == "over_observed_limits"
    assert "설문 범위 10%" in low_tolerance["historical_guard"]["message"]

    monotonic = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 상승 경로", includes_distributions=True, return_currency="KRW",
        strategic_weights=portfolio.BASE_ALLOCATIONS["moderate"],
        investable_assets_krw=10_000_000, max_loss_budget_krw=1_000_000,
        declared_loss_tolerance="up_to_10", as_of=date(2026, 9, 4),
    )
    assert monotonic["metrics"]["max_drawdown_pct"] == 0.0
    assert monotonic["metrics"]["longest_underwater_months"] == 0
    assert monotonic["historical_guard"]["status"] == "within_observed_history"
    assert monotonic["stress_coverage"]["status"] == "insufficient_stress"
    assert monotonic["stress_coverage"]["meets_large_allocation_standard"] is False
    assert all(not row["passed"] for row in monotonic["stress_coverage"]["criteria"])
    assert monotonic["path_uncertainty"]["status"] == "insufficient_evidence"
    assert monotonic["path_uncertainty"]["policy_guard"]["status"] == "insufficient_evidence"
    for row in monotonic["metrics"]["rolling_horizons"]:
        assert row["negative_windows"] == 0
        assert math.isclose(row["worst_annualized_return_pct"], 12.6825, abs_tol=1e-4)
        assert row["worst_annualized_return_pct"] == row["median_annualized_return_pct"]
    print("✅ portfolio.analyze_total_return_history: 총수익 경로·MDD·원화 손실 가드 OK")


def test_portfolio_market_overlay_history_replays_without_future_data():
    rows = _portfolio_observed_like_rows(120, start_year=2016, start_month=9)
    strategic = portfolio.BASE_ALLOCATIONS["moderate"]

    def analyze(
        source_rows, *, annual_cost=1.0, rebalance_cost=25.0,
        loss_budget=4_000_000, market_signal_source=None,
        goal_target=0, goal_monthly=0, goal_horizon=0,
    ):
        return portfolio.analyze_total_return_history(
            source_rows, strategic,
            source_name="합성 시장조정 재생 경로",
            includes_distributions=True, return_currency="KRW",
            strategic_weights=strategic,
            market_signal_source=market_signal_source,
            investable_assets_krw=10_000_000, max_loss_budget_krw=loss_budget,
            declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
            additional_annual_cost_pct=annual_cost,
            rebalance_cost_bps=rebalance_cost,
            goal_target_krw=goal_target,
            goal_monthly_contribution_krw=goal_monthly,
            goal_horizon_months=goal_horizon,
        )

    result = analyze(rows)
    overlay = result["market_overlay_history"]
    assert overlay["status"] == "evaluated"
    assert overlay["observation_months"] == 120
    assert overlay["signal_observation_months"] == 109
    assert sum(overlay["regime_months"].values()) == 109
    assert overlay["strategic"]["cagr_pct"] == result["metrics"]["cagr_pct"]
    assert overlay["strategic"]["max_drawdown_pct"] == result["metrics"]["max_drawdown_pct"]
    assert overlay["dynamic_overlay"]["rebalance_events"] >= 1
    assert overlay["policy_guard"]["status"] == "within_observed_history"
    assert overlay["relative_policy_guard"]["status"] == "tradeoff_or_better"
    assert overlay["relative_policy_guard"]["dominated_by_strategic"] is False
    assert overlay["cost_assumptions"] == {
        "additional_annual_cost_pct": 1.0,
        "rebalance_cost_bps": 25.0,
        "initial_allocation_cost_included": False,
    }
    assert overlay["cost_stressed"]["strategic"]["cagr_pct"] < overlay["strategic"]["cagr_pct"]
    assert overlay["cost_stressed"]["dynamic_overlay"]["cagr_pct"] < overlay["dynamic_overlay"]["cagr_pct"]
    assert overlay["cost_impact"]["dynamic_ending_value_reduction_pct"] > 0
    assert overlay["signal_basis"] == "equity_total_return_fallback"
    assert "별도 VT 가격이 없는" in overlay["methodology_note"]
    decisions = overlay["quarterly_decisions"]
    assert decisions
    for decision in decisions:
        assert decision["signal_cutoff_month"] < decision["applied_month"]
        assert decision["threshold_triggered"] is decision["rebalanced"]
        if decision["signal_status"] == "evaluated":
            assert len(decision["signal_evidence"]) == 2
            assert decision["signal_evidence"][-1]["month"] == decision["signal_cutoff_month"]
            assert all(
                row["month"] <= decision["signal_cutoff_month"]
                for row in decision["signal_evidence"]
            )
        else:
            assert decision["signal_status"] == "warmup_neutral"
            assert decision["signal_evidence"] == [] and decision["regime"] == "neutral"
        if decision["rebalanced"]:
            assert decision["max_deviation_pct"] + 1e-9 >= decision["threshold_pct"]
            assert decision["turnover_pct"] > 0
        else:
            assert decision["turnover_pct"] == 0
    uncertainty = result["path_uncertainty"]
    assert uncertainty["status"] == "evaluated"
    assert uncertainty["path_count"] == portfolio.PATH_RESAMPLE_COUNT == 300
    assert uncertainty["block_months"] == portfolio.PATH_RESAMPLE_BLOCK_MONTHS == 12
    assert uncertainty["horizon_months"] == 120
    assert uncertainty["dynamic_cost_stressed"]["cagr_pct"]["p10"] <= uncertainty["dynamic_cost_stressed"]["cagr_pct"]["median"] <= uncertainty["dynamic_cost_stressed"]["cagr_pct"]["p90"]
    assert uncertainty["dynamic_cost_stressed"]["max_drawdown_pct"]["median"] <= uncertainty["dynamic_cost_stressed"]["max_drawdown_pct"]["p90"] <= uncertainty["dynamic_cost_stressed"]["max_drawdown_pct"]["worst"]
    assert uncertainty["policy_guard"]["status"] == "within_resampled_range"
    assert uncertainty["relative_policy_guard"]["status"] == "not_dominated_across_resamples"
    assert uncertainty["comparison"]["dynamic_dominated_paths"] <= uncertainty["comparison"]["dynamic_underperformed_strategic_paths"]
    assert analyze(rows)["path_uncertainty"] == uncertainty

    attainable_goal = analyze(
        rows, goal_target=20_000_000, goal_monthly=300_000, goal_horizon=60,
    )["path_uncertainty"]["goal_guard"]
    assert attainable_goal["status"] == "within_resampled_goal"
    assert attainable_goal["p10_final_amount_krw"] >= attainable_goal["target_amount_krw"]
    assert attainable_goal["target_hit_paths"] <= portfolio.PATH_RESAMPLE_COUNT
    unattainable_goal = analyze(
        rows, goal_target=100_000_000, goal_monthly=300_000, goal_horizon=60,
    )["path_uncertainty"]["goal_guard"]
    assert unattainable_goal["status"] == "below_resampled_goal"
    assert unattainable_goal["p10_final_amount_krw"] < unattainable_goal["target_amount_krw"]
    assert unattainable_goal["worst_shortfall_krw"] > 0

    signal_source = _portfolio_market_signal_source(rows)
    signal_result = analyze(rows, market_signal_source=signal_source)
    assert signal_result["evidence_integrity"]["market_signal_complete"] is True
    assert signal_result["market_overlay_history"]["signal_basis"] == "vt_month_end_price"
    assert signal_result["path_uncertainty"]["signal_basis"] == "vt_month_end_price"
    flat_signal_source = json.loads(json.dumps(signal_source))
    for row in flat_signal_source["rows"]:
        row["close"] = 100
    flat_signal_overlay = analyze(
        rows, market_signal_source=flat_signal_source,
    )["market_overlay_history"]
    assert flat_signal_overlay["regime_months"] == {
        "risk_on": 0, "neutral": 109, "risk_off": 0,
    }
    assert flat_signal_overlay["dynamic_overlay"] == flat_signal_overlay["strategic"]
    changed_latest_signal = json.loads(json.dumps(signal_source))
    changed_latest_signal["rows"][-1]["close"] *= 2
    changed_latest_result = analyze(rows, market_signal_source=changed_latest_signal)
    assert changed_latest_result["market_overlay_history"]["dynamic_overlay"] == signal_result["market_overlay_history"]["dynamic_overlay"]
    assert changed_latest_result["market_overlay_history"]["quarterly_decisions"] == signal_result["market_overlay_history"]["quarterly_decisions"]

    low_budget_uncertainty = analyze(rows, loss_budget=1_000_000)["path_uncertainty"]
    assert low_budget_uncertainty["policy_guard"]["status"] == "over_resampled_limits"
    assert low_budget_uncertainty["dynamic_cost_stressed"]["combined_limit_breach_paths"] > 0

    dominated_rows = []
    year, month = 2016, 9
    whipsaw_pattern = [12.0] * 7 + [-12.0] * 7
    for index in range(120):
        dominated_rows.append({
            "month": f"{year:04d}-{month:02d}",
            "equity": whipsaw_pattern[index % len(whipsaw_pattern)],
            "bond": -5.0 if index == 54 else 0.1,
            "gold": 0.1,
            "cash": 0.1,
        })
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    dominated = portfolio.analyze_total_return_history(
        dominated_rows, strategic, source_name="합성 후행 휩쏘 경로",
        includes_distributions=True, return_currency="KRW", strategic_weights=strategic,
        investable_assets_krw=10_000_000, max_loss_budget_krw=10_000_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
    )
    assert dominated["market_overlay_history"]["policy_guard"]["status"] == "within_observed_history"
    assert dominated["market_overlay_history"]["relative_policy_guard"]["status"] == "dominated_by_strategic"
    assert dominated["path_uncertainty"]["policy_guard"]["status"] == "within_resampled_range"
    assert dominated["path_uncertainty"]["comparison"]["dynamic_dominated_paths_pct"] >= portfolio.PATH_DOMINANCE_BLOCK_PCT
    assert dominated["path_uncertainty"]["relative_policy_guard"]["status"] == "dominated_across_resamples"

    no_cost = analyze(rows, annual_cost=0, rebalance_cost=0)["market_overlay_history"]
    assert no_cost["cost_stressed"]["strategic"] == no_cost["strategic"]
    assert no_cost["cost_stressed"]["dynamic_overlay"] == no_cost["dynamic_overlay"]
    assert no_cost["cost_impact"]["dynamic_cagr_drag_pct"] == 0

    flat = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(value=0.0), strategic,
        source_name="비용만 발생하는 경로",
        includes_distributions=True, return_currency="KRW", strategic_weights=strategic,
        investable_assets_krw=10_000_000, max_loss_budget_krw=500_000,
        declared_loss_tolerance="over_25", additional_annual_cost_pct=1,
        rebalance_cost_bps=0, as_of=date(2026, 9, 4),
    )["market_overlay_history"]
    assert flat["dynamic_overlay"]["max_drawdown_pct"] == 0
    assert flat["cost_stressed"]["dynamic_overlay"]["max_drawdown_pct"] > 9
    assert flat["policy_guard"]["status"] == "over_observed_limits"
    assert "비용 차감 동적 경로" in flat["policy_guard"]["message"]

    changed_last_month = json.loads(json.dumps(rows))
    changed_last_month[-1]["equity"] = -40.0
    changed = analyze(changed_last_month)["market_overlay_history"]
    # 마지막 달 수익률은 그 달의 목표 신호가 아니라 다음 달 신호에만 쓸 수 있다.
    assert changed["regime_months"] == overlay["regime_months"]
    assert changed["signal_observation_months"] == overlay["signal_observation_months"]

    for invalid_kwargs, field in (
        ({"additional_annual_cost_pct": -0.1}, "additional_annual_cost_pct"),
        ({"additional_annual_cost_pct": 20.1}, "additional_annual_cost_pct"),
        ({"rebalance_cost_bps": -1}, "rebalance_cost_bps"),
        ({"rebalance_cost_bps": 501}, "rebalance_cost_bps"),
    ):
        try:
            portfolio.analyze_total_return_history(
                rows, strategic, source_name="비용 범위 검증",
                includes_distributions=True, return_currency="KRW", **invalid_kwargs,
            )
            raise AssertionError("비용 가정 범위를 벗어난 값은 거부해야 해요")
        except ValueError as error:
            assert field in str(error)
    print("✅ portfolio.market_overlay_history: 직전 2개월 신호·미래참조 차단·다자산 재생 OK")


def test_portfolio_forward_observation_uses_only_post_baseline_completed_months():
    rows = _portfolio_observed_like_rows()

    def analyze(values, baseline, *, loss_budget=4_000_000):
        return portfolio.analyze_total_return_history(
            values, portfolio.BASE_ALLOCATIONS["aggressive"],
            source_name="전진 관찰 합성 경로",
            source_url="https://www.portfoliovisualizer.com/",
            market_signal_source=_portfolio_market_signal_source(values),
            includes_distributions=True,
            return_currency="KRW",
            strategic_weights=portfolio.BASE_ALLOCATIONS["aggressive"],
            investable_assets_krw=10_000_000,
            max_loss_budget_krw=loss_budget,
            declared_loss_tolerance="over_25",
            forward_baseline_recorded_at=baseline,
            require_forward_observation=True,
            as_of=date(2026, 9, 4),
        )["forward_observation"]

    observed = analyze(rows, "2025-08-31")
    assert observed["status"] == "evaluated"
    assert observed["required_for_large_allocation"] is True
    assert observed["period_from"] == "2025-09"
    assert observed["period_to"] == "2026-08"
    assert observed["observation_months"] == observed["minimum_months"] == 12
    assert observed["signal_basis"] == "vt_month_end_price"
    assert observed["policy_guard"]["status"] == "within_forward_limits"
    assert observed["meets_large_allocation_standard"] is True
    assert observed["strategic"] is not None and observed["dynamic_overlay"] is not None

    stale = analyze(rows[:-2], "2025-06-30")
    assert stale["status"] == "stale"
    assert stale["observation_months"] == 12
    assert stale["period_to"] == "2026-06"
    assert stale["latest_completed_month"] == "2026-08"
    assert stale["data_lag_months"] == 2
    assert stale["policy_guard"]["status"] == "stale_forward_data"
    assert stale["meets_large_allocation_standard"] is False

    collecting = analyze(rows, "2026-02-15")
    assert collecting["status"] == "collecting"
    assert collecting["period_from"] == "2026-03"
    assert collecting["observation_months"] == 6
    assert collecting["policy_guard"]["status"] == "collecting"
    assert collecting["meets_large_allocation_standard"] is False

    shocked = [dict(row) for row in rows]
    shocked[-1] = {**shocked[-1], "equity": -60.0}
    breached = analyze(shocked, "2026-02-15")
    assert breached["status"] == "collecting"
    assert breached["policy_guard"]["status"] == "over_forward_limits"
    assert breached["policy_guard"]["observed_loss_amount_krw"] > 4_000_000
    assert breached["meets_large_allocation_standard"] is False

    dominated_rows = _portfolio_total_return_rows(
        132, start_year=2015, start_month=9, value=0.1,
    )
    for row in dominated_rows[:120]:
        row["equity"] = 2.0
    dominated_rows[120]["equity"] = -30.0
    dominated = analyze(dominated_rows, "2025-08-31", loss_budget=10_000_000)
    assert dominated["status"] == "evaluated"
    assert dominated["policy_guard"]["status"] == "dominated_by_strategic"
    assert dominated["policy_guard"]["dominated_by_strategic"] is True
    assert dominated["difference"]["total_return_pct"] < 0
    assert dominated["difference"]["max_drawdown_pct"] > 0
    assert dominated["meets_large_allocation_standard"] is False

    baseline_needed = analyze(rows, None)
    assert baseline_needed["status"] == "baseline_needed"
    assert baseline_needed["policy_guard"]["status"] == "baseline_needed"
    print("✅ portfolio forward observation: 기준점 이후 12개월·조기 손실 차단·미래 구간 분리 OK")


def test_portfolio_total_return_history_quality_rebalancing_and_validation():
    divergent = _portfolio_total_return_rows(12, start_year=2025, value=0.0)
    # 중간형 60% 주식이 딱 65%가 되는 수익률: 5%p 경계에서도 분기 재조정.
    divergent[2]["equity"] = 23.8095238095238
    rebalanced = portfolio.analyze_total_return_history(
        divergent, portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 이탈 경로", includes_distributions=True, return_currency="KRW",
        minimum_months=12, as_of=date(2026, 9, 4),
    )
    assert rebalanced["metrics"]["rebalance_events"] == 1

    limited = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(24, start_year=2024),
        portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="짧은 기간", includes_distributions=True, return_currency="KRW",
        strategic_weights=portfolio.BASE_ALLOCATIONS["moderate"],
        as_of=date(2026, 9, 4),
    )
    assert limited["status"] == "limited"
    assert limited["historical_guard"]["status"] == "insufficient_evidence"
    assert limited["path_uncertainty"]["status"] == "insufficient_evidence"
    limited_horizons = {row["years"]: row for row in limited["metrics"]["rolling_horizons"]}
    assert limited_horizons[1]["window_count"] == 13
    assert limited_horizons[3]["sample_quality"] == "unavailable"
    assert limited_horizons[3]["worst_annualized_return_pct"] is None
    usd = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="달러 기준", includes_distributions=True, return_currency="USD",
        as_of=date(2026, 9, 4),
    )
    assert usd["status"] == "limited" and any("환율" in issue for issue in usd["quality_issues"])

    freshness_boundary = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(120, start_year=2016, start_month=6),
        portfolio.BASE_ALLOCATIONS["moderate"], source_name="최신성 경계",
        includes_distributions=True, return_currency="KRW", as_of=date(2026, 9, 4),
    )
    assert freshness_boundary["status"] == "analyzed"
    assert freshness_boundary["data_lag_months"] == 3
    assert freshness_boundary["is_stale"] is False
    stale = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(120, start_year=2016, start_month=5),
        portfolio.BASE_ALLOCATIONS["moderate"], source_name="오래된 자료",
        includes_distributions=True, return_currency="KRW", as_of=date(2026, 9, 4),
    )
    assert stale["status"] == "limited" and stale["is_stale"] is True
    assert stale["data_lag_months"] == 4
    assert stale["historical_guard"]["status"] == "insufficient_evidence"
    assert any("최신 완료월" in issue and "4개월" in issue for issue in stale["quality_issues"])

    cases = [
        (_portfolio_total_return_rows(11), {"includes_distributions": True}, "최소 12개"),
        (_portfolio_total_return_rows(12), {"includes_distributions": False}, "총수익률"),
    ]
    current_month = _portfolio_total_return_rows(12, start_year=2025, start_month=10)
    cases.append((current_month, {"includes_distributions": True}, "현재 월"))
    gap = _portfolio_total_return_rows(13, start_year=2025, start_month=8)
    gap.pop(5)
    cases.append((gap, {"includes_distributions": True}, "연속적이지"))
    duplicate = _portfolio_total_return_rows(12, start_year=2025, start_month=9)
    duplicate.append(dict(duplicate[-1]))
    cases.append((duplicate, {"includes_distributions": True}, "중복"))
    invalid_loss = _portfolio_total_return_rows(12, start_year=2025, start_month=9)
    invalid_loss[0]["gold"] = -100.0
    cases.append((invalid_loss, {"includes_distributions": True}, "올바르지"))
    for rows, options, expected in cases:
        try:
            portfolio.analyze_total_return_history(
                rows, portfolio.BASE_ALLOCATIONS["moderate"],
                source_name="검증", return_currency="KRW", as_of=date(2026, 9, 4),
                **options,
            )
            raise AssertionError(f"잘못된 총수익 자료를 거부해야 해요: {expected}")
        except ValueError as error:
            assert expected in str(error), error
    try:
        portfolio.analyze_total_return_history(
            _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
            source_name="잘못된 최신성", includes_distributions=True,
            return_currency="KRW", maximum_data_lag_months=25,
            as_of=date(2026, 9, 4),
        )
        raise AssertionError("최신성 허용 범위 24개월 초과는 거부해야 해요")
    except ValueError as error:
        assert "0~24" in str(error)
    print("✅ portfolio.analyze_total_return_history: 120개월·원화·최신성·분기 5%p 검증 OK")


def test_portfolio_evidence_integrity_separates_observed_and_hypothetical_data():
    protected_record = {
        "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
        "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
        "data_source": "portfolio_evidence_endpoint",
        "saved_at": "2026-09-04T10:00:00+09:00",
        "profile_binding": {"schema_version": 1, "evidence_revision": 0},
        "rows": [{"month": "2026-08", "equity": 1, "bond": 0, "gold": 0, "cash": 0}],
    }
    protected_record["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(protected_record)
    )
    assert portfolio.verify_total_return_evidence_record(
        protected_record, required=True,
    )["valid"] is True
    damaged_record = json.loads(json.dumps(protected_record))
    damaged_record["profile_binding"]["evidence_revision"] = 1
    assert portfolio.verify_total_return_evidence_record(
        damaged_record, required=True,
    )["valid"] is False

    base_options = {
        "source_name": "자료 형태 검사",
        "includes_distributions": True,
        "return_currency": "KRW",
        "as_of": date(2026, 9, 4),
    }
    observed_rows = _portfolio_observed_like_rows(120, start_year=2016, start_month=9)
    unverified = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], **base_options,
    )
    assert unverified["evidence_integrity"]["status"] == "unverified"

    hypothetical = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="hypothetical", **base_options,
    )
    assert hypothetical["data_quality"] == "sufficient"
    assert hypothetical["evidence_integrity"]["status"] == "hypothetical"
    assert "분석 연습" in hypothetical["evidence_integrity"]["message"]

    no_url = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed", **base_options,
    )
    assert no_url["evidence_integrity"]["status"] == "unverified"

    copied_rows = _portfolio_total_return_rows()
    copied = portfolio.analyze_total_return_history(
        copied_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(copied_rows), require_source_snapshots=True,
        **base_options,
    )
    assert copied["evidence_integrity"]["status"] == "suspicious"
    assert copied["evidence_integrity"]["all_asset_series_identical"] is True
    assert copied["evidence_integrity"]["meets_large_allocation_standard"] is False

    observed = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(observed_rows), require_source_snapshots=True,
        **base_options,
    )
    integrity = observed["evidence_integrity"]
    assert integrity["status"] == "source_matched_observed"
    assert integrity["source_url_valid"] is True
    assert integrity["asset_sources_complete"] is True
    assert integrity["source_snapshots_complete"] is True
    assert integrity["source_values_match"] is True
    assert integrity["meets_large_allocation_standard"] is True
    assert len(observed["dataset_sha256"]) == 64
    assert observed["evidence_integrity"]["fingerprint_status"] == "not_required"
    assert all(
        integrity["unique_return_counts"][asset] >= portfolio.MIN_DISTINCT_RISKY_RETURNS
        for asset in ("equity", "bond", "gold")
    )
    assert "인증한 것은 아니" in integrity["message"]

    market_signal_source = _portfolio_market_signal_source(observed_rows)
    live_signal_matched = portfolio.analyze_total_return_history(
        observed_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(observed_rows),
        market_signal_source=market_signal_source,
        require_source_snapshots=True, require_market_signal_source=True,
        strategic_weights=portfolio.BASE_ALLOCATIONS["moderate"], **base_options,
    )
    assert live_signal_matched["evidence_integrity"]["status"] == "source_matched_observed"
    assert live_signal_matched["evidence_integrity"]["market_signal_complete"] is True
    assert live_signal_matched["market_overlay_history"]["signal_basis"] == "vt_month_end_price"

    missing_market_signal = portfolio.analyze_total_return_history(
        observed_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", asset_sources=_portfolio_asset_sources(observed_rows),
        require_source_snapshots=True, require_market_signal_source=True, **base_options,
    )
    assert missing_market_signal["evidence_integrity"]["status"] == "market_signal_missing"
    assert missing_market_signal["evidence_integrity"]["meets_large_allocation_standard"] is False

    mismatched_signal_source = json.loads(json.dumps(market_signal_source))
    mismatched_signal_source["rows"].pop()
    mismatched_market_signal = portfolio.analyze_total_return_history(
        observed_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", asset_sources=_portfolio_asset_sources(observed_rows),
        market_signal_source=mismatched_signal_source,
        require_source_snapshots=True, require_market_signal_source=True, **base_options,
    )
    assert mismatched_market_signal["evidence_integrity"]["status"] == "market_signal_mismatch"

    provenance_payload = {
        "source_name": base_options["source_name"],
        "source_url": "",
        "evidence_kind": "observed",
        "return_currency": "KRW",
        "includes_distributions": True,
        "asset_sources": _portfolio_asset_sources(observed_rows),
        "rows": observed_rows,
    }
    provenance_manifest = portfolio.build_total_return_provenance_manifest(
        provenance_payload,
    )
    assert len(provenance_manifest["manifest_sha256"]) == 64
    assert provenance_manifest == portfolio.build_total_return_provenance_manifest(
        provenance_payload,
    )

    sealed = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=_portfolio_asset_sources(observed_rows),
        stored_dataset_sha256=observed["dataset_sha256"],
        stored_provenance_manifest=provenance_manifest,
        require_stored_fingerprint=True, require_source_snapshots=True,
        require_provenance_manifest=True, **base_options,
    )
    assert sealed["evidence_integrity"]["status"] == "source_matched_observed"
    assert sealed["evidence_integrity"]["fingerprint_status"] == "match"
    assert sealed["evidence_integrity"]["provenance_manifest_status"] == "match"

    unsealed = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=_portfolio_asset_sources(observed_rows), require_stored_fingerprint=True,
        require_source_snapshots=True,
        **base_options,
    )
    assert unsealed["evidence_integrity"]["status"] == "unsealed_observed"
    assert unsealed["evidence_integrity"]["meets_large_allocation_standard"] is False

    mismatched = portfolio.analyze_total_return_history(
        observed_rows,
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=_portfolio_asset_sources(observed_rows), stored_dataset_sha256="0" * 64,
        require_stored_fingerprint=True, require_source_snapshots=True, **base_options,
    )
    assert mismatched["evidence_integrity"]["status"] == "fingerprint_mismatch"
    assert mismatched["evidence_integrity"]["fingerprint_status"] == "mismatch"
    assert mismatched["evidence_integrity"]["meets_large_allocation_standard"] is False

    missing_snapshots = portfolio.analyze_total_return_history(
        observed_rows, portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=_portfolio_asset_sources(), require_source_snapshots=True,
        **base_options,
    )
    assert missing_snapshots["evidence_integrity"]["status"] == "source_snapshot_missing"

    source_mismatch = _portfolio_asset_sources(observed_rows)
    source_mismatch["equity"]["rows"][0]["total_return"] += 0.01
    mismatched_source = portfolio.analyze_total_return_history(
        observed_rows, portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=source_mismatch, require_source_snapshots=True, **base_options,
    )
    assert mismatched_source["evidence_integrity"]["status"] == "source_snapshot_mismatch"
    assert mismatched_source["evidence_integrity"]["source_values_match"] is False
    assert "1개월 달라" in mismatched_source["evidence_integrity"]["message"]

    invalid_sources = _portfolio_asset_sources()
    invalid_sources["cash"] = {
        "series_name": "예시 현금 시계열",
        "source_url": "https://example.com/cash",
    }
    invalid = portfolio.analyze_total_return_history(
        _portfolio_observed_like_rows(120, start_year=2016, start_month=9),
        portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
        asset_sources=invalid_sources, **base_options,
    )
    assert invalid["evidence_integrity"]["status"] == "unverified"
    assert invalid["evidence_integrity"]["asset_sources_complete"] is False
    assert any("현금 출처" in issue for issue in invalid["evidence_integrity"]["asset_source_issues"])

    for rejected_url in (
        "http://data.example.kr/cash",
        "https://localhost/cash",
        "https://127.0.0.1/cash",
        "https://10.0.0.1/cash",
    ):
        rejected_sources = _portfolio_asset_sources()
        rejected_sources["cash"] = {
            "series_name": "거부 대상 현금 시계열",
            "source_url": rejected_url,
        }
        rejected = portfolio.analyze_total_return_history(
            _portfolio_observed_like_rows(120, start_year=2016, start_month=9),
            portfolio.BASE_ALLOCATIONS["moderate"], evidence_kind="observed",
            asset_sources=rejected_sources, **base_options,
        )
        assert rejected["evidence_integrity"]["status"] == "unverified", rejected_url

    reversed_rows = list(reversed(_portfolio_observed_like_rows(120, start_year=2016, start_month=9)))
    same_data = portfolio.analyze_total_return_history(
        reversed_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", asset_sources=_portfolio_asset_sources(), **base_options,
    )
    assert same_data["dataset_sha256"] == observed["dataset_sha256"]
    changed_rows = _portfolio_observed_like_rows(120, start_year=2016, start_month=9)
    changed_rows[0]["equity"] += 0.01
    changed = portfolio.analyze_total_return_history(
        changed_rows, portfolio.BASE_ALLOCATIONS["moderate"],
        evidence_kind="observed", asset_sources=_portfolio_asset_sources(), **base_options,
    )
    assert changed["dataset_sha256"] != observed["dataset_sha256"]
    print("✅ portfolio evidence integrity: 자산군별 공개 출처·자료 형태·데이터 지문 검증 OK")


def test_portfolio_evidence_revision_allows_only_append_only_continuation():
    def payload(rows):
        value = {
            "source_name": "전진 관찰 월별 총수익률",
            "source_url": "https://www.portfoliovisualizer.com/",
            "evidence_kind": "observed",
            "return_currency": "KRW",
            "includes_distributions": True,
            "asset_sources": _portfolio_asset_sources(rows),
            "market_signal_source": _portfolio_market_signal_source(rows),
            "rows": rows,
        }
        return value

    prior = payload(_portfolio_observed_like_rows(119, start_year=2016, start_month=9))
    prior["dataset_sha256"] = portfolio.total_return_dataset_sha256(prior["rows"])
    prior["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(prior)
    same = json.loads(json.dumps(prior))
    appended = payload(_portfolio_observed_like_rows(120, start_year=2016, start_month=9))

    assert portfolio.assess_total_return_evidence_update(None, appended)["mode"] == "initial"
    unchanged = portfolio.assess_total_return_evidence_update(prior, same)
    assert unchanged["mode"] == "unchanged" and unchanged["requires_policy_reset"] is False
    continuation = portfolio.assess_total_return_evidence_update(prior, appended)
    assert continuation["mode"] == "append_only"
    assert continuation["requires_policy_reset"] is False

    corrected = payload(json.loads(json.dumps(appended["rows"])))
    corrected["rows"][0]["equity"] += 0.01
    corrected["asset_sources"] = _portfolio_asset_sources(corrected["rows"])
    corrected["market_signal_source"] = _portfolio_market_signal_source(corrected["rows"])
    replacement = portfolio.assess_total_return_evidence_update(prior, corrected)
    assert replacement["mode"] == "replacement"
    assert replacement["requires_policy_reset"] is True

    renamed = json.loads(json.dumps(appended))
    renamed["asset_sources"]["equity"]["series_name"] += " 수정"
    assert portfolio.assess_total_return_evidence_update(
        prior, renamed,
    )["requires_policy_reset"] is True
    unsealed = json.loads(json.dumps(prior))
    unsealed.pop("provenance_manifest")
    assert portfolio.assess_total_return_evidence_update(
        unsealed, appended,
    )["requires_policy_reset"] is True
    print("✅ portfolio evidence revision: 기존 행·출처 보존 후 완료 월 추가만 같은 정책으로 인정 OK")


def test_portfolio_historical_goal_paths_require_full_horizon_and_multiple_starts():
    options = {
        "source_name": "합성 목표경로",
        "includes_distributions": True,
        "return_currency": "KRW",
        "investable_assets_krw": 0,
        "goal_target_krw": 1_200_000,
        "goal_monthly_contribution_krw": 100_000,
        "goal_horizon_months": 12,
        "as_of": date(2026, 9, 4),
    }
    reached = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(24, start_year=2024, value=0.0),
        portfolio.BASE_ALLOCATIONS["moderate"], minimum_months=12, **options,
    )["goal_history"]
    assert reached["status"] == "evaluated"
    assert reached["window_count"] == 13
    assert reached["target_hit_windows"] == 13
    assert reached["missed_windows"] == 0
    assert reached["all_observed_paths_hit"] is True
    assert reached["worst_final_amount_krw"] == 1_200_000
    assert reached["worst_shortfall_krw"] == 0
    assert reached["cost_stress_missed_windows"] == 13
    assert reached["cost_headroom_passed"] is False
    assert reached["max_annual_cost_drag_pct"] == 0

    robust = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(132, start_year=2015, start_month=9, value=1.2),
        portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 비용여유", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, goal_target_krw=100_000_000,
        goal_monthly_contribution_krw=300_000, goal_horizon_months=120,
        as_of=date(2026, 9, 4),
    )["goal_history"]
    assert robust["status"] == "evaluated"
    assert robust["cost_stress_target_hit_windows"] == robust["window_count"] == 13
    assert robust["cost_stress_missed_windows"] == 0
    assert robust["cost_stress_worst_final_amount_krw"] >= 100_000_000
    assert robust["max_annual_cost_drag_pct"] > portfolio.GOAL_COST_STRESS_PCT
    assert robust["cost_headroom_passed"] is True
    assert "실제 비용 추정치가 아니라" in robust["methodology_note"]

    missed = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(132, start_year=2015, start_month=9, value=0.0),
        portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="합성 미달경로", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, goal_target_krw=20_000_000,
        goal_horizon_months=120, as_of=date(2026, 9, 4),
    )["goal_history"]
    assert missed["status"] == "evaluated"
    assert missed["window_count"] == missed["missed_windows"] == 13
    assert missed["target_hit_windows_pct"] == 0
    assert missed["worst_shortfall_krw"] == 10_000_000
    assert missed["max_annual_cost_drag_pct"] == 0
    assert missed["cost_headroom_passed"] is False
    assert "위험등급 상향" in missed["methodology_note"]
    assert "미래 달성확률" in missed["methodology_note"]

    few = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="단일 경로", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, goal_target_krw=20_000_000,
        goal_horizon_months=120, as_of=date(2026, 9, 4),
    )["goal_history"]
    assert few["status"] == "few_windows" and few["window_count"] == 1

    insufficient = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="기간 부족", includes_distributions=True, return_currency="KRW",
        goal_target_krw=20_000_000, goal_horizon_months=240,
        as_of=date(2026, 9, 4),
    )["goal_history"]
    assert insufficient["status"] == "insufficient_horizon"
    assert insufficient["window_count"] == 0

    currency_mismatch = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
        source_name="달러 경로", includes_distributions=True, return_currency="USD",
        goal_target_krw=20_000_000, goal_horizon_months=12,
        as_of=date(2026, 9, 4),
    )["goal_history"]
    assert currency_mismatch["status"] == "currency_mismatch"

    invalid_goal_options = (
        {"goal_target_krw": -1},
        {"goal_monthly_contribution_krw": -1},
        {"goal_horizon_months": -1},
    )
    for invalid in invalid_goal_options:
        try:
            portfolio.analyze_total_return_history(
                _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
                source_name="잘못된 목표", includes_distributions=True,
                return_currency="KRW", as_of=date(2026, 9, 4), **invalid,
            )
            raise AssertionError("음수 목표 계획 값은 거부해야 해요")
        except ValueError as error:
            assert "0 이상" in str(error)
    try:
        portfolio.analyze_total_return_history(
            _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
            source_name="잘못된 시작월 수", includes_distributions=True,
            return_currency="KRW", minimum_goal_windows=0, as_of=date(2026, 9, 4),
        )
        raise AssertionError("최소 시작월 수 0은 거부해야 해요")
    except ValueError as error:
        assert "1 이상" in str(error)
    try:
        portfolio.analyze_total_return_history(
            _portfolio_total_return_rows(), portfolio.BASE_ALLOCATIONS["moderate"],
            source_name="잘못된 기준", includes_distributions=True,
            return_currency="KRW", evaluation_basis="optimized",
            as_of=date(2026, 9, 4),
        )
        raise AssertionError("알 수 없는 검증비중 기준은 거부해야 해요")
    except ValueError as error:
        assert "evaluation_basis" in str(error)
    print("✅ portfolio goal history: 전체 목표기간·12개 시작월·미달 경로 우선 검증 OK")


def test_portfolio_base_allocation_comparison_is_fixed_and_does_not_rank_results():
    rows = _portfolio_total_return_rows(value=0.0)
    for row in rows:
        row.update({"equity": 1.2, "bond": 0.3, "gold": 0.1, "cash": 0.05})
    rows[60].update({"equity": -40.0, "bond": -5.0, "gold": 5.0, "cash": 0.05})

    options = {
        "source_name": "합성 기본비중 비교",
        "includes_distributions": True,
        "return_currency": "KRW",
        "investable_assets_krw": 10_000_000,
        "max_loss_budget_krw": 2_000_000,
        "declared_loss_tolerance": "over_25",
        "as_of": date(2026, 9, 4),
    }
    comparison = portfolio.compare_base_allocation_history(
        rows, selected_risk_level="moderate", **options,
    )
    assert [row["risk_level"] for row in comparison] == list(portfolio.RISK_LEVELS)
    assert [row["risk_level"] for row in comparison if row["selected"]] == ["moderate"]
    assert all(
        row["strategic_weights"] == portfolio.BASE_ALLOCATIONS[row["risk_level"]]
        for row in comparison
    )
    assert [row["annualized_volatility_pct"] for row in comparison] == sorted(
        row["annualized_volatility_pct"] for row in comparison
    )
    assert [row["max_drawdown_pct"] for row in comparison] == sorted(
        row["max_drawdown_pct"] for row in comparison
    )
    assert [row["historical_guard_status"] for row in comparison] == [
        "within_observed_history", "over_observed_limits", "over_observed_limits",
    ]
    assert all(not ({"rank", "recommended", "best"} & set(row)) for row in comparison)
    assert "자동 선택" in portfolio.ALLOCATION_COMPARISON_NOTE
    assert "보장하지 않" in portfolio.ALLOCATION_COMPARISON_NOTE

    defensive_selected = portfolio.compare_base_allocation_history(
        rows, selected_risk_level="defensive", **options,
    )
    for original, changed in zip(comparison, defensive_selected, strict=True):
        assert {key: value for key, value in original.items() if key != "selected"} == {
            key: value for key, value in changed.items() if key != "selected"
        }
    assert [row["risk_level"] for row in defensive_selected if row["selected"]] == ["defensive"]

    try:
        portfolio.compare_base_allocation_history(
            rows, selected_risk_level="unknown", **options,
        )
        raise AssertionError("알 수 없는 위험등급은 거부해야 해요")
    except ValueError as error:
        assert "올바르지" in str(error)
    print("✅ portfolio.compare_base_allocation_history: 고정 3종·동일 규칙·자동 선정 없음 OK")


def test_portfolio_large_allocation_readiness_requires_all_evidence_and_behavior():
    profile = _portfolio_profile(experience_level="over_3y", max_loss_budget_krw=4_000_000)
    assessment = portfolio.assess_profile(profile)
    stress = portfolio.build_stress_test(
        10_000_000, portfolio.BASE_ALLOCATIONS["aggressive"],
        max_loss_budget_krw=4_000_000, declared_loss_tolerance="over_25",
    )
    no_history = portfolio.build_large_allocation_readiness(
        assessment, stress, portfolio.missing_total_return_evidence(),
        portfolio.summarize_adherence(None),
    )
    assert no_history["status"] == "evidence_needed"
    assert no_history["can_consider_large_allocation"] is False
    assert no_history["checks_passed"] == 2

    missing_amounts = portfolio.build_large_allocation_readiness(
        assessment,
        portfolio.build_stress_test(0, portfolio.BASE_ALLOCATIONS["aggressive"]),
        portfolio.missing_total_return_evidence(),
        portfolio.summarize_adherence(None),
    )
    assert missing_amounts["status"] == "blocked"
    assert "입력" in missing_amounts["next_action"]

    history_rows = _portfolio_observed_like_rows()
    history = portfolio.analyze_total_return_history(
        history_rows, portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="관측형 검증", source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(history_rows), require_source_snapshots=True,
        evidence_kind="observed", includes_distributions=True, return_currency="KRW",
        strategic_weights=portfolio.BASE_ALLOCATIONS["aggressive"],
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
        goal_target_krw=20_000_000, goal_monthly_contribution_krw=300_000,
        goal_horizon_months=60,
    )
    three_reviews = portfolio.summarize_adherence([
        {"reviewed_at": f"2026-0{month}-01", "rules_followed": True}
        for month in (1, 4, 7)
    ])
    practice = portfolio.build_large_allocation_readiness(
        assessment, stress, history, three_reviews,
    )
    assert practice["status"] == "practice_period"
    assert practice["checks_passed"] == 9
    assert practice["current_review_streak"] == 3

    four_reviews = portfolio.summarize_adherence([
        {"reviewed_at": "2025-07-01", "rules_followed": False, "baseline_only": True},
        {"reviewed_at": "2025-10-01", "rules_followed": True},
        {"reviewed_at": "2026-01-01", "rules_followed": True},
        {"reviewed_at": "2026-04-01", "rules_followed": True},
        {"reviewed_at": "2026-07-01", "rules_followed": True},
    ])
    eligible = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews,
    )
    assert eligible["status"] == "eligible_for_review"
    assert eligible["can_consider_large_allocation"] is True
    assert eligible["checks_passed"] == eligible["checks_total"] == 10
    assert "안전하다는 판정이 아니" in eligible["guarantee_boundary"]
    assert "투입 권고" not in eligible["headline"]

    damaged_adherence = dict(four_reviews)
    damaged_adherence.update({
        "record_integrity_required": True,
        "record_integrity_error_records": 1,
        "message": "분기 점검 기록 1건의 SHA-256이 맞지 않아요.",
    })
    damaged_behavior_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, history, damaged_adherence,
    )
    assert damaged_behavior_gate["status"] == "blocked"
    assert damaged_behavior_gate["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "behavior_record" and row["status"] == "blocked"
        for row in damaged_behavior_gate["criteria"]
    )

    protected_capital_blocked = portfolio.build_protected_capital_guard({
        **profile, "total_financial_assets_krw": 0,
    })
    protected_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews,
        protected_capital_guard=protected_capital_blocked,
    )
    assert protected_gate["status"] == "blocked"
    assert protected_gate["can_consider_large_allocation"] is False
    protected_criterion = next(
        row for row in protected_gate["criteria"] if row["id"] == "protected_capital"
    )
    assert protected_criterion["status"] == "blocked"
    assert "총 금융자산" in protected_criterion["detail"]

    current_profile = portfolio.assess_profile_freshness(
        "2026-09-01T09:00:00+09:00", as_of=date(2026, 9, 4),
    )
    eligible_with_profile = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews,
        profile_freshness=current_profile,
    )
    assert eligible_with_profile["status"] == "eligible_for_review"
    assert eligible_with_profile["checks_passed"] == eligible_with_profile["checks_total"] == 11

    stale_profile = portfolio.assess_profile_freshness(
        "2026-05-01T09:00:00+09:00", as_of=date(2026, 9, 4),
    )
    stale_profile_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews,
        profile_freshness=stale_profile,
    )
    assert stale_profile_gate["status"] == "blocked"
    assert stale_profile_gate["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "profile_freshness" and row["status"] == "blocked"
        for row in stale_profile_gate["criteria"]
    )

    forward_breached_history = json.loads(json.dumps(history))
    forward_breached_history["forward_observation"] = {
        "required_for_large_allocation": True,
        "meets_large_allocation_standard": False,
        "policy_guard": {
            "status": "over_forward_limits",
            "message": "전진 관찰 손실예산을 초과했어요.",
        },
    }
    forward_breached_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, forward_breached_history, four_reviews,
    )
    assert forward_breached_gate["status"] == "blocked"
    assert forward_breached_gate["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "forward_observation" and row["status"] == "blocked"
        for row in forward_breached_gate["criteria"]
    )

    fresh_market = {
        "regime": "neutral", "data_as_of": "2026-08-31",
        "is_stale": False, "reason": "완료월 데이터 확인",
    }
    eligible_with_market = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews, market_regime=fresh_market,
    )
    assert eligible_with_market["status"] == "eligible_for_review"
    assert eligible_with_market["checks_passed"] == eligible_with_market["checks_total"] == 11
    stale_market = {
        "regime": "unavailable", "data_as_of": "2026-07-31",
        "is_stale": True, "reason": "최신 완료월 VT 데이터가 없어요.",
    }
    stale_market_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews, market_regime=stale_market,
    )
    assert stale_market_gate["status"] == "evidence_needed"
    assert stale_market_gate["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "current_market_data" and row["status"] == "pending"
        for row in stale_market_gate["criteria"]
    )

    calm_rows = _portfolio_observed_like_rows()
    calm_rows[54].update({"equity": 4.0, "bond": -0.2, "gold": 1.0, "cash": 0.2})
    calm_history = portfolio.analyze_total_return_history(
        calm_rows, portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="하락장이 빠진 관측형 검증",
        source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(calm_rows), require_source_snapshots=True,
        evidence_kind="observed", includes_distributions=True, return_currency="KRW",
        strategic_weights=portfolio.BASE_ALLOCATIONS["aggressive"],
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
        goal_target_krw=20_000_000, goal_monthly_contribution_krw=300_000,
        goal_horizon_months=60,
    )
    assert calm_history["evidence_integrity"]["status"] == "source_matched_observed"
    assert calm_history["historical_guard"]["status"] == "within_observed_history"
    assert calm_history["stress_coverage"]["status"] == "insufficient_stress"
    calm_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, calm_history, four_reviews,
    )
    assert calm_gate["status"] == "evidence_needed"
    assert calm_gate["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "history_stress_coverage" and row["status"] == "pending"
        for row in calm_gate["criteria"]
    )

    suspicious_rows = _portfolio_total_return_rows()
    suspicious_history = portfolio.analyze_total_return_history(
        suspicious_rows, portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="복제된 입력", source_url="https://www.portfoliovisualizer.com/",
        asset_sources=_portfolio_asset_sources(suspicious_rows), require_source_snapshots=True,
        evidence_kind="observed", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
        goal_target_krw=20_000_000, goal_monthly_contribution_krw=300_000,
        goal_horizon_months=60,
    )
    suspicious_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, suspicious_history, four_reviews,
    )
    assert suspicious_gate["status"] == "blocked"
    assert any(
        row["id"] == "evidence_integrity" and row["status"] == "blocked"
        for row in suspicious_gate["criteria"]
    )

    fingerprint_mismatch_history = json.loads(json.dumps(history))
    fingerprint_mismatch_history["evidence_integrity"].update({
        "status": "fingerprint_mismatch",
        "meets_large_allocation_standard": False,
        "fingerprint_status": "mismatch",
        "message": "저장 지문과 현재 데이터가 달라요.",
    })
    fingerprint_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, fingerprint_mismatch_history, four_reviews,
    )
    assert fingerprint_gate["status"] == "blocked"
    assert any(
        row["id"] == "evidence_integrity" and row["status"] == "blocked"
        for row in fingerprint_gate["criteria"]
    )

    provenance_mismatch_history = json.loads(json.dumps(history))
    provenance_mismatch_history["evidence_integrity"].update({
        "status": "provenance_manifest_mismatch",
        "meets_large_allocation_standard": False,
        "provenance_manifest_status": "mismatch",
        "message": "저장 당시 출처 묶음 지문과 달라요.",
    })
    provenance_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, provenance_mismatch_history, four_reviews,
    )
    assert provenance_gate["status"] == "blocked"
    assert any(
        row["id"] == "evidence_integrity" and row["status"] == "blocked"
        for row in provenance_gate["criteria"]
    )

    overlay_conflict_history = json.loads(json.dumps(history))
    overlay_conflict_history["market_overlay_history"]["policy_guard"].update({
        "status": "over_observed_limits",
        "message": "동적 시장 조정 경로가 손실예산을 초과했어요.",
    })
    overlay_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, overlay_conflict_history, four_reviews,
    )
    assert overlay_gate["status"] == "blocked"
    assert any(
        row["id"] == "market_overlay_history" and row["status"] == "blocked"
        for row in overlay_gate["criteria"]
    )

    overlay_dominated_history = json.loads(json.dumps(history))
    overlay_dominated_history["market_overlay_history"]["relative_policy_guard"].update({
        "status": "dominated_by_strategic",
        "dominated_by_strategic": True,
        "message": "비용 후 수익과 낙폭이 기본비중보다 동시에 열위예요.",
    })
    overlay_dominated_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, overlay_dominated_history, four_reviews,
    )
    assert overlay_dominated_gate["status"] == "blocked"
    assert any(
        row["id"] == "market_overlay_history" and row["status"] == "blocked"
        for row in overlay_dominated_gate["criteria"]
    )

    path_conflict_history = json.loads(json.dumps(history))
    path_conflict_history["path_uncertainty"]["policy_guard"].update({
        "status": "over_resampled_limits",
        "message": "경로 MDD 90백분위가 손실예산을 초과했어요.",
    })
    path_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, path_conflict_history, four_reviews,
    )
    assert path_gate["status"] == "blocked"
    assert any(
        row["id"] == "path_uncertainty" and row["status"] == "blocked"
        for row in path_gate["criteria"]
    )

    path_dominated_history = json.loads(json.dumps(history))
    path_dominated_history["path_uncertainty"]["relative_policy_guard"].update({
        "status": "dominated_across_resamples",
        "message": "재표본 경로 절반 이상에서 수익과 낙폭이 동시에 열위예요.",
    })
    path_dominated_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, path_dominated_history, four_reviews,
    )
    assert path_dominated_gate["status"] == "blocked"
    assert any(
        row["id"] == "path_uncertainty" and row["status"] == "blocked"
        for row in path_dominated_gate["criteria"]
    )

    path_goal_shortfall_history = json.loads(json.dumps(history))
    path_goal_shortfall_history["path_uncertainty"]["goal_guard"].update({
        "status": "below_resampled_goal",
        "message": "재표본 종료금액 하위 10%가 목표금액보다 낮아요.",
    })
    path_goal_gate = portfolio.build_large_allocation_readiness(
        assessment, stress, path_goal_shortfall_history, four_reviews,
    )
    assert path_goal_gate["status"] == "blocked"
    assert any(
        row["id"] == "path_uncertainty" and row["status"] == "blocked"
        for row in path_goal_gate["criteria"]
    )

    missed_goal_history = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(132, start_year=2015, start_month=9, value=0.0),
        portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="합성 목표미달", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", goal_target_krw=20_000_000,
        goal_horizon_months=120, as_of=date(2026, 9, 4),
    )
    goal_blocked = portfolio.build_large_allocation_readiness(
        assessment, stress, missed_goal_history, four_reviews,
    )
    assert goal_blocked["status"] == "blocked"
    assert any(
        row["id"] == "goal_paths" and row["status"] == "blocked"
        for row in goal_blocked["criteria"]
    )

    fragile_goal_history = portfolio.analyze_total_return_history(
        _portfolio_total_return_rows(132, start_year=2015, start_month=9, value=0.0),
        portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="합성 비용취약", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", goal_target_krw=10_000_000,
        goal_horizon_months=120, as_of=date(2026, 9, 4),
    )
    assert fragile_goal_history["goal_history"]["all_observed_paths_hit"] is True
    assert fragile_goal_history["goal_history"]["cost_headroom_passed"] is False
    cost_blocked = portfolio.build_large_allocation_readiness(
        assessment, stress, fragile_goal_history, four_reviews,
    )
    assert cost_blocked["status"] == "blocked"
    assert any(
        row["id"] == "goal_paths" and "연 1%" in row["detail"]
        for row in cost_blocked["criteria"]
    )

    stale_review = portfolio.build_large_allocation_readiness(
        assessment, stress, history, four_reviews, {"is_due": True},
    )
    assert stale_review["status"] == "practice_period"
    assert "최신 점검" in stale_review["next_action"]

    same_quarter = portfolio.summarize_adherence([
        {"reviewed_at": "2026-01-01", "rules_followed": True},
        {"reviewed_at": "2026-02-01", "rules_followed": True},
    ])
    assert same_quarter["current_streak"] == 2
    assert same_quarter["quarterly_streak"] == 1

    loss_rows = _portfolio_total_return_rows()
    for asset in portfolio.ASSET_CLASSES:
        loss_rows[60][asset] = -50.0
    conflicting_history = portfolio.analyze_total_return_history(
        loss_rows, portfolio.BASE_ALLOCATIONS["aggressive"],
        source_name="합성 손실", includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, max_loss_budget_krw=4_000_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
    )
    blocked = portfolio.build_large_allocation_readiness(
        assessment, stress, conflicting_history, four_reviews,
    )
    assert blocked["status"] == "blocked"
    assert blocked["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "historical_loss" and row["status"] == "blocked"
        for row in blocked["criteria"]
    )

    try:
        portfolio.build_large_allocation_readiness(
            assessment, stress, history, four_reviews, required_review_streak=0,
        )
        raise AssertionError("규칙 준수 요구 횟수는 1 이상이어야 해요")
    except ValueError as error:
        assert "1 이상" in str(error)
    print("✅ portfolio.build_large_allocation_readiness: 준비·충격·과거손실·4분기 게이트 OK")


def test_portfolio_entry_plan_compares_immediate_and_three_month_without_ranking():
    readiness = {
        "status": "eligible_for_review",
        "next_action": "투입 직전 조건을 다시 확인하세요.",
    }
    stress = {"capital_guard": {"worst_loss_pct": 22.0}}
    history = {
        "metrics": {"max_drawdown_pct": 18.0},
        "path_uncertainty": {
            "dynamic_cost_stressed": {"max_drawdown_pct": {"p90": 27.5}},
        },
    }
    result = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_001,
        account_cash_krw=12_000_000, required_cash_reserve_krw=1_999_999,
        account_pilot_latest_value_krw=200_000_000,
        as_of=date(2026, 9, 4),
    )
    assert result["status"] == "review_options"
    assert result["reference_loss_pct"] == 27.5
    assert [row["id"] for row in result["options"]] == [
        "immediate", "three_month_cost_averaging",
    ]
    assert all(not ({"recommended", "rank", "selected"} & set(row)) for row in result["options"])
    immediate, phased = result["options"]
    assert immediate["installment_count"] == 1
    assert immediate["steps"][0]["amount_krw"] == 10_000_001
    assert phased["installment_count"] == 3
    assert sum(row["amount_krw"] for row in phased["steps"]) == 10_000_001
    assert [row["review_date"] for row in phased["steps"]] == [
        "2026-09-04", "2026-10-04", "2026-11-04",
    ]
    assert phased["steps"][-1]["cumulative_amount_krw"] == 10_000_001
    assert phased["steps"][-1]["cumulative_pct"] == 100.0
    assert result["step_recheck_required"] is True
    assert len(result["step_recheck_items"]) == 4
    assert all(row["requires_live_recheck"] for row in phased["steps"])
    assert all(row["automatic"] is False for row in phased["steps"])
    assert all(
        row["incremental_reference_loss_amount_krw"]
        == row["reference_loss_amount_krw"]
        for row in phased["steps"]
    )
    assert result["schedule_as_of"] == "2026-09-04"
    assert result["schedule_kind"] == "rolling_example"
    assert [row["review_offset_months"] for row in phased["steps"]] == [0, 1, 2]
    assert "저장된 계획" in result["schedule_boundary"]
    assert "자동 실행일" in result["schedule_boundary"]
    assert "기대" in phased["tradeoff"] and "보장하지 않" in result["message"]

    unconnected = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=2_000_000,
        account_pilot_latest_value_krw=30_000_000,
    )
    assert unconnected["status"] == "locked" and unconnected["options"] == []
    assert unconnected["cash_check_status"] == "account_check_required"
    assert "토스 계좌를 연결" in unconnected["message"]

    separated = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=2_000_000,
        account_cash_krw=3_000_000,
        required_cash_reserve_krw=500_000,
        account_pilot_latest_value_krw=30_000_000,
        account_reference_loss_guard={
            "status": "within_limits",
            "reference_loss_amount_krw": 2_750_000,
            "loss_budget_krw": 4_000_000,
            "reference_loss_source": "재표본 MDD 90백분위",
        },
        as_of=date(2026, 9, 4),
    )
    assert separated["status"] == "review_options"
    assert separated["portfolio_scope_amount_krw"] == 10_000_000
    assert separated["total_amount_krw"] == 2_000_000
    assert separated["available_excess_cash_krw"] == 2_500_000
    assert separated["account_buying_power_krw"] == 3_000_000
    assert separated["cash_class_excess_krw"] == 2_500_000
    assert separated["cash_check_status"] == "within_available_excess"
    assert separated["options"][0]["steps"][0]["amount_krw"] == 2_000_000
    assert separated["full_account_reference_loss_amount_krw"] == 2_750_000
    assert separated["full_account_loss_budget_krw"] == 4_000_000
    assert separated["full_account_reference_loss_source"] == "재표본 MDD 90백분위"

    over_cash = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=2_500_001,
        account_cash_krw=3_000_000,
        required_cash_reserve_krw=500_000,
        account_pilot_latest_value_krw=30_000_000,
    )
    assert over_cash["status"] == "locked" and over_cash["options"] == []
    assert over_cash["cash_check_status"] == "over_available_excess"
    assert "매도 없는 사용 가능액 2,500,000원보다 커요" in over_cash["message"]

    cash_equivalent_is_not_buying_power = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=1_000_000,
        account_cash_krw=3_000_000,
        account_buying_power_krw=400_000,
        required_cash_reserve_krw=500_000,
        account_pilot_latest_value_krw=30_000_000,
    )
    assert cash_equivalent_is_not_buying_power["status"] == "locked"
    assert cash_equivalent_is_not_buying_power["cash_class_excess_krw"] == 2_500_000
    assert cash_equivalent_is_not_buying_power["account_buying_power_krw"] == 400_000
    assert cash_equivalent_is_not_buying_power["available_excess_cash_krw"] == 400_000
    assert "현금성 ETF" in cash_equivalent_is_not_buying_power["message"]

    exact_scale_boundary = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=1_000_000,
        account_cash_krw=2_000_000,
        required_cash_reserve_krw=500_000,
        account_pilot_latest_value_krw=10_000_000,
    )
    assert exact_scale_boundary["status"] == "locked"
    assert exact_scale_boundary["cash_check_status"] == "within_available_excess"
    assert exact_scale_boundary["pilot_scale_check_status"] == "over_step"
    assert exact_scale_boundary["maximum_continuity_preserving_inflow_krw"] == 999_999
    assert "10% 미만 한도" in exact_scale_boundary["message"]

    below_scale_boundary = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=999_999,
        account_cash_krw=2_000_000,
        required_cash_reserve_krw=500_000,
        account_pilot_latest_value_krw=10_000_000,
    )
    assert below_scale_boundary["status"] == "review_options"
    assert below_scale_boundary["pilot_scale_check_status"] == "within_step"

    missing_scale_reference = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000,
        planned_lump_sum_krw=999_999,
        account_cash_krw=2_000_000,
        required_cash_reserve_krw=500_000,
    )
    assert missing_scale_reference["status"] == "locked"
    assert missing_scale_reference["pilot_scale_check_status"] == "reference_required"

    no_new_cash = portfolio.build_entry_plan_comparison(
        readiness, stress, history, 10_000_000, planned_lump_sum_krw=0,
    )
    assert no_new_cash["status"] == "locked"
    assert no_new_cash["cash_check_status"] == "setup_needed"
    assert "이미 투자된 자산을 제외" in no_new_cash["message"]

    locked = portfolio.build_entry_plan_comparison(
        {"status": "practice_period", "next_action": "분기 기록을 쌓으세요."},
        stress, history, 10_000_001, as_of=date(2026, 9, 4),
    )
    assert locked["status"] == "locked" and locked["options"] == []
    assert locked["message"] == "분기 기록을 쌓으세요."
    print("✅ portfolio.build_entry_plan_comparison: 계좌 현금·파일럿 규모 확인 후만 일시·3개월 비교 OK")


def test_portfolio_account_classification_threshold_and_safety_blocks():
    target = {"equity": 50.0, "bond": 25.0, "gold": 15.0, "cash": 10.0}
    holdings = [
        {"symbol": "AAPL", "name": "Apple", "quantity": "5", "lastPrice": "10", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "25", "lastPrice": "1", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "15", "lastPrice": "1", "currency": "KRW"},
    ]
    exact = portfolio.analyze_account(
        holdings, 10, 0, None, target, security_types={"AAPL": "STOCK"}, threshold_pct=5,
    )
    assert exact["actionable"] is True and exact["account_complete"] is True
    # 주식 50%로 목표와 같고 나머지도 목표와 같아 제안이 없다.
    assert exact["suggestions"] == []
    assert any("AAPL" in warning and "집중도" in warning for warning in exact["warnings"])
    assert exact["concentration_guard"]["status"] == "over_limit"
    assert exact["concentration_guard"]["positions"][0]["portfolio_pct"] == 50.0

    diversified_fund = portfolio.analyze_account(
        [{"symbol": "VT", "quantity": "9", "lastPrice": "10", "currency": "KRW"}],
        10, 0, None,
        {"equity": 90.0, "bond": 0.0, "gold": 0.0, "cash": 10.0},
        security_types={"VT": "STOCK"},
    )
    assert diversified_fund["concentration_guard"]["status"] == "within_limit"
    boundary = portfolio.analyze_account(
        [
            {"symbol": "AAPL", "quantity": "1", "lastPrice": "10", "currency": "KRW"},
            {"symbol": "VT", "quantity": "8", "lastPrice": "10", "currency": "KRW"},
        ],
        10, 0, None,
        {"equity": 90.0, "bond": 0.0, "gold": 0.0, "cash": 10.0},
        security_types={"AAPL": "STOCK"},
    )
    assert boundary["concentration_guard"]["status"] == "within_limit"

    duplicate_stock_rows = portfolio.analyze_account(
        [
            {"symbol": "AAPL", "quantity": "6", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "AAPL", "quantity": "6", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "VT", "quantity": "78", "lastPrice": "1", "currency": "KRW"},
        ],
        10, 0, None,
        {"equity": 90.0, "bond": 0.0, "gold": 0.0, "cash": 10.0},
        security_types={"AAPL": "STOCK"},
    )
    assert duplicate_stock_rows["concentration_guard"]["status"] == "over_limit"
    assert len(duplicate_stock_rows["concentration_guard"]["positions"]) == 1
    assert duplicate_stock_rows["concentration_guard"]["positions"][0]["value_krw"] == 12
    assert duplicate_stock_rows["concentration_guard"]["positions"][0]["portfolio_pct"] == 12

    drift_holdings = [{"symbol": "AAPL", "quantity": "55", "lastPrice": "1", "currency": "KRW"}]
    drift = portfolio.analyze_account(
        drift_holdings, 45, 0, None,
        {"equity": 50.0, "bond": 0.0, "gold": 0.0, "cash": 50.0},
        security_types={"AAPL": "STOCK"}, threshold_pct=5,
    )
    assert len(drift["suggestions"]) == 2
    assert all(abs(abs(row["diff_pct"]) - 5) < 1e-9 for row in drift["suggestions"])
    assert drift["rebalance_sequence"]["status"] == "review"
    assert drift["rebalance_sequence"]["triggered_assets"] == ["equity", "cash"]

    # 어느 한 자산군이 임계값을 넘으면 전체 목표 차이를 계산하되, 현금을 먼저 쓴다.
    cash_first = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "60", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "BND", "quantity": "15", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "IAU", "quantity": "10", "lastPrice": "1", "currency": "KRW"},
        ],
        15, 0, None, target, threshold_pct=5,
    )
    cash_plan = cash_first["rebalance_sequence"]
    assert cash_plan["triggered_assets"] == ["equity", "bond", "gold", "cash"]
    assert cash_plan["target_cash_reserve_krw"] == 10
    assert cash_plan["cash_deployment_krw"] == 5
    assert cash_plan["cash_equivalent_reduction_review_krw"] == 0
    assert cash_plan["noncash_reduction_review_krw"] == 10
    by_asset = {row["asset_class"]: row for row in cash_first["suggestions"]}
    assert by_asset["cash"]["action"] == "DEPLOY"
    assert by_asset["cash"]["amount_krw"] == 5
    assert by_asset["bond"]["cash_first_amount_krw"] == 5
    assert by_asset["bond"]["after_cash_amount_krw"] == 5
    assert by_asset["gold"]["cash_first_amount_krw"] == 0
    assert by_asset["gold"]["after_cash_amount_krw"] == 5
    assert by_asset["equity"]["action"] == "REDUCE"
    assert sum(
        row["cash_first_amount_krw"] for row in cash_first["suggestions"]
        if row["action"] == "INCREASE"
    ) == cash_plan["cash_deployment_krw"]
    assert sum(
        row["after_cash_amount_krw"] for row in cash_first["suggestions"]
        if row["action"] == "INCREASE"
    ) == cash_plan["noncash_reduction_review_krw"]
    assert sum(
        row["amount_krw"] for row in cash_first["suggestions"]
        if row["action"] == "REDUCE"
    ) == cash_plan["noncash_reduction_review_krw"]

    # 단 하나가 5%p에 닿아도 나머지 5%p 미만 상대편까지 목표 복귀 금액에 포함한다.
    full_target = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "56", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "BND", "quantity": "21", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "IAU", "quantity": "14", "lastPrice": "1", "currency": "KRW"},
        ],
        9, 0, None, target, threshold_pct=5,
    )
    assert full_target["rebalance_sequence"]["triggered_assets"] == ["equity"]
    assert {row["asset_class"] for row in full_target["suggestions"]} == {
        "equity", "bond", "gold", "cash",
    }

    within_band = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "54", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "BND", "quantity": "22", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "IAU", "quantity": "14", "lastPrice": "1", "currency": "KRW"},
        ],
        10, 0, None, target, threshold_pct=5,
    )
    assert within_band["suggestions"] == []
    assert within_band["rebalance_sequence"]["status"] == "within_band"

    cash_equivalent = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "40", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "BND", "quantity": "10", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "IAU", "quantity": "5", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "SGOV", "quantity": "35", "lastPrice": "1", "currency": "KRW"},
        ],
        10, 0, None, target, threshold_pct=5,
    )
    assert cash_equivalent["cash_equivalent_holdings_krw"] == 35
    assert cash_equivalent["buying_power_cash_krw"] == 10
    assert cash_equivalent["values_krw"]["cash"] == 45
    cash_equivalent_plan = cash_equivalent["rebalance_sequence"]
    assert cash_equivalent_plan["cash_deployment_krw"] == 10
    assert cash_equivalent_plan["cash_equivalent_reduction_review_krw"] == 25
    cash_equivalent_suggestion = next(
        row for row in cash_equivalent["suggestions"] if row["asset_class"] == "cash"
    )
    assert cash_equivalent_suggestion["action"] == "DEPLOY_OR_REDUCE"
    assert cash_equivalent_suggestion["cash_first_amount_krw"] == 10
    assert cash_equivalent_suggestion["after_cash_amount_krw"] == 25

    unknown = portfolio.analyze_account(
        [{"symbol": "MYSTERY", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None, target, security_types={"MYSTERY": "ETF"},
    )
    assert unknown["actionable"] is False
    assert unknown["suggestions"] == [] and unknown["unclassified"][0]["symbol"] == "MYSTERY"
    assert unknown["concentration_guard"]["status"] == "incomplete"

    user_classified_etf = portfolio.analyze_account(
        [{"symbol": "MYSTERY", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None, target, security_types={"MYSTERY": "ETF"},
        classification_overrides={"MYSTERY": "gold"},
    )
    assert user_classified_etf["unclassified"] == []
    assert user_classified_etf["values_krw"]["gold"] == 100
    assert user_classified_etf["ignored_classification_overrides"] == []

    conflicting_overrides = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "80", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "AAPL", "quantity": "20", "lastPrice": "1", "currency": "KRW"},
        ],
        0, 0, None, target, security_types={"VT": "ETF", "AAPL": "STOCK"},
        classification_overrides={"VT": "cash", "AAPL": "bond"},
    )
    assert conflicting_overrides["values_krw"]["equity"] == 100
    assert conflicting_overrides["values_krw"]["bond"] == 0
    assert conflicting_overrides["values_krw"]["cash"] == 0
    assert conflicting_overrides["concentration_guard"]["status"] == "over_limit"
    assert conflicting_overrides["concentration_guard"]["positions"][0]["symbol"] == "AAPL"
    assert conflicting_overrides["ignored_classification_overrides"] == [
        {
            "symbol": "AAPL", "requested_asset_class": "bond",
            "effective_asset_class": "equity", "reason": "known_stock",
        },
        {
            "symbol": "VT", "requested_asset_class": "cash",
            "effective_asset_class": "equity", "reason": "registered_instrument",
        },
    ]
    assert any("AAPL(채권→주식)" in row for row in conflicting_overrides["warnings"])
    assert any("VT(현금→주식)" in row for row in conflicting_overrides["warnings"])

    fx_failed = portfolio.analyze_account(
        [{"symbol": "AAPL", "quantity": "1", "lastPrice": "100", "currency": "USD"}],
        1000, 10, None, target, security_types={"AAPL": "STOCK"},
    )
    assert fx_failed["actionable"] is False and fx_failed["excluded_symbols"] == ["AAPL"]
    assert any("환율" in warning for warning in fx_failed["warnings"])
    assert fx_failed["concentration_guard"]["status"] == "incomplete"

    unsupported_currency = portfolio.analyze_account(
        [{"symbol": "SAP", "quantity": "1", "lastPrice": "100", "currency": "EUR"}],
        1000, 0, 1400, target, security_types={"SAP": "STOCK"},
    )
    assert unsupported_currency["actionable"] is False
    assert unsupported_currency["excluded_symbols"] == ["SAP"]
    assert unsupported_currency["unsupported_currency_symbols"] == ["SAP"]
    assert unsupported_currency["total_value_krw"] == 1000
    assert any("KRW·USD 외 통화" in warning for warning in unsupported_currency["warnings"])

    missing_currency = portfolio.analyze_account(
        [{"symbol": "AAPL", "quantity": "1", "lastPrice": "100"}],
        1000, 0, 1400, target, security_types={"AAPL": "STOCK"},
    )
    assert missing_currency["actionable"] is False
    assert missing_currency["currency_missing_symbols"] == ["AAPL"]
    assert missing_currency["total_value_krw"] == 1000
    assert any("통화 정보가 없어" in warning for warning in missing_currency["warnings"])

    invalid_valuation = portfolio.analyze_account(
        [{"symbol": "AAPL", "quantity": "-1", "lastPrice": "100", "currency": "USD"}],
        1000, 0, 1400, target, security_types={"AAPL": "STOCK"},
    )
    assert invalid_valuation["actionable"] is False
    assert invalid_valuation["account_complete"] is False
    assert invalid_valuation["valuation_incomplete_symbols"] == ["AAPL"]
    assert invalid_valuation["suggestions"] == []

    official_values = portfolio.analyze_account(
        [
            {
                "symbol": "VT", "quantity": "1", "lastPrice": "90", "currency": "KRW",
                "marketValue": {"amount": "100"},
            },
            {
                "symbol": "BND", "quantity": "1", "lastPrice": "1.5", "currency": "USD",
                "marketValue": {"amount": "2"},
            },
        ],
        100, 0, 100,
        {"equity": 25.0, "bond": 50.0, "gold": 0.0, "cash": 25.0},
        reported_market_values={"krw": "100", "usd": "2"},
        require_reported_market_values=True,
    )
    assert official_values["values_krw"] == {
        "equity": 100.0, "bond": 200.0, "gold": 0.0, "cash": 100.0,
    }
    assert official_values["total_value_krw"] == 400
    assert official_values["valuation_reconciliation"]["status"] == "matched"
    assert official_values["account_complete"] is True
    assert official_values["suggestions"] == []

    krw_only_summary = portfolio.analyze_account(
        [{
            "symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "KRW",
            "marketValue": {"amount": "100"},
        }],
        100, 0, None,
        {"equity": 50.0, "bond": 0.0, "gold": 0.0, "cash": 50.0},
        reported_market_values={"krw": "100"},
        require_reported_market_values=True,
    )
    assert krw_only_summary["valuation_reconciliation"]["status"] == "matched"
    assert krw_only_summary["account_complete"] is True

    mismatch = portfolio.analyze_account(
        [{
            "symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "KRW",
            "marketValue": {"amount": "100"},
        }],
        100, 0, None,
        {"equity": 50.0, "bond": 0.0, "gold": 0.0, "cash": 50.0},
        reported_market_values={"krw": "105", "usd": None},
        require_reported_market_values=True,
    )
    assert mismatch["valuation_reconciliation"]["status"] == "mismatch"
    assert mismatch["account_complete"] is False
    assert mismatch["actionable"] is False and mismatch["suggestions"] == []

    missing_item_value = portfolio.analyze_account(
        [{"symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None, target,
        reported_market_values={"krw": "100", "usd": None},
        require_reported_market_values=True,
    )
    assert missing_item_value["account_complete"] is False
    assert missing_item_value["valuation_incomplete_symbols"] == ["VT"]
    assert missing_item_value["valuation_reconciliation"]["status"] == "mismatch"

    invalid_summary = portfolio.analyze_account(
        [{
            "symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "KRW",
            "marketValue": {"amount": "100"},
        }],
        0, 0, None, target,
        reported_market_values={"krw": float("nan"), "usd": None},
        require_reported_market_values=True,
    )
    assert invalid_summary["valuation_reconciliation"]["status"] == "invalid"
    assert invalid_summary["account_complete"] is False

    missing_summary = portfolio.analyze_account(
        [{
            "symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "KRW",
            "marketValue": {"amount": "100"},
        }],
        0, 0, None, target,
        require_reported_market_values=True,
    )
    assert missing_summary["valuation_reconciliation"]["status"] == "missing"
    assert missing_summary["actionable"] is False

    eligible_reference = portfolio.build_security_reference_map([{
        "symbol": "379800", "securityType": "ETF", "status": "ACTIVE",
        "market": "KOSPI", "currency": "KRW", "leverageFactor": "1",
        "koreanMarketDetail": {
            "liquidationTrading": False, "krxTradingSuspended": False,
            "nxtSupported": False, "nxtTradingSuspended": None,
        },
        "activeWarningsChecked": True,
        "activeWarnings": [],
    }])
    eligible = portfolio.analyze_account(
        [{"symbol": "379800", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types=eligible_reference,
        require_security_metadata=True,
    )
    assert eligible["instrument_eligibility_guard"]["status"] == "within_limit"
    assert eligible["actionable"] is True

    unregistered_fund_reference = {
        "THEME": _security_reference(
            "ETF", market_name="KOSPI", leverage_factor="1",
        ),
    }
    over_satellite_limit = portfolio.analyze_account(
        [{"symbol": "THEME", "quantity": "9", "lastPrice": "10", "currency": "KRW"}],
        10, 0, None,
        {"equity": 90.0, "bond": 0.0, "gold": 0.0, "cash": 10.0},
        security_types=unregistered_fund_reference,
        classification_overrides={"THEME": "equity"},
        require_security_metadata=True,
    )
    assert over_satellite_limit["instrument_eligibility_guard"]["status"] == "blocked"
    restricted_fund = over_satellite_limit["instrument_eligibility_guard"][
        "restricted_holdings"
    ][0]
    assert restricted_fund["symbol"] == "THEME"
    assert restricted_fund["portfolio_pct"] == 90
    assert over_satellite_limit["actionable"] is False
    assert over_satellite_limit["suggestions"] == []

    satellite_boundary = portfolio.analyze_account(
        [{"symbol": "THEME", "quantity": "1", "lastPrice": "10", "currency": "KRW"}],
        90, 0, None,
        {"equity": 10.0, "bond": 0.0, "gold": 0.0, "cash": 90.0},
        security_types=unregistered_fund_reference,
        classification_overrides={"THEME": "equity"},
        require_security_metadata=True,
    )
    assert satellite_boundary["instrument_eligibility_guard"]["status"] == "within_limit"
    assert satellite_boundary["actionable"] is True

    diversified_only_by_row_count = portfolio.analyze_account(
        [
            {"symbol": "AAPL", "quantity": "6", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "MSFT", "quantity": "6", "lastPrice": "1", "currency": "KRW"},
        ],
        88, 0, None,
        {"equity": 12.0, "bond": 0.0, "gold": 0.0, "cash": 88.0},
        security_types={
            "AAPL": _security_reference("STOCK"),
            "MSFT": _security_reference("STOCK"),
        },
        require_security_metadata=True,
    )
    aggregate_guard = diversified_only_by_row_count["instrument_eligibility_guard"]
    assert diversified_only_by_row_count["concentration_guard"]["status"] == "within_limit"
    assert aggregate_guard["status"] == "blocked"
    assert aggregate_guard["satellite_total_pct"] == 12
    assert {row["symbol"] for row in aggregate_guard["satellite_positions"]} == {
        "AAPL", "MSFT",
    }
    assert diversified_only_by_row_count["actionable"] is False

    aggregate_boundary = portfolio.analyze_account(
        [
            {"symbol": "AAPL", "quantity": "5", "lastPrice": "1", "currency": "KRW"},
            {"symbol": "MSFT", "quantity": "5", "lastPrice": "1", "currency": "KRW"},
        ],
        90, 0, None,
        {"equity": 10.0, "bond": 0.0, "gold": 0.0, "cash": 90.0},
        security_types={
            "AAPL": _security_reference("STOCK"),
            "MSFT": _security_reference("STOCK"),
        },
        require_security_metadata=True,
    )
    assert aggregate_boundary["instrument_eligibility_guard"]["status"] == "within_limit"
    assert aggregate_boundary["instrument_eligibility_guard"]["satellite_total_pct"] == 10
    assert aggregate_boundary["actionable"] is True

    investment_warning = portfolio.analyze_account(
        [{"symbol": "WARN", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={
            "WARN": _security_reference(
                "STOCK", market_name="KOSPI",
                active_warning_types=("INVESTMENT_WARNING",),
            ),
        },
        require_security_metadata=True,
    )
    assert investment_warning["instrument_eligibility_guard"]["status"] == "blocked"
    assert "INVESTMENT_WARNING" in investment_warning["instrument_eligibility_guard"]["message"]

    unknown_warning = portfolio.analyze_account(
        [{"symbol": "NEWCODE", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={
            "NEWCODE": _security_reference(
                "STOCK", market_name="KOSPI",
                active_warning_types=("FUTURE_WARNING_CODE",),
            ),
        },
        require_security_metadata=True,
    )
    assert unknown_warning["instrument_eligibility_guard"]["status"] == "blocked"
    assert "FUTURE_WARNING_CODE" in unknown_warning["instrument_eligibility_guard"]["message"]

    unknown_security_type = portfolio.analyze_account(
        [{"symbol": "NEWTYPE", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={"NEWTYPE": _security_reference("FUTURE_SECURITY_TYPE")},
        classification_overrides={"NEWTYPE": "equity"},
        require_security_metadata=True,
    )
    assert unknown_security_type["instrument_eligibility_guard"]["status"] == "blocked"
    assert "FUTURE_SECURITY_TYPE" in unknown_security_type["instrument_eligibility_guard"]["message"]

    missing_market_reference = _security_reference("STOCK")
    missing_market_reference["market"] = ""
    missing_market = portfolio.analyze_account(
        [{"symbol": "NOMARKET", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={"NOMARKET": missing_market_reference},
        require_security_metadata=True,
    )
    assert missing_market["instrument_eligibility_guard"]["status"] == "blocked"
    assert "상장 시장이 누락" in missing_market["instrument_eligibility_guard"]["message"]

    transient_vi = portfolio.analyze_account(
        [{"symbol": "VI", "quantity": "1", "lastPrice": "10", "currency": "KRW"}],
        90, 0, None,
        {"equity": 10.0, "bond": 0.0, "gold": 0.0, "cash": 90.0},
        security_types={
            "VI": _security_reference(
                "STOCK", market_name="KOSPI", active_warning_types=("VI_STATIC",),
            ),
        },
        require_security_metadata=True,
    )
    assert transient_vi["instrument_eligibility_guard"]["status"] == "within_limit"

    leveraged_reference = {
        "LEV2": _security_reference(
            "ETF", market_name="KOSPI", leverage_factor="2",
        ),
    }
    leveraged = portfolio.analyze_account(
        [{"symbol": "LEV2", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types=leveraged_reference,
        classification_overrides={"LEV2": "equity"},
        require_security_metadata=True,
    )
    assert leveraged["account_complete"] is True
    assert leveraged["values_krw"]["equity"] == 100
    assert leveraged["instrument_eligibility_guard"]["status"] == "blocked"
    assert leveraged["instrument_eligibility_guard"]["restricted_holdings"][0][
        "leverage_factor"
    ] == 2
    assert leveraged["actionable"] is False and leveraged["suggestions"] == []
    assert any("2배" in warning for warning in leveraged["warnings"])

    delisted = portfolio.analyze_account(
        [{"symbol": "005930", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={
            "005930": _security_reference(
                "STOCK", status="DELISTED", market_name="KOSPI",
            ),
        },
        require_security_metadata=True,
    )
    assert delisted["instrument_eligibility_guard"]["status"] == "blocked"
    assert "DELISTED" in delisted["instrument_eligibility_guard"]["message"]

    missing_current_metadata = portfolio.analyze_account(
        [{"symbol": "VT", "quantity": "1", "lastPrice": "100", "currency": "USD"}],
        0, 0, 1400,
        {"equity": 100.0, "bond": 0.0, "gold": 0.0, "cash": 0.0},
        security_types={}, require_security_metadata=True,
    )
    assert missing_current_metadata["account_complete"] is True
    assert missing_current_metadata["instrument_eligibility_guard"]["status"] == "blocked"
    assert missing_current_metadata["actionable"] is False
    for field, value in (
        ("buying_power_krw", float("nan")),
        ("buying_power_usd", -1),
        ("exchange_rate", 0),
    ):
        kwargs = {
            "holdings_items": [],
            "buying_power_krw": 0,
            "buying_power_usd": 0,
            "exchange_rate": None,
            "target_weights": target,
        }
        kwargs[field] = value
        try:
            portfolio.analyze_account(**kwargs)
            raise AssertionError(f"유효하지 않은 계좌 입력을 거부해야 해요: {field}")
        except ValueError:
            pass

    empty = portfolio.analyze_account([], 0, 0, None, target)
    assert empty["total_value_krw"] == 0 and empty["suggestions"] == []
    assert empty["actionable"] is False
    assert empty["concentration_guard"]["status"] == "unavailable"

    paused = portfolio.analyze_account(
        holdings, 10, 0, None, target,
        security_types={"AAPL": "STOCK"}, can_rebalance=False,
        blocked_reason="손실 가드 통과 전 금액 제안 중지",
    )
    assert paused["suggestions"] == [] and paused["actionable"] is False
    assert paused["note"] == "손실 가드 통과 전 금액 제안 중지"
    print("✅ portfolio.analyze_account: 공식 평가액 대조·통화·집중도·현금 우선 제안 검증 OK")


def test_portfolio_connected_account_gate_requires_classification_and_diversification():
    readiness = {
        "status": "eligible_for_review", "can_consider_large_allocation": True,
        "headline": "사전 조건 충족", "checks_passed": 1, "checks_total": 1,
        "criteria": [{"id": "base", "label": "기본", "status": "passed", "detail": "통과"}],
        "next_action": "검토", "guarantee_boundary": "보장하지 않아요.",
    }
    scope = {"can_use_account_amounts": True, "message": "범위 일치"}
    loss = {
        "status": "within_limits", "message": "손실예산 안",
        "loss_budget_krw": 40,
    }
    current_loss = {"status": "within_limits", "message": "현재 미실현 손실예산 안"}
    target = {"equity": 80.0, "bond": 10.0, "gold": 5.0, "cash": 5.0}
    clean = portfolio.analyze_account(
        [
            {"symbol": "VT", "quantity": "8", "lastPrice": "10", "currency": "KRW"},
            {"symbol": "BND", "quantity": "1", "lastPrice": "10", "currency": "KRW"},
            {"symbol": "IAU", "quantity": "1", "lastPrice": "5", "currency": "KRW"},
        ],
        5, 0, None, target,
        security_types={
            symbol: _security_reference("ETF", leverage_factor="1")
            for symbol in ("VT", "BND", "IAU")
        },
        require_security_metadata=True,
    )
    unconfirmed_scope = portfolio.add_account_checks_to_large_allocation_readiness(
        readiness, scope, loss, current_loss, clean,
    )
    unconfirmed_checks = {row["id"]: row for row in unconfirmed_scope["criteria"]}
    assert unconfirmed_scope["status"] == "blocked"
    assert unconfirmed_scope["can_consider_large_allocation"] is False
    assert unconfirmed_checks["account_product_scope"]["status"] == "blocked"
    assert "해외 옵션·직접 채권" in unconfirmed_scope["next_action"]

    def add_account_checks(*args, **kwargs):
        kwargs.setdefault("holdings_api_scope_confirmed", True)
        return portfolio.add_account_checks_to_large_allocation_readiness(
            *args, **kwargs,
        )

    allowed = add_account_checks(
        readiness, scope, loss, current_loss, clean,
    )
    assert allowed["status"] == "evidence_needed"
    assert allowed["can_consider_large_allocation"] is False
    assert allowed["checks_passed"] == 9
    assert allowed["checks_total"] == 13
    allowed_checks = {row["id"]: row for row in allowed["criteria"]}
    assert allowed_checks["account_connection"]["status"] == "passed"
    assert allowed_checks["account_product_scope"]["status"] == "passed"
    assert allowed_checks["account_cash_continuity"]["status"] == "pending"
    assert allowed_checks["account_scale_continuity"]["status"] == "pending"
    assert allowed_checks["account_interim_loss"]["status"] == "pending"
    assert allowed_checks["account_pilot"]["status"] == "pending"

    pilot_pending = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            "status": "observing", "meets_large_allocation_standard": False,
            "message": "연속 2/12개월 관찰 중",
        },
    )
    assert pilot_pending["status"] == "evidence_needed"
    assert pilot_pending["can_consider_large_allocation"] is False
    assert pilot_pending["checks_total"] == 13
    assert pilot_pending["criteria"][-1]["id"] == "account_pilot"
    assert pilot_pending["criteria"][-1]["status"] == "pending"

    pilot_deviated = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            "status": "allocation_deviation", "meets_large_allocation_standard": False,
            "message": "현재 계좌가 목표에서 5.0%p 벗어남",
        },
    )
    assert pilot_deviated["status"] == "blocked"
    assert pilot_deviated["can_consider_large_allocation"] is False
    assert pilot_deviated["criteria"][-1]["status"] == "blocked"
    assert "5.0%p" in pilot_deviated["next_action"]

    pilot_large_flow = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            "status": "large_cash_flow_unvalued", "meets_large_allocation_standard": False,
            "message": "큰 외부 현금흐름 시점 재평가 필요",
        },
    )
    assert pilot_large_flow["status"] == "blocked"
    assert pilot_large_flow["criteria"][-1]["status"] == "blocked"
    assert "재평가" in pilot_large_flow["next_action"]

    pilot_loss_breach = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            "status": "loss_limit_exceeded", "meets_large_allocation_standard": False,
            "message": "같은 정책의 과거 유효 구간에서 손실 기준 초과",
        },
    )
    assert pilot_loss_breach["status"] == "blocked"
    assert pilot_loss_breach["can_consider_large_allocation"] is False
    assert pilot_loss_breach["criteria"][-1]["status"] == "blocked"
    assert "손실 기준 초과" in pilot_loss_breach["next_action"]

    pilot_gap_with_loss_breach = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            "status": "observing",
            "meets_large_allocation_standard": False,
            "current_policy_loss_breach": True,
            "loss_breach_drawdown_pct": 20,
            "loss_breach_ceiling_pct": 10,
            "message": "60일 공백을 새 기준점으로 복구 중",
        },
    )
    assert pilot_gap_with_loss_breach["status"] == "blocked"
    assert pilot_gap_with_loss_breach["can_consider_large_allocation"] is False
    assert pilot_gap_with_loss_breach["criteria"][-1]["status"] == "blocked"
    assert "낙폭 20.0%" in pilot_gap_with_loss_breach["next_action"]
    assert "적용 기준 10.0%" in pilot_gap_with_loss_breach["next_action"]

    small_pilot = {
        "status": "sufficient", "meets_large_allocation_standard": True,
        **_pilot_store_gate_fields(),
        "message": "12개월 관찰 완료",
        "latest_total_value_krw": 100,
        "latest_cash_value_krw": 5,
        "effective_loss_ceiling_pct": 10,
        "latest_recorded_effective_loss_ceiling_pct": 10,
    }
    pilot_allowed = add_account_checks(
        readiness, scope, loss, current_loss, clean, small_pilot,
    )
    assert pilot_allowed["status"] == "eligible_for_review"
    assert pilot_allowed["checks_passed"] == pilot_allowed["checks_total"] == 13

    unsealed_pilot = dict(small_pilot)
    unsealed_pilot.pop("observation_store_integrity")
    pilot_unsealed = add_account_checks(
        readiness, scope, loss, current_loss, clean, unsealed_pilot,
    )
    assert pilot_unsealed["status"] == "blocked"
    assert pilot_unsealed["can_consider_large_allocation"] is False
    assert pilot_unsealed["criteria"][-1]["status"] == "blocked"
    assert "목록 전체" in pilot_unsealed["next_action"]

    unsealed_valuation_pilot = {
        **small_pilot,
        "stored_cash_flow_valuations": 1,
        "cash_flow_valuation_records": 1,
    }
    pilot_unsealed_valuation = add_account_checks(
        readiness, scope, loss, current_loss, clean, unsealed_valuation_pilot,
    )
    assert pilot_unsealed_valuation["status"] == "blocked"
    assert pilot_unsealed_valuation["can_consider_large_allocation"] is False
    assert pilot_unsealed_valuation["criteria"][-1]["status"] == "blocked"
    assert "입·출금 직전" in pilot_unsealed_valuation["next_action"]

    sealed_valuation_pilot = {
        **unsealed_valuation_pilot,
        "cash_flow_valuation_store_integrity": {
            "status": "sealed",
            "data_source": (
                portfolio.ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE
            ),
            "record_count": 1,
            "valuations_sha256": "c" * 64,
            "record_sha256": "d" * 64,
        },
    }
    pilot_sealed_valuation = add_account_checks(
        readiness, scope, loss, current_loss, clean, sealed_valuation_pilot,
    )
    assert pilot_sealed_valuation["status"] == "eligible_for_review"

    continuity_pilot = {
        "status": "sufficient", "meets_large_allocation_standard": True,
        **_pilot_store_gate_fields(),
        "latest_total_value_krw": 10_000_000,
        "latest_cash_value_krw": 500_000,
        "effective_loss_ceiling_pct": 10,
        "latest_recorded_effective_loss_ceiling_pct": 10,
    }
    exact_continuity = portfolio.build_account_cash_continuity_guard(
        continuity_pilot, 1_500_000,
    )
    assert exact_continuity["status"] == "over_limit"
    assert exact_continuity["blocks_amounts"] is True
    assert exact_continuity["unobserved_cash_increase_pct"] == 10
    assert exact_continuity["maximum_continuity_preserving_increase_krw"] == 999_999
    below_continuity = portfolio.build_account_cash_continuity_guard(
        continuity_pilot, 1_499_999,
    )
    assert below_continuity["status"] == "within_limit"
    assert below_continuity["blocks_amounts"] is False
    missing_continuity = portfolio.build_account_cash_continuity_guard(
        {**continuity_pilot, "latest_cash_value_krw": None}, 1_499_999,
    )
    assert missing_continuity["status"] == "incomplete"
    assert missing_continuity["blocks_amounts"] is True
    pending_continuity = portfolio.build_account_cash_continuity_guard(
        {"status": "observing", "meets_large_allocation_standard": False},
        1_500_000,
    )
    assert pending_continuity["status"] == "pending"
    assert pending_continuity["blocks_amounts"] is False

    exact_scale = portfolio.build_account_scale_continuity_guard(
        continuity_pilot, 11_000_000,
    )
    assert exact_scale["status"] == "over_limit"
    assert exact_scale["blocks_amounts"] is True
    assert exact_scale["unobserved_total_increase_pct"] == 10
    assert exact_scale["maximum_continuity_preserving_total_increase_krw"] == 999_999
    below_scale = portfolio.build_account_scale_continuity_guard(
        continuity_pilot, 10_999_999,
    )
    assert below_scale["status"] == "within_limit"
    assert below_scale["blocks_amounts"] is False
    missing_scale = portfolio.build_account_scale_continuity_guard(
        {**continuity_pilot, "latest_total_value_krw": None}, 10_999_999,
    )
    assert missing_scale["status"] == "incomplete"
    assert missing_scale["blocks_amounts"] is True

    exact_interim_loss = portfolio.build_account_interim_loss_guard(
        continuity_pilot, 9_000_000, 1_000_000,
    )
    assert exact_interim_loss["status"] == "within_limits"
    assert exact_interim_loss["interim_decrease_pct"] == 10
    one_won_over_interim_loss = portfolio.build_account_interim_loss_guard(
        continuity_pilot, 8_999_999, 1_000_000,
    )
    assert one_won_over_interim_loss["status"] == "over_limits"
    assert one_won_over_interim_loss["percentage_limit_exceeded"] is True
    assert one_won_over_interim_loss["krw_budget_exceeded"] is True
    stricter_recorded_limit = portfolio.build_account_interim_loss_guard(
        {
            **continuity_pilot,
            "effective_loss_ceiling_pct": 20,
            "latest_recorded_effective_loss_ceiling_pct": 5,
        },
        9_400_000,
        2_000_000,
    )
    assert stricter_recorded_limit["status"] == "over_limits"
    assert stricter_recorded_limit["applied_loss_ceiling_pct"] == 5
    assert stricter_recorded_limit["percentage_limit_exceeded"] is True
    missing_interim_limit = portfolio.build_account_interim_loss_guard(
        {**continuity_pilot, "effective_loss_ceiling_pct": None},
        9_500_000,
        1_000_000,
    )
    assert missing_interim_limit["status"] == "incomplete"
    assert missing_interim_limit["blocks_amounts"] is True

    active_pilot_loss = portfolio.build_account_pilot_loss_guard({
        **continuity_pilot,
        "status": "stale",
        "current_policy_loss_breach": True,
        "loss_breach_drawdown_pct": 12,
        "loss_breach_ceiling_pct": 10,
    })
    assert active_pilot_loss["status"] == "over_limits"
    assert active_pilot_loss["blocks_amounts"] is True
    assert "12.0%" in active_pilot_loss["message"]
    prior_only_pilot_loss = portfolio.build_account_pilot_loss_guard({
        **continuity_pilot,
        "prior_policy_loss_breach": True,
        "current_policy_loss_breach": False,
    })
    assert prior_only_pilot_loss["status"] == "within_limits"
    assert prior_only_pilot_loss["blocks_amounts"] is False
    pending_pilot_loss = portfolio.build_account_pilot_loss_guard(None)
    assert pending_pilot_loss["status"] == "pending"
    assert pending_pilot_loss["blocks_amounts"] is False
    damaged_valuation_guard = portfolio.build_account_pilot_loss_guard({
        **continuity_pilot,
        "cash_flow_valuation_integrity_required": True,
        "cash_flow_valuation_integrity_error_records": 1,
    })
    assert damaged_valuation_guard["status"] == "record_integrity_failed"
    assert damaged_valuation_guard["blocks_amounts"] is True
    assert "입·출금 직전 평가 1건" in damaged_valuation_guard["message"]

    invested_growth = {**clean, "total_value_krw": 120, "values_krw": {
        "equity": 96, "bond": 12, "gold": 6, "cash": 6,
    }}
    invested_growth_gate = add_account_checks(
        readiness, scope, loss, current_loss, invested_growth, {
            "status": "sufficient", "meets_large_allocation_standard": True,
            **_pilot_store_gate_fields(),
            "message": "12개월 관찰 완료",
            "latest_total_value_krw": 100,
            "latest_cash_value_krw": 5,
        },
    )
    invested_growth_checks = {
        row["id"]: row for row in invested_growth_gate["criteria"]
    }
    assert invested_growth_checks["account_cash_continuity"]["status"] == "passed"
    assert invested_growth_checks["account_scale_continuity"]["status"] == "blocked"
    assert invested_growth_gate["status"] == "blocked"

    disconnected = portfolio.add_unavailable_account_checks_to_large_allocation_readiness(
        readiness, {
            "status": "sufficient", "meets_large_allocation_standard": True,
            **_pilot_store_gate_fields(),
            "message": "12개월 관찰 완료",
        }, reason="이번 조회에서는 현재 계좌를 확인하지 않았어요.",
    )
    disconnected_checks = {row["id"]: row for row in disconnected["criteria"]}
    assert disconnected["status"] == "evidence_needed"
    assert disconnected["can_consider_large_allocation"] is False
    assert disconnected["checks_passed"] == 2 and disconnected["checks_total"] == 3
    assert disconnected_checks["account_connection"]["status"] == "pending"
    assert disconnected_checks["account_pilot"]["status"] == "passed"

    disconnected_breach = portfolio.add_unavailable_account_checks_to_large_allocation_readiness(
        readiness, {
            "status": "loss_limit_exceeded", "meets_large_allocation_standard": False,
            "message": "실계좌 손실 기준 초과",
        }, reason="현재 계좌를 확인하지 못했어요.",
    )
    assert disconnected_breach["status"] == "blocked"
    assert disconnected_breach["can_consider_large_allocation"] is False
    assert "손실 기준 초과" in disconnected_breach["next_action"]

    practice_readiness = {
        **readiness,
        "status": "practice_period",
        "can_consider_large_allocation": False,
        "headline": "준수 기록 관찰 중",
        "next_action": "분기 점검을 이어가세요.",
    }
    disconnected_practice = (
        portfolio.add_unavailable_account_checks_to_large_allocation_readiness(
            practice_readiness, None, reason="현재 계좌를 확인하지 못했어요.",
        )
    )
    assert disconnected_practice["status"] == "practice_period"
    assert disconnected_practice["can_consider_large_allocation"] is False
    assert disconnected_practice["next_action"] == "분기 점검을 이어가세요."

    reference_over = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            **small_pilot, "message": "12개월 관찰 완료",
        }, account_reference_loss_guard={
            "status": "over_limits", "within_limit": False,
            "message": "실제 계좌 환산손실 262만원이 예산 255만원을 초과",
        },
    )
    reference_checks = {row["id"]: row for row in reference_over["criteria"]}
    assert reference_over["status"] == "blocked"
    assert reference_over["can_consider_large_allocation"] is False
    assert reference_checks["account_reference_loss"]["status"] == "blocked"
    assert "262만원" in reference_over["next_action"]

    reference_pending = add_account_checks(
        readiness, scope, loss, current_loss, clean, {
            **small_pilot, "message": "12개월 관찰 완료",
        }, account_reference_loss_guard={
            "status": "needs_evidence", "within_limit": False,
            "message": "세 손실 기준이 필요",
        },
    )
    assert reference_pending["status"] == "evidence_needed"
    assert reference_pending["can_consider_large_allocation"] is False
    assert reference_pending["next_action"] == "세 손실 기준이 필요"

    concentrated = portfolio.analyze_account(
        [
            {"symbol": "AAPL", "quantity": "8", "lastPrice": "10", "currency": "KRW"},
            {"symbol": "BND", "quantity": "1", "lastPrice": "10", "currency": "KRW"},
        ],
        10, 0, None, target, security_types={
            "AAPL": _security_reference("STOCK"),
            "BND": _security_reference("ETF", leverage_factor="1"),
        }, require_security_metadata=True,
    )
    blocked = add_account_checks(
        readiness, scope, loss, current_loss, concentrated,
    )
    statuses = {row["id"]: row["status"] for row in blocked["criteria"]}
    assert blocked["status"] == "blocked" and blocked["can_consider_large_allocation"] is False
    assert statuses["account_classification"] == "passed"
    assert statuses["account_instrument_eligibility"] == "blocked"
    assert statuses["account_concentration"] == "blocked"
    assert "위성자산 합계" in blocked["next_action"]
    assert "AAPL 80.0%" in concentrated["concentration_guard"]["message"]

    unknown = portfolio.analyze_account(
        [{"symbol": "MYSTERY", "quantity": "1", "lastPrice": "100", "currency": "KRW"}],
        0, 0, None, target, security_types={
            "MYSTERY": _security_reference("ETF", leverage_factor="1"),
        }, require_security_metadata=True,
    )
    unclassified = add_account_checks(
        readiness, scope, loss, current_loss, unknown,
    )
    statuses = {row["id"]: row["status"] for row in unclassified["criteria"]}
    assert unclassified["status"] == "blocked"
    assert statuses["account_classification"] == "blocked"
    assert statuses["account_concentration"] == "blocked"
    assert "MYSTERY" in unclassified["next_action"]

    leveraged_account = portfolio.analyze_account(
        [{"symbol": "LEV2", "quantity": "8", "lastPrice": "10", "currency": "KRW"}],
        20, 0, None, target,
        security_types={
            "LEV2": _security_reference(
                "ETF", market_name="KOSPI", leverage_factor="2",
            ),
        },
        classification_overrides={"LEV2": "equity"},
        require_security_metadata=True,
    )
    ineligible = add_account_checks(
        readiness, scope, loss, current_loss, leveraged_account,
    )
    ineligible_checks = {row["id"]: row for row in ineligible["criteria"]}
    assert ineligible["status"] == "blocked"
    assert ineligible_checks["account_classification"]["status"] == "passed"
    assert ineligible_checks["account_instrument_eligibility"]["status"] == "blocked"
    assert "2배" in ineligible["next_action"]
    print("✅ portfolio 큰 비중 계좌 게이트: 상품 적격성·분류·집중도·실계좌 파일럿 강제 OK")


def test_portfolio_loss_amendment_requires_post_correction_regular_observation():
    policy_id = "p29-current-amendment-recheck"
    target = {"equity": 80.0, "bond": 10.0, "gold": 5.0, "cash": 5.0}

    def observation(
        recorded_at, total_value, *, role, flows=None, amendments=None,
    ):
        return {
            "schema_version": 4,
            "recorded_at": recorded_at,
            "policy_fingerprint": policy_id,
            "total_value_krw": total_value,
            "weights_pct": dict(target),
            "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "instrument_eligibility_within_limit": True,
            "restricted_instruments": [],
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 10,
            "cash_flows_confirmed": True,
            "external_cash_flows": flows or [],
            "data_source": "toss_account_query",
            "observation_role": role,
            **({"amendment_history": amendments} if amendments is not None else {}),
        }

    baseline = observation(
        "2026-08-01T09:00:00+09:00", 10_000_000, role="initial_baseline",
    )
    corrected_flows = [{"occurred_on": "2026-09-01", "amount_krw": -2_000_000}]
    corrected = observation(
        "2026-09-01T09:00:00+09:00", 8_000_000,
        role="monthly_observation", flows=corrected_flows,
        amendments=[{
            "amended_at": "2026-09-02T10:00:00+09:00",
            "reason": "누락 출금 복원",
            "previous_external_cash_flows": [],
            "replacement_external_cash_flows": corrected_flows,
        }],
    )
    pending = portfolio.summarize_account_loss_amendment_audit(
        [baseline, corrected], policy_id,
        declared_loss_ceiling_pct=10,
        loss_budget_ceiling_pct=20,
        as_of=date(2026, 9, 5),
    )
    assert pending["current_policy_superseded_loss_breach"] is True
    assert pending["current_policy_superseded_loss_breach_count"] == 1
    assert pending["current_policy_loss_amendment_recheck_required"] is True
    assert pending["current_policy_latest_superseded_breach_amended_at"] == (
        "2026-09-02T10:00:00+09:00"
    )
    assert pending["current_policy_post_amendment_observation_at"] is None
    blocked_guard = portfolio.build_account_pilot_loss_guard({
        "status": "sufficient",
        "meets_large_allocation_standard": True,
        "latest_total_value_krw": 8_000_000,
        **pending,
    })
    assert blocked_guard["status"] == "amendment_recheck_required"
    assert blocked_guard["blocks_amounts"] is True
    assert "정정 뒤" in blocked_guard["message"]

    malformed_audit = {
        **corrected,
        "amendment_history": [{
            **corrected["amendment_history"][0],
            "amended_at": "잘못된 시각",
        }],
    }
    malformed = portfolio.summarize_account_loss_amendment_audit(
        [baseline, malformed_audit], policy_id,
        declared_loss_ceiling_pct=10,
        loss_budget_ceiling_pct=20,
        as_of=date(2026, 9, 5),
    )
    assert malformed["current_policy_invalid_loss_breach_amendment_records"] == 1
    assert malformed["current_policy_loss_amendment_integrity_blocked"] is True
    malformed_guard = portfolio.build_account_pilot_loss_guard({
        "status": "observing",
        "latest_total_value_krw": 8_000_000,
        **malformed,
    })
    assert malformed_guard["status"] == "amendment_recheck_required"
    assert malformed_guard["blocks_amounts"] is True
    assert "완전하게 검증" in malformed_guard["message"]

    loss_checkpoint = observation(
        "2026-09-03T09:00:00+09:00", 8_000_000, role="loss_checkpoint",
    )
    checkpoint_only = portfolio.summarize_account_loss_amendment_audit(
        [baseline, corrected, loss_checkpoint], policy_id,
        declared_loss_ceiling_pct=10,
        loss_budget_ceiling_pct=20,
        as_of=date(2026, 9, 3),
    )
    assert checkpoint_only["current_policy_loss_amendment_recheck_required"] is True
    assert checkpoint_only["current_policy_post_amendment_observation_at"] is None

    regular_observation = observation(
        "2026-09-25T09:00:00+09:00", 8_000_000, role="monthly_observation",
    )
    confirmed = portfolio.summarize_account_loss_amendment_audit(
        [baseline, corrected, loss_checkpoint, regular_observation], policy_id,
        declared_loss_ceiling_pct=10,
        loss_budget_ceiling_pct=20,
        as_of=date(2026, 9, 25),
    )
    assert confirmed["current_policy_superseded_loss_breach"] is True
    assert confirmed["current_policy_loss_amendment_recheck_required"] is False
    assert confirmed["current_policy_post_amendment_observation_at"] == (
        "2026-09-25T09:00:00+09:00"
    )
    released_guard = portfolio.build_account_pilot_loss_guard({
        "status": "sufficient",
        "meets_large_allocation_standard": True,
        "latest_total_value_krw": 8_000_000,
        **confirmed,
    })
    assert released_guard["status"] == "within_limits"
    assert released_guard["blocks_amounts"] is False
    print("✅ portfolio 손실 정정: 후속 정규 계좌 관찰 전 금액 차단·체크포인트 우회 방지 OK")


def test_portfolio_current_unrealized_loss_guard_requires_complete_cost_basis():
    holdings = [
        {
            "symbol": "AAPL", "quantity": "3", "lastPrice": "100",
            "averagePurchasePrice": "200", "currency": "KRW",
        },
        {
            "symbol": "BND", "quantity": "1", "lastPrice": "200",
            "averagePurchasePrice": "100", "currency": "KRW",
        },
    ]
    exact = portfolio.build_current_unrealized_loss_guard(holdings, None, 200)
    assert exact["status"] == "within_limits"
    assert exact["net_unrealized_profit_loss_krw"] == -200
    assert exact["current_unrealized_loss_krw"] == 200
    assert exact["coverage_complete"] is True

    over = portfolio.build_current_unrealized_loss_guard(holdings, None, 199)
    assert over["status"] == "over_limits" and over["within_limit"] is False
    assert "200원" in over["message"] and "199원" in over["message"]

    usd = portfolio.build_current_unrealized_loss_guard([
        {
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "USD",
        },
    ], 1400, 30_000)
    assert usd["status"] == "within_limits"
    assert usd["current_unrealized_loss_krw"] == 28_000

    official_after_cost = portfolio.build_current_unrealized_loss_guard(
        [{
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "KRW",
            "profitLoss": {"amount": "-20", "amountAfterCost": "-25"},
        }],
        None, 25,
        reported_profit_loss_values={"krw": "-25"},
        require_reported_profit_loss=True,
    )
    assert official_after_cost["status"] == "within_limits"
    assert official_after_cost["current_unrealized_loss_krw"] == 25
    assert official_after_cost["profit_loss_source"] == "toss_profit_loss_amount_after_cost"
    assert official_after_cost["profit_loss_reconciliation"]["status"] == "matched"

    profit_loss_mismatch = portfolio.build_current_unrealized_loss_guard(
        [{
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "KRW",
            "profitLoss": {"amountAfterCost": "-25"},
        }],
        None, 1_000,
        reported_profit_loss_values={"krw": "-30", "usd": None},
        require_reported_profit_loss=True,
    )
    assert profit_loss_mismatch["status"] == "incomplete"
    assert profit_loss_mismatch["within_limit"] is False
    assert profit_loss_mismatch["profit_loss_reconciliation"]["status"] == "mismatch"

    missing_official_profit_loss = portfolio.build_current_unrealized_loss_guard(
        [{
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "KRW",
        }],
        None, 1_000,
        reported_profit_loss_values={"krw": "-20"},
        require_reported_profit_loss=True,
    )
    assert missing_official_profit_loss["status"] == "incomplete"
    assert missing_official_profit_loss["missing_symbols"] == ["VT"]

    invalid_profit_loss_summary = portfolio.build_current_unrealized_loss_guard(
        [{
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "KRW",
            "profitLoss": {"amountAfterCost": "-25"},
        }],
        None, 1_000,
        reported_profit_loss_values={"krw": float("nan")},
        require_reported_profit_loss=True,
    )
    assert invalid_profit_loss_summary["status"] == "incomplete"
    assert invalid_profit_loss_summary["profit_loss_reconciliation"]["status"] == "invalid"

    missing_profit_loss_summary = portfolio.build_current_unrealized_loss_guard(
        [{
            "symbol": "VT", "quantity": "2", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "KRW",
            "profitLoss": {"amountAfterCost": "-25"},
        }],
        None, 1_000,
        require_reported_profit_loss=True,
    )
    assert missing_profit_loss_summary["status"] == "incomplete"
    assert missing_profit_loss_summary["profit_loss_reconciliation"]["status"] == "missing"

    missing_cost = portfolio.build_current_unrealized_loss_guard([
        {"symbol": "AAPL", "quantity": "1", "lastPrice": "100", "currency": "KRW"},
    ], None, 1_000)
    assert missing_cost["status"] == "incomplete"
    assert missing_cost["missing_symbols"] == ["AAPL"]

    missing_fx = portfolio.build_current_unrealized_loss_guard([
        {
            "symbol": "VT", "quantity": "1", "lastPrice": "90",
            "averagePurchasePrice": "100", "currency": "USD",
        },
    ], None, 1_000)
    assert missing_fx["status"] == "incomplete"
    assert missing_fx["excluded_symbols"] == ["VT"]

    missing_currency = portfolio.build_current_unrealized_loss_guard([
        {
            "symbol": "AAPL", "quantity": "1", "lastPrice": "90",
            "averagePurchasePrice": "100",
        },
    ], 1400, 1_000)
    assert missing_currency["status"] == "incomplete"
    assert missing_currency["missing_symbols"] == ["AAPL"]

    no_budget = portfolio.build_current_unrealized_loss_guard([], None, 0)
    assert no_budget["status"] == "needs_inputs"
    try:
        portfolio.build_current_unrealized_loss_guard([], -1, 1_000)
        raise AssertionError("0 이하 환율을 거부해야 해요")
    except ValueError as error:
        assert "0보다 큰" in str(error)
    print("✅ portfolio 현재 미실현 손실 가드: 공식 비용 후 손익 대조·경계·누락 차단 OK")


def test_portfolio_account_scope_guard_requires_same_analysis_principal():
    aligned = portfolio.build_account_scope_guard(10_000_000, 10_500_000)
    assert aligned["status"] == "aligned"
    assert aligned["can_use_account_amounts"] is True
    assert aligned["allowed_min_krw"] == 9_500_000
    assert aligned["allowed_max_krw"] == 10_500_000

    below = portfolio.build_account_scope_guard(10_000_000, 1_000_000)
    assert below["status"] == "below_declared"
    assert below["can_use_account_amounts"] is False
    assert "다른 계좌" in below["message"]
    above = portfolio.build_account_scope_guard(10_000_000, 100_000_000)
    assert above["status"] == "above_declared"
    assert above["difference_krw"] == 90_000_000
    assert "보호자금" in above["message"]
    missing = portfolio.build_account_scope_guard(0, 10_000_000)
    assert missing["status"] == "needs_input"
    empty = portfolio.build_account_scope_guard(10_000_000, 0)
    assert empty["status"] == "empty"
    incomplete = portfolio.build_account_scope_guard(
        10_000_000, 10_000_000, account_complete=False,
    )
    assert incomplete["status"] == "incomplete"

    try:
        portfolio.build_account_scope_guard(10_000_000, 10_000_000, tolerance_pct=20.1)
        raise AssertionError("account scope tolerance over 20% must be rejected")
    except ValueError as error:
        assert "0~20%" in str(error)
    print("✅ portfolio.build_account_scope_guard: 계좌·손실검사 원금 ±5% 일치 강제 OK")


def test_portfolio_account_reference_loss_guard_rechecks_actual_principal():
    stress = {"capital_guard": {"worst_loss_pct": 20.0}}
    history = {
        "metrics": {"max_drawdown_pct": 24.0},
        "path_uncertainty": {
            "dynamic_cost_stressed": {"max_drawdown_pct": {"p90": 25.0}},
        },
    }
    # 설문 원금 1,000만원에서는 250만원이지만, 허용오차 상단의 실제 계좌
    # 1,050만원에는 262.5만원이므로 255만원 예산을 통과시키면 안 된다.
    over = portfolio.build_account_reference_loss_guard(
        10_500_000, 2_550_000, stress, history,
    )
    assert over["status"] == "over_limits"
    assert over["within_limit"] is False
    assert over["reference_inputs_complete"] is True
    assert over["reference_loss_source"] == "재표본 MDD 90백분위"
    assert over["reference_loss_pct"] == 25.0
    assert over["reference_loss_amount_krw"] == 2_625_000
    assert "2,625,000원" in over["message"]

    exact = portfolio.build_account_reference_loss_guard(
        10_500_000, 2_625_000, stress, history,
    )
    assert exact["status"] == "within_limits"
    assert exact["within_limit"] is True

    missing = portfolio.build_account_reference_loss_guard(
        10_500_000, 2_625_000, stress, {"metrics": None},
    )
    assert missing["status"] == "needs_evidence"
    assert missing["reference_inputs_complete"] is False
    assert "관측 최대낙폭" in missing["message"]
    assert "재표본 MDD 90백분위" in missing["message"]

    for principal, budget in ((-1, 100), (100, -1), (float("nan"), 100)):
        try:
            portfolio.build_account_reference_loss_guard(
                principal, budget, stress, history,
            )
            raise AssertionError("음수·비유한 계좌 총액과 손실예산을 거부해야 해요")
        except ValueError as error:
            assert "유한한 0 이상" in str(error)
    print("✅ portfolio 연결 계좌 복합 손실: 실제 총액 재환산·정확한 예산 경계·근거 누락 차단 OK")


def test_sma():
    assert backtest.sma([1, 2, 3, 4, 5], 3) == [None, None, 2.0, 3.0, 4.0]
    print("✅ SMA 계산 OK")


def test_ma_crossover_round_trip():
    # 평평한 구간(MA 동일) → 상승(골든크로스 매수) → 하락(데드크로스 매도)
    # 선형 상승/하락만 이어붙이면 두 이평선이 처음부터 벌어진 채 시작해 교차가
    # 감지되지 않으므로, 교차가 실제로 "발생"하도록 평평한 구간을 앞에 둔다.
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)

    assert len(result.equity_curve) == len(candles) - 1
    assert len(result.closed_trades) >= 1, "상승 후 하락 구간에서 최소 1거래는 체결돼야 해요"
    # 상승장 매수 → 고점 부근 매도이므로 첫 거래는 이익이어야 함
    first = result.closed_trades[0]
    assert first.return_pct > 0, f"첫 거래가 손실이에요: {first.return_pct}"
    assert result.max_drawdown_pct >= 0
    print(f"✅ MA 크로스 백테스트 OK (수익률 {result.total_return_pct:+.2f}%, "
          f"거래 {len(result.closed_trades)}회, MDD {result.max_drawdown_pct:.2f}%)")


def _trend_candles():
    flat = [100] * 10
    up = [100 + i for i in range(1, 31)]
    down = [130 - i for i in range(1, 31)]
    closes = flat + up + down
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p}
        for i, p in enumerate(closes)
    ]


def test_ma_crossover_fees_and_slippage_reduce_return():
    candles = _trend_candles()
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    costly = backtest.run_ma_crossover(
        "TEST", candles, short_window=3, long_window=6,
        fee_bps=20, slippage_bps=10,
    )
    assert costly.total_return_pct < plain.total_return_pct, \
        "수수료/슬리피지가 있으면 수익률이 더 낮아야 해요"
    assert len(costly.closed_trades) == len(plain.closed_trades), \
        "비용 반영이 거래 시점 자체를 바꾸면 안 돼요 (같은 크로스 시점이어야 함)"
    print(f"✅ 수수료/슬리피지 반영 시 수익률 하락 확인 "
          f"(무비용 {plain.total_return_pct:+.2f}% vs 유비용 {costly.total_return_pct:+.2f}%)")


def test_ma_crossover_position_pct_partial_invest():
    candles = _trend_candles()
    full = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                      position_pct=1.0)
    half = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                      position_pct=0.5)
    assert half.total_return_pct < full.total_return_pct, \
        "절반만 투입하면 상승장에서 전액매수보다 수익률이 낮아야 해요"
    assert half.total_return_pct > 0
    print(f"✅ position_pct 분할매수 반영 OK (전액 {full.total_return_pct:+.2f}% "
          f"vs 50% {half.total_return_pct:+.2f}%)")

    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=0)
        raise AssertionError("position_pct=0 은 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=1.5)
        raise AssertionError("position_pct>1 은 에러여야 해요")
    except ValueError:
        pass


def test_ma_crossover_metrics():
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    assert result.profit_factor is None or result.profit_factor > 0
    assert result.avg_win_pct is not None and result.avg_win_pct > 0
    assert result.cagr_pct is not None
    assert result.sharpe_ratio is not None
    print(f"✅ 확장 지표 계산 OK (CAGR {result.cagr_pct:+.2f}%, "
          f"Sharpe {result.sharpe_ratio:.2f}, PF {result.profit_factor})")


def _crash_candles():
    """골든크로스 이후 하루 만에 급락(-3% 손절선을 즉시 뚫음)하는 캔들.

    급락 폭이 워낙 커서 데드크로스(이평선 역전)도 결국 같은 날 발생하므로,
    "손절 없이도 같은 날/같은 가격에 청산되지만 사유가 다르게 기록돼야 한다"를 검증한다.
    이평선(느림)보다 원시 종가 기준 손절(빠름)이 우선 적용되는지 확인하는 게 핵심.
    """
    flat = [100] * 10
    up = [100 + i for i in range(1, 11)]   # 101..110, 완만한 상승 (골든크로스 유발)
    crash = [90] * 11                       # 하루 만에 -3%선(≈97.97) 아래로 급락 후 유지
    closes = flat + up + crash
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p}
        for i, p in enumerate(closes)
    ]


def test_ma_crossover_stop_loss_labels_exit_reason():
    candles = _crash_candles()
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    protected = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                           stop_loss_pct=3)
    assert protected.closed_trades, "손절 버전에도 최소 1거래는 체결돼야 해요"
    first = protected.closed_trades[0]
    assert first.exit_reason == "stop_loss", f"손절로 청산돼야 하는데 {first.exit_reason}"
    assert plain.closed_trades[0].exit_reason == "cross", \
        "손절 미사용 시엔 같은 청산이 데드크로스로 기록돼야 해요"
    assert protected.total_return_pct >= plain.total_return_pct, \
        "손절이 있으면 급락 구간에서 손실이 더 크지 않아야 해요"
    print(f"✅ stop_loss_pct 손절 우선 트리거/사유 기록 OK (무손절 {plain.total_return_pct:+.2f}% "
          f"vs 손절 {protected.total_return_pct:+.2f}%)")


def test_ma_crossover_take_profit_locks_in_gains():
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                        take_profit_pct=3)
    first = result.closed_trades[0]
    assert first.exit_reason == "take_profit", f"익절로 청산돼야 하는데 {first.exit_reason}"
    # 종가가 하루 단위(정수)로만 움직이는 합성 데이터라 3% 목표를 살짝 넘겨 체결될 수 있음
    assert 0 < first.return_pct <= 5, f"익절 목표(3%) 근처에서 청산돼야 하는데 {first.return_pct}"
    print(f"✅ take_profit_pct 익절 트리거 OK (첫 거래 {first.return_pct:+.2f}%, "
          f"사유={first.exit_reason})")

    try:
        backtest.run_ma_crossover("TEST", candles, stop_loss_pct=0)
        raise AssertionError("stop_loss_pct=0 은 에러여야 해요")
    except ValueError:
        pass


def _peak_pullback_candles():
    """상승 후 고점 부근에서 살짝만 눌리는(1% 미만) 캔들 — 진입가 기준 손절선(-50%)은
    전혀 안 건드리지만, 고점 대비 소폭 하락에도 반응하는 좁은 트레일링 스탑은 발동해야 한다."""
    flat = [100] * 10
    up = [100 + i for i in range(1, 31)]      # 101..130, 완만한 상승 (골든크로스 유발)
    plateau = [130] * 6                        # 고점 부근에서 잠시 횡보 (이평선 수렴)
    decline = [130 - i for i in range(1, 10)]  # 129..122, 고점 대비 최대 -6% 완만한 하락
    closes = flat + up + plateau + decline
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p} for i, p in enumerate(closes)
    ]


def test_ma_crossover_trailing_stop_triggers_before_fixed_stop_loss():
    candles = _peak_pullback_candles()
    # 진입가(~102) 기준 -50% 손절선은 이 구간에서 절대 도달하지 않지만,
    # 고점(130) 대비 -0.5% 트레일링 스탑은 첫 하락일(129, 고점 대비 -0.77%)에 바로 도달한다.
    protected = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                           stop_loss_pct=50, trailing_stop_pct=0.5)
    stop_loss_only = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                                stop_loss_pct=50)
    assert protected.closed_trades, "트레일링 스탑 버전에도 최소 1거래는 체결돼야 해요"
    first = protected.closed_trades[0]
    assert first.exit_reason == "trailing_stop", \
        f"손절선이 닿기 전에 트레일링 스탑으로 청산돼야 하는데 {first.exit_reason}"
    assert stop_loss_only.closed_trades[0].exit_reason != "trailing_stop", \
        "트레일링 스탑 미사용 시엔 다른 사유로 청산돼야 해요"
    print(f"✅ trailing_stop_pct 고점 대비 소폭 하락에도 우선 발동 OK "
          f"(고정 손절 미사용 사유={stop_loss_only.closed_trades[0].exit_reason})")


def test_ma_crossover_trailing_stop_validation():
    candles = _peak_pullback_candles()
    try:
        backtest.run_ma_crossover("TEST", candles, trailing_stop_pct=0)
        raise AssertionError("trailing_stop_pct=0 은 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, trailing_stop_pct=-1)
        raise AssertionError("trailing_stop_pct<0 은 에러여야 해요")
    except ValueError:
        pass
    print("✅ trailing_stop_pct<=0 검증 OK")


def _closes_to_candles(closes: list[float]) -> list[dict]:
    """종가만 있는 캔들 목록 생성 (openPrice 없으면 run_ma_crossover 가 closePrice 로 대체함 —
    시가=종가로 취급해 진입가/청산가를 손으로 검산하기 쉽게 만든 헬퍼)."""
    start = date(2026, 1, 1)
    return [
        {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
         "closePrice": p}
        for i, p in enumerate(closes)
    ]


def test_ma_crossover_trailing_take_profit_requires_activation_then_triggers():
    closes = [10, 10, 10, 10, 12, 16, 20, 24, 26, 25, 22, 18, 14, 10]
    candles = _closes_to_candles(closes)

    base = backtest.run_ma_crossover("TEST", candles, short_window=2, long_window=3)
    protected = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
        trailing_take_profit_pct=3, trailing_take_profit_activate_pct=25,
    )
    # 활성화 임계값(+25%)에 절대 못 미치는 경우엔 발동하지 않고 base 와 완전히 같아야 함
    unactivated = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
        trailing_take_profit_pct=3, trailing_take_profit_activate_pct=90,
    )
    assert unactivated.closed_trades[0].exit_reason == base.closed_trades[0].exit_reason == "cross"
    assert unactivated.closed_trades[0].exit_price == base.closed_trades[0].exit_price

    first = protected.closed_trades[0]
    assert first.exit_reason == "trailing_take_profit", \
        f"활성화 후 고점 대비 하락에 트레일링 테이크프로핏으로 청산돼야 하는데 {first.exit_reason}"
    assert first.exit_time < base.closed_trades[0].exit_time, \
        "활성화된 트레일링 테이크프로핏은 데드크로스보다 먼저 청산돼야 해요"
    print(f"✅ trailing_take_profit_pct 활성화 전 미발동 + 활성화 후 고점대비 하락 발동 OK "
          f"(청산가 {first.exit_price} vs 무보호 {base.closed_trades[0].exit_price})")


def test_ma_crossover_trailing_take_profit_validation():
    candles = _closes_to_candles([10, 10, 10, 10, 12, 16, 20, 24, 26, 25, 22, 18, 14, 10])
    try:
        backtest.run_ma_crossover("TEST", candles, trailing_take_profit_pct=3)
        raise AssertionError("activate 없이 trailing_take_profit_pct 만 주면 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, trailing_take_profit_activate_pct=5)
        raise AssertionError("trailing_take_profit_pct 없이 activate 만 주면 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, trailing_take_profit_pct=0,
                                   trailing_take_profit_activate_pct=5)
        raise AssertionError("trailing_take_profit_pct=0 은 에러여야 해요")
    except ValueError:
        pass
    print("✅ 트레일링 테이크프로핏 파라미터 짝 검증 OK")


def test_ma_crossover_scale_out_blends_exit_price():
    closes = [10, 10, 10, 10, 12, 16, 20, 24, 26, 25, 22, 18, 14, 10]
    candles = _closes_to_candles(closes)
    fraction = 0.4
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
        scale_out_pct=25, scale_out_fraction=fraction,
    )
    trade = result.closed_trades[0]
    assert "scale-out" in trade.exit_reason and "cross" in trade.exit_reason
    # 부분청산가(24, +25% 도달 시 시가 체결)·최종청산가(18, 데드크로스 체결)의 수량가중평균
    partial_price, final_price = 24.0, 18.0
    expected_exit_price = fraction * partial_price + (1 - fraction) * final_price
    assert abs(trade.exit_price - expected_exit_price) < 1e-9, \
        f"수량가중평균 청산가와 안 맞아요: {trade.exit_price} vs {expected_exit_price}"
    print(f"✅ scale_out 부분청산 후 Trade.exit_price 가 수량가중평균({expected_exit_price}) OK")


def test_ma_crossover_scale_out_validation():
    candles = _closes_to_candles([10, 10, 10, 10, 12, 16, 20, 24, 26, 25, 22, 18, 14, 10])
    try:
        backtest.run_ma_crossover("TEST", candles, scale_out_pct=5)
        raise AssertionError("scale_out_fraction 없이 scale_out_pct 만 주면 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, scale_out_fraction=0.5)
        raise AssertionError("scale_out_pct 없이 scale_out_fraction 만 주면 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, scale_out_pct=5, scale_out_fraction=1.5)
        raise AssertionError("scale_out_fraction>1 은 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, scale_out_pct=5, scale_out_fraction=1.0)
        raise AssertionError(
            "scale_out_fraction=1.0(전량청산)은 에러여야 해요 — 포지션이 열린 채로 남아 "
            "DCA가 guard를 우회해 재진입할 수 있음"
        )
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, scale_out_pct=5, scale_out_fraction=0)
        raise AssertionError("scale_out_fraction=0 은 에러여야 해요")
    except ValueError:
        pass
    print("✅ scale_out_pct/scale_out_fraction 검증 OK")


def test_ma_crossover_dca_cannot_bypass_guard_after_full_scale_out():
    """scale_out_fraction 은 1.0 미만으로 제한되므로, 전량청산 후 DCA가 포지션을 몰래
    되살려 거래정지 가드(guard)를 우회하는 상황 자체가 애초에 만들어질 수 없어야 한다."""
    closes = [10, 10, 10, 10, 12, 16, 20, 24, 26, 25, 22, 18, 14, 10, 11, 13, 16, 20]
    candles = _closes_to_candles(closes)
    try:
        backtest.run_ma_crossover(
            "TEST", candles, short_window=2, long_window=3, position_pct=0.5,
            scale_out_pct=25, scale_out_fraction=1.0,
            dca_trigger_pct=10, dca_add_fraction=0.5, dca_max_adds=2,
            guard_max_consecutive_losses=1,
        )
        raise AssertionError("scale_out_fraction=1.0 은 dca/guard 조합에서도 에러여야 해요")
    except ValueError:
        pass
    print("✅ scale_out_fraction=1.0 차단으로 DCA의 guard 우회 재진입 시나리오 봉쇄 OK")


def _declining_oscillation_candles(n: int = 60) -> list[dict]:
    """연속 손실 + 누적 낙폭을 만들어내는 하락추세+진동 합성 데이터 — 거래정지 가드 테스트용.
    수수료 없이도 매 왕복이 실손실이 나도록 하락 기울기가 진동폭보다 크게 설계했다."""
    closes = [100.0] * 3
    for i in range(n):
        closes.append(100 - 0.7 * i + 3 * math.sin(i * 2 * math.pi / 6))
    return _closes_to_candles(closes)


def test_ma_crossover_guard_max_consecutive_losses_blocks_new_entries_only():
    candles = _declining_oscillation_candles()
    base = backtest.run_ma_crossover("TEST", candles, short_window=2, long_window=3)
    assert len(base.closed_trades) >= 4, "가드 없이는 여러 번 매매가 반복돼야 해요"
    assert all(t.return_pct is not None and t.return_pct < 0 for t in base.closed_trades[:3]), \
        "테스트 전제: 처음 3거래가 전부 손실이어야 해요"

    guarded = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3, guard_max_consecutive_losses=3,
    )
    assert len(guarded.closed_trades) == 3, \
        f"3연속 손절 이후엔 신규 진입이 막혀 거래가 3건에서 멈춰야 하는데 {len(guarded.closed_trades)}건"
    assert all(t.exit_price is not None for t in guarded.closed_trades), \
        "가드가 걸리기 전 이미 보유했던 포지션들은 정상적으로 전부 청산돼야 해요(청산은 항상 허용)"
    assert guarded.guard_triggered_count > 0, "가드 발동 횟수가 기록돼야 해요"
    print(f"✅ guard_max_consecutive_losses 3연속 손절 후 신규 진입 차단(청산은 정상) OK "
          f"(가드 없음 {len(base.closed_trades)}건 vs 가드 {len(guarded.closed_trades)}건, "
          f"차단 {guarded.guard_triggered_count}회)")


def test_ma_crossover_guard_max_drawdown_blocks_new_entries():
    candles = _declining_oscillation_candles()
    base = backtest.run_ma_crossover("TEST", candles, short_window=2, long_window=3)
    guarded = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3, guard_max_drawdown_pct=15,
    )
    assert len(guarded.closed_trades) < len(base.closed_trades), \
        "낙폭 가드가 걸리면 가드 없을 때보다 거래 수가 줄어야 해요"
    assert all(t.exit_price is not None for t in guarded.closed_trades), \
        "가드가 걸리기 전 이미 보유했던 포지션들은 정상적으로 전부 청산돼야 해요(청산은 항상 허용)"
    assert guarded.guard_triggered_count > 0
    print(f"✅ guard_max_drawdown_pct 낙폭 초과 후 신규 진입 차단(청산은 정상) OK "
          f"(가드 없음 {len(base.closed_trades)}건 vs 가드 {len(guarded.closed_trades)}건, "
          f"차단 {guarded.guard_triggered_count}회)")


def test_latest_signal_and_latest_signal_for_force_hold_when_guard_active():
    candles = _declining_oscillation_candles()
    # 4번째 진입(골든크로스 확정) 바로 직전까지만 잘라서 "지금 시점 신호"가 BUY 가 되게 만든다.
    base = backtest.run_ma_crossover("TEST", candles, short_window=2, long_window=3)
    fourth_entry_time = base.closed_trades[3].entry_time
    cutoff = next(i for i, c in enumerate(candles) if c["timestamp"] == fourth_entry_time)
    truncated = candles[:cutoff]

    raw = backtest.latest_signal(truncated, 2, 3)
    assert raw == "BUY", "테스트 전제: 가드 없이는 지금 시점 신호가 BUY 여야 해요"

    guarded_sig = backtest.latest_signal(truncated, 2, 3, guard_max_consecutive_losses=3)
    assert guarded_sig == "HOLD", "3연속 손절 뒤라 가드가 BUY 를 HOLD 로 강제해야 해요"

    unguarded_sig = backtest.latest_signal(truncated, 2, 3, guard_max_consecutive_losses=10)
    assert unguarded_sig == "BUY", "가드 기준을 못 넘으면 원래 신호(BUY)가 그대로 나와야 해요"

    info = backtest.latest_signal_for(
        "ma", truncated, short_window=2, long_window=3, guard_max_consecutive_losses=3,
    )
    assert info["action"] == "HOLD"
    assert "가드" in info["detail"] and "신규 진입 보류" in info["detail"], \
        f"detail 에 가드 안내 문구가 있어야 해요: {info['detail']}"
    print(f"✅ latest_signal/latest_signal_for 가드 발동 시 BUY→HOLD 강제 + 안내 문구 OK "
          f"(detail={info['detail']})")


def test_ma_crossover_dca_blends_entry_price_and_respects_max_adds():
    closes = [10, 10, 10, 10, 12, 16, 14, 12, 10, 9, 8, 14, 18, 22, 18, 14, 10]
    candles = _closes_to_candles(closes)
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3, position_pct=0.5,
        dca_trigger_pct=10, dca_add_fraction=0.5, dca_max_adds=2,
    )
    without_dca = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3, position_pct=0.5,
    )
    first = result.closed_trades[0]
    # 손으로 검산: 진입 16(투입 0.5) → 1차 추가매수 12(투입 0.25, 평단 14.4) →
    # 2차 추가매수 10(투입 0.125, 평단 13.548387...) — dca_max_adds=2 라 더 안 늘어남.
    assert "DCA 2회 추가매수" in first.exit_reason, first.exit_reason
    assert abs(first.entry_price - 13.548387096774196) < 1e-9
    assert first.entry_price < without_dca.closed_trades[0].entry_price, \
        "추가매수로 평단가가 원래 진입가(16)보다 낮아져야 해요"
    print(f"✅ run_ma_crossover DCA 추가매수 평단가 수량가중평균 계산 + dca_max_adds 제한 OK "
          f"(평단가 {first.entry_price:.4f}, DCA 없으면 {without_dca.closed_trades[0].entry_price})")


def test_ma_crossover_dca_validation():
    candles = _closes_to_candles([10, 10, 10, 10, 12, 16, 14, 12, 10, 9, 8, 14, 18, 22, 18, 14, 10])
    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=0.5, dca_trigger_pct=5)
        raise AssertionError("dca_add_fraction/dca_max_adds 없이 dca_trigger_pct 만 주면 에러여야 해요")
    except ValueError:
        pass
    try:
        backtest.run_ma_crossover("TEST", candles, position_pct=0.5,
                                   dca_trigger_pct=5, dca_add_fraction=1.5, dca_max_adds=1)
        raise AssertionError("dca_add_fraction 이 1을 넘으면 에러여야 해요")
    except ValueError:
        pass
    try:
        # position_pct=1.0(기본값, 전액매수)이면 추가매수용 현금이 안 남아 조용히 무시될
        # 위험이 있어 명시적으로 막아야 한다 — 자기점검 과정에서 발견한 버그의 회귀 테스트.
        backtest.run_ma_crossover("TEST", candles,
                                   dca_trigger_pct=5, dca_add_fraction=0.5, dca_max_adds=1)
        raise AssertionError("position_pct=1.0(기본값)에서 DCA 를 쓰면 에러여야 해요(추가매수 현금 없음)")
    except ValueError:
        pass
    print("✅ DCA 파라미터 짝 검증 + position_pct=1.0 조합 차단 OK")


def test_periods_per_year_by_interval_affects_annualization():
    assert backtest.PERIODS_PER_YEAR_BY_INTERVAL == {"1d": 252, "1m": 252 * 390}
    candles = _trend_candles()
    daily = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                       periods_per_year=backtest.PERIODS_PER_YEAR_BY_INTERVAL["1d"])
    minute = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6,
                                        periods_per_year=backtest.PERIODS_PER_YEAR_BY_INTERVAL["1m"])
    assert daily.cagr_pct is not None and minute.cagr_pct is not None
    assert daily.cagr_pct != minute.cagr_pct, \
        "periods_per_year 이 다르면 같은 곡선이라도 CAGR 연율화 결과가 달라야 해요"
    assert daily.sharpe_ratio != minute.sharpe_ratio, \
        "periods_per_year 이 다르면 샤프비율 연율화 결과도 달라야 해요"
    print(f"✅ periods_per_year(1d vs 1m) 연율화 반영 OK "
          f"(샤프 {daily.sharpe_ratio:.2f} vs {minute.sharpe_ratio:.2f})")


def test_result_to_dict_and_trade_to_dict_are_json_serializable():
    candles = _trend_candles()
    result = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    d = backtest.result_to_dict(result)
    assert set(d) == {"symbol", "strategy", "strategy_label", "short_window", "long_window",
                       "trades", "correlations", "metrics"}
    assert d["strategy"] == "ma" and d["strategy_label"] == backtest.STRATEGY_LABELS["ma"]
    metric_keys = {"total_return_pct", "cagr_pct", "max_drawdown_pct", "sharpe_ratio",
                   "win_rate_pct", "profit_factor", "avg_win_pct", "avg_loss_pct",
                   "trade_count", "open_trade_count"}
    assert set(d["metrics"]) == metric_keys
    assert d["trades"], "closed 거래가 있는 시나리오라 trades 가 비어있으면 안돼요"
    trade_keys = {"entry_time", "entry_price", "exit_time", "exit_price",
                  "exit_reason", "return_pct"}
    assert set(d["trades"][0]) == trade_keys
    json.dumps(d, ensure_ascii=False)  # 예외 없이 직렬화돼야 함
    print("✅ backtest.result_to_dict/trade_to_dict JSON 직렬화 OK")


def test_buy_and_hold_benchmark():
    candles = _trend_candles()
    bench = backtest.run_buy_and_hold("TEST", candles)
    assert len(bench.closed_trades) == 1
    assert bench.closed_trades[0].exit_reason == "end_of_data"
    # 첫 종가(100) 대비 마지막 종가(100) 라운드트립이라 대략 본전 근처여야 함
    assert -1 < bench.total_return_pct < 1
    print(f"✅ 바이앤홀드 벤치마크 OK (수익률 {bench.total_return_pct:+.2f}%)")


def test_buy_and_hold_charges_round_trip_costs():
    candles = [_mk_bar(i, 100, 100, 100, 100) for i in range(5)]
    result = backtest.run_buy_and_hold(
        "TEST", candles, fee_bps=5, slippage_bps=5,
    )
    cost_rate = 10 / 10_000
    expected = (1 - cost_rate) / (1 + cost_rate)
    assert abs(result.final_equity - expected) < 1e-12, \
        "바이앤홀드는 마지막 매도 비용까지 최종 자산에 반영해야 해요"
    print("✅ 바이앤홀드 왕복 수수료/슬리피지 최종 자산 반영 OK")


def test_signal_exit_updates_same_bar_equity():
    closes = [10, 10, 10, 11, 12, 11, 9, 8]
    candles = [_mk_bar(i, p, p, p, p) for i, p in enumerate(closes)]
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
        fee_bps=5, slippage_bps=5,
    )
    trade = result.closed_trades[-1]
    assert trade.exit_time == candles[-1]["timestamp"]
    expected = (1 / trade.entry_price) * trade.exit_price
    assert abs(result.final_equity - expected) < 1e-12, \
        "실행 봉의 청산 비용이 같은 봉의 최종 자산에 반영돼야 해요"
    print("✅ 신호 다음 실행 봉 비용 최종 자산 반영 OK")


def test_ma_signals_execute_at_next_open():
    closes = [10, 10, 10, 11, 12, 11, 9, 8]
    opens = [10, 10, 10, 11, 20, 11, 9, 7]
    candles = [
        _mk_bar(i, o, max(o, c), min(o, c), c)
        for i, (o, c) in enumerate(zip(opens, closes))
    ]
    result = backtest.run_ma_crossover(
        "TEST", candles, short_window=2, long_window=3,
    )
    trade = result.closed_trades[-1]
    assert trade.entry_time == candles[4]["timestamp"]
    assert trade.entry_price == 20, \
        "종가로 확인된 골든크로스는 다음 봉 시가에 체결돼야 해요"
    assert trade.exit_time == candles[7]["timestamp"]
    assert trade.exit_price == 7, \
        "종가로 확인된 데드크로스는 다음 봉 시가에 체결돼야 해요"
    print("✅ MA 종가 신호 다음 봉 시가 체결 OK")


def test_optimize_ma_crossover():
    candles = _trend_candles()
    ranked = backtest.optimize_ma_crossover(
        "TEST", candles, short_windows=[3, 4], long_windows=[6, 8],
    )
    assert len(ranked) > 0
    # 내림차순 정렬 확인
    returns = [r.total_return_pct for _, _, r in ranked]
    assert returns == sorted(returns, reverse=True)
    best_s, best_l, best_r = ranked[0]
    assert best_s < best_l
    print(f"✅ 파라미터 그리드서치 OK (최고 조합 MA({best_s},{best_l}) "
          f"{best_r.total_return_pct:+.2f}%)")


def test_ma_crossover_dedupes_duplicate_timestamps():
    # market.get_all_candles 의 페이지네이션 경계에서 같은 캔들이 중복 수집될 수 있음
    candles = _trend_candles()
    duplicated = candles + [candles[20], candles[21], candles[20]]  # 임의로 중복 삽입
    plain = backtest.run_ma_crossover("TEST", candles, short_window=3, long_window=6)
    with_dupes = backtest.run_ma_crossover("TEST", duplicated, short_window=3, long_window=6)
    assert with_dupes.total_return_pct == plain.total_return_pct, \
        "중복 캔들이 있어도 결과가 같아야 해요 (내부적으로 timestamp 기준 중복 제거)"
    assert len(with_dupes.equity_curve) == len(plain.equity_curve)
    print("✅ 중복 timestamp 캔들 자동 제거 OK")


def test_split_train_test():
    candles = _trend_candles()
    train, test = backtest.split_train_test(candles, train_ratio=0.7)
    assert len(train) + len(test) == len(candles)
    assert len(train) == int(len(candles) * 0.7)
    assert train[-1]["timestamp"] < test[0]["timestamp"], "학습 구간이 검증 구간보다 앞서야 해요"
    try:
        backtest.split_train_test(candles, train_ratio=1.0)
        raise AssertionError("train_ratio=1.0 은 에러여야 해요")
    except ValueError:
        pass
    print("✅ train/test 시간순 분할 OK")


def test_split_train_test_dedupes_boundary():
    candles = [
        {"timestamp": ts, "closePrice": float(i + 1)}
        for i, ts in enumerate(("1", "2", "3", "3", "4", "5"))
    ]
    train, test = backtest.split_train_test(candles, 0.5)
    train_times = {c["timestamp"] for c in train}
    test_times = {c["timestamp"] for c in test}
    assert train_times.isdisjoint(test_times), \
        "동일 timestamp가 학습/검증 양쪽에 들어가면 데이터 누수예요"
    assert len(train) + len(test) == 5
    print("✅ train/test 경계 중복 timestamp 제거 OK")


def test_walk_forward_validate():
    candles = _trend_candles()
    out = backtest.walk_forward_validate(
        "TEST", candles, train_ratio=0.5,
        short_windows=[3, 4], long_windows=[6, 8],
    )
    assert out["train_result"] is not None
    assert set(out) == {"short_window", "long_window", "train_result", "test_result"}
    print(f"✅ walk-forward 검증 OK (선택된 MA({out['short_window']},{out['long_window']}), "
          f"학습 {out['train_result'].total_return_pct:+.2f}%, "
          f"검증 {out['test_result'].total_return_pct if out['test_result'] else 'N/A'})")


def _mk_bar(i: int, o: float, h: float, l: float, c: float) -> dict:
    start = date(2026, 1, 1)
    return {"timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
            "openPrice": o, "highPrice": h, "lowPrice": l, "closePrice": c}


def test_rsi():
    # 순수 상승 구간 → RSI 는 100 에 수렴
    up = [100 + i for i in range(30)]
    r = backtest.rsi(up, 14)
    assert r[13] is None and r[14] is not None
    assert r[-1] == 100.0
    # 순수 하락 구간 → RSI 는 0 에 수렴
    down = [130 - i for i in range(30)]
    r2 = backtest.rsi(down, 14)
    assert r2[-1] == 0.0
    print("✅ RSI(Wilder) 계산 OK")


def test_ibs_value():
    assert backtest.ibs_value({"highPrice": 110, "lowPrice": 100, "closePrice": 110}) == 1.0
    assert backtest.ibs_value({"highPrice": 110, "lowPrice": 100, "closePrice": 100}) == 0.0
    assert backtest.ibs_value({"highPrice": 100, "lowPrice": 100, "closePrice": 100}) is None
    print("✅ IBS(Internal Bar Strength) 계산 OK")


def test_run_ibs_mean_reversion():
    bars = [
        _mk_bar(0, 100, 102, 98, 100),
        _mk_bar(1, 100, 102, 95, 96),    # IBS=(96-95)/(102-95)≈0.14 < 0.2 → 매수
        _mk_bar(2, 96, 110, 95, 109),    # IBS=(109-95)/(110-95)≈0.93 > 0.8 → 매도
        _mk_bar(3, 109, 111, 107, 108),
    ]
    r = backtest.run_ibs("TEST", bars, buy_threshold=0.2, sell_threshold=0.8)
    assert len(r.closed_trades) == 1
    t = r.closed_trades[0]
    assert t.entry_price == 96.0 and t.exit_price == 109.0
    assert t.entry_time == bars[2]["timestamp"]
    assert t.exit_time == bars[3]["timestamp"]
    assert t.exit_reason == "signal"
    assert r.strategy == "ibs"
    print(f"✅ run_ibs 평균회귀 매매 OK (수익률 {r.total_return_pct:+.2f}%)")


def test_run_volatility_breakout_no_lookahead():
    bars = [
        _mk_bar(0, 100, 105, 98, 102),    # 레인지 7
        _mk_bar(1, 103, 112, 102, 110),   # 목표가=103+0.5*7=106.5, 고가 112 ≥ 목표가 → 진입
        _mk_bar(2, 111, 113, 109, 112),   # 전날 진입분 → 오늘 시가(111)에 청산
    ]
    r = backtest.run_volatility_breakout("TEST", bars, k=0.5)
    assert len(r.closed_trades) == 1
    t = r.closed_trades[0]
    assert t.entry_price == 106.5, f"목표가(전일 레인지 기준)에 진입해야 하는데 {t.entry_price}"
    assert t.exit_price == 111.0, f"익일 시가에 청산해야 하는데 {t.exit_price}"
    assert t.exit_reason == "next_open"
    assert r.strategy == "vbo"

    # 당일 레인지가 아무리 커도(=미래참조라면 뚫렸을 상황) 첫날은 목표가 계산에 쓰이지 않아야 함
    bars_huge_day0_range = [
        _mk_bar(0, 100, 500, 1, 102),     # 당일 레인지가 극단적으로 커도
        _mk_bar(1, 103, 106, 102, 104),   # 전일(=day0) 레인지 기준 목표가가 매우 높아 진입 안 돼야
        _mk_bar(2, 104, 106, 103, 105),
    ]
    r2 = backtest.run_volatility_breakout("TEST", bars_huge_day0_range, k=0.5)
    assert len(r2.closed_trades) == 0, "전일 레인지가 크면 목표가도 높아져 진입하지 않아야 해요"
    print("✅ run_volatility_breakout 진입가/청산 시점 + 목표가가 '전일' 레인지 기준인지 확인 OK")

    try:
        backtest.run_volatility_breakout("TEST", bars, k=0)
        raise AssertionError("k=0 은 에러여야 해요")
    except ValueError:
        pass


def test_run_trend_meanrev_combo():
    bars = []
    price = 100.0
    for i in range(20):
        price += 0.8
        bars.append(_mk_bar(i, price - 0.3, price + 0.5, price - 0.5, price))
    price -= 1.2
    bars.append(_mk_bar(20, price + 1.2, price + 1.3, price - 0.1, price))  # 눌림목 시작
    price -= 0.8
    bars.append(_mk_bar(21, price + 0.8, price + 0.9, price - 0.05, price))  # RSI(2)/IBS 과매도
    for i in range(22, 32):
        price += 1.0
        bars.append(_mk_bar(i, price - 0.2, price + 0.3, price - 1.1, price))  # 반등 → RSI 과매수

    r = backtest.run_trend_meanrev_combo(
        "TEST", bars, ma_filter=10, rsi_period=2, rsi_buy=25, rsi_sell=70,
        ibs_buy=0.3, max_hold_days=5, stop_loss_pct=-10,
    )
    assert len(r.closed_trades) >= 1, "추세 안의 눌림목에서 최소 1거래는 체결돼야 해요"
    first = r.closed_trades[0]
    assert first.entry_time == "2026-01-22T00:00:00+09:00"
    assert first.exit_reason == "signal"
    assert r.strategy == "combo"

    try:
        backtest.run_trend_meanrev_combo("TEST", bars, stop_loss_pct=1)
        raise AssertionError("stop_loss_pct 는 양수면 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ run_trend_meanrev_combo(추세필터+RSI(2)+IBS) OK "
          f"(진입 {first.entry_time[:10]}, 청산사유={first.exit_reason})")


def _trend_bars():
    """_trend_candles() 와 같은 종가 흐름에 OHLC 를 덧붙인 버전 (ibs/vbo 러너용)."""
    closes = [c["closePrice"] for c in _trend_candles()]
    return [_mk_bar(i, p - 0.2, p + 0.5, p - 0.5, p) for i, p in enumerate(closes)]


def test_strategy_registry():
    assert set(backtest.STRATEGY_RUNNERS) == {"ma", "ibs", "combo", "vbo", "vote", "portfolio"}
    assert set(backtest.STRATEGY_LABELS) == set(backtest.STRATEGY_RUNNERS)
    bars = _trend_bars()
    for key, runner in backtest.STRATEGY_RUNNERS.items():
        if key == "combo":
            result = runner("TEST", bars, ma_filter=6)
        elif key == "portfolio":
            result = runner("TEST", bars, {"ma": 0.5, "ibs": 0.5})  # 기본 조합은 200일선 필요
        else:
            result = runner("TEST", bars)
        assert result.strategy == key
    print("✅ STRATEGY_RUNNERS/STRATEGY_LABELS 레지스트리 OK")




def _cyclic_bars(n=150):
    """MA(5,20) 등 기본 파라미터로도 실제 크로스 신호가 나오는 사인파 기반 합성 데이터."""
    closes = [100 + 15 * math.sin(i / 10) + i * 0.05 for i in range(n)]
    return [_mk_bar(i, p - 0.2, p + 0.5, p - 0.5, p) for i, p in enumerate(closes)]


def _noisy_bars(n=1000, seed=7):
    """일별 노이즈가 있는 결정론적 랜덤워크 — 사인파와 달리 combo(RSI(2)/IBS 과매도)도
    실제로 거래가 나올 만큼 들쭉날쭉하다. 여러 전략을 동시에 굴리는 테스트(포트폴리오 등)에 쓴다."""
    rng = random.Random(seed)
    bars = []
    price = 100.0
    for i in range(n):
        o = price
        price += rng.uniform(-1.5, 1.6)
        h = max(o, price) + rng.uniform(0, 1)
        low = min(o, price) - rng.uniform(0, 1)
        bars.append(_mk_bar(i, o, h, low, price))
    return bars


def test_run_portfolio():
    bars = _cyclic_bars()

    # 단일 전략 100% 배분은 그 전략 단독 실행과 수익률이 일치해야
    solo = backtest.run_ma_crossover("TEST", bars)
    port_solo = backtest.run_portfolio("TEST", bars, {"ma": 1.0})
    assert port_solo.strategy == "portfolio"
    assert abs(port_solo.total_return_pct - solo.total_return_pct) < 1e-6, \
        f"단일 전략 100% 배분은 단독 실행과 일치해야: {port_solo.total_return_pct} vs {solo.total_return_pct}"

    # 가중치 합 ≠ 1.0 이면 에러
    try:
        backtest.run_portfolio("TEST", bars, {"ma": 0.5, "ibs": 0.6})
        raise AssertionError("가중치 합이 1.0이 아니면 에러여야 해요")
    except ValueError:
        pass

    # 두 전략 혼합 시 거래가 합쳐지고 시간순 정렬돼야
    mixed = backtest.run_portfolio("TEST", bars, {"ma": 0.5, "ibs": 0.5})
    entry_times = [t.entry_time for t in mixed.trades]
    assert entry_times == sorted(entry_times), "포트폴리오 거래는 시간순 정렬돼야 해요"
    assert any(":" in (t.exit_reason or "") or t.exit_reason in ("ma", "ibs")
               for t in mixed.trades if t.exit_reason), "거래에 출처 전략 표시가 있어야 해요"

    try:
        backtest.run_portfolio("TEST", bars, {"portfolio": 1.0})
        raise AssertionError("allocations 에 portfolio 자기 자신은 금지돼야 해요")
    except ValueError:
        pass

    # 두 전략 이상이면 구성 전략 간 상관관계가 채워지고, 단일 전략이면 None 이어야
    # (ibs 는 이 합성 데이터에서 한 번도 거래가 없어 무상관 → vbo 로 검증: 둘 다 확실히 거래함)
    assert port_solo.correlations is None, "단일 전략 배분은 상관관계가 없어야 해요"
    corr_pair = backtest.run_portfolio("TEST", bars, {"ma": 0.5, "vbo": 0.5})
    assert corr_pair.correlations is not None and "ma-vbo" in corr_pair.correlations, \
        f"정렬된 키 조합('ma-vbo')이어야 하는데: {corr_pair.correlations}"
    assert -1.0 <= corr_pair.correlations["ma-vbo"] <= 1.0
    print(f"✅ run_portfolio 단일전략 재현 + 가중치 검증 + 거래 병합/정렬 + 상관관계 측정 OK "
          f"(50:50 혼합 수익률 {mixed.total_return_pct:+.2f}%, "
          f"ma-vbo 상관계수 {corr_pair.correlations['ma-vbo']:+.4f})")


def test_portfolio_propagates_costs():
    bars = _cyclic_bars()
    plain = backtest.run_portfolio("TEST", bars, {"ma": 1.0})
    costly = backtest.run_portfolio(
        "TEST", bars, {"ma": 1.0}, fee_bps=5, slippage_bps=5,
    )
    direct_costly = backtest.run_ma_crossover(
        "TEST", bars, fee_bps=5, slippage_bps=5,
    )
    assert costly.total_return_pct < plain.total_return_pct
    assert abs(costly.total_return_pct - direct_costly.total_return_pct) < 1e-6
    assert costly.fee_bps == 5 and costly.slippage_bps == 5
    print("✅ portfolio 구성 전략 수수료/슬리피지 전달 OK")


def test_ema_macd():
    # 계단형 점프 직후: EMA 는 SMA 보다 최신값에 더 민감하게 반응해야 함
    step = [100] * 20 + [200] * 10
    e, s = backtest.ema(step, 10), backtest.sma(step, 10)
    i = 23
    assert abs(e[i] - step[i]) < abs(s[i] - step[i]), \
        f"EMA가 SMA보다 최신값에 민감해야 하는데 EMA={e[i]} SMA={s[i]} (가격={step[i]})"

    # MACD: 가속 상승(복리 성장) 구간에서는 단기 EMA가 장기 EMA를 계속 앞서가
    # macd_line 이 signal_line 을 웃돌며 히스토그램이 양수가 돼야 함
    # (참고: 순수 선형 상승은 EMA 지연폭이 즉시 상수로 수렴해 macd_line 이 평평해지고
    #  histogram≈0 이 되는 특수 케이스라 이 검증에는 부적합함)
    up = [100 * (1.02 ** i) for i in range(60)]
    _m, _sig, hist = backtest.macd(up, fast=12, slow=26, signal=9)
    valid = [h for h in hist if h is not None]
    assert valid and valid[-1] > 0, "가속 상승 구간에서 MACD 히스토그램은 양수여야 해요"
    print("✅ EMA(최신값 민감도) + MACD(히스토그램 부호) OK")


def test_rolling_indicators():
    # z-score: 튄 값은 큰(양수) z-score 를 가져야
    vals = [100] * 20 + [130]
    z = backtest.rolling_zscore(vals, window=10)
    assert z[8] is None and z[9] is not None  # window=10 → 첫 유효값은 인덱스 9
    assert z[-1] is not None and z[-1] > 2, f"급등 직후 z-score 는 커야 하는데 {z[-1]}"

    # 상관계수: 동일 시계열 → +1, 완전 반대 시계열 → -1
    x = [i + (i % 3) for i in range(30)]
    same = backtest.rolling_correlation(x, x, window=30)
    assert abs(same[-1] - 1.0) < 1e-9
    inverse = backtest.rolling_correlation(x, [-v for v in x], window=30)
    assert abs(inverse[-1] - (-1.0)) < 1e-9
    try:
        backtest.rolling_correlation([1, 2], [1, 2, 3], window=2)
        raise AssertionError("길이가 다르면 에러여야 해요")
    except ValueError:
        pass

    # 롤링 MDD: 직전 window 안의 고점→저점 낙폭만 봐야 (전체 누적 MDD와 다름)
    eq = [1.0, 1.1, 1.2, 0.9, 1.0]
    mdd = backtest.rolling_max_drawdown(eq, window=5)
    assert abs(mdd[-1] - 25.0) < 0.01, f"1.2→0.9 은 -25%인데 {mdd[-1]}"
    print(f"✅ rolling_zscore/rolling_correlation/rolling_max_drawdown "
          f"(gs-quant 알고리즘 이식) OK")


def test_evaluate_strategy_windows():
    bars = _cyclic_bars(n=600)

    out = backtest.evaluate_strategy_windows(
        "TEST", bars, window_days=200, step_days=100,
        strategies={"ma": backtest.run_ma_crossover, "vbo": backtest.run_volatility_breakout},
    )
    assert out["symbol"] == "TEST"
    assert out["windows_used"] >= 2, "600일을 200일 구간/100일 스텝으로 자르면 여러 구간이 나와야 해요"
    ma_res = out["results"]["ma"]
    assert ma_res["windows_evaluated"] == out["windows_used"]
    assert 0 <= ma_res["win_rate_pct"] <= 100
    assert ma_res["worst_return_pct"] <= ma_res["mean_return_pct"] <= ma_res["best_return_pct"]

    # 구간이 그 전략의 워밍업 기간보다 짧으면 스킵되고 error 로 표시돼야
    out2 = backtest.evaluate_strategy_windows(
        "TEST", bars, window_days=100, step_days=100,
        strategies={"combo": backtest.run_trend_meanrev_combo},  # 기본 ma_filter=200 > window=100
    )
    assert "error" in out2["results"]["combo"]
    assert out2["results"]["combo"]["skipped"] == out2["windows_used"]

    # 전체 데이터보다 window_days 가 크면 에러
    try:
        backtest.evaluate_strategy_windows("TEST", bars, window_days=10_000)
        raise AssertionError("데이터보다 큰 window_days 는 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ evaluate_strategy_windows 롤링 구간 진단 OK "
          f"(윈도우 {out['windows_used']}개, ma 승률 {ma_res['win_rate_pct']}%)")


def test_optimize_ma_crossover_robust():
    bars = _cyclic_bars(n=600)

    ranked = backtest.optimize_ma_crossover_robust(
        "TEST", bars, short_windows=[3, 5], long_windows=[15, 20],
        window_days=200, step_days=100,
    )
    assert ranked, "유효한 조합이 하나는 나와야 해요"
    # win_rate_pct 기준 내림차순 정렬 확인 (동점이면 mean_return_pct 로 2차 정렬)
    win_rates = [r["win_rate_pct"] for r in ranked]
    assert win_rates == sorted(win_rates, reverse=True)
    for a, b in zip(ranked, ranked[1:]):
        if a["win_rate_pct"] == b["win_rate_pct"]:
            assert a["mean_return_pct"] >= b["mean_return_pct"], \
                "승률이 같으면 평균 수익률로 2차 정렬돼야 해요"
    best = ranked[0]
    assert set(best) >= {"short_window", "long_window", "windows_evaluated",
                          "mean_return_pct", "win_rate_pct", "worst_mdd_pct"}

    # 일반 optimize_ma_crossover 는 전체 기간 단일 수익률로만 순위를 매기므로
    # robust 버전과 순위 기준(metric)이 다르다는 걸 확인 — 최소한 함수가 별개로 동작함을 보장
    plain = backtest.optimize_ma_crossover(
        "TEST", bars, short_windows=[3, 5], long_windows=[15, 20],
    )
    assert len(plain) > 0

    try:
        backtest.optimize_ma_crossover_robust("TEST", bars, window_days=100_000)
        raise AssertionError("데이터보다 큰 window_days 는 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ optimize_ma_crossover_robust 롤링 구간 기반 파라미터 선택 OK "
          f"(최고 조합 MA({best['short_window']},{best['long_window']}) "
          f"승률 {best['win_rate_pct']}%, 평균수익 {best['mean_return_pct']:+.2f}%)")


def test_atr():
    # 레인지가 항상 10(고가105/저가95)으로 일정하면 ATR도 10으로 수렴해야
    bars = [_mk_bar(i, 100, 105, 95, 100) for i in range(30)]
    a = backtest.atr(bars, period=14)
    assert a[13] is None and a[14] is not None
    assert abs(a[-1] - 10) < 0.01, f"ATR이 10으로 수렴해야 하는데 {a[-1]}"
    print(f"✅ ATR(Wilder) 수렴 확인 OK (수렴값 {a[-1]:.2f})")


def test_donchian_no_lookahead():
    bars = [_mk_bar(i, 100, 101, 99, 100) for i in range(24)]
    bars.append(_mk_bar(24, 100, 200, 99, 150))  # 당일에만 급등(고가 200)
    upper, _lower = backtest.donchian(bars, period=20)
    assert upper[24] is not None
    assert upper[24] < 150, f"당일 고가(200)가 상단 계산에 섞이면 안 되는데 upper={upper[24]}"
    assert upper[24] == 101.0, f"직전 20개 봉의 최고가(101)여야 하는데 {upper[24]}"
    print("✅ donchian 당일 봉 미포함(미래참조 방지) 확인 OK")


def test_voting_requires_majority():
    bars = _trend_bars()  # flat(10) + up(30, 골든크로스+MACD+돈치안 결국 모두 강세로 수렴) + down(30)
    r = backtest.run_voting_ensemble(
        "TEST", bars, min_votes=2, ma_short=5, ma_long=15,
        macd_fast=5, macd_slow=13, macd_signal=4,
        donchian_entry=15, donchian_exit=7,
    )
    assert len(r.trades) >= 1, "3종 추세추종이 결국 동조하는 상승장에서 최소 1거래는 있어야 해요"
    assert r.strategy == "vote"

    # 만장일치(min_votes=3)는 과반(2)보다 진입이 더 늦거나 같아야(더 보수적) 함
    unanimous = backtest.run_voting_ensemble(
        "TEST", bars, min_votes=3, ma_short=5, ma_long=15,
        macd_fast=5, macd_slow=13, macd_signal=4,
        donchian_entry=15, donchian_exit=7,
    )
    if unanimous.trades and r.trades:
        assert unanimous.trades[0].entry_time >= r.trades[0].entry_time, \
            "만장일치 모드는 과반 모드보다 먼저 진입할 수 없어요"

    try:
        backtest.run_voting_ensemble("TEST", bars, min_votes=0)
        raise AssertionError("min_votes=0 은 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ 투표 앙상블 과반 요구 OK (과반 거래 {len(r.trades)}건, "
          f"만장일치 거래 {len(unanimous.trades)}건)")


def test_regime_filter_blocks_buy():
    stock_bars = _trend_bars()
    n = len(stock_bars)

    # 지수가 계속 하락(항상 자기 10일선 아래) → 전 구간 신규 매수 차단돼야
    declining_index = [_mk_bar(i, p, p + 1, p - 1, p)
                        for i, p in enumerate(200 - i * 0.5 for i in range(n))]
    plain = backtest.run_ma_crossover("TEST", stock_bars, short_window=3, long_window=6)
    assert plain.trades, "필터 없이는 최소 1거래가 있어야 해요 (전제 조건 확인)"

    wrapped = backtest.apply_index_regime_filter(
        backtest.run_ma_crossover, declining_index, ma_period=10,
    )
    filtered = wrapped("TEST", stock_bars, short_window=3, long_window=6)
    assert len(filtered.trades) == 0, \
        "지수가 계속 이평선 아래면 신규 매수가 전혀 없어야 해요"

    # 지수가 상승 중일 때 이미 진입한 포지션은, 이후 지수가 하락 전환해도 청산은 허용돼야
    rising_then_falling_index = (
        [_mk_bar(i, p, p + 1, p - 1, p) for i, p in enumerate(100 + i * 0.3 for i in range(30))]
        + [_mk_bar(i, p, p + 1, p - 1, p)
           for i, p in enumerate((200 - i * 2 for i in range(n - 30)), start=30)]
    )
    wrapped2 = backtest.apply_index_regime_filter(
        backtest.run_ma_crossover, rising_then_falling_index, ma_period=10,
    )
    filtered2 = wrapped2("TEST", stock_bars, short_window=3, long_window=6)
    assert len(filtered2.closed_trades) == len(plain.closed_trades), \
        "진입 시점에 지수가 강세였다면 이후 지수가 약세로 바뀌어도 청산은 막히면 안 돼요"

    # index_filter 를 안 만들면(직접 러너 호출) 항상 기존과 동일해야
    assert backtest.run_ma_crossover(
        "TEST", stock_bars, short_window=3, long_window=6,
    ).total_return_pct == plain.total_return_pct

    # index_filter 미지원 러너(run_portfolio)에 적용하면 감싸는 시점에 바로 에러
    try:
        backtest.apply_index_regime_filter(backtest.run_portfolio, declining_index)
        raise AssertionError("run_portfolio 에 적용하면 에러여야 해요")
    except ValueError:
        pass
    print("✅ apply_index_regime_filter 신규 매수 차단 + 기존 청산 허용 확인 OK")


def test_order_quantity_or_amount_validation():
    c = make_client()
    # 둘 다 안 주거나 둘 다 주면 에러
    try:
        order.create_market_order(c, "005930", "BUY")
        raise AssertionError("quantity/order_amount 둘 다 없으면 에러여야 해요")
    except ValueError:
        pass
    try:
        order.create_market_order(c, "005930", "BUY", quantity=1, order_amount=10)
        raise AssertionError("quantity/order_amount 둘 다 있으면 에러여야 해요")
    except ValueError:
        pass
    # 국내 종목은 금액 주문 불가
    try:
        order.create_market_order(c, "005930", "BUY", order_amount=100000)
        raise AssertionError("국내 종목은 order_amount 를 거부해야 해요")
    except ValueError:
        pass
    print("✅ 주문 파라미터 검증(quantity/order_amount 배타, KR 금액주문 거부) OK")


def test_order_create_market_order_limit_price():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/orders") and method == "POST":
            body = kw["json"]
            assert body["symbol"] == "005930"
            assert body["side"] == "BUY"
            assert body["orderType"] == "LIMIT"
            assert body["price"] == 79000
            assert body["quantity"] == 1
            return FakeResp(200, {"result": {"orderId": "ord-limit", "clientOrderId": None}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch.dict(
             os.environ, {LIVE_TRADING_ENV: LIVE_TRADING_CONFIRMATION}, clear=False,
         ):
        result = order.create_market_order(
            c, "005930", "BUY", quantity=1, order_type="LIMIT", price=79000,
            live_confirmed=True,
        )
    assert result["orderId"] == "ord-limit"

    # LIMIT 인데 price 없으면 ValueError
    try:
        order.create_market_order(c, "005930", "BUY", quantity=1, order_type="LIMIT")
        raise AssertionError("LIMIT 인데 price 가 없으면 에러여야 해요")
    except ValueError:
        pass
    # LIMIT 인데 price 가 0 이하여도 ValueError
    try:
        order.create_market_order(c, "005930", "BUY", quantity=1, order_type="LIMIT", price=0)
        raise AssertionError("LIMIT 인데 price<=0 이면 에러여야 해요")
    except ValueError:
        pass
    # MARKET 인데 price 가 있으면 ValueError
    try:
        order.create_market_order(c, "005930", "BUY", quantity=1, order_type="MARKET", price=79000)
        raise AssertionError("MARKET 인데 price 가 있으면 에러여야 해요")
    except ValueError:
        pass
    print("✅ 지정가(LIMIT) 주문 생성 body 검증 + LIMIT/MARKET price 검증 OK")


def test_order_mutations_blocked_by_default():
    c = make_client()
    with mock.patch.dict(os.environ, {}, clear=True):
        try:
            order.create_market_order(
                c, "005930", "BUY", quantity=1, live_confirmed=True,
            )
            raise AssertionError("환경 안전 해제 없이는 주문이 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)

        try:
            c.post(
                "/api/v1/orders", json={"symbol": "005930"}, account=True,
                allow_order_mutation=True,
            )
            raise AssertionError("HTTP 클라이언트 직접 호출도 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)

        try:
            order.cancel_order(c, "ord-1", live_confirmed=True)
            raise AssertionError("주문 취소도 기본 차단돼야 해요")
        except RuntimeError as e:
            assert "차단" in str(e)
    print("✅ 실거래 주문 생성/취소 + HTTP 직접 호출 기본 차단 OK")


def test_order_create_and_buying_power():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            assert kw["headers"].get("X-Tossinvest-Account") == "12345"
            assert kw["params"]["currency"] == "KRW"
            return FakeResp(200, {"result": {"currency": "KRW", "cashBuyingPower": 500000}})
        if url.endswith("/api/v1/sellable-quantity"):
            assert kw["params"]["symbol"] == "005930"
            return FakeResp(200, {"result": {"sellableQuantity": 3}})
        if url.endswith("/api/v1/orders") and method == "POST":
            body = kw["json"]
            assert body["symbol"] == "005930"
            assert body["side"] == "BUY"
            assert body["orderType"] == "MARKET"
            assert body["quantity"] == 5
            return FakeResp(200, {"result": {"orderId": "ord-1", "clientOrderId": None}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        cash = order.get_buying_power(c, "KRW")
        assert cash == 500000
        qty = order.get_sellable_quantity(c, "005930")
        assert qty == 3
        with mock.patch.dict(
            os.environ, {LIVE_TRADING_ENV: LIVE_TRADING_CONFIRMATION}, clear=False,
        ):
            result = order.create_market_order(
                c, "005930", "BUY", quantity=5, live_confirmed=True,
            )
        assert result["orderId"] == "ord-1"
    print("✅ 매수가능금액/매도가능수량 조회 + 시장가 매수 주문 생성 OK")


def test_get_buying_power_validates_official_response():
    class StubClient:
        def __init__(self, payload):
            self.payload = payload
            self.params = None

        def get(self, _path, *, params, account):
            assert account is True
            self.params = params
            return self.payload

    valid = StubClient({
        "result": {"currency": "KRW", "cashBuyingPower": "123456"},
    })
    assert order.get_buying_power(valid, "krw") == 123456
    assert valid.params == {"currency": "KRW"}

    try:
        order.get_buying_power(valid, "EUR")
        raise AssertionError("지원하지 않는 매수가능금액 통화를 거부해야 해요")
    except ValueError as error:
        assert "KRW 또는 USD" in str(error)

    invalid_payloads = [
        {"result": {"currency": "USD", "cashBuyingPower": "100"}},
        {"result": {"currency": "KRW"}},
        {"result": {"currency": "KRW", "cashBuyingPower": "-1"}},
        {"result": {"currency": "KRW", "cashBuyingPower": "nan"}},
        {"result": {"currency": "KRW", "cashBuyingPower": True}},
        {"result": []},
    ]
    for payload in invalid_payloads:
        try:
            order.get_buying_power(StubClient(payload), "KRW")
            raise AssertionError(f"잘못된 매수가능금액 응답을 거부해야 해요: {payload}")
        except RuntimeError:
            pass
    print("✅ 매수가능금액: 공식 통화·필수값·유한한 비음수 현금 응답 검증 OK")


def test_order_mutations_are_not_retried():
    c = make_client()
    state = {"order_calls": 0}

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/orders"):
            state["order_calls"] += 1
            return FakeResp(503, {"error": "unknown outcome"})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch.dict(
             os.environ, {LIVE_TRADING_ENV: LIVE_TRADING_CONFIRMATION}, clear=False,
         ):
        try:
            order.create_market_order(
                c, "005930", "BUY", quantity=1, live_confirmed=True,
            )
            raise AssertionError("503 주문 응답은 오류여야 해요")
        except TossApiError as e:
            assert e.status == 503
    assert state["order_calls"] == 1, "결과 불명 주문을 자동 재시도하면 안 돼요"
    print("✅ 주문 변경 요청 5xx 자동 재시도 금지 OK")


def test_cancel_requires_live_and_confirmation():
    c = make_client()
    with mock.patch("main.order.cancel_order", return_value={"ok": True}) as cancel:
        cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=False))
        cancel.assert_not_called()

        with mock.patch("builtins.input", return_value="n"):
            cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=True))
        cancel.assert_not_called()

        with mock.patch("builtins.input", return_value="y"):
            cmd_cancel(c, SimpleNamespace(order_id="ord-1", live=True))
        cancel.assert_called_once_with(c, "ord-1", live_confirmed=True)
    print("✅ 주문 취소 --live + 대화형 확인 이중 장치 OK")


def _capture_stdout(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


def _backtest_args(**overrides) -> SimpleNamespace:
    """cmd_backtest 의 argparse 기본값을 그대로 흉내낸 SimpleNamespace (main.py 의 p_bt 정의와 동기화)."""
    defaults = dict(
        symbol="TEST", strategy="ma", count=300, interval="1d", fee_bps=0.0, slippage_bps=0.0,
        position_pct=1.0, no_benchmark=False, json=False, csv=None,
        short=5, long=20, stop_loss=None, take_profit=None, trailing_stop=None,
        trailing_take_profit=None, trailing_take_profit_activate=None,
        scale_out_pct=None, scale_out_fraction=None,
        guard_max_losses=None, guard_max_drawdown=None,
        dca_trigger=None, dca_fraction=None, dca_max_adds=None,
        ibs_buy=0.2, ibs_sell=0.8,
        ma_filter=200, rsi_period=2, rsi_buy=10.0, rsi_sell=70.0,
        combo_ibs_buy=0.2, max_hold_days=5, combo_stop_loss=-4.0,
        k=0.5,
        min_votes=2, vote_ma_short=5, vote_ma_long=20,
        macd_fast=12, macd_slow=26, macd_signal=9,
        donchian_entry=20, donchian_exit=10,
        allocations="combo:0.5,vote:0.5",
        regime_index=None, regime_ma_period=200,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_cmd_backtest_ma_and_portfolio_output():
    c = make_client()
    with mock.patch("main.market.get_all_candles", return_value=_cyclic_bars(n=600)):
        ma_out = _capture_stdout(cmd_backtest, c, _backtest_args(strategy="ma"))
    # 사인파 데이터는 combo 가 한 번도 거래를 안 해 상관계수가 비어버리므로,
    # combo/vote 둘 다 실제로 거래가 나오는 노이즈 있는 랜덤워크로 포트폴리오를 검증한다.
    with mock.patch("main.market.get_all_candles", return_value=_noisy_bars(n=1000)):
        port_out = _capture_stdout(
            cmd_backtest, c, _backtest_args(strategy="portfolio", count=1000),
        )
    assert "MA 크로스" in ma_out and "총 수익률" in ma_out and "바이앤홀드 대비" in ma_out
    assert "포트폴리오" in port_out and "구성전략 상관계수" in port_out
    print("✅ cmd_backtest(ma/portfolio) 출력 OK")


def test_cmd_backtest_unsupported_regime_strategy_warns_and_continues():
    # main.py 의 CLI 는 (webapp API 와 달리) 지원 안 하는 조합에서 에러로 끊지 않고
    # 경고만 찍은 뒤 필터 없이 정상 진행한다 — 의도된 그레이스풀 디그레이드.
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_backtest, c, _backtest_args(
            strategy="portfolio", count=1000, regime_index="KOSPI",
        ))
    assert "지원하지 않아요" in out and "필터 없이 진행" in out
    assert "총 수익률" in out, "경고 후에도 백테스트 자체는 끝까지 실행돼야 해요"
    print("✅ cmd_backtest portfolio+regime_index 조합 경고 후 정상 진행 OK")


def test_cmd_backtest_json_output_is_valid_json():
    c = make_client()
    bars = _cyclic_bars(n=600)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_backtest, c, _backtest_args(strategy="ma", json=True))
    payload = json.loads(out)
    assert set(payload) == {"result", "candle_count", "benchmark"}
    assert payload["result"]["strategy"] == "ma"
    assert payload["benchmark"] is not None
    print("✅ cmd_backtest --json 출력이 유효한 JSON OK")


def test_cmd_backtest_csv_writes_trade_rows():
    c = make_client()
    bars = _cyclic_bars(n=600)
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = str(Path(tmp) / "trades.csv")
        with mock.patch("main.market.get_all_candles", return_value=bars):
            out = _capture_stdout(cmd_backtest, c, _backtest_args(strategy="ma", csv=csv_path))
            expected = backtest.run_ma_crossover(
                "TEST", bars, short_window=5, long_window=20,
                periods_per_year=backtest.PERIODS_PER_YEAR_BY_INTERVAL["1d"],
            )
        assert f"{csv_path}" in out and "저장했어요" in out
        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == len(expected.trades)
        assert set(rows[0]) == {"entry_time", "entry_price", "exit_time", "exit_price",
                                 "exit_reason", "return_pct"}
    print(f"✅ cmd_backtest --csv 거래 내역 저장 OK ({len(rows)}건)")


def test_cmd_compare_lists_all_strategies():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_compare, c, SimpleNamespace(symbol="TEST", count=1000))
    for label in backtest.STRATEGY_LABELS.values():
        assert label in out, f"compare 출력에 '{label}' 가 없어요"
    assert "바이앤홀드" in out
    print("✅ cmd_compare 전략 라벨 전체 출력 OK")


def test_cmd_compare_json_output_is_valid_json():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_compare, c, SimpleNamespace(symbol="TEST", count=1000, json=True))
    rows = json.loads(out)
    assert isinstance(rows, list) and rows
    assert rows[0]["strategy"] == "buyhold"
    assert {row["strategy"] for row in rows} >= set(backtest.STRATEGY_RUNNERS) | {"buyhold"}
    print("✅ cmd_compare --json 출력이 유효한 JSON OK")


def test_cmd_optimize_plain_and_robust():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    common = dict(symbol="TEST", count=1000, short_min=3, short_max=8,
                  long_min=15, long_max=30, step=5, top=3,
                  fee_bps=0.0, slippage_bps=0.0)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        plain_out = _capture_stdout(cmd_optimize, c, SimpleNamespace(
            **common, metric="total_return_pct", robust=False,
            window_days=252, step_days=126, robust_metric="win_rate_pct",
        ))
        robust_out = _capture_stdout(cmd_optimize, c, SimpleNamespace(
            **common, metric="total_return_pct", robust=True,
            window_days=252, step_days=126, robust_metric="win_rate_pct",
        ))
    assert "상위" in plain_out and "총수익률" in plain_out
    assert "롤링 구간 일관성" in robust_out and "승률" in robust_out
    print("✅ cmd_optimize 일반/--robust 두 경로 출력 OK")


def test_cmd_validate_walk_forward_output():
    c = make_client()
    bars = _cyclic_bars(n=600)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_validate, c, SimpleNamespace(
            symbol="TEST", count=600, train_ratio=0.7,
            short_min=3, short_max=8, long_min=15, long_max=30, step=5,
            metric="total_return_pct", fee_bps=0.0, slippage_bps=0.0,
        ))
    assert "선택된 파라미터" in out and "학습" in out
    print("✅ cmd_validate walk-forward 출력 OK")


def test_cmd_stresstest_output():
    c = make_client()
    bars = _cyclic_bars(n=1000)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_stresstest, c, SimpleNamespace(
            symbol="TEST", count=1000, window_days=252, step_days=126,
            fee_bps=5.0, slippage_bps=5.0,
        ))
    assert "롤링 구간 스트레스 테스트" in out
    assert "MA 크로스" in out
    print("✅ cmd_stresstest 출력 OK")


def test_screen_symbol_picks_best_strategy_and_includes_validate_stress():
    bars = _noisy_bars(n=1000)

    result = screen.screen_symbol("TEST", bars, name="테스트ETF")

    assert result["symbol"] == "TEST"
    assert result["name"] == "테스트ETF"
    assert "error" not in result
    assert result["best_strategy"] in backtest.STRATEGY_RUNNERS
    assert result["best_strategy_label"] == backtest.STRATEGY_LABELS[result["best_strategy"]]
    assert isinstance(result["max_drawdown_pct"], float)
    assert result["validate_note"], "검증 결과 설명 문구가 있어야 해요"
    assert result["validate_ok"] in (True, False, None)
    if result["stress_win_rate_pct"] is not None:
        assert 0 <= result["stress_win_rate_pct"] <= 100
    print(f"✅ screen.screen_symbol 최적전략 선정 + 검증/스트레스테스트 결합 OK "
          f"(최적전략={result['best_strategy']}, validate={result['validate_note']})")


def test_screen_symbol_insufficient_candles_returns_error():
    bars = _cyclic_bars(n=1)  # 6개 전략 전부 워밍업 기간을 못 채우는 극단적으로 짧은 구간

    result = screen.screen_symbol("TEST", bars)

    assert result["symbol"] == "TEST"
    assert result["best_strategy"] is None
    assert "error" in result
    print("✅ screen.screen_symbol 캔들 부족 시 error 로 스킵 OK")


def test_screen_universe_sorts_by_sharpe_and_tags_names():
    candles_by_symbol = {
        "GOOD": _noisy_bars(n=1000, seed=7),
        "BAD": _cyclic_bars(n=1),
    }
    names = {"GOOD": "우량후보", "BAD": "데이터부족후보"}

    rows = screen.screen_universe(candles_by_symbol, names=names)

    assert [r["symbol"] for r in rows] == ["GOOD", "BAD"], \
        "샤프비율이 있는(=None 이 아닌) 종목이 앞에 와야 해요"
    assert rows[0]["name"] == "우량후보"
    assert rows[1]["name"] == "데이터부족후보"
    assert "error" in rows[1]
    print("✅ screen.screen_universe 샤프비율 기준 정렬 + 종목명 태깅 OK")


def test_cmd_screen_output():
    c = make_client()
    bars = _noisy_bars(n=600)
    fake_candidates = {"isa": [{"symbol": "T1", "name": "테스트ETF1"}]}
    with mock.patch.object(screen, "ACCOUNT_CANDIDATES", fake_candidates), \
         mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_screen, c, SimpleNamespace(
            account="isa", count=600, train_ratio=0.7,
            window_days=200, step_days=100, fee_bps=5.0, slippage_bps=5.0,
        ))
    assert "ISA" in out
    assert "T1" in out and "테스트ETF1" in out
    for header in ("연환산 수익률", "최대 낙폭", "수익률/변동성", "검증", "구간을 변동하며 계산한 승률"):
        assert header in out, f"'{header}' 컬럼이 출력에 없어요"
    print("✅ cmd_screen 출력(후보군 스크리닝 리포트) OK")


def test_load_watchlist_candidates_missing_file_returns_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        missing_path = Path(tmpdir) / "watchlist.json"
        result = screen.load_watchlist_candidates(missing_path)
    assert result == []
    print("✅ screen.load_watchlist_candidates: 파일 없으면 빈 리스트 OK")


def test_load_watchlist_candidates_reads_existing_file():
    items = [
        {"symbol": "005930", "name": "삼성전자", "market": "KR", "added_at": "2026-01-01"},
        {"symbol": "AAPL", "name": "애플", "market": "US", "added_at": "2026-01-02"},
    ]
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "watchlist.json"
        path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        result = screen.load_watchlist_candidates(path)
    assert result == [
        {"symbol": "005930", "name": "삼성전자"},
        {"symbol": "AAPL", "name": "애플"},
    ]
    print("✅ screen.load_watchlist_candidates: 관심종목 파일 파싱 OK")


def _screen_args(**overrides) -> SimpleNamespace:
    defaults = dict(
        account="all", watchlist=False, json=False, count=600,
        train_ratio=0.7, window_days=200, step_days=100, fee_bps=5.0, slippage_bps=5.0,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_cmd_screen_watchlist_empty_prints_guidance_without_error():
    c = make_client()
    with mock.patch.object(screen, "load_watchlist_candidates", return_value=[]), \
         mock.patch("main.market.get_all_candles",
                     side_effect=AssertionError("관심종목이 비어있으면 시세 조회를 하면 안 돼요")):
        out = _capture_stdout(cmd_screen, c, _screen_args(watchlist=True))
    assert "관심종목이 비어있어요" in out
    print("✅ cmd_screen --watchlist 관심종목 비어있을 때 에러 없이 안내만 하고 종료 OK")


def test_cmd_screen_watchlist_uses_watchlist_candidates():
    c = make_client()
    bars = _noisy_bars(n=600)
    fake_watchlist = [{"symbol": "W1", "name": "관심종목1"}]
    with mock.patch.object(screen, "load_watchlist_candidates", return_value=fake_watchlist), \
         mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_screen, c, _screen_args(watchlist=True, account="isa"))
    assert "W1" in out and "관심종목1" in out
    print("✅ cmd_screen --watchlist 관심종목 스크리닝(--account 무시) OK")


def test_cmd_screen_json_output_is_valid_json():
    c = make_client()
    bars = _noisy_bars(n=600)
    fake_candidates = {"isa": [{"symbol": "T1", "name": "테스트ETF1"}]}
    with mock.patch.object(screen, "ACCOUNT_CANDIDATES", fake_candidates), \
         mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_screen, c, _screen_args(account="isa", json=True))
    rows = json.loads(out)
    assert isinstance(rows, list) and len(rows) == 1
    assert rows[0]["symbol"] == "T1"
    assert rows[0]["name"] == "테스트ETF1"
    assert "실전 적용 전" not in out, "JSON 모드에서는 사람이 읽는 경고문이 섞이면 안 돼요"
    print("✅ cmd_screen --json 표 대신 순수 JSON 출력 OK")


def test_notify_telegram_is_configured():
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok123", "TOSS_TELEGRAM_CHAT_ID": "999"}):
        assert notify_telegram.is_configured() is True
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "", "TOSS_TELEGRAM_CHAT_ID": ""}):
        assert notify_telegram.is_configured() is False
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok123", "TOSS_TELEGRAM_CHAT_ID": ""}):
        assert notify_telegram.is_configured() is False  # 하나만 있어도 미설정 취급
    print("✅ notify_telegram.is_configured: 둘 다 있어야 True OK")


def test_notify_telegram_send_message_skips_network_when_not_configured():
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "", "TOSS_TELEGRAM_CHAT_ID": ""}), \
         mock.patch("toss.notify_telegram.urllib.request.urlopen") as fake_urlopen:
        assert notify_telegram.send_message("hello") is False
    fake_urlopen.assert_not_called()
    print("✅ notify_telegram.send_message: 미설정 시 네트워크 호출 없이 False OK")


class _FakeUrlopenResp:
    def __init__(self, status: int = 200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_notify_telegram_send_message_success():
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok123", "TOSS_TELEGRAM_CHAT_ID": "999"}), \
         mock.patch("toss.notify_telegram.urllib.request.urlopen",
                     return_value=_FakeUrlopenResp(200)) as fake_urlopen:
        assert notify_telegram.send_message("✅ 테스트 메시지") is True
    fake_urlopen.assert_called_once()
    print("✅ notify_telegram.send_message: 전송 성공 시 True OK")


def test_notify_telegram_send_message_swallows_exceptions():
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok123", "TOSS_TELEGRAM_CHAT_ID": "999"}), \
         mock.patch("toss.notify_telegram.urllib.request.urlopen",
                     side_effect=urllib.error.URLError("network down")):
        assert notify_telegram.send_message("hello") is False  # 예외가 전파되지 않아야 함

    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok123", "TOSS_TELEGRAM_CHAT_ID": "999"}), \
         mock.patch("toss.notify_telegram.urllib.request.urlopen",
                     side_effect=RuntimeError("boom")):
        assert notify_telegram.send_message("hello") is False  # 예상치 못한 예외도 전파 안 됨
    print("✅ notify_telegram.send_message: 전송 실패/예외 시 예외 전파 없이 False OK")


def test_cmd_signal_output():
    c = make_client()
    bars = _cyclic_bars(n=120)
    with mock.patch("main.market.get_all_candles", return_value=bars):
        out = _capture_stdout(cmd_signal, c, SimpleNamespace(symbol="TEST", short=5, long=20))
    assert "MA(5,20)" in out
    assert any(k in out for k in ("BUY", "SELL", "HOLD"))
    print("✅ cmd_signal 출력 OK")


def test_cmd_signal_telegram_flag_sends_only_on_buy_or_sell():
    c = make_client()
    bars = _cyclic_bars(n=120)

    with mock.patch("main.market.get_all_candles", return_value=bars), \
         mock.patch("main.backtest.latest_signal", return_value="BUY"), \
         mock.patch("main.notify_telegram.send_message") as send:
        _capture_stdout(cmd_signal, c, SimpleNamespace(symbol="TEST", short=5, long=20, telegram=True))
    send.assert_called_once()

    with mock.patch("main.market.get_all_candles", return_value=bars), \
         mock.patch("main.backtest.latest_signal", return_value="HOLD"), \
         mock.patch("main.notify_telegram.send_message") as send:
        _capture_stdout(cmd_signal, c, SimpleNamespace(symbol="TEST", short=5, long=20, telegram=True))
    send.assert_not_called()  # HOLD면 --telegram 이어도 전송 안 함

    with mock.patch("main.market.get_all_candles", return_value=bars), \
         mock.patch("main.backtest.latest_signal", return_value="SELL"), \
         mock.patch("main.notify_telegram.send_message") as send:
        _capture_stdout(cmd_signal, c, SimpleNamespace(symbol="TEST", short=5, long=20))  # --telegram 없음
    send.assert_not_called()  # 플래그 없으면 BUY/SELL이어도 전송 안 함
    print("✅ cmd_signal --telegram: BUY/SELL만 전송, HOLD·플래그 미지정 시 미전송 OK")


def test_cmd_trade_dry_run_does_not_order():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch("main.order.create_market_order") as create_order, \
         mock.patch("main.notify_telegram.send_message") as send:
        out = _capture_stdout(cmd_trade, c, SimpleNamespace(symbol="005930", side="buy", live=False))
    create_order.assert_not_called()
    send.assert_not_called()  # dry-run은 실주문이 안 나가므로 알림도 보내면 안 됨
    assert "미리보기" in out and "dry-run" in out
    print("✅ cmd_trade dry-run 시 실제 주문·텔레그램 알림 모두 미호출 확인 OK")


def test_cmd_trade_live_success_sends_telegram_notification():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch("main.order.create_market_order",
                     return_value={"orderId": "ord-1"}) as create_order, \
         mock.patch("builtins.input", return_value="y"), \
         mock.patch("main.notify_telegram.send_message") as send:
        out = _capture_stdout(
            cmd_trade, c,
            SimpleNamespace(symbol="005930", side="buy", live=True, telegram_confirm=False),
        )
    create_order.assert_called_once()
    send.assert_called_once()
    assert "orderId=ord-1" in send.call_args.args[0]
    assert "주문 접수 완료" in out
    print("✅ cmd_trade --live 성공 시 텔레그램 알림 전송 OK")


def test_cmd_trade_telegram_confirm_sends_pre_confirmation_notice():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)), \
         mock.patch("main.order.create_market_order",
                     return_value={"orderId": "ord-2"}), \
         mock.patch("builtins.input", return_value="n"), \
         mock.patch("main.notify_telegram.send_message") as send:
        _capture_stdout(
            cmd_trade, c,
            SimpleNamespace(symbol="005930", side="buy", live=True, telegram_confirm=True),
        )
    # n으로 취소했으니 주문 완료 알림은 없고, 확인 요청 알림만 1번 나가야 함
    send.assert_called_once()
    assert "확인 요청" in send.call_args.args[0]
    print("✅ cmd_trade --telegram-confirm: 확인 대기 중 안내 메시지만 전송 OK")


def test_preview_market_order():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        if url.endswith("/api/v1/sellable-quantity"):
            return FakeResp(200, {"result": {"sellableQuantity": 3}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        buy = order.preview_market_order(c, "005930", "BUY")
        assert buy["quantity"] == 1  # TRADE_AMOUNT_KRW(기본 10만원) // 79000
        assert buy["order_amount"] is None
        assert buy["buying_power"] == 500000

        sell = order.preview_market_order(c, "005930", "SELL")
        assert sell["quantity"] == 3
        assert sell["buying_power"] is None  # 매도는 매수가능금액과 무관
    print(f"✅ preview_market_order 미리보기 계산 OK "
          f"(매수 {buy['quantity']}주, 매도 {sell['quantity']}주)")


def test_preview_market_order_limit_buy_uses_given_price():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
        if url.endswith("/api/v1/prices"):
            raise AssertionError("LIMIT + BUY 는 시세 조회 API 를 호출하면 안 돼요")
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        buy = order.preview_market_order(
            c, "005930", "BUY", order_type="LIMIT", price=50000,
        )
    assert buy["quantity"] == 2  # TRADE_AMOUNT_KRW(기본 10만원) // 50000
    assert buy["price"] == 50000
    assert buy["estimated_cost"] == 100000

    # LIMIT 인데 price 없으면 ValueError
    try:
        order.preview_market_order(c, "005930", "BUY", order_type="LIMIT")
        raise AssertionError("LIMIT 인데 price 가 없으면 에러여야 해요")
    except ValueError:
        pass
    print(f"✅ preview_market_order LIMIT+BUY 시 시세 조회 없이 지정가로 계산 OK "
          f"(매수 {buy['quantity']}주)")


def test_preview_market_order_sell_partial_quantity():
    c = make_client()

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/sellable-quantity"):
            return FakeResp(200, {"result": {"sellableQuantity": 5}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    with mock.patch.object(c.session, "request", side_effect=fake_request), \
         mock.patch.object(c.session, "post",
                           side_effect=lambda url, **kw: fake_request("POST", url, **kw)):
        partial = order.preview_market_order(c, "005930", "SELL", quantity=2)
        assert partial["quantity"] == 2

        capped = order.preview_market_order(c, "005930", "SELL", quantity=100)
        assert capped["quantity"] == 5
        assert "보유수량" in capped["note"] or "제한" in capped["note"]

    # BUY 와 quantity 를 함께 쓰면 ValueError
    try:
        order.preview_market_order(c, "005930", "BUY", quantity=1)
        raise AssertionError("BUY 에 quantity 를 쓰면 에러여야 해요")
    except ValueError:
        pass
    print("✅ preview_market_order 부분 매도(quantity 제한) + BUY+quantity 거부 OK")


def test_ws_subscribe_unsubscribe_state():
    stream = TossStream(make_client())
    stream.subscribe("trade:kr", ["005930", "000660"])
    stream.subscribe("trade:kr", ["005930"])  # 중복 추가는 set 이라 무시됨
    assert stream.subscriptions == {"trade:kr": {"005930", "000660"}}

    stream.unsubscribe("trade:kr", ["000660"])
    assert stream.subscriptions == {"trade:kr": {"005930"}}

    stream.unsubscribe("trade:kr")  # codes 생략하면 채널 전체 해제
    assert stream.subscriptions == {}

    stream.unsubscribe("trade:kr")  # 이미 없는 채널 해제는 조용히 무시
    print("✅ TossStream subscribe/unsubscribe 상태 관리 OK")


def test_ws_payload_is_declarative_full_list():
    stream = TossStream(make_client())
    stream.subscribe("trade:kr", ["005930"])
    stream.subscribe("orderbook:us", ["TSLA", "AAPL"])
    payload = stream._payload()
    assert {"type": "trade:kr", "codes": ["005930"]} in payload
    assert {"type": "orderbook:us", "codes": ["AAPL", "TSLA"]} in payload  # codes 는 정렬됨
    assert len(payload) == 2
    print("✅ TossStream _payload() 선언형 전체 구독 목록 생성 OK")


def test_ws_run_requires_at_least_one_subscription():
    stream = TossStream(make_client())
    try:
        asyncio.run(stream.run())
        raise AssertionError("구독 없이 run() 하면 ValueError 가 나야 해요")
    except ValueError:
        pass
    print("✅ TossStream run() 구독 없이 호출 시 ValueError OK")


def test_ws_dispatch_calls_sync_and_async_callbacks():
    received: list[tuple[str, dict]] = []
    sync_stream = TossStream(make_client(), on_message=lambda d: received.append(("sync", d)))
    asyncio.run(sync_stream._dispatch(json.dumps({"type": "trade:kr", "data": {"code": "005930"}})))
    assert received == [("sync", {"type": "trade:kr", "data": {"code": "005930"}})]

    async def on_message(d):
        received.append(("async", d))

    async_stream = TossStream(make_client(), on_message=on_message)
    asyncio.run(async_stream._dispatch(json.dumps({"type": "pong"})))
    assert received[-1] == ("async", {"type": "pong"})
    print("✅ TossStream _dispatch() 동기/비동기 콜백 모두 호출 OK")


def test_ws_dispatch_handles_error_frame_and_bad_json():
    received: list[dict] = []
    stream = TossStream(make_client(), on_message=lambda d: received.append(d))

    asyncio.run(stream._dispatch(json.dumps(
        {"type": "error", "error": {"code": "x", "message": "y"}})))
    assert received[-1]["type"] == "error"  # 에러 프레임도 콜백에는 그대로 전달됨(로그만 추가)

    asyncio.run(stream._dispatch("이건 JSON이 아니에요"))
    assert len(received) == 1  # JSON 파싱에 실패하면 콜백을 호출하지 않음
    print("✅ TossStream _dispatch() 에러 프레임 로깅 + 잘못된 JSON 무시 OK")


def test_offline_evaluation_fixture():
    cases = build_cases()
    assert set(cases) == {
        "up_252", "up_756", "down_252", "down_756",
        "sideways_252", "sideways_756", "mixed_756",
    }
    for candles in cases.values():
        assert [c["timestamp"] for c in candles] == sorted(
            c["timestamp"] for c in candles
        )
        for previous, current in zip(candles, candles[1:]):
            assert current["openPrice"] == previous["closePrice"]
            assert current["highPrice"] >= max(current["openPrice"], current["closePrice"])
            assert current["lowPrice"] <= min(current["openPrice"], current["closePrice"])

    results = evaluate()
    assert results["costs"] == {"fee_bps_per_side": 5.0, "slippage_bps_per_side": 5.0}
    assert set(results["aggregates"]) == {
        "ma", "ibs", "combo", "vbo", "vote", "portfolio",
    }
    assert all(v["case_count"] == 7 for v in results["aggregates"].values())
    print("✅ 결정론적 다기간 상승/하락/횡보 오프라인 평가 fixture OK")




def test_cache_load_reads_existing_file_without_client():
    bars = _cyclic_bars(n=30)
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("TEST", "1d", bars, cache_dir=tmpdir)
        # client=None 이어도 캐시 파일이 있으면 네트워크 없이 읽어야 한다.
        loaded = cache.load_candles(None, "TEST", need=30, cache_dir=tmpdir)
        metadata = cache.candle_cache_metadata("TEST", "1d", cache_dir=tmpdir)
    assert len(loaded) == 30
    assert loaded[0]["timestamp"] == bars[0]["timestamp"]
    assert metadata["schema_version"] == 2
    assert metadata["record_integrity_version"] == 1
    assert metadata["data_source"] == cache.CANDLE_CACHE_DEFAULT_DATA_SOURCE
    assert metadata["symbol"] == "TEST" and metadata["interval"] == "1d"
    assert metadata["candle_count"] == 30 and len(metadata["candles_sha256"]) == 64
    assert len(metadata["record_sha256"]) == 64
    print("✅ cache.load_candles: 캐시 파일이 있으면 client 없이도 오프라인으로 읽음 OK")


def test_cache_atomic_save_preserves_previous_file_on_serialization_failure():
    bars = _cyclic_bars(n=30)
    with tempfile.TemporaryDirectory() as tmpdir:
        path = cache.save_candles("ATOMIC", "1d", bars, cache_dir=tmpdir)
        original = path.read_bytes()
        try:
            cache.save_candles(
                "ATOMIC", "1d", [{"closePrice": object()}], cache_dir=tmpdir,
            )
            raise AssertionError("직렬화 실패가 기존 정상 캐시를 덮으면 안 돼요")
        except TypeError:
            pass
        assert path.read_bytes() == original
        assert cache.load_candles(None, "ATOMIC", need=30, cache_dir=tmpdir) == bars
        assert list(Path(tmpdir).glob(".ATOMIC_1d.json.*.tmp")) == []
    print("✅ cache.save_candles: 실패 시 이전 캐시 보존 + 원자 교체 OK")


def test_cache_rejects_wrong_identity_legacy_format_and_tampered_content():
    bars = _cyclic_bars(n=30)
    with tempfile.TemporaryDirectory() as tmpdir:
        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["symbol"] = "OTHER"
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("다른 종목 캐시를 BOUND 데이터로 읽으면 안 돼요")
        except ValueError as error:
            assert "정체성" in str(error)

        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["candles"][0]["closePrice"] += 1
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("내용이 바뀐 캐시 지문을 신뢰하면 안 돼요")
        except ValueError as error:
            assert "내용 지문" in str(error)

        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload.pop("schema_version")
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("연결 정보가 없는 기존 캐시를 자동 신뢰하면 안 돼요")
        except ValueError as error:
            assert "버전" in str(error) and "다시 갱신" in str(error)

        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["fetched_at"] = "2026-01-01T00:00:00+00:00"
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("수집 시각이 바뀐 캐시 전체 지문을 신뢰하면 안 돼요")
        except ValueError as error:
            assert "전체 레코드 SHA-256" in str(error)

        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["data_source"] = "unknown"
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("알 수 없는 출처의 캔들 캐시를 신뢰하면 안 돼요")
        except ValueError as error:
            assert "데이터 출처" in str(error)

        try:
            cache.save_candles(
                "BOUND", "1d", bars, cache_dir=tmpdir, data_source="unknown",
            )
            raise AssertionError("알 수 없는 출처로 새 캔들 캐시를 만들면 안 돼요")
        except ValueError as error:
            assert "데이터 출처" in str(error)

        path = cache.save_candles("BOUND", "1d", bars, cache_dir=tmpdir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["fetched_at"] = "2999-01-01T00:00:00+00:00"
        payload["record_sha256"] = cache.candle_cache_record_sha256(payload)
        path.write_text(json.dumps(payload), encoding="utf-8")
        try:
            cache.load_candles(None, "BOUND", need=30, cache_dir=tmpdir)
            raise AssertionError("미래 수집 시각을 정상 캐시로 신뢰하면 안 돼요")
        except ValueError as error:
            assert "현재보다 미래" in str(error)
    print("✅ cache.load_candles: 종목·주기·버전·내용 지문 불일치 차단 OK")


def test_cache_load_fetches_and_saves_when_missing():
    bars = _cyclic_bars(n=50)
    c = make_client()
    with tempfile.TemporaryDirectory() as tmpdir:
        with mock.patch("toss.cache.market.get_all_candles", return_value=bars) as fake:
            loaded = cache.load_candles(c, "NEWSYM", need=50, cache_dir=tmpdir)
        assert fake.call_count == 1
        # 저장까지 됐는지: 다시 읽을 때는 get_all_candles 가 또 호출되면 안 된다.
        with mock.patch("toss.cache.market.get_all_candles",
                         side_effect=AssertionError("캐시가 있는데 네트워크를 또 불렀어요")):
            loaded_again = cache.load_candles(c, "NEWSYM", need=50, cache_dir=tmpdir)
    assert len(loaded) == 50 and len(loaded_again) == 50
    print("✅ cache.load_candles: 캐시 없으면 수집 후 저장, 다음부터는 재사용 OK")


def test_cache_load_raises_on_insufficient_candles():
    bars = _cyclic_bars(n=10)
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("SHORT", "1d", bars, cache_dir=tmpdir)
        try:
            cache.load_candles(None, "SHORT", need=20, cache_dir=tmpdir)
            raise AssertionError("캔들 부족인데 예외가 안 났어요")
        except ValueError as e:
            assert "20" in str(e) and "10" in str(e)
    print("✅ cache.load_candles: 캔들 부족 시 필요/현재 개수 포함 ValueError OK")


def test_cache_load_refresh_forces_refetch():
    old_bars = _cyclic_bars(n=20)
    new_bars = _cyclic_bars(n=40)
    c = make_client()
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("SYM", "1d", old_bars, cache_dir=tmpdir)
        with mock.patch("toss.cache.market.get_all_candles", return_value=new_bars) as fake:
            loaded = cache.load_candles(c, "SYM", need=40, refresh=True, cache_dir=tmpdir)
        assert fake.call_count == 1
    assert len(loaded) == 40
    print("✅ cache.load_candles: refresh=True 면 캐시 있어도 강제로 재수집 OK")


def test_fetch_symbols_skips_cached_and_sleeps_between_network_calls():
    bars = _cyclic_bars(n=15)
    c = make_client()
    sleep_calls = []
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_candles("CACHED", "1d", bars, cache_dir=tmpdir)
        with mock.patch("toss.cache.market.get_all_candles", return_value=bars) as fake, \
             mock.patch("toss.cache.time.sleep", side_effect=sleep_calls.append):
            counts = cache.fetch_symbols(
                c, ["CACHED", "NEW1", "NEW2"], need=15, cache_dir=tmpdir,
            )
    assert counts == {"CACHED": 15, "NEW1": 15, "NEW2": 15}
    assert fake.call_count == 2, "이미 캐시된 CACHED는 네트워크를 부르면 안 돼요"
    assert len(sleep_calls) == 1, "실제 네트워크 호출 2건 사이에만 1번 sleep 해야 해요"
    print("✅ cache.fetch_symbols: 캐시된 종목 스킵 + 네트워크 호출 사이만 sleep OK")


def test_fetch_symbols_skips_404_and_continues_rest():
    # 상장폐지·티커 변경 등으로 종목 하나가 404를 반환해도 나머지 종목 수집은 계속돼야 한다
    # (실제로 인수합병으로 상장폐지된 종목에서 겪은 문제 — 전체 배치가 죽으면 안 됨).
    bars = _cyclic_bars(n=10)

    def fake_get_all_candles(client, symbol, interval="1d", limit=800):
        if symbol == "DELISTED":
            raise TossApiError(404, "종목을 찾을 수 없습니다.")
        return bars

    with tempfile.TemporaryDirectory() as tmpdir:
        with mock.patch("toss.cache.market.get_all_candles", side_effect=fake_get_all_candles):
            counts = cache.fetch_symbols(
                make_client(), ["AAA", "DELISTED", "BBB"], need=10, cache_dir=tmpdir,
            )
    assert counts == {"AAA": 10, "BBB": 10}, "DELISTED은 결과에서 빠지고 나머지는 정상 수집돼야 해요"
    print("✅ cache.fetch_symbols: 404(상장폐지)인 종목만 건너뛰고 나머지는 계속 수집 OK")


def _fake_stock(symbol: str, name: str) -> dict:
    return {"symbol": symbol, "name": name, "securityType": "STOCK",
            "isCommonShare": True, "isinCode": f"ISIN-{symbol}"}


def test_get_all_stocks_calls_correct_endpoint_and_validates_market():
    c = make_client()
    with mock.patch.object(c, "get", return_value={"result": [_fake_stock("005930", "삼성전자")]}) as fake_get:
        rows = market.get_all_stocks(c, "KOSPI")
    fake_get.assert_called_once_with(
        "/api/v1/stocks/all",
        params={"market": "KOSPI", "securityType": "STOCK", "commonShare": "true"})
    assert rows[0]["name"] == "삼성전자"
    try:
        market.get_all_stocks(c, "MARS")
        raise AssertionError("잘못된 market 인데 예외가 안 났어요")
    except ValueError:
        pass
    print("✅ market.get_all_stocks: 엔드포인트 파라미터 + market 검증 OK")


def test_get_stock_infos_uses_official_endpoint_and_rejects_untrusted_rows():
    client = make_client()
    response_rows = [
        {"symbol": "aapl", "name": "Apple", "securityType": "stock"},
        {"symbol": "069500", "name": "KODEX 200", "securityType": "ETF"},
    ]
    with mock.patch.object(client, "get", return_value={"result": response_rows}) as fake_get:
        rows = market.get_stock_infos(client, ["aapl", "069500", "AAPL"])
    fake_get.assert_called_once_with(
        "/api/v1/stocks", params={"symbols": "AAPL,069500"},
    )
    assert rows == [
        {"symbol": "AAPL", "name": "Apple", "securityType": "STOCK"},
        {"symbol": "069500", "name": "KODEX 200", "securityType": "ETF"},
    ]

    invalid_cases = (
        (["AAPL,$BAD"], {"result": []}),
        (["AAPL"], {"result": "not-a-list"}),
        (["AAPL"], {"result": [{"symbol": "MSFT", "securityType": "STOCK"}]}),
        (["AAPL"], {"result": [
            {"symbol": "AAPL", "securityType": "STOCK"},
            {"symbol": "AAPL", "securityType": "ETF"},
        ]}),
    )
    for symbols, payload in invalid_cases:
        with mock.patch.object(client, "get", return_value=payload):
            try:
                market.get_stock_infos(client, symbols)
                raise AssertionError("잘못된 종목 기본 정보인데 예외가 안 났어요")
            except ValueError:
                pass
    assert market.get_stock_infos(client, []) == []
    print("✅ market.get_stock_infos: 공식 엔드포인트·중복 제거·응답 신뢰경계 검증 OK")


def test_get_stock_warnings_preserves_unknown_codes_and_rejects_bad_rows():
    client = make_client()
    payload = {"result": [
        {"warningType": "investment_warning", "exchange": "KRX"},
        {"warningType": "future_warning_code", "exchange": None},
    ]}
    with mock.patch.object(client, "get", return_value=payload) as fake_get:
        rows = market.get_stock_warnings(client, "005930")
    fake_get.assert_called_once_with("/api/v1/stocks/005930/warnings")
    assert [row["warningType"] for row in rows] == [
        "INVESTMENT_WARNING", "FUTURE_WARNING_CODE",
    ]

    for symbol, response in (
        ("BAD,$", {"result": []}),
        ("005930", {"result": "not-a-list"}),
        ("005930", {"result": ["not-an-object"]}),
        ("005930", {"result": [{"warningType": ""}]}),
    ):
        with mock.patch.object(client, "get", return_value=response):
            try:
                market.get_stock_warnings(client, symbol)
                raise AssertionError("잘못된 종목 유의사항을 거부해야 해요")
            except ValueError:
                pass
    print("✅ market.get_stock_warnings: 활성 유의사항·신규 코드 신뢰경계 검증 OK")


def test_cache_load_all_stocks_aggregates_markets_and_tags_market_field():
    c = make_client()
    per_market = {
        "KOSPI": [_fake_stock("005930", "삼성전자")],
        "KOSDAQ": [_fake_stock("035720", "카카오")],
        "NYSE": [],
        "NASDAQ": [_fake_stock("AAPL", "Apple")],
        "AMEX": [],
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        with mock.patch("toss.cache.market.get_all_stocks",
                         side_effect=lambda client, mkt: per_market[mkt]) as fake, \
             mock.patch("toss.cache.time.sleep"):
            stocks = cache.load_all_stocks(c, cache_dir=tmpdir)
        assert fake.call_count == 5
        by_symbol = {s["symbol"]: s for s in stocks}
        assert by_symbol["005930"]["market"] == "KOSPI"
        assert by_symbol["AAPL"]["market"] == "NASDAQ"
        # 캐시 저장 후 재호출 시 네트워크 없이 재사용
        with mock.patch("toss.cache.market.get_all_stocks",
                         side_effect=AssertionError("캐시가 있는데 또 호출했어요")):
            cached = cache.load_all_stocks(c, cache_dir=tmpdir)
        assert len(cached) == len(stocks)
    print("✅ cache.load_all_stocks: 마켓별 수집·market 태깅 + 캐시 재사용 OK")


def test_cache_load_all_stocks_refreshes_after_max_age():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_all_stocks([_fake_stock("005930", "삼성전자")], cache_dir=tmpdir)
        path = Path(tmpdir) / "stocks_all.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        path.write_text(json.dumps(payload), encoding="utf-8")

        c = make_client()
        with mock.patch("toss.cache.market.get_all_stocks",
                         return_value=[_fake_stock("035720", "카카오")]) as fake, \
             mock.patch("toss.cache.time.sleep"):
            stocks = cache.load_all_stocks(c, markets=("KOSPI",), max_age_hours=24, cache_dir=tmpdir)
        assert fake.call_count == 1
        assert stocks[0]["symbol"] == "035720"
    print("✅ cache.load_all_stocks: max_age_hours 지나면 재수집 OK")


def test_cache_search_stocks_ranks_symbol_then_name_then_contains():
    with tempfile.TemporaryDirectory() as tmpdir:
        stocks = [
            {**_fake_stock("005930", "삼성전자"), "market": "KOSPI"},
            {**_fake_stock("000660", "SK하이닉스"), "market": "KOSPI"},
            {**_fake_stock("005935", "삼성전자우"), "market": "KOSPI"},
        ]
        cache.save_all_stocks(stocks, cache_dir=tmpdir)
        results = cache.search_stocks(None, "삼성전자", cache_dir=tmpdir)
    assert [r["symbol"] for r in results] == ["005930", "005935"]
    print("✅ cache.search_stocks: 이름 시작일치 우선 정렬 OK")


def test_cache_search_stocks_matches_symbol_case_insensitively():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache.save_all_stocks(
            [{**_fake_stock("AAPL", "Apple Inc."), "market": "NASDAQ"}], cache_dir=tmpdir)
        results = cache.search_stocks(None, "aapl", cache_dir=tmpdir)
    assert results[0]["symbol"] == "AAPL"
    print("✅ cache.search_stocks: 심볼 대소문자 무시 매칭 OK")


def test_cache_search_stocks_blank_query_returns_empty_without_loading():
    results = cache.search_stocks(None, "   ", cache_dir="/nonexistent/should/not/be/read")
    assert results == []
    print("✅ cache.search_stocks: 빈 검색어는 캐시 조회 없이 빈 리스트 OK")




def _daily_series(day0_iso: str, n: int, start: float = 100.0, step: float = 1.0) -> list[dict]:
    """day0_iso부터 매일 open->open+step 으로 오르는 결정론적 연속 시가·종가 캔들 n개.
    close[i] = start + (i+1)*step, open[i] = start + i*step."""
    y, m, d = map(int, day0_iso.split("-"))
    base = date(y, m, d)
    bars = []
    price = start
    for i in range(n):
        o = price
        price = o + step
        h = max(o, price) + 0.3
        l = min(o, price) - 0.3
        day = (base + timedelta(days=i)).isoformat()
        bars.append({"timestamp": f"{day}T09:00:00+09:00",
                     "openPrice": o, "highPrice": h, "lowPrice": l, "closePrice": price})
    return bars


def test_portfolio_account_pilot_separates_cash_flows_and_policy_periods():
    policy_id = "v-test-current"
    target_weights = {"equity": 60, "bond": 25, "gold": 10, "cash": 5}
    allocation_snapshot = {
        "weights_pct": dict(target_weights),
        "target_weights_pct": dict(target_weights),
        "max_deviation_pct": 0,
    }
    observation_dates = [
        "2025-08-01", "2025-09-01", "2025-10-01", "2025-11-01",
        "2025-12-01", "2026-01-01", "2026-02-01", "2026-03-01",
        "2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01",
        "2026-08-01",
    ]
    observations = [{
        "schema_version": 1,
        "recorded_at": f"{observation_dates[0]}T09:00:00+09:00",
        "policy_fingerprint": policy_id,
        "total_value_krw": 10_000_000,
        **allocation_snapshot,
        "cash_flows_confirmed": True,
        "external_cash_flows": [],
    }]
    observation_fingerprint = portfolio.account_observations_fingerprint(observations)
    assert len(observation_fingerprint) == 64
    assert portfolio.account_observations_fingerprint(observations) == observation_fingerprint
    assert portfolio.account_observations_fingerprint([
        {**observations[0], "amendment_history": [{"reason": "정정"}]},
    ]) != observation_fingerprint
    valuation_fingerprint = portfolio.account_cash_flow_valuations_fingerprint([{
        "valuation_id": "valuation-1", "total_value_krw": 10_000_000,
    }])
    assert len(valuation_fingerprint) == 64
    assert portfolio.account_cash_flow_valuations_fingerprint([{
        "valuation_id": "valuation-1", "total_value_krw": 10_000_001,
    }]) != valuation_fingerprint
    protected_valuation = {
        "schema_version": portfolio.ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION,
        "record_integrity_version": (
            portfolio.ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION
        ),
        "valuation_id": "a" * 64,
        "recorded_at": "2026-09-05T09:00:00+09:00",
        "expected_occurrence_on": "2026-09-05",
        "expected_amount_krw": 1_000_000,
        "policy_fingerprint": (
            f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-integrity-test"
        ),
        "total_value_krw": 10_000_000,
        "data_source": "toss_account_query",
        "purpose": "before_external_cash_flow",
        "user_confirmation": True,
    }
    protected_valuation["record_sha256"] = (
        portfolio.account_cash_flow_valuation_record_sha256(protected_valuation)
    )
    assert portfolio.verify_account_cash_flow_valuation_record(
        protected_valuation, required=True,
    )["valid"] is True
    damaged_valuation = {**protected_valuation, "total_value_krw": 1}
    damaged_check = portfolio.verify_account_cash_flow_valuation_record(
        damaged_valuation, required=True,
    )
    assert damaged_check["valid"] is False
    assert "SHA-256" in str(damaged_check["error"])
    value = 10_000_000.0
    for index, observed_on in enumerate(observation_dates[1:], start=1):
        start_on = date.fromisoformat(observation_dates[index - 1])
        end_on = date.fromisoformat(observed_on)
        flow_on = start_on + timedelta(days=(end_on - start_on).days // 2)
        cash_flow = 100_000.0
        weight = (end_on - flow_on).days / (end_on - start_on).days
        value = value + cash_flow + 0.01 * (value + weight * cash_flow)
        observations.append({
            "schema_version": 1,
            "recorded_at": f"{observed_on}T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": value,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [{
                "occurred_on": flow_on.isoformat(), "amount_krw": cash_flow,
            }],
        })

    result = portfolio.analyze_account_pilot(
        [
            {
                "recorded_at": "2025-07-01T09:00:00+09:00",
                "policy_fingerprint": "v-old-policy",
                "total_value_krw": 9_000_000,
                "cash_flows_confirmed": True,
                "external_cash_flows": [],
            },
            *observations,
        ],
        policy_id,
        declared_loss_ceiling_pct=10,
        as_of=date(2026, 9, 1),
    )
    assert result["status"] == "sufficient"
    assert result["current_policy_observations"] == 13
    assert result["current_interval_streak"] == result["required_intervals"] == 12
    assert result["allocation_adherent_intervals"] == 12
    assert result["measurement_qualified_intervals"] == 12
    assert result["latest_total_value_krw"] == int(round(value))
    assert result["latest_cash_value_krw"] == int(round(value * 0.05))
    assert result["latest_allocation_within_policy"] is True
    assert result["latest_max_deviation_pct"] == 0
    assert result["excluded_policy_observations"] == 1
    assert abs(result["cumulative_return_pct"] - 12.682503) < 1e-5
    assert result["max_drawdown_pct"] == 0
    assert result["current_streak_max_drawdown_pct"] == 0
    assert result["qualified_policy_segments"] == 1
    assert result["current_policy_loss_breach"] is False
    assert all(abs(row["return_pct"] - 1) < 1e-5 for row in result["intervals"])
    assert result["return_method"] == "modified_dietz_or_cash_flow_time_twr"
    assert "단순 평가액 증감을 성과로 사용하지 않" in result["methodology_note"]
    assert "보장되지 않" in result["guarantee_boundary"]

    material_flow = [dict(row) for row in observations[:2]]
    material_flow[1] = {
        **material_flow[1],
        "external_cash_flows": [{
            "occurred_on": "2025-08-16", "amount_krw": 1_000_000,
        }],
    }
    material = portfolio.analyze_account_pilot(
        material_flow, policy_id, as_of=date(2025, 9, 2),
    )
    assert material["status"] == "large_cash_flow_unvalued"
    assert material["latest_interval_status"] == "valid"
    assert material["current_interval_streak"] == 0
    assert material["measurement_qualified_intervals"] == 0
    assert material["latest_gross_cash_flow_pct"] == 10
    assert material["latest_large_cash_flow_requires_revaluation"] is True
    assert material["latest_cash_flow_time_valued"] is False
    assert material["intervals"][0]["return_method"] == "modified_dietz_estimate"
    assert material["intervals"][0]["return_pct"] is not None
    assert "10.0% 이상" in material["message"]

    cash_flow_time_valued = [
        {
            **observations[0],
            "total_value_krw": 10_000_000,
        },
        {
            **observations[1],
            "total_value_krw": 11_550_000,
            "external_cash_flows": [{
                "occurred_on": "2025-08-16",
                "amount_krw": 1_000_000,
                "valuation_id": "server-snapshot-1",
                "valuation_recorded_at": "2025-08-16T08:30:00+09:00",
                "valuation_before_krw": 10_500_000,
                "valuation_expected_amount_krw": 1_000_000,
                "valuation_policy_fingerprint": policy_id,
                "valuation_source": "toss_account_query",
            }],
        },
    ]
    valued = portfolio.analyze_account_pilot(
        cash_flow_time_valued, policy_id, as_of=date(2025, 9, 2),
    )
    expected_linked_return = ((10_500_000 / 10_000_000)
                              * (11_550_000 / 11_500_000) - 1) * 100
    assert valued["status"] == "observing"
    assert valued["current_interval_streak"] == 0
    assert valued["measurement_qualified_intervals"] == 0
    assert valued["loss_surveillance_intervals"] == 1
    assert valued["latest_large_cash_flow_requires_revaluation"] is False
    assert valued["latest_cash_flow_time_valued"] is True
    assert valued["latest_cash_flow_valuation_count"] == 1
    assert valued["intervals"][0]["large_cash_flow_detected"] is True
    assert valued["intervals"][0]["cash_flow_time_valued"] is True
    assert valued["intervals"][0]["return_method"] == "cash_flow_time_twr"
    assert abs(valued["intervals"][0]["return_pct"] - expected_linked_return) < 1e-6
    assert "연속 횟수는 오늘 계좌값부터 다시 시작" in valued["message"]

    sufficient_value = float(observations[-1]["total_value_krw"])
    expansion_amount = sufficient_value * 0.1
    expanded_after_sufficient = portfolio.analyze_account_pilot(
        [
            *observations,
            {
                **observations[-1],
                "recorded_at": "2026-09-01T09:00:00+09:00",
                "total_value_krw": sufficient_value + expansion_amount,
                "external_cash_flows": [{
                    "occurred_on": "2026-08-16",
                    "amount_krw": expansion_amount,
                    "valuation_id": "server-snapshot-after-sufficient",
                    "valuation_recorded_at": "2026-08-16T08:30:00+09:00",
                    "valuation_before_krw": sufficient_value,
                    "valuation_expected_amount_krw": expansion_amount,
                    "valuation_policy_fingerprint": policy_id,
                    "valuation_source": "toss_account_query",
                }],
            },
        ],
        policy_id,
        declared_loss_ceiling_pct=10,
        as_of=date(2026, 9, 2),
    )
    assert expanded_after_sufficient["status"] == "observing"
    assert expanded_after_sufficient["meets_large_allocation_standard"] is False
    assert expanded_after_sufficient["current_interval_streak"] == 0
    assert expanded_after_sufficient["measurement_qualified_intervals"] == 12
    assert expanded_after_sufficient["loss_surveillance_intervals"] == 13
    assert expanded_after_sufficient["latest_cash_flow_time_valued"] is True

    mismatched_valuation = [dict(row) for row in cash_flow_time_valued]
    mismatched_valuation[1] = {
        **mismatched_valuation[1],
        "external_cash_flows": [{
            **mismatched_valuation[1]["external_cash_flows"][0],
            "valuation_expected_amount_krw": 900_000,
        }],
    }
    mismatch = portfolio.analyze_account_pilot(
        mismatched_valuation, policy_id, as_of=date(2025, 9, 2),
    )
    assert mismatch["status"] == "large_cash_flow_unvalued"
    assert mismatch["current_interval_streak"] == 0
    assert mismatch["intervals"][0]["cash_flow_time_valued"] is False
    assert "같은 날·같은 금액" in mismatch["intervals"][0]["revaluation_error"]

    partially_valued = [
        {**observations[0], "total_value_krw": 10_000_000},
        {
            **observations[1],
            "total_value_krw": 10_500_000,
            "external_cash_flows": [
                {
                    "occurred_on": "2025-08-10",
                    "amount_krw": 600_000,
                    "valuation_id": "server-snapshot-partial",
                    "valuation_recorded_at": "2025-08-10T08:30:00+09:00",
                    "valuation_before_krw": 10_200_000,
                    "valuation_expected_amount_krw": 600_000,
                    "valuation_policy_fingerprint": policy_id,
                    "valuation_source": "toss_account_query",
                },
                {"occurred_on": "2025-08-20", "amount_krw": -500_000},
            ],
        },
    ]
    partial = portfolio.analyze_account_pilot(
        partially_valued, policy_id, as_of=date(2025, 9, 2),
    )
    assert partial["latest_gross_cash_flow_pct"] == 11
    assert partial["status"] == "large_cash_flow_unvalued"
    assert partial["latest_cash_flow_time_valued"] is False
    assert partial["intervals"][0]["cash_flow_valuation_count"] == 1
    assert "직전 계좌 평가 기록" in partial["intervals"][0]["revaluation_error"]

    below_material = [dict(row) for row in material_flow]
    below_material[1] = {
        **below_material[1],
        "external_cash_flows": [{
            "occurred_on": "2025-08-16", "amount_krw": 999_999,
        }],
    }
    below = portfolio.analyze_account_pilot(
        below_material, policy_id, as_of=date(2025, 9, 2),
    )
    assert below["status"] == "observing"
    assert below["current_interval_streak"] == 1
    assert below["latest_large_cash_flow_requires_revaluation"] is False

    gap_recovery = [
        {
            **observations[0],
            "recorded_at": "2025-08-01T09:00:00+09:00",
            "total_value_krw": 10_000_000,
            "external_cash_flows": [],
        },
        {
            **observations[1],
            "recorded_at": "2025-10-01T09:00:00+09:00",
            "total_value_krw": 10_500_000,
            "external_cash_flows": [],
        },
    ]
    recovered = portfolio.analyze_account_pilot(
        gap_recovery, policy_id, as_of=date(2025, 10, 2),
    )
    assert recovered["status"] == "observing"
    assert recovered["latest_interval_status"] == "gap_restart"
    assert recovered["current_interval_streak"] == 0
    assert recovered["valid_intervals"] == 0
    assert recovered["intervals"][0]["return_pct"] is None
    assert recovered["intervals"][0]["return_method"] == "not_calculated"
    assert recovered["intervals"][0]["loss_surveillance_return_pct"] == 5
    assert recovered["intervals"][0]["loss_surveillance_qualified"] is True
    assert recovered["loss_surveillance_intervals"] == 1
    assert recovered["intervals"][0]["measurement_break_reason"] is not None
    assert "손실감시에만 보존" in recovered["intervals"][0]["measurement_break_reason"]
    assert "새 기준점" in recovered["message"]

    gap_loss_observations = [
        gap_recovery[0],
        {**gap_recovery[1], "total_value_krw": 8_000_000},
    ]
    gap_loss = portfolio.analyze_account_pilot(
        gap_loss_observations, policy_id,
        declared_loss_ceiling_pct=10,
        as_of=date(2025, 10, 2),
    )
    assert gap_loss["status"] == "observing"
    assert gap_loss["current_interval_streak"] == 0
    assert gap_loss["intervals"][0]["return_pct"] is None
    assert gap_loss["intervals"][0]["loss_surveillance_return_pct"] == -20
    assert gap_loss["intervals"][0]["loss_surveillance_qualified"] is True
    assert gap_loss["max_drawdown_pct"] == 20
    assert gap_loss["current_policy_loss_breach"] is True
    assert gap_loss["loss_breach_period_from"] == "2025-08-01"
    assert gap_loss["loss_breach_period_to"] == "2025-10-01"

    gap_loss_resumed = portfolio.analyze_account_pilot([
        *gap_loss_observations,
        {
            **observations[2],
            "recorded_at": "2025-11-01T09:00:00+09:00",
            "total_value_krw": 8_080_000,
            "external_cash_flows": [],
        },
    ], policy_id, declared_loss_ceiling_pct=10, required_intervals=1,
       as_of=date(2025, 11, 2))
    assert gap_loss_resumed["status"] == "loss_limit_exceeded"
    assert gap_loss_resumed["current_interval_streak"] == 1
    assert gap_loss_resumed["current_policy_loss_breach"] is True

    unvalued_large_flow_gap = portfolio.analyze_account_pilot([
        gap_recovery[0],
        {
            **gap_recovery[1],
            "total_value_krw": 9_000_000,
            "external_cash_flows": [{
                "occurred_on": "2025-09-01", "amount_krw": 1_000_000,
            }],
        },
    ], policy_id, declared_loss_ceiling_pct=10, as_of=date(2025, 10, 2))
    assert unvalued_large_flow_gap["status"] == "observing"
    assert unvalued_large_flow_gap["intervals"][0]["return_pct"] is None
    assert unvalued_large_flow_gap["intervals"][0]["loss_surveillance_return_pct"] is None
    assert unvalued_large_flow_gap["intervals"][0]["loss_surveillance_qualified"] is False
    assert unvalued_large_flow_gap["latest_large_cash_flow_requires_revaluation"] is True
    assert unvalued_large_flow_gap["loss_surveillance_intervals"] == 0
    assert "손실감시를 모두 연결하지 못했" in unvalued_large_flow_gap["message"]

    resumed = portfolio.analyze_account_pilot([
        *gap_recovery,
        {
            **observations[2],
            "recorded_at": "2025-11-01T09:00:00+09:00",
            "total_value_krw": 10_605_000,
            "external_cash_flows": [],
        },
    ], policy_id, as_of=date(2025, 11, 2))
    assert resumed["status"] == "observing"
    assert resumed["current_interval_streak"] == 1
    assert resumed["valid_intervals"] == 1
    assert resumed["intervals"][0]["status"] == "gap_restart"
    assert resumed["intervals"][1]["status"] == "valid"
    assert abs(resumed["intervals"][1]["return_pct"] - 1) < 1e-9

    early_loss_checkpoint_observations = [
        gap_recovery[0],
        {
            **gap_recovery[1],
            "recorded_at": "2025-08-10T09:00:00+09:00",
            "observation_role": "loss_checkpoint",
            "total_value_krw": 8_000_000,
        },
    ]
    early_loss_checkpoint = portfolio.analyze_account_pilot(
        early_loss_checkpoint_observations, policy_id,
        declared_loss_ceiling_pct=10,
        as_of=date(2025, 8, 11),
    )
    assert early_loss_checkpoint["status"] == "observing"
    assert early_loss_checkpoint["latest_interval_status"] == "loss_checkpoint"
    assert early_loss_checkpoint["current_interval_streak"] == 0
    assert early_loss_checkpoint["valid_intervals"] == 0
    assert early_loss_checkpoint["loss_surveillance_intervals"] == 1
    assert early_loss_checkpoint["intervals"][0]["return_pct"] is None
    assert early_loss_checkpoint["intervals"][0]["return_method"] == "not_calculated"
    assert early_loss_checkpoint["intervals"][0]["loss_surveillance_return_pct"] == -20
    assert early_loss_checkpoint["intervals"][0]["loss_surveillance_qualified"] is True
    assert early_loss_checkpoint["current_policy_loss_breach"] is True
    assert early_loss_checkpoint["max_drawdown_pct"] == 20
    assert "조기 손실 체크포인트" in early_loss_checkpoint["message"]

    checkpoint_resumed = portfolio.analyze_account_pilot([
        *early_loss_checkpoint_observations,
        {
            **observations[2],
            "recorded_at": "2025-09-01T09:00:00+09:00",
            "total_value_krw": 8_080_000,
            "external_cash_flows": [],
        },
    ], policy_id, declared_loss_ceiling_pct=10, required_intervals=1,
       as_of=date(2025, 9, 2))
    assert checkpoint_resumed["status"] == "loss_limit_exceeded"
    assert checkpoint_resumed["current_interval_streak"] == 1
    assert checkpoint_resumed["current_policy_loss_breach"] is True

    too_early = portfolio.analyze_account_pilot([
        gap_recovery[0],
        {
            **gap_recovery[1],
            "recorded_at": "2025-08-10T09:00:00+09:00",
        },
    ], policy_id, as_of=date(2025, 8, 11))
    assert too_early["status"] == "invalid"
    assert too_early["latest_interval_status"] == "invalid"
    assert "최소 20일보다 짧아요" in too_early["message"]

    exact_threshold = [dict(row) for row in observations]
    exact_threshold[-1] = {
        **exact_threshold[-1],
        "weights_pct": {"equity": 65, "bond": 20, "gold": 10, "cash": 5},
        "max_deviation_pct": 5,
    }
    deviated = portfolio.analyze_account_pilot(
        exact_threshold, policy_id, as_of=date(2026, 9, 1),
    )
    assert deviated["status"] == "allocation_deviation"
    assert deviated["current_interval_streak"] == 0
    assert deviated["latest_allocation_within_policy"] is False
    assert deviated["intervals"][-1]["status"] == "valid"
    assert deviated["intervals"][-1]["policy_adherent"] is False
    assert "5.0%p 미만" in deviated["message"]

    interrupted = [dict(row) for row in observations]
    interrupted[6] = {
        **interrupted[6],
        "weights_pct": {"equity": 66, "bond": 19, "gold": 10, "cash": 5},
        "max_deviation_pct": 6,
    }
    restarted = portfolio.analyze_account_pilot(
        interrupted, policy_id, as_of=date(2026, 9, 1),
    )
    assert restarted["status"] == "observing"
    assert restarted["current_interval_streak"] == 5
    assert restarted["allocation_adherent_intervals"] == 10

    inconsistent_allocation = [dict(row) for row in observations[:2]]
    inconsistent_allocation[1] = {
        **inconsistent_allocation[1], "max_deviation_pct": 3,
    }
    inconsistent = portfolio.analyze_account_pilot(
        inconsistent_allocation, policy_id, as_of=date(2025, 9, 2),
    )
    assert inconsistent["status"] == "invalid"
    assert "자산군 비중과 일치하지 않" in inconsistent["message"]

    bad_flow = [dict(row) for row in observations[:2]]
    bad_flow[1] = {
        **bad_flow[1],
        "external_cash_flows": [{"occurred_on": "2025-08-01", "amount_krw": 100_000}],
    }
    invalid = portfolio.analyze_account_pilot(
        bad_flow, policy_id, as_of=date(2025, 9, 2),
    )
    assert invalid["status"] == "invalid"
    assert invalid["current_interval_streak"] == 0
    assert "이전 관찰일 다음" in invalid["message"]

    loss_observations = [observations[0], {
        **observations[1],
        "total_value_krw": 8_000_000,
        "external_cash_flows": [],
    }]
    loss = portfolio.analyze_account_pilot(
        loss_observations, policy_id,
        declared_loss_ceiling_pct=25,
        loss_budget_ceiling_pct=10,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert loss["status"] == "loss_limit_exceeded"
    assert loss["max_drawdown_pct"] == 20
    assert loss["current_streak_max_drawdown_pct"] == 20
    assert loss["qualified_policy_segments"] == 1
    assert loss["current_policy_loss_breach"] is True
    assert loss["max_drawdown_period_from"] == "2025-08-01"
    assert loss["max_drawdown_period_to"] == "2025-09-01"
    assert loss["declared_loss_ceiling_pct"] == 25
    assert loss["loss_budget_ceiling_pct"] == loss["effective_loss_ceiling_pct"] == 10
    assert loss["meets_large_allocation_standard"] is False

    exact_loss_boundary = portfolio.analyze_account_pilot(
        loss_observations, policy_id,
        declared_loss_ceiling_pct=20,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert exact_loss_boundary["status"] == "sufficient"
    assert exact_loss_boundary["current_policy_loss_breach"] is False

    historical_ceiling_observations = [
        {
            **loss_observations[0],
            "schema_version": 3,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 25,
            "effective_loss_ceiling_pct": 10,
        },
        {
            **loss_observations[1],
            "schema_version": 3,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 25,
            "effective_loss_ceiling_pct": 10,
        },
    ]
    loosened_after_loss = portfolio.analyze_account_pilot(
        historical_ceiling_observations, policy_id,
        declared_loss_ceiling_pct=30,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert loosened_after_loss["status"] == "loss_limit_exceeded"
    assert loosened_after_loss["current_policy_loss_breach"] is True
    assert loosened_after_loss["loss_breach_drawdown_pct"] == 20
    assert loosened_after_loss["loss_breach_ceiling_pct"] == 10
    assert loosened_after_loss["loss_breach_period_from"] == "2025-08-01"
    assert loosened_after_loss["loss_breach_period_to"] == "2025-09-01"
    assert loosened_after_loss["intervals"][0]["recorded_loss_ceiling_pct_start"] == 10
    assert loosened_after_loss["intervals"][0]["recorded_loss_ceiling_pct_end"] == 10
    assert loosened_after_loss["intervals"][0]["applied_loss_ceiling_pct"] == 10
    assert "상향도 마찬가지" in loosened_after_loss["message"]

    exact_recorded_boundary = portfolio.analyze_account_pilot(
        [
            {
                **row,
                "declared_loss_ceiling_pct": 20,
                "loss_budget_ceiling_pct": 25,
                "effective_loss_ceiling_pct": 20,
            }
            for row in historical_ceiling_observations
        ],
        policy_id,
        declared_loss_ceiling_pct=30,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert exact_recorded_boundary["status"] == "sufficient"
    assert exact_recorded_boundary["current_policy_loss_breach"] is False
    assert exact_recorded_boundary["intervals"][0]["applied_loss_ceiling_pct"] == 20

    tightened_after_loss = portfolio.analyze_account_pilot(
        historical_ceiling_observations, policy_id,
        declared_loss_ceiling_pct=5,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert tightened_after_loss["status"] == "loss_limit_exceeded"
    assert tightened_after_loss["loss_breach_ceiling_pct"] == 5
    assert tightened_after_loss["intervals"][0]["applied_loss_ceiling_pct"] == 5

    allocation_deviation_loss_observations = [
        historical_ceiling_observations[0],
        {
            **historical_ceiling_observations[1],
            "weights_pct": {"equity": 54, "bond": 31, "gold": 10, "cash": 5},
            "max_deviation_pct": 6,
        },
    ]
    deviated_loss = portfolio.analyze_account_pilot(
        allocation_deviation_loss_observations, policy_id,
        declared_loss_ceiling_pct=10,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert deviated_loss["status"] == "allocation_deviation"
    assert deviated_loss["measurement_qualified_intervals"] == 0
    assert deviated_loss["loss_surveillance_intervals"] == 1
    assert deviated_loss["qualified_policy_segments"] == 0
    assert deviated_loss["loss_surveillance_segments"] == 1
    assert deviated_loss["max_drawdown_pct"] == 20
    assert deviated_loss["current_policy_loss_breach"] is True
    assert deviated_loss["loss_breach_drawdown_pct"] == 20
    assert "실제 계좌 손실은 별도 감시" in deviated_loss["message"]

    recovered_after_deviated_loss = [
        *allocation_deviation_loss_observations,
        {
            **historical_ceiling_observations[1],
            "recorded_at": "2025-10-01T09:00:00+09:00",
            "total_value_krw": 8_000_000,
            **allocation_snapshot,
        },
    ]
    recovered_value = 8_000_000.0
    recovered_baseline = date(2025, 10, 1)
    for interval_index in range(1, 13):
        recovered_value *= 1.01
        recovered_on = recovered_baseline + timedelta(days=30 * interval_index)
        recovered_after_deviated_loss.append({
            **historical_ceiling_observations[1],
            "recorded_at": f"{recovered_on.isoformat()}T09:00:00+09:00",
            "total_value_krw": recovered_value,
            **allocation_snapshot,
        })
    recovered_loss = portfolio.analyze_account_pilot(
        recovered_after_deviated_loss, policy_id,
        declared_loss_ceiling_pct=10,
        required_intervals=12,
        as_of=recovered_baseline + timedelta(days=360),
    )
    assert recovered_loss["status"] == "loss_limit_exceeded"
    assert recovered_loss["current_interval_streak"] == 12
    assert recovered_loss["measurement_qualified_intervals"] == 12
    assert recovered_loss["loss_surveillance_intervals"] == 14
    assert recovered_loss["current_policy_loss_breach"] is True
    assert recovered_loss["max_drawdown_pct"] == 20
    assert recovered_loss["meets_large_allocation_standard"] is False

    incomplete_snapshot = portfolio.analyze_account_pilot(
        [
            {
                **historical_ceiling_observations[0],
                "effective_loss_ceiling_pct": 10,
            },
            {
                key: value for key, value in historical_ceiling_observations[1].items()
                if key != "loss_budget_ceiling_pct"
            },
        ],
        policy_id,
        declared_loss_ceiling_pct=30,
        required_intervals=1,
        as_of=date(2025, 9, 2),
    )
    assert incomplete_snapshot["status"] == "invalid"
    assert "스냅샷이 완전하지 않" in incomplete_snapshot["message"]

    persistent_loss_observations = [
        {
            "schema_version": 2,
            "recorded_at": "2024-01-01T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 10_000_000,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
        },
        {
            "schema_version": 2,
            "recorded_at": "2024-01-31T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 8_000_000,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
        },
        {
            "schema_version": 2,
            "recorded_at": "2024-04-01T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 8_000_000,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
        },
    ]
    resumed_value = 8_000_000.0
    restart_on = date(2024, 4, 1)
    for month_index in range(1, 13):
        resumed_value *= 1.01
        observed_on = restart_on + timedelta(days=30 * month_index)
        persistent_loss_observations.append({
            "schema_version": 2,
            "recorded_at": f"{observed_on.isoformat()}T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": resumed_value,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
        })
    persistent_loss = portfolio.analyze_account_pilot(
        persistent_loss_observations,
        policy_id,
        declared_loss_ceiling_pct=10,
        required_intervals=12,
        as_of=restart_on + timedelta(days=360),
    )
    assert persistent_loss["status"] == "loss_limit_exceeded"
    assert persistent_loss["current_interval_streak"] == 12
    assert persistent_loss["qualified_policy_segments"] == 2
    assert persistent_loss["max_drawdown_pct"] == 20
    assert persistent_loss["current_streak_max_drawdown_pct"] == 0
    assert persistent_loss["current_policy_loss_breach"] is True
    assert persistent_loss["max_drawdown_period_from"] == "2024-01-01"
    assert persistent_loss["max_drawdown_period_to"] == "2024-01-31"
    assert persistent_loss["meets_large_allocation_standard"] is False
    assert "공백이나 비중 이탈은 이 위반을 지우지 않" in persistent_loss["message"]

    prior_policy_id = "p15-prior-loss-policy"
    current_policy_id = "p29-current-policy"
    prior_loss_history = [
        {
            **historical_ceiling_observations[0],
            "policy_fingerprint": prior_policy_id,
        },
        {
            **historical_ceiling_observations[1],
            "policy_fingerprint": prior_policy_id,
        },
        {
            **historical_ceiling_observations[1],
            "recorded_at": "2025-10-01T09:00:00+09:00",
            "policy_fingerprint": current_policy_id,
            "total_value_krw": 8_000_000,
        },
    ]
    prior_experience = portfolio.summarize_prior_account_loss_experience(
        prior_loss_history,
        current_policy_id,
        as_of=date(2025, 10, 2),
    )
    assert prior_experience["prior_policy_observations"] == 2
    assert prior_experience["prior_policy_groups"] == 1
    assert prior_experience["prior_policy_assessable_groups"] == 1
    assert prior_experience["prior_policy_loss_breach"] is True
    assert prior_experience["prior_policy_loss_breach_count"] == 1
    assert prior_experience["prior_policy_worst_breach_drawdown_pct"] == 20
    assert prior_experience["prior_policy_worst_breach_ceiling_pct"] == 10
    assert prior_experience["prior_policy_worst_breach_period_from"] == "2025-08-01"
    assert prior_experience["prior_policy_worst_breach_period_to"] == "2025-09-01"
    assert prior_experience["prior_policy_worst_breach_fingerprint"] == prior_policy_id
    assert (
        prior_experience["prior_policy_worst_breach_recorded_at"]
        == "2025-09-01T09:00:00+09:00"
    )
    assert prior_experience["prior_policy_worst_breach_external_cash_flows"] == []
    assert prior_experience["prior_policy_worst_breach_amendment_count"] == 0
    assert prior_experience["prior_policy_returns_linked"] is False
    assert "현재 정책 성과로 판정하지 않" in prior_experience["prior_policy_loss_experience_note"]

    no_prior_experience = portfolio.summarize_prior_account_loss_experience(
        prior_loss_history[-1:], current_policy_id,
    )
    assert no_prior_experience["prior_policy_loss_breach"] is False
    assert no_prior_experience["prior_policy_observations"] == 0
    assert "손실이 없었다는 뜻은 아니" in no_prior_experience["prior_policy_loss_experience_note"]

    midnight_kst = portfolio.analyze_account_pilot([
        {
            "recorded_at": "2026-09-05T00:30:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 10_000_000,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
        },
        {
            "recorded_at": "2026-10-05T00:30:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 10_100_000,
            **allocation_snapshot,
            "cash_flows_confirmed": True,
            "external_cash_flows": [
                {"occurred_on": "2026-10-05", "amount_krw": 100_000},
            ],
        },
    ], policy_id, required_intervals=1, as_of=date(2026, 10, 5))
    assert midnight_kst["status"] == "sufficient"
    assert midnight_kst["intervals"][0]["status"] == "valid"
    assert midnight_kst["latest_recorded_at"].startswith("2026-10-05")
    print("✅ portfolio: 현금흐름 분리·10% 재평가 경계·목표비중 준수·12개월 파일럿 분석 OK")


def test_portfolio_account_pilot_excludes_ineligible_instrument_intervals():
    policy_id = f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-eligibility-test"
    target = {"equity": 60, "bond": 25, "gold": 10, "cash": 5}
    common = {
        "schema_version": portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION,
        "record_integrity_version": portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION,
        "data_source": "toss_account_query",
        "weights_pct": dict(target), "target_weights_pct": dict(target),
        "max_deviation_pct": 0,
        "declared_loss_ceiling_pct": 20,
        "loss_budget_ceiling_pct": 20,
        "effective_loss_ceiling_pct": 20,
        "cash_flows_confirmed": True, "external_cash_flows": [],
    }
    observations = [
        {
            **common,
            "recorded_at": "2026-01-01T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 10_000_000,
            "instrument_eligibility_within_limit": False,
            "restricted_instruments": [{
                "symbol": "LEV2", "reason": "공식 레버리지 배수가 2배예요.",
            }],
            "observation_role": "initial_baseline",
        },
        {
            **common,
            "recorded_at": "2026-02-01T09:00:00+09:00",
            "policy_fingerprint": policy_id,
            "total_value_krw": 9_000_000,
            "instrument_eligibility_within_limit": True,
            "restricted_instruments": [],
            "observation_role": "monthly_observation",
        },
    ]
    for observation in observations:
        observation["record_sha256"] = portfolio.account_observation_record_sha256(
            observation,
        )
    result = portfolio.analyze_account_pilot(
        observations, policy_id, required_intervals=1, as_of=date(2026, 2, 1),
    )
    assert result["status"] == "observing"
    assert result["valid_intervals"] == 1
    assert result["allocation_adherent_intervals"] == 0
    assert result["measurement_qualified_intervals"] == 0
    assert result["loss_surveillance_intervals"] == 1
    assert result["max_drawdown_pct"] == 10
    assert result["intervals"][0]["policy_adherent"] is False
    assert result["intervals"][0]["start_instrument_eligibility_within_policy"] is False
    assert "구간 시작 계좌에 부적격" in result["message"]
    assert result["latest_instrument_eligibility_within_policy"] is True
    assert result["record_integrity_checked_records"] == 2
    assert result["record_integrity_verified_records"] == 2

    missing_snapshot_item = {
        key: value for key, value in observations[0].items()
        if key not in {
            "instrument_eligibility_within_limit", "restricted_instruments",
            "record_sha256",
        }
    }
    missing_snapshot_item["record_sha256"] = (
        portfolio.account_observation_record_sha256(missing_snapshot_item)
    )
    missing_snapshot = [missing_snapshot_item]
    invalid = portfolio.analyze_account_pilot(
        missing_snapshot, policy_id, as_of=date(2026, 1, 1),
    )
    assert invalid["status"] == "invalid"
    assert "상품 적격성 스냅샷" in invalid["message"]

    tampered = [dict(observations[0])]
    tampered[0]["total_value_krw"] = 1
    integrity_failure = portfolio.analyze_account_pilot(
        tampered, policy_id, as_of=date(2026, 1, 1),
    )
    assert integrity_failure["status"] == "invalid"
    assert integrity_failure["record_integrity_error_records"] == 1
    assert "SHA-256" in integrity_failure["message"]
    integrity_guard = portfolio.build_account_pilot_loss_guard(integrity_failure)
    assert integrity_guard["status"] == "record_integrity_failed"
    assert integrity_guard["blocks_amounts"] is True

    fingerprint_tampered = [dict(observations[0])]
    fingerprint_tampered[0]["policy_fingerprint"] = "p29-disguised-record"
    fingerprint_failure = portfolio.analyze_account_pilot(
        fingerprint_tampered, policy_id, as_of=date(2026, 1, 1),
    )
    assert fingerprint_failure["status"] == "invalid"
    assert fingerprint_failure["current_policy_observations"] == 0
    assert fingerprint_failure["record_integrity_checked_records"] == 1
    assert fingerprint_failure["record_integrity_error_records"] == 1
    fingerprint_guard = portfolio.build_account_pilot_loss_guard(
        fingerprint_failure,
    )
    assert fingerprint_guard["status"] == "record_integrity_failed"
    assert fingerprint_guard["blocks_amounts"] is True
    print("✅ portfolio 실계좌 파일럿: 부적격 상품 구간 제외·체크섬 손상 금액 차단 OK")




if __name__ == "__main__":
    test_token_and_prices()
    test_429_retry_and_candles()
    test_401_reauth()
    test_accounts_and_holdings()
    test_get_exchange_rate_uses_official_currency_contract()
    test_get_exchange_rate_rejects_invalid_request_and_response()
    test_tax_overseas_stock_deduction_status_within_over_and_loss_cases()
    test_tax_suggest_sell_for_tax_within_limit_says_no_extra_tax()
    test_tax_suggest_sell_for_tax_over_limit_warns_additional_tax()
    test_tax_suggest_sell_for_tax_loss_position_suggests_offset()
    test_tax_isa_loss_offset_summary_mixes_gains_and_losses()
    test_rebalance_compute_plan_flags_over_and_underweight_symbols()
    test_rebalance_compute_plan_rejects_target_weights_not_summing_to_one()
    test_rebalance_compute_plan_excludes_diffs_within_threshold()
    test_rebalance_compute_plan_treats_new_symbol_as_zero_current_weight()
    test_portfolio_assessment_uses_more_conservative_axis_and_blocks_upward_override()
    test_portfolio_assessment_score_boundaries()
    test_portfolio_assessment_preparation_blockers_disable_ready_status()
    test_portfolio_protected_capital_guard_reconciles_actual_amounts()
    test_portfolio_allocations_sum_to_100_for_every_profile_and_regime()
    test_portfolio_market_regime_uses_completed_months_and_ignores_current_month()
    test_portfolio_market_overlay_compares_drawdown_and_turnover_without_tuning()
    test_portfolio_contribution_policy_and_adherence_history()
    test_portfolio_instrument_registry_fails_closed_when_manual_review_expires()
    test_portfolio_profile_freshness_requires_quarterly_reconfirmation()
    test_portfolio_goal_funding_quantifies_required_return_without_recommending_it()
    test_portfolio_goal_target_distinguishes_purchasing_power_and_nominal_amounts()
    test_portfolio_fixed_shock_stress_test_is_explanatory_not_a_guarantee()
    test_portfolio_total_return_history_describes_observed_risk_and_guards_capital()
    test_portfolio_market_overlay_history_replays_without_future_data()
    test_portfolio_forward_observation_uses_only_post_baseline_completed_months()
    test_portfolio_total_return_history_quality_rebalancing_and_validation()
    test_portfolio_evidence_integrity_separates_observed_and_hypothetical_data()
    test_portfolio_evidence_revision_allows_only_append_only_continuation()
    test_portfolio_historical_goal_paths_require_full_horizon_and_multiple_starts()
    test_portfolio_base_allocation_comparison_is_fixed_and_does_not_rank_results()
    test_portfolio_large_allocation_readiness_requires_all_evidence_and_behavior()
    test_portfolio_entry_plan_compares_immediate_and_three_month_without_ranking()
    test_portfolio_account_classification_threshold_and_safety_blocks()
    test_portfolio_connected_account_gate_requires_classification_and_diversification()
    test_portfolio_loss_amendment_requires_post_correction_regular_observation()
    test_portfolio_current_unrealized_loss_guard_requires_complete_cost_basis()
    test_portfolio_account_scope_guard_requires_same_analysis_principal()
    test_portfolio_account_reference_loss_guard_rechecks_actual_principal()
    test_portfolio_account_pilot_separates_cash_flows_and_policy_periods()
    test_portfolio_account_pilot_excludes_ineligible_instrument_intervals()
    test_sma()
    test_ma_crossover_round_trip()
    test_ma_crossover_fees_and_slippage_reduce_return()
    test_ma_crossover_position_pct_partial_invest()
    test_ma_crossover_metrics()
    test_ma_crossover_stop_loss_labels_exit_reason()
    test_ma_crossover_take_profit_locks_in_gains()
    test_ma_crossover_trailing_stop_triggers_before_fixed_stop_loss()
    test_ma_crossover_trailing_stop_validation()
    test_ma_crossover_trailing_take_profit_requires_activation_then_triggers()
    test_ma_crossover_trailing_take_profit_validation()
    test_ma_crossover_scale_out_blends_exit_price()
    test_ma_crossover_scale_out_validation()
    test_ma_crossover_dca_cannot_bypass_guard_after_full_scale_out()
    test_ma_crossover_guard_max_consecutive_losses_blocks_new_entries_only()
    test_ma_crossover_guard_max_drawdown_blocks_new_entries()
    test_latest_signal_and_latest_signal_for_force_hold_when_guard_active()
    test_ma_crossover_dca_blends_entry_price_and_respects_max_adds()
    test_ma_crossover_dca_validation()
    test_periods_per_year_by_interval_affects_annualization()
    test_result_to_dict_and_trade_to_dict_are_json_serializable()
    test_buy_and_hold_benchmark()
    test_buy_and_hold_charges_round_trip_costs()
    test_signal_exit_updates_same_bar_equity()
    test_ma_signals_execute_at_next_open()
    test_optimize_ma_crossover()
    test_ma_crossover_dedupes_duplicate_timestamps()
    test_split_train_test()
    test_split_train_test_dedupes_boundary()
    test_walk_forward_validate()
    test_rsi()
    test_ibs_value()
    test_run_ibs_mean_reversion()
    test_run_volatility_breakout_no_lookahead()
    test_run_trend_meanrev_combo()
    test_strategy_registry()
    test_ema_macd()
    test_atr()
    test_donchian_no_lookahead()
    test_voting_requires_majority()
    test_run_portfolio()
    test_portfolio_propagates_costs()
    test_rolling_indicators()
    test_evaluate_strategy_windows()
    test_optimize_ma_crossover_robust()
    test_regime_filter_blocks_buy()
    test_order_quantity_or_amount_validation()
    test_order_create_market_order_limit_price()
    test_order_mutations_blocked_by_default()
    test_order_create_and_buying_power()
    test_get_buying_power_validates_official_response()
    test_order_mutations_are_not_retried()
    test_cancel_requires_live_and_confirmation()
    test_cmd_backtest_ma_and_portfolio_output()
    test_cmd_backtest_unsupported_regime_strategy_warns_and_continues()
    test_cmd_backtest_json_output_is_valid_json()
    test_cmd_backtest_csv_writes_trade_rows()
    test_cmd_compare_lists_all_strategies()
    test_cmd_compare_json_output_is_valid_json()
    test_cmd_optimize_plain_and_robust()
    test_cmd_validate_walk_forward_output()
    test_cmd_stresstest_output()
    test_screen_symbol_picks_best_strategy_and_includes_validate_stress()
    test_screen_symbol_insufficient_candles_returns_error()
    test_screen_universe_sorts_by_sharpe_and_tags_names()
    test_cmd_screen_output()
    test_load_watchlist_candidates_missing_file_returns_empty()
    test_load_watchlist_candidates_reads_existing_file()
    test_cmd_screen_watchlist_empty_prints_guidance_without_error()
    test_cmd_screen_watchlist_uses_watchlist_candidates()
    test_cmd_screen_json_output_is_valid_json()
    test_notify_telegram_is_configured()
    test_notify_telegram_send_message_skips_network_when_not_configured()
    test_notify_telegram_send_message_success()
    test_notify_telegram_send_message_swallows_exceptions()
    test_cmd_signal_output()
    test_cmd_signal_telegram_flag_sends_only_on_buy_or_sell()
    test_cmd_trade_dry_run_does_not_order()
    test_cmd_trade_live_success_sends_telegram_notification()
    test_cmd_trade_telegram_confirm_sends_pre_confirmation_notice()
    test_preview_market_order()
    test_preview_market_order_limit_buy_uses_given_price()
    test_preview_market_order_sell_partial_quantity()
    test_ws_subscribe_unsubscribe_state()
    test_ws_payload_is_declarative_full_list()
    test_ws_run_requires_at_least_one_subscription()
    test_ws_dispatch_calls_sync_and_async_callbacks()
    test_ws_dispatch_handles_error_frame_and_bad_json()
    test_offline_evaluation_fixture()
    test_cache_load_reads_existing_file_without_client()
    test_cache_atomic_save_preserves_previous_file_on_serialization_failure()
    test_cache_rejects_wrong_identity_legacy_format_and_tampered_content()
    test_cache_load_fetches_and_saves_when_missing()
    test_cache_load_raises_on_insufficient_candles()
    test_cache_load_refresh_forces_refetch()
    test_fetch_symbols_skips_cached_and_sleeps_between_network_calls()
    test_fetch_symbols_skips_404_and_continues_rest()
    test_get_all_stocks_calls_correct_endpoint_and_validates_market()
    test_get_stock_infos_uses_official_endpoint_and_rejects_untrusted_rows()
    test_get_stock_warnings_preserves_unknown_codes_and_rejects_bad_rows()
    test_cache_load_all_stocks_aggregates_markets_and_tags_market_field()
    test_cache_load_all_stocks_refreshes_after_max_age()
    test_cache_search_stocks_ranks_symbol_then_name_then_contains()
    test_cache_search_stocks_matches_symbol_case_insensitively()
    test_cache_search_stocks_blank_query_returns_empty_without_loading()
    print("\n모든 mock 테스트 통과 🎉")
