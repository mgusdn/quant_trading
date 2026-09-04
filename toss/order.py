"""4단계: 주문 API — 매수가능금액/매도가능수량 조회 + 시장가 주문 생성·조회·취소.

⚠️ 실제 계좌에 실제 돈이 오가는 API예요. 이 모듈의 함수를 직접 호출하는 코드는
반드시 사람의 확인(y/n)을 거치도록 만드세요. main.py 의 `trade` 명령이 그 예시입니다.

rate limit: 주문 생성/정정/취소 10회/초, 주문 조회 5회/초, 조건주문 5회/초
"""
from __future__ import annotations

import math
from typing import Any, Literal

from . import market
from .client import TossClient
from .config import TRADE_AMOUNT_KRW, TRADE_AMOUNT_USD

Side = Literal["BUY", "SELL"]


def is_kr_symbol(symbol: str) -> bool:
    """국내 종목(6자리 숫자) 여부. 미국은 영문 티커."""
    return symbol.isdigit() and len(symbol) == 6


def get_buying_power(client: TossClient, currency: str = "KRW") -> float:
    """미수 없는 현금 매수가능금액을 요청 통화와 대조해 반환한다."""
    normalized_currency = str(currency).upper()
    if normalized_currency not in {"KRW", "USD"}:
        raise ValueError("currency 는 KRW 또는 USD 여야 해요.")
    data = client.get(
        "/api/v1/buying-power",
        params={"currency": normalized_currency},
        account=True,
    )
    result = data.get("result") if isinstance(data, dict) else data
    if not isinstance(result, dict):
        raise RuntimeError("매수가능금액 응답 형식을 확인할 수 없어요.")
    response_currency = str(result.get("currency") or "").upper()
    if response_currency != normalized_currency:
        raise RuntimeError(
            f"매수가능금액 응답 통화가 요청과 달라요: "
            f"요청 {normalized_currency}, 응답 {response_currency or '누락'}"
        )
    raw_amount = result.get("cashBuyingPower")
    if isinstance(raw_amount, bool) or raw_amount is None:
        raise RuntimeError("현금 기반 매수가능금액이 응답에 없어요.")
    try:
        amount = float(raw_amount)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("현금 기반 매수가능금액이 숫자가 아니에요.") from exc
    if not math.isfinite(amount) or amount < 0:
        raise RuntimeError("현금 기반 매수가능금액은 유한한 0 이상의 값이어야 해요.")
    return amount


def get_sellable_quantity(client: TossClient, symbol: str) -> float:
    """특정 종목의 매도가능수량."""
    data = client.get("/api/v1/sellable-quantity", params={"symbol": symbol}, account=True)
    result = data.get("result") if isinstance(data, dict) else data
    return float((result or {}).get("sellableQuantity", 0))


def get_commissions(client: TossClient) -> dict[str, Any]:
    data = client.get("/api/v1/commissions", account=True)
    return data.get("result", {}) if isinstance(data, dict) else (data or {})


