"""계좌·자산 API (2단계).

rate limit: 계좌 조회(ACCOUNT) 초당 1회, 자산 조회(ASSET) 초당 5회
계좌·자산 API는 X-Tossinvest-Account 헤더가 필요하다(단, 계좌 목록 조회 자체는 예외).
"""
from __future__ import annotations

from typing import Any

from .client import TossClient


def get_accounts(client: TossClient) -> list[dict[str, Any]]:
    """보유 계좌 목록 조회. 헤더 불필요 (accountSeq 를 얻기 위한 첫 호출).

    반환 항목 예: {"accountNo": "...", "accountSeq": 123456, "accountType": "BROKERAGE"}
    """
    data = client.get("/api/v1/accounts")
    return data.get("result", []) if isinstance(data, dict) else data


def get_holdings(client: TossClient, symbol: str | None = None) -> dict[str, Any]:
    """보유 종목 + 손익 개요 조회. X-Tossinvest-Account 헤더 필요 (.env 의 TOSS_ACCOUNT_SEQ).

    반환 구조:
        {
          "totalPurchaseAmount": {...},         # 투자원금(통화별 합산)
          "marketValue": {"purchaseAmount", "amount", "amountAfterCost"},
          "profitLoss": {"amount", "amountAfterCost", "rate", "rateAfterCost"},
          "dailyProfitLoss": {...},
          "items": [                             # 종목별 보유 내역
            {"symbol", "name", "currency", "quantity", "lastPrice",
             "averagePurchasePrice", "marketValue", "profitLoss",
             "dailyProfitLoss", "cost"}, ...
          ],
        }
    """
    params = {"symbol": symbol} if symbol else None
    data = client.get("/api/v1/holdings", params=params, account=True)
    result = data.get("result") if isinstance(data, dict) else data
    return result or {"items": []}
