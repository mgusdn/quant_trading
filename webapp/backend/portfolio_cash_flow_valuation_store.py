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
from toss import portfolio

DEFAULT_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "portfolio_cash_flow_valuations.json"
)


def _missing_metadata() -> dict[str, Any]:
    return {
        "status": "missing",
        "schema_version": portfolio.ACCOUNT_CASH_FLOW_VALUATION_FILE_SCHEMA_VERSION,
        "record_integrity_version": (
            portfolio.ACCOUNT_CASH_FLOW_VALUATION_FILE_INTEGRITY_VERSION
        ),
        "data_source": portfolio.ACCOUNT_CASH_FLOW_VALUATION_FILE_DATA_SOURCE,
        "record_count": 0,
        "valuations_sha256": None,
        "record_sha256": None,
    }


def _record_integrity_required(valuation: dict[str, Any]) -> bool:
    return portfolio.account_cash_flow_valuation_integrity_required(valuation)


def _verify_protected_records(items: list[dict[str, Any]]) -> None:
    for index, item in enumerate(items):
        verification = portfolio.verify_account_cash_flow_valuation_record(
            item, required=_record_integrity_required(item),
        )
        if not verification["valid"]:
            raise ValueError(
                f"현금흐름 시점 평가 {index + 1}번 레코드 무결성을 확인할 수 없어요: "
                + str(verification["error"])
            )


def _decode(value: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if isinstance(value, list):
        if any(
            isinstance(item, dict)
            and str(item.get("policy_fingerprint") or "").startswith(
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
            )
            for item in value
        ):
            raise ValueError(
                "현재 정책의 현금흐름 시점 평가가 전체 파일 봉인 없이 "
                "저장돼 있어요. 이 기록으로 금액 판단을 계속할 수 없어요."
            )
        if any(not isinstance(item, dict) for item in value):
            raise ValueError(
                "기존 현금흐름 시점 평가 파일 형식이 올바르지 않아요."
            )
        _verify_protected_records(value)
        # p33 이전 목록은 현재 파일럿에 합쳐지 않는 감사 이력으로만
        # 읽고, 다음 정상 쓰기 때 순서와 원문을 그대로 봉인한다.
        return value, {
            "status": "legacy_audit_only",
            "schema_version": None,
            "record_integrity_version": None,
            "data_source": None,
            "record_count": len(value),
            "valuations_sha256": (
                portfolio.account_cash_flow_valuations_fingerprint(value)
            ),
            "record_sha256": None,
        }
    verification = portfolio.verify_account_cash_flow_valuation_file(value)
    if not verification["valid"]:
        raise ValueError(
            "현금흐름 시점 평가 파일 전체 무결성을 확인할 수 없어요: "
            + str(verification["error"])
        )
    items = verification["items"]
    _verify_protected_records(items)
    return items, {
        "status": "sealed",
        "schema_version": value["schema_version"],
        "record_integrity_version": value["record_integrity_version"],
        "data_source": value["data_source"],
        "record_count": value["record_count"],
        "valuations_sha256": value["valuations_sha256"],
        "record_sha256": value["record_sha256"],
    }


def load_with_metadata(
    path: Path | str = DEFAULT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """같은 원자 스냅샷에서 평가 목록과 저장 파일 봉인 상태를 읽는다."""
    resolved_path = Path(path)
    if not resolved_path.exists():
        return [], _missing_metadata()
    return _decode(read_private_json(resolved_path))


def load(path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    items, _ = load_with_metadata(path)
    return items


def metadata(path: Path | str = DEFAULT_PATH) -> dict[str, Any]:
    """현재 저장 파일의 봉인 상태와 전체 목록 지문을 반환한다."""
    _, store_metadata = load_with_metadata(path)
    return store_metadata


def sealed_metadata(items: list[dict[str, Any]]) -> dict[str, Any]:
    """한 평가 목록을 저장했을 때의 결정적 봉인 메타데이터를 반환한다."""
    sealed = portfolio.seal_account_cash_flow_valuation_file(items)
    return {
        "status": "sealed",
        "schema_version": sealed["schema_version"],
        "record_integrity_version": sealed["record_integrity_version"],
        "data_source": sealed["data_source"],
        "record_count": sealed["record_count"],
        "valuations_sha256": sealed["valuations_sha256"],
        "record_sha256": sealed["record_sha256"],
    }


def _save_unlocked(items: list[dict[str, Any]], path: Path) -> None:
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("현금흐름 시점 평가 목록 형식이 올바르지 않아요.")
    _verify_protected_records(items)
    sealed = portfolio.seal_account_cash_flow_valuation_file(items)
    write_private_json(sealed, path)


def save(
    items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH,
) -> None:
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        _save_unlocked(items, resolved_path)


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
        _save_unlocked(items, resolved_path)
        return items