def preview_market_order(
    client: TossClient,
    symbol: str,
    side: Side,
    order_type: Literal["MARKET", "LIMIT"] = "MARKET",
    price: float | None = None,
    quantity: float | None = None,
) -> dict[str, Any]:
    """실제 주문 없이, `create_market_order` 를 호출한다면 어떤 파라미터가 나갈지 미리 계산한다.

    main.py 의 `trade` 명령(dry-run)과 완전히 같은 계산을 쓴다 — 웹 등 다른 진입점에서도
    이 함수로 미리보기만 하고, 실제 주문은 CLI(`trade ... --live`)로만 하도록 강제하는 게 안전하다.

    order_type="LIMIT" 이면 BUY 시 시세 조회 대신 `price`(지정가)로 수량/예상금액을 계산한다.
    quantity 는 SELL 전용 부분 매도 옵션이다 — 매도가능수량보다 많으면 매도가능수량으로 제한한다.
    BUY 는 여전히 예산 기반 자동 계산만 지원하므로 BUY + quantity 조합은 ValueError.

    반환 예시(BUY, 국내):
      {"symbol": "005930", "side": "BUY", "quantity": 3, "order_amount": None,
       "buying_power": 500000.0, "buying_power_currency": "KRW",
       "estimated_cost": 237000.0, "price": 79000.0, "note": "..."}
    반환 예시(SELL): quantity 에 매도가능수량(또는 제한된 부분 매도 수량), buying_power 관련 필드는 None.
    """
    if order_type == "LIMIT" and (price is None or price <= 0):
        raise ValueError("지정가(LIMIT) 주문은 0보다 큰 price 가 필요해요.")
    if order_type == "MARKET" and price is not None:
        raise ValueError("시장가(MARKET) 주문에는 price 를 지정할 수 없어요.")
    if quantity is not None and side == "BUY":
        raise ValueError("BUY 는 예산 기반 자동 계산만 지원해요. quantity 를 함께 쓸 수 없어요.")

    is_kr = is_kr_symbol(symbol)
    order_label = "지정가" if order_type == "LIMIT" else "시장가"

    if side == "BUY":
        currency = "KRW" if is_kr else "USD"
        cash = get_buying_power(client, currency)
        budget = min(cash, TRADE_AMOUNT_KRW if is_kr else TRADE_AMOUNT_USD)
        if order_type == "LIMIT":
            ref_price = float(price)
        else:
            rows = market.get_prices(client, [symbol])
            ref_price = float(rows[0]["lastPrice"]) if rows and rows[0].get("lastPrice") else None

        if is_kr:
            if not ref_price:
                raise RuntimeError("현재가를 가져오지 못해 수량을 계산할 수 없어요.")
            qty = int(budget // ref_price)
            if qty < 1:
                raise RuntimeError(
                    f"매수가능금액({cash:,.0f}원)이 1주 가격({ref_price:,.0f}원)보다 적어요.")
            return {
                "symbol": symbol, "side": side, "quantity": qty, "order_amount": None,
                "buying_power": cash, "buying_power_currency": currency,
                "estimated_cost": qty * ref_price, "price": ref_price,
                "note": f"{order_label} 매수 {qty}주 (대략 {qty * ref_price:,.0f}원)",
            }
        if budget <= 0:
            raise RuntimeError(f"매수가능금액이 없어요 (${cash:,.2f}).")
        order_amount = round(budget, 2)
        return {
            "symbol": symbol, "side": side, "quantity": None, "order_amount": order_amount,
            "buying_power": cash, "buying_power_currency": currency,
            "estimated_cost": order_amount, "price": ref_price,
            "note": f"{order_label} 매수 약 ${order_amount:,.2f}어치",
        }

    # SELL: 매도가능수량 조회 후 전량 또는 부분 매도
    sellable = get_sellable_quantity(client, symbol)
    if sellable <= 0:
        return {
            "symbol": symbol, "side": side, "quantity": 0, "order_amount": None,
            "buying_power": None, "buying_power_currency": None,
            "estimated_cost": None, "price": price,
            "note": "매도가능수량이 없어요 (보유하고 있지 않거나 이미 전량 매도).",
        }

    if quantity is not None:
        qty = min(quantity, sellable)
        if quantity > sellable:
            note = (f"{order_label} 매도 {qty:,g}주 "
                    f"(요청 {quantity:,g}주 → 보유수량({sellable:,g}주)으로 제한했어요)")
        else:
            note = f"{order_label} 매도 {qty:,g}주 (부분 매도)"
    else:
        qty = sellable
        note = f"{order_label} 매도 {qty:,g}주 (보유 전량)"

    return {
        "symbol": symbol, "side": side, "quantity": qty, "order_amount": None,
        "buying_power": None, "buying_power_currency": None,
        "estimated_cost": None, "price": price,
        "note": note,
    }


def create_market_order(
    client: TossClient,
    symbol: str,
    side: Side,
    quantity: float | None = None,
    order_amount: float | None = None,
    client_order_id: str | None = None,
    live_confirmed: bool = False,
    order_type: Literal["MARKET", "LIMIT"] = "MARKET",
    price: float | None = None,
) -> dict[str, Any]:
    """시장가/지정가 주문 생성. quantity 또는 order_amount 중 정확히 하나만 지정하세요.

    - 국내(KR) 종목: quantity(정수, 주 단위)만 지원돼요. order_amount 는 미국 시장 전용이에요.
    - 미국(US) 종목: quantity 또는 order_amount(달러 금액) 둘 다 가능해요.
    - order_type="LIMIT" 이면 price(지정가)가 필수예요. order_type="MARKET" 이면 price 를
      지정할 수 없어요(현재가로 즉시 체결되므로).

    반환: {"orderId": "...", "clientOrderId": "..." 또는 None}

    ⚠️ side 의 정확한 enum 값("BUY"/"SELL")은 토스증권 공식 문서에 리터럴로 명시돼 있지
    않아 업계 관례를 따라 구현했어요. 만약 400 에러가 나면 에러 메시지에 힌트가 있을 거예요.
    """
    if (quantity is None) == (order_amount is None):
        raise ValueError("quantity 또는 order_amount 중 정확히 하나만 지정하세요.")
    if order_amount is not None and is_kr_symbol(symbol):
        raise ValueError("국내 종목은 금액(order_amount) 주문을 지원하지 않아요. quantity를 쓰세요.")
    if order_type == "LIMIT" and (price is None or price <= 0):
        raise ValueError("지정가(LIMIT) 주문은 0보다 큰 price 가 필요해요.")
    if order_type == "MARKET" and price is not None:
        raise ValueError("시장가(MARKET) 주문에는 price 를 지정할 수 없어요.")

    body: dict[str, Any] = {
        "symbol": symbol,
        "side": side,
        "orderType": order_type,
    }
    if order_type == "LIMIT":
        body["price"] = price
    if quantity is not None:
        body["quantity"] = quantity
    else:
        body["orderAmount"] = order_amount
    if client_order_id:
        body["clientOrderId"] = client_order_id

    data = client.post(
        "/api/v1/orders", json=body, account=True,
        allow_order_mutation=live_confirmed,
    )
    return data.get("result", {}) if isinstance(data, dict) else (data or {})


def cancel_order(
    client: TossClient, order_id: str, *, live_confirmed: bool = False,
) -> dict[str, Any]:
    data = client.post(
        f"/api/v1/orders/{order_id}/cancel", json={}, account=True,
        allow_order_mutation=live_confirmed,
    )
    return data or {}


def get_orders(client: TossClient) -> list[dict[str, Any]]:
    data = client.get("/api/v1/orders", account=True)
    return data.get("result", []) if isinstance(data, dict) else (data or [])


def get_order(client: TossClient, order_id: str) -> dict[str, Any]:
    data = client.get(f"/api/v1/orders/{order_id}", account=True)
    return data.get("result", {}) if isinstance(data, dict) else (data or {})
