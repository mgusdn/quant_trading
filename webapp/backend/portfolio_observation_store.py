"""실계좌 포트폴리오 파일럿 관찰 로컬 저장 — data/portfolio_observations.json.

외부 입·출금과 계좌 평가액은 재생성할 수 없는 민감한 개인 데이터다.
private_json_store를 통해 소유자 전용 권한(0600), 원자 교체, 프로세스 간
쓰기 잠금으로 저장한다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from private_json_store import private_json_lock, read_private_json, write_private_json
from toss import portfolio

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_observations.json"


def _missing_metadata() -> dict[str, Any]:
    return {
        "status": "missing",
        "schema_version": portfolio.ACCOUNT_OBSERVATION_FILE_SCHEMA_VERSION,
        "record_integrity_version": (
            portfolio.ACCOUNT_OBSERVATION_FILE_INTEGRITY_VERSION
        ),
        "data_source": portfolio.ACCOUNT_OBSERVATION_FILE_DATA_SOURCE,
        "record_count": 0,
        "observations_sha256": None,
        "record_sha256": None,
    }


def _record_integrity_required(observation: dict[str, Any]) -> bool:
    return bool(
        str(observation.get("policy_fingerprint") or "").startswith(
            f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
        )
        or observation.get("schema_version")
        == portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION
        or observation.get("record_integrity_version")
        == portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION
    )


def _verify_protected_records(items: list[dict[str, Any]]) -> None:
    for index, item in enumerate(items):
        verification = portfolio.verify_account_observation_record(
            item, required=_record_integrity_required(item),
        )
        if not verification["valid"]:
            raise ValueError(
                f"실계좌 관찰 {index + 1}번 레코드 무결성을 확인할 수 없어요: "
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
                "현재 실계좌 파일럿 관찰이 전체 파일 봉인 없이 저장돼 있어요. "
                "이 기록으로 금액 판단을 계속할 수 없어요."
            )
        if any(not isinstance(item, dict) for item in value):
            raise ValueError("기존 포트폴리오 관찰 파일 형식이 올바르지 않아요.")
        _verify_protected_records(value)
        # p32 이전 목록은 현재 큰 비중 준비도에 포함되지 않는 감사 이력으로만 읽고,
        # 다음 정상 쓰기 때 전체 파일 봉인 형식으로 옮긴다.
        return value, {
            "status": "legacy_audit_only",
            "schema_version": None,
            "record_integrity_version": None,
            "data_source": None,
            "record_count": len(value),
            "observations_sha256": portfolio.account_observations_fingerprint(value),
            "record_sha256": None,
        }
    verification = portfolio.verify_account_observation_file(value)
    if not verification["valid"]:
        raise ValueError(
            "포트폴리오 관찰 파일 전체 무결성을 확인할 수 없어요: "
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
        "observations_sha256": value["observations_sha256"],
        "record_sha256": value["record_sha256"],
    }


def load_with_metadata(
    path: Path | str = DEFAULT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """같은 원자 스냅샷에서 관찰 목록과 저장 파일 봉인 상태를 읽는다."""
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
    """한 관찰 목록을 저장했을 때의 결정적 봉인 메타데이터를 반환한다."""
    sealed = portfolio.seal_account_observation_file(items)
    return {
        "status": "sealed",
        "schema_version": sealed["schema_version"],
        "record_integrity_version": sealed["record_integrity_version"],
        "data_source": sealed["data_source"],
        "record_count": sealed["record_count"],
        "observations_sha256": sealed["observations_sha256"],
        "record_sha256": sealed["record_sha256"],
    }


def _save_unlocked(items: list[dict[str, Any]], path: Path) -> None:
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("포트폴리오 관찰 목록 형식이 올바르지 않아요.")
    _verify_protected_records(items)
    sealed = portfolio.seal_account_observation_file(items)
    write_private_json(sealed, path)


def save(
    items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH,
) -> None:
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        _save_unlocked(items, resolved_path)


def append(
    observation: dict[str, Any], path: Path | str = DEFAULT_PATH,
    max_entries: int | None = None,
) -> list[dict[str, Any]]:
    """표준 관찰은 같은 정책·같은 달 한 번, 손실 체크포인트는 하루 한 번 허용한다.

    입·출금 확인 내용이 포함되므로 나중 스냅샷으로 묵음 덮어쓰지
    않는다. 정책이 바뀌면 같은 달에도 새 기준점을 기록할 수 있다.
    """
    if max_entries is not None and max_entries < 2:
        raise ValueError("max_entries는 2 이상이어야 해요.")
    policy_fingerprint = str(observation.get("policy_fingerprint") or "").strip()
    recorded_day = str(observation.get("recorded_at") or "")[:10]
    recorded_month = str(observation.get("recorded_at") or "")[:7]
    observation_role = str(observation.get("observation_role") or "monthly_observation")
    if not policy_fingerprint or len(recorded_day) != 10 or len(recorded_month) != 7:
        raise ValueError("관찰의 정책 지문과 기록 시각이 필요해요.")
    if observation_role not in {
        "initial_baseline", "monthly_observation", "restart_baseline", "loss_checkpoint",
    }:
        raise ValueError("관찰 역할이 올바르지 않아요.")
    integrity_required = _record_integrity_required(observation)
    integrity = portfolio.verify_account_observation_record(
        observation,
        required=integrity_required,
    )
    if not integrity["valid"]:
        raise ValueError(f"관찰 레코드 무결성을 확인할 수 없어요: {integrity['error']}")
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        items = load(resolved_path)
        if max_entries is not None and len(items) >= max_entries:
            raise ValueError(
                f"실계좌 관찰 {max_entries}건 저장 상한에 도달했어요. 기존 손실·감사 기록은 "
                "자동 삭제하지 않습니다. JSON 전체를 내보낸 뒤 저장 정책을 확인하세요."
            )
        if observation_role == "loss_checkpoint":
            if any(
                str(item.get("policy_fingerprint") or "") == policy_fingerprint
                and str(item.get("recorded_at") or "")[:10] == recorded_day
                for item in items
            ):
                raise ValueError("같은 운용정책의 손실 체크포인트는 하루에 한 번만 기록할 수 있어요.")
        elif any(
            str(item.get("policy_fingerprint") or "") == policy_fingerprint
            and str(item.get("recorded_at") or "")[:7] == recorded_month
            and str(item.get("observation_role") or "") != "loss_checkpoint"
            for item in items
        ):
            raise ValueError("같은 운용정책의 표준 관찰은 한 달에 한 번만 기록할 수 있어요.")
        items.append(observation)
        _save_unlocked(items, resolved_path)
        return items


def amend_external_cash_flows(
    recorded_at: str,
    policy_fingerprint: str,
    external_cash_flows: list[dict[str, Any]],
    reason: str,
    amended_at: str,
    path: Path | str = DEFAULT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """사용자 확인 입·출금만 정정하고 이전 값을 관찰 안에 보존한다.

    서버가 기록한 평가액·현재비중·목표비중은 건드리지 않는다. 원본을 조용히
    덮어쓰지 않도록 매 정정마다 직전 값과 사유를 `amendment_history`에 남긴다.
    """
    target_time = str(recorded_at or "").strip()
    target_policy = str(policy_fingerprint or "").strip()
    correction_reason = str(reason or "").strip()
    correction_time = str(amended_at or "").strip()
    if not target_time or not target_policy or not correction_reason or not correction_time:
        raise ValueError("정정 대상·정책 지문·사유·정정 시각이 필요해요.")
    if len(correction_reason) > 200:
        raise ValueError("정정 사유는 200자 이하여야 해요.")
    if not isinstance(external_cash_flows, list):
        raise ValueError("정정할 외부 입·출금 목록 형식이 올바르지 않아요.")

    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        items = load(resolved_path)
        matching_indexes = [
            index for index, item in enumerate(items)
            if isinstance(item, dict)
            and str(item.get("recorded_at") or "") == target_time
            and str(item.get("policy_fingerprint") or "") == target_policy
        ]
        if len(matching_indexes) != 1:
            raise ValueError("현재 관찰 정책에서 정정할 기록을 하나로 찾을 수 없어요.")
        index = matching_indexes[0]
        original = items[index]
        integrity_required = _record_integrity_required(original)
        original_integrity = portfolio.verify_account_observation_record(
            original,
            required=integrity_required,
        )
        if not original_integrity["valid"]:
            raise ValueError(
                "손상된 관찰은 입·출금 정정으로 체크섬을 덮어쓸 수 없어요: "
                + str(original_integrity["error"])
            )
        previous_flows = original.get("external_cash_flows") or []
        if not isinstance(previous_flows, list):
            raise ValueError("기존 외부 입·출금 목록 형식이 올바르지 않아요.")
        if previous_flows == external_cash_flows:
            raise ValueError("기존 기록과 다른 입·출금 내용을 입력하세요.")
        history = original.get("amendment_history") or []
        if not isinstance(history, list):
            raise ValueError("기존 정정 이력 형식이 올바르지 않아요.")
        if len(history) >= 20:
            raise ValueError("한 관찰의 정정 이력이 20회에 도달했어요. 원본을 별도로 확인하세요.")
        updated = {
            **original,
            "cash_flows_confirmed": True,
            "external_cash_flows": external_cash_flows,
            "amendment_history": [
                *history,
                {
                    "amended_at": correction_time,
                    "reason": correction_reason,
                    "previous_external_cash_flows": previous_flows,
                    "replacement_external_cash_flows": external_cash_flows,
                },
            ],
        }
        if original_integrity["required"]:
            updated["record_sha256"] = portfolio.account_observation_record_sha256(
                updated,
            )
        items[index] = updated
        _save_unlocked(items, resolved_path)
        return items, updated
