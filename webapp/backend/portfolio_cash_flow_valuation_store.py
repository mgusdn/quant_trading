"""외부 입·출금 직전 실계좌 평가액 로컬 저장.

큰 현금흐름 구간의 시간가중 수익률에 쓰는 민감한 개인 데이터다.
private_json_store를 통해 소유자 전용 권한(0600), 원자 교체, 프로세스 간
쓰기 잠금으로 저장하며 오래된 감사 기록을 자동 삭제하지 않는다.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from private_json_store import private_json_lock, read_private_json, write_private_json

DEFAULT_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "portfolio_cash_flow_valuations.json"
)


def load(path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    resolved_path = Path(path)
    if not resolved_path.exists():
        return []
    value = read_private_json(resolved_path)
    if not isinstance(value, list):
        raise ValueError("현금흐름 시점 계좌 평가 파일 형식이 올바르지 않아요.")
    return value


def save(
    items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH,
) -> None:
    write_private_json(items, Path(path))


def append(
    valuation: dict[str, Any], path: Path | str = DEFAULT_PATH,
    max_entries: int | None = None,
) -> list[dict[str, Any]]:
    """서버가 조회한 입·출금 직전 평가액을 추가하고 묵음 덮어쓰기를 막는다."""
    if max_entries is not None and max_entries < 1:
        raise ValueError("max_entries는 1 이상이어야 해요.")
    valuation_id = str(valuation.get("valuation_id") or "").strip()
    policy_fingerprint = str(valuation.get("policy_fingerprint") or "").strip()
    recorded_at = str(valuation.get("recorded_at") or "").strip()
    expected_on = str(valuation.get("expected_occurrence_on") or "").strip()
    try:
        expected_amount = float(valuation.get("expected_amount_krw"))
        total_value = float(valuation.get("total_value_krw"))
    except (TypeError, ValueError) as exc:
        raise ValueError("현금흐름 시점 평가액과 예정금액을 확인하세요.") from exc
    if (
        not valuation_id or not policy_fingerprint or not recorded_at
        or len(expected_on) != 10
        or not math.isfinite(expected_amount) or expected_amount == 0
        or not math.isfinite(total_value) or total_value <= 0
        or valuation.get("data_source") != "toss_account_query"
    ):
        raise ValueError("현금흐름 시점 평가 기록의 필수값이 올바르지 않아요.")
    from toss import portfolio  # 평가 기록도 관찰과 같은 단일 무결성 구현을 쓴다.
    integrity = portfolio.verify_account_cash_flow_valuation_record(
        valuation,
        required=portfolio.account_cash_flow_valuation_integrity_required(
            valuation,
        ),
    )
    if not integrity["valid"]:
        raise ValueError(
            "현금흐름 시점 평가 레코드 무결성을 확인할 수 없어요: "
            + str(integrity["error"])
        )

    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        items = load(resolved_path)
        if max_entries is not None and len(items) >= max_entries:
            raise ValueError(
                f"현금흐름 시점 평가 {max_entries}건 저장 상한에 도달했어요. 기존 감사 기록은 "
                "자동 삭제하지 않습니다. JSON 전체를 내보낸 뒤 저장 정책을 확인하세요."
            )
        if any(
            isinstance(item, dict)
            and str(item.get("valuation_id") or "") == valuation_id
            for item in items
        ):
            raise ValueError("같은 현금흐름 시점 평가 기록이 이미 있어요.")
        # 같은 예정 흐름을 다시 평가할 수 있다. 기존 기록은 감사 이력으로 보존하고
        # 연결 시 가장 최근 서버 평가만 사용한다.
        items.append(valuation)
        save(items, resolved_path)
        return items
