"""실계좌 포트폴리오 파일럿 관찰 로컬 저장 — data/portfolio_observations.json.

외부 입·출금과 계좌 평가액은 재생성할 수 없는 민감한 개인 데이터다.
private_json_store를 통해 소유자 전용 권한(0600), 원자 교체, 프로세스 간
쓰기 잠금으로 저장한다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from private_json_store import private_json_lock, read_private_json, write_private_json

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_observations.json"


def load(path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    resolved_path = Path(path)
    if not resolved_path.exists():
        return []
    value = read_private_json(resolved_path)
    if not isinstance(value, list):
        raise ValueError("포트폴리오 관찰 파일 형식이 올바르지 않아요.")
    return value


def save(
    items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH,
) -> None:
    write_private_json(items, Path(path))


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
    from toss import portfolio  # 로컬 앱의 단일 무결성 구현을 저장 경계에서도 사용한다.
    integrity_required = (
        policy_fingerprint.startswith(
            f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
        )
        or observation.get("schema_version")
        == portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION
        or observation.get("record_integrity_version")
        == portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION
    )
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
        save(items, resolved_path)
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
        from toss import portfolio  # 정상 정정 전에 기존 체크섬부터 검증한다.
        integrity_required = (
            target_policy.startswith(
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-"
            )
            or original.get("schema_version")
            == portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION
            or original.get("record_integrity_version")
            == portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION
        )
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
        save(items, resolved_path)
        return items, updated
