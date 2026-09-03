"""자산배분 리밸런싱 계산 — 순수 계산, 네트워크 호출도 자동 매매도 없다.

Hummingbot의 Inventory Skew(목표 재고비율 대비 스프레드 자동조정) 아이디어를 참고했지만,
여기서는 마켓메이킹 스프레드가 아니라 "실제 계좌"의 보유 종목 시가총액 비중이 사용자가
정한 목표 비중에서 얼마나 벗어났는지만 계산한다.

⚠️ 여기서 만드는 건 "제안"뿐이다. 실제 매수/매도는 사람이 main.py trade 명령으로
직접 확인해서 실행해야 한다(이 프로젝트의 실주문 안전 원칙과 동일 — order.py 를 호출하지 않는다).
"""
from __future__ import annotations


def compute_rebalance_plan(
    holdings_value_by_symbol: dict[str, float],
    target_weights: dict[str, float],
    threshold_pct: float = 5.0,
) -> dict:
    """보유 종목 평가금액과 목표 비중을 비교해 리밸런싱 제안을 계산한다.

    holdings_value_by_symbol: 종목별 현재 평가금액(원화 등 단일 통화로 이미 환산됐다고 가정).
    target_weights: {"005930": 0.4, "069500": 0.6} 형태, 합이 1.0이어야 함(오차 허용 1e-6).
        holdings_value_by_symbol 에 없는 심볼이 여기 있으면 아직 안 산 종목으로 보고
        현재 비중 0%로 취급한다. 반대로 holdings_value_by_symbol 에는 있는데 여기 없는
        심볼은 "목표 비중 0%(전량 매도 대상)"로 취급한다 — target_weights 는 포트폴리오
        전체의 의도된 배분이라고 보기 때문이다.
    threshold_pct: 현재 비중과 목표 비중의 차이(%p)가 이 값 이하인 종목은 사소한 차이로
        보고 suggestions 에서 제외한다(리밸런싱할 때마다 매번 알림이 뜨는 걸 막기 위함).

    반환:
        {
          "total_value": float,                       # 전체 평가금액 합
          "current_weights": {symbol: pct, ...},       # 0~100 스케일
          "target_weights": {symbol: pct, ...},        # 0~100 스케일
          "suggestions": [
            {"symbol", "current_pct", "target_pct", "diff_pct",
             "action": "BUY"|"SELL", "amount"},         # amount 는 항상 양수
            ...
          ],  # |diff_pct| 큰 순으로 정렬
        }
    """
    if not target_weights:
        raise ValueError("target_weights 가 비어 있어요.")
    if threshold_pct < 0:
        raise ValueError("threshold_pct 는 0 이상이어야 해요.")
    weight_sum = sum(target_weights.values())
    if abs(weight_sum - 1.0) > 1e-6:
        raise ValueError(f"target_weights 의 합은 1.0 이어야 해요 (현재 {weight_sum}).")

    total_value = sum(holdings_value_by_symbol.values())
    symbols = sorted(set(holdings_value_by_symbol) | set(target_weights))

    current_weights: dict[str, float] = {}
    target_weights_pct: dict[str, float] = {}
    for symbol in symbols:
        value = holdings_value_by_symbol.get(symbol, 0.0)
        current_weights[symbol] = (value / total_value * 100) if total_value > 0 else 0.0
        target_weights_pct[symbol] = target_weights.get(symbol, 0.0) * 100

    suggestions: list[dict] = []
    for symbol in symbols:
        current_pct = current_weights[symbol]
        target_pct = target_weights_pct[symbol]
        diff_pct = current_pct - target_pct
        if abs(diff_pct) <= threshold_pct:
            continue
        suggestions.append({
            "symbol": symbol,
            "current_pct": current_pct,
            "target_pct": target_pct,
            "diff_pct": diff_pct,
            "action": "SELL" if diff_pct > 0 else "BUY",
            "amount": abs(diff_pct) / 100 * total_value,
        })
    suggestions.sort(key=lambda s: abs(s["diff_pct"]), reverse=True)

    return {
        "total_value": total_value,
        "current_weights": current_weights,
        "target_weights": target_weights_pct,
        "suggestions": suggestions,
    }
