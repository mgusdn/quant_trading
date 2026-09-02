"""계좌 스냅샷 히스토리 로컬 저장 — data/account_history.json.

사용자의 개인 데이터라 git 에는 올리지 않는다(.gitignore 참고). 재발급 가능한
data/cache/ 와 달리 재생성이 안 되는 실제 사용자 상태라서 별도 파일로 둔다.
watchlist_store.py 와 같은 패턴: 파일 하나에 리스트를 통째로 읽고 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "account_history.json"


def load(path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save(items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def append(
    snapshot: dict[str, Any], path: Path | str = DEFAULT_PATH, max_entries: int = 3650,
) -> list[dict[str, Any]]:
    """스냅샷을 추가하고 저장한다. max_entries 를 넘으면 오래된 것부터 버려서 파일이 무한정
    커지지 않게 한다(하루 1번 기록 기준 약 10년치)."""
    items = load(path)
    items.append(snapshot)
    if len(items) > max_entries:
        items = items[-max_entries:]
    save(items, path)
    return items
