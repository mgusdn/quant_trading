"""개인 맞춤 포트폴리오 프로필 로컬 저장소.

설문과 사용자 자산군 분류에는 개인 재무 정보가 포함되므로 data/ 아래의 git 제외 파일에
보관한다. 프로필 하나만 쓰는 로컬 전용 앱이라 단일 JSON 객체로 충분하다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_profile.json"
REQUIRED_ADHERENCE_CHECKS = (
    "no_impulse_trades",
    "protected_funds_untouched",
    "allocation_based_decisions",
)


def load(path: Path | str = DEFAULT_PATH) -> dict[str, Any] | None:
    path = Path(path)
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("저장된 포트폴리오 프로필 형식이 올바르지 않아요.")
    return value


def save(profile: dict[str, Any], path: Path | str = DEFAULT_PATH) -> dict[str, Any]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return profile


def mark_reviewed(
    reviewed_at: str,
    path: Path | str = DEFAULT_PATH,
    adherence: dict[str, bool] | None = None,
    policy_fingerprint: str | None = None,
    baseline_only: bool = False,
) -> dict[str, Any]:
    profile = load(path)
    if profile is None:
        raise ValueError("먼저 투자 프로필을 저장하세요.")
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
    history = [
        row for row in profile.get("review_history", [])
        if str(row.get("reviewed_at")) != reviewed_at
    ]
    history.append(record)
    profile["review_history"] = history[-40:]
    profile["last_reviewed_at"] = reviewed_at
    return save(profile, path)
