"""사용자가 확인한 월별 총수익률 자료를 로컬 JSON으로 보관한다."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from private_json_store import private_json_lock, read_private_json, write_private_json
from toss import portfolio


DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "portfolio_evidence.json"


def load(path: Path | str = DEFAULT_PATH) -> dict[str, Any] | None:
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        if not resolved_path.exists():
            return None
        value = read_private_json(resolved_path)
        if not isinstance(value, dict) or not isinstance(value.get("rows"), list):
            raise ValueError("저장된 포트폴리오 총수익 증거 형식이 올바르지 않아요.")
        return value


def save(evidence: dict[str, Any], path: Path | str = DEFAULT_PATH) -> dict[str, Any]:
    resolved_path = Path(path)
    required = portfolio.total_return_evidence_record_integrity_required(evidence)
    verification = portfolio.verify_total_return_evidence_record(
        evidence, required=required,
    )
    if not verification["valid"]:
        raise ValueError(
            "총수익 증거 레코드의 무결성이 맞지 않아 저장하지 않아요. "
            + str(verification["error"])
        )
    with private_json_lock(resolved_path):
        write_private_json(evidence, resolved_path)
    return evidence


def clear(path: Path | str = DEFAULT_PATH) -> bool:
    resolved_path = Path(path)
    with private_json_lock(resolved_path):
        if not resolved_path.exists():
            return False
        resolved_path.unlink()
        directory_descriptor = os.open(resolved_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
        return True
