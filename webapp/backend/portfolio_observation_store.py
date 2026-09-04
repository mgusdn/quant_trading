"""실계좌 포트폴리오 파일럿 관찰 로컬 저장 — data/portfolio_observations.json.

외부 입·출금과 계좌 평가액은 재생성할 수 없는 민감한 개인 데이터다.
private_json_store를 통해 소유자 전용 권한(0600)으로 원자적 저장한다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from private_json_store import read_private_json, write_private_json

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
    max_entries: int = 600,
) -> list[dict[str, Any]]:
    """관찰을 추가한다. 같은 정책·같은 달은 한 번만 허용한다.

    입·출금 확인 내용이 포함되므로 나중 스냅샷으로 묵음 덮어쓰지
    않는다. 정책이 바뀌면 같은 달에도 새 기준점을 기록할 수 있다.
    """
    if max_entries < 2:
        raise ValueError("max_entries는 2 이상이어야 해요.")
    policy_fingerprint = str(observation.get("policy_fingerprint") or "").strip()
    recorded_month = str(observation.get("recorded_at") or "")[:7]
    if not policy_fingerprint or len(recorded_month) != 7:
        raise ValueError("관찰의 정책 지문과 기록 시각이 필요해요.")
    items = load(path)
    if any(
        str(item.get("policy_fingerprint") or "") == policy_fingerprint
        and str(item.get("recorded_at") or "")[:7] == recorded_month
        for item in items
    ):
        raise ValueError("같은 운용정책의 관찰은 한 달에 한 번만 기록할 수 있어요.")
    items.append(observation)
    if len(items) > max_entries:
        items = items[-max_entries:]
    save(items, path)
    return items
