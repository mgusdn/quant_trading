"""사용자가 확인한 월별 총수익률 자료를 로컬 JSON으로 보관한다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_evidence.json"


def load(path: Path | str = DEFAULT_PATH) -> dict[str, Any] | None:
    path = Path(path)
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("rows"), list):
        raise ValueError("저장된 포트폴리오 총수익 증거 형식이 올바르지 않아요.")
    return value


def save(evidence: dict[str, Any], path: Path | str = DEFAULT_PATH) -> dict[str, Any]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    return evidence


def clear(path: Path | str = DEFAULT_PATH) -> bool:
    path = Path(path)
    if not path.exists():
        return False
    path.unlink()
    return True
