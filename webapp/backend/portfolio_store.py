"""개인 맞춤 포트폴리오 프로필 로컬 저장소.

설문과 사용자 자산군 분류에는 개인 재무 정보가 포함되므로 data/ 아래의 git 제외 파일에
보관한다. 프로필 하나만 쓰는 로컬 전용 앱이라 단일 JSON 객체로 충분하다.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from private_json_store import private_json_lock, read_private_json, write_private_json
from toss import portfolio


DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_profile.json"
REQUIRED_ADHERENCE_CHECKS = (
    "no_impulse_trades",
    "protected_funds_untouched",
    "allocation_based_decisions",
)


def _verify_profile_record(
    profile: dict[str, Any], *, require_integrity: bool,
) -> None:
    required = (
        require_integrity
        or portfolio.profile_record_integrity_required(profile)
    )
    verification = portfolio.verify_profile_record(profile, required=required)
    if not verification["valid"]:
        raise ValueError(
            "저장된 포트폴리오 프로필의 무결성이 맞지 않아요. "
            + str(verification["error"])
        )


def _load_unlocked(
    path: Path, require_integrity: bool = True,
) -> dict[str, Any] | None:
    if not path.exists():
        return None
    value = read_private_json(path)
    if not isinstance(value, dict):
        raise ValueError("저장된 포트폴리오 프로필 형식이 올바르지 않아요.")
    _verify_profile_record(value, require_integrity=require_integrity)
    return value


def load(path: Path | str = DEFAULT_PATH) -> dict[str, Any] | None:
    return _load_unlocked(Path(path))


def load_for_replacement(path: Path | str = DEFAULT_PATH) -> dict[str, Any] | None:
    """미보호 기존 프로필은 재저장 화면에서만 읽되, 보호 형식 손상은 거부한다."""
    return _load_unlocked(Path(path), require_integrity=False)


def save(profile: dict[str, Any], path: Path | str = DEFAULT_PATH) -> dict[str, Any]:
    resolved_path = Path(path)
    if portfolio.profile_record_integrity_required(profile):
        _verify_profile_record(profile, require_integrity=True)
    sealed = portfolio.seal_profile_record(profile)
    with private_json_lock(resolved_path):
        write_private_json(sealed, resolved_path)
    return sealed


def update_profile(
    transform: Callable[[dict[str, Any]], dict[str, Any]],
    path: Path | str = DEFAULT_PATH,
) -> dict[str, Any]:
    """최신 프로필을 잠금 안에서 읽고 수정해 경쟁 요청의 필드 손실을 막는다."""
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        profile = _load_unlocked(resolved_path)
        if profile is None:
            raise ValueError("먼저 투자 프로필을 저장하세요.")
        updated = transform(dict(profile))
        if not isinstance(updated, dict):
            raise ValueError("수정된 포트폴리오 프로필 형식이 올바르지 않아요.")
        sealed = portfolio.seal_profile_record(updated)
        write_private_json(sealed, resolved_path)
        return sealed


def replace_preserving_operational_state(
    profile: dict[str, Any], path: Path | str = DEFAULT_PATH,
) -> dict[str, Any]:
    """설문을 교체하되 같은 순간에 기록된 점검·증거 개정 상태는 보존한다."""
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        previous = _load_unlocked(resolved_path, require_integrity=False)
        updated = dict(profile)
        if previous:
            updated["evidence_revision"] = previous.get("evidence_revision", 0)
            if previous.get("last_reviewed_at"):
                updated["last_reviewed_at"] = previous["last_reviewed_at"]
            if previous.get("review_history"):
                updated["review_history"] = previous["review_history"]
        sealed = portfolio.seal_profile_record(updated)
        write_private_json(sealed, resolved_path)
        return sealed


def apply_review(
    profile: dict[str, Any],
    reviewed_at: str,
    *,
    adherence: dict[str, bool] | None = None,
    policy_fingerprint: str | None = None,
    baseline_only: bool = False,
) -> dict[str, Any]:
    """이미 잠긴 최신 프로필에 검증된 분기 점검 한 건을 적용한다."""
    updated = dict(profile)
    if not isinstance(adherence, dict) or set(adherence) != set(REQUIRED_ADHERENCE_CHECKS):
        raise ValueError("분기 점검의 세 가지 운용 규칙을 모두 명시적으로 확인해야 해요.")
    if any(type(adherence[key]) is not bool for key in REQUIRED_ADHERENCE_CHECKS):
        raise ValueError("분기 점검 결과는 true 또는 false 값이어야 해요.")
    checks = {key: adherence[key] for key in REQUIRED_ADHERENCE_CHECKS}
    record = {
        "reviewed_at": reviewed_at,
        **checks,
        "rules_followed": False if baseline_only else all(checks.values()),
        "baseline_only": bool(baseline_only),
    }
    if baseline_only and policy_fingerprint is None:
        raise ValueError("정책 시작 기준점에는 운용정책 식별자가 필요해요.")
    if baseline_only and not all(checks.values()):
        raise ValueError("정책 시작 기준점은 세 가지 운용 규칙을 모두 확인해야 저장할 수 있어요.")
    if policy_fingerprint is not None:
        normalized_fingerprint = str(policy_fingerprint).strip()
        if not normalized_fingerprint:
            raise ValueError("운용정책 식별자가 비어 있어요.")
        record["policy_fingerprint"] = normalized_fingerprint
    raw_history = updated.get("review_history", [])
    if not isinstance(raw_history, list) or any(not isinstance(row, dict) for row in raw_history):
        raise ValueError("저장된 분기 점검 이력 형식이 올바르지 않아요.")
    for row in raw_history:
        required = portfolio.operating_review_integrity_required(row)
        verification = portfolio.verify_operating_review_record(
            row, required=required,
        )
        if not verification["valid"]:
            raise ValueError(
                "저장된 분기 점검 기록의 무결성이 맞지 않아 새 점검을 추가하지 않아요. "
                + str(verification["error"])
            )
    if policy_fingerprint is not None:
        record.update({
            "schema_version": portfolio.OPERATING_REVIEW_SCHEMA_VERSION,
            "record_integrity_version": portfolio.OPERATING_REVIEW_INTEGRITY_VERSION,
            "data_source": "portfolio_review_endpoint",
        })
        record["record_sha256"] = portfolio.operating_review_record_sha256(record)
        verification = portfolio.verify_operating_review_record(
            record, required=True,
        )
        if not verification["valid"]:
            raise ValueError(str(verification["error"]))
    history = [
        row for row in raw_history
        if str(row.get("reviewed_at")) != reviewed_at
    ]
    history.append(record)
    updated["review_history"] = history[-40:]
    updated["last_reviewed_at"] = reviewed_at
    return updated


def mark_reviewed(
    reviewed_at: str,
    path: Path | str = DEFAULT_PATH,
    adherence: dict[str, bool] | None = None,
    policy_fingerprint: str | None = None,
    baseline_only: bool = False,
) -> dict[str, Any]:
    return update_profile(
        lambda profile: apply_review(
            profile,
            reviewed_at,
            adherence=adherence,
            policy_fingerprint=policy_fingerprint,
            baseline_only=baseline_only,
        ),
        path,
    )
