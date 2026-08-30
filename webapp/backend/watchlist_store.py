"""관심종목 리스트 로컬 저장 — data/watchlist.json.

사용자의 개인 데이터라 git 에는 올리지 않는다(.gitignore 참고). 재발급 가능한
data/cache/ 와 달리 재생성이 안 되는 실제 사용자 상태라서 별도 파일로 둔다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "watchlist.json"


def load(path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save(items: list[dict[str, Any]], path: Path | str = DEFAULT_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def add(item: dict[str, Any], path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    """symbol 이 이미 있으면 조용히 무시(중복 추가 안 함)."""
    items = load(path)
    if any(i.get("symbol") == item.get("symbol") for i in items):
        return items
    items.append(item)
    save(items, path)
    return items


def remove(symbol: str, path: Path | str = DEFAULT_PATH) -> list[dict[str, Any]]:
    items = [i for i in load(path) if i.get("symbol") != symbol]
    save(items, path)
    return items
