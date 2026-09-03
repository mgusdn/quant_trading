"""ISA 손익통산 / 해외주식 양도세 공제 계산 — 순수 계산, 네트워크 호출 없음.

⚠️ 세법은 매년 바뀔 수 있고 개인 상황(다른 소득, 이미 사용한 공제, 배우자 증여 활용 여부
등)에 따라 실제 세액은 크게 달라진다. 이 모듈은 "대략적인 참고 수치"만 제공한다 —
실제 세무 판단·신고는 반드시 세무사 또는 국세청(홈택스) 안내를 따를 것.

이 프로젝트는 자동 매도 실행 기능이 없다("절대 금지" 참고) — 이 모듈도 마찬가지로
"팔면 유리한가"에 대한 안내 문구만 만들 뿐, 실제 매도는 사람이 판단해서 실행한다.
"""
from __future__ import annotations

OVERSEAS_STOCK_ANNUAL_DEDUCTION_KRW = 2_500_000  # 해외주식 양도소득 연간 기본공제(참고값)


def overseas_stock_deduction_status(realized_gains_krw: list[float]) -> dict:
    """올해 이미 실현한 해외주식 양도차익(원화, 손실이면 음수)들의 합계를 받아 기본공제
    한도 소진 현황을 계산한다.

    손실은 공제 대상 "이익"이 아니므로 과세표준 계산에서는 0으로 취급한다(즉, 순손실이면
    아직 공제 한도를 하나도 안 쓴 것으로 본다) — 반대로 이익과 손실을 섞어 순손익을 내는
    "손익통산"은 이 함수가 아니라 `isa_loss_offset_summary()` (ISA 계좌 전용) 몫이다.
    일반계좌 해외주식 양도세는 종목별로 따로 보지 않고 연간 전체 합산 기준이라, 이 함수도
    합계값 하나를 기준으로 계산한다.

    반환: {"total_realized_krw", "deduction_limit_krw", "remaining_deduction_krw",
           "taxable_gain_krw"}
    """
    total = sum(realized_gains_krw)
    limit = OVERSEAS_STOCK_ANNUAL_DEDUCTION_KRW
    taxable_base = max(total, 0.0)
    remaining = max(limit - taxable_base, 0.0)
    taxable_gain = max(taxable_base - limit, 0.0)
    return {
        "total_realized_krw": total,
        "deduction_limit_krw": limit,
        "remaining_deduction_krw": remaining,
        "taxable_gain_krw": taxable_gain,
    }


def suggest_sell_for_tax(
    realized_gains_krw: list[float],
    unrealized_position_gain_krw: float,
) -> dict:
    """지금 미실현 포지션(손실이면 음수)을 팔면 올해 해외주식 양도세 기본공제 한도 안에
    들어오는지, 이미 한도를 다 썼는지 등을 판단해 사람이 읽을 안내문을 만든다.

    ⚠️ 참고용 계산이다 — realized_gains_krw 에 올해 이미 실현한 손익을 정확히 담지
    못하면(이 프로젝트는 체결 내역 전체를 보관하지 않는다) 결과도 그만큼 부정확해진다.

    반환: {"recommendation"(한국어 안내), "would_be_taxable", "additional_taxable_krw",
           "status_before", "status_after"}
    """
    status_before = overseas_stock_deduction_status(realized_gains_krw)
    status_after = overseas_stock_deduction_status(
        [*realized_gains_krw, unrealized_position_gain_krw]
    )
    additional_taxable = status_after["taxable_gain_krw"] - status_before["taxable_gain_krw"]
    would_be_taxable = additional_taxable > 0

    if unrealized_position_gain_krw <= 0:
        recommendation = (
            "이 포지션은 지금 팔아도 미실현 손실(또는 손익 없음) 상태예요. 과세 대상 이익이 "
            "늘지 않고, 오히려 실현손실로 잡혀 올해 다른 종목 이익과 상쇄하는 데 쓸 수 있어요 "
            "(정확한 처리는 세무사·국세청 안내 확인 필요)."
        )
    elif not would_be_taxable:
        recommendation = (
            f"지금 팔아도 올해 해외주식 양도소득 기본공제"
            f"({OVERSEAS_STOCK_ANNUAL_DEDUCTION_KRW:,.0f}원) 한도 안이라 추가로 내야 할 "
            f"세금이 없을 것으로 보여요 (공제 후 남는 한도 약 "
            f"{status_after['remaining_deduction_krw']:,.0f}원)."
        )
    else:
        recommendation = (
            f"지금 팔면 올해 기본공제 한도를 넘어서 대략 {additional_taxable:,.0f}원이 "
            "과세 대상 이익에 새로 추가될 수 있어요. 연도를 나눠 분할 매도하거나, 손실 중인 "
            "다른 종목과 같은 해에 realize 해서 상쇄하는 방법을 검토해볼 만해요(참고용 — "
            "정확한 세율·신고는 세무사 확인 필요)."
        )

    return {
        "recommendation": recommendation,
        "would_be_taxable": would_be_taxable,
        "additional_taxable_krw": additional_taxable,
        "status_before": status_before,
        "status_after": status_after,
    }


def isa_loss_offset_summary(account_gains_krw: list[float]) -> dict:
    """ISA 계좌 손익통산 — 계좌 내 여러 종목의 실현손익(원화, 손실은 음수) 리스트를 받아
    순손익(합산)을 계산한다.

    ISA는 종목별이 아니라 계좌 단위로 손익을 합산해서 순이익에만 비과세/분리과세 혜택을
    적용하므로, "이 종목은 손실이지만 다른 종목 이익과 합치면 과세 대상 순이익이 줄어든다"는
    걸 보여주는 게 이 함수의 목적이다. 실제 비과세/분리과세 한도·세율은 계좌 유형(중개형/
    신탁형/일임형)과 가입자 소득 수준에 따라 달라지므로 여기서는 계산하지 않는다 — 순손익
    금액만 참고로 제공한다.

    반환: {"net_gain_krw", "total_gains_krw", "total_losses_krw"}
    """
    total_gains = sum(g for g in account_gains_krw if g > 0)
    total_losses = sum(g for g in account_gains_krw if g < 0)  # 음수 그대로 합산
    return {
        "net_gain_krw": total_gains + total_losses,
        "total_gains_krw": total_gains,
        "total_losses_krw": total_losses,
    }
