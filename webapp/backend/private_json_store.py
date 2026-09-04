"""로컬 사용자 JSON을 소유자 전용 권한으로 원자적으로 저장한다."""
from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any


PRIVATE_FILE_MODE = 0o600


def _ensure_private_regular_file(path: Path) -> None:
    """심볼릭 따라가기를 거부하고 기존 파일도 소유자 전용으로 보정한다."""
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"로컬 저장 경로가 일반 파일이 아니에요: {path}")
    if stat.S_IMODE(metadata.st_mode) != PRIVATE_FILE_MODE:
        path.chmod(PRIVATE_FILE_MODE)


def read_private_json(path: Path | str) -> Any:
    """JSON을 읽기 전에 파일 유형과 권한을 확인한다."""
    resolved_path = Path(path)
    _ensure_private_regular_file(resolved_path)
    return json.loads(resolved_path.read_text(encoding="utf-8"))


def write_private_json(value: Any, path: Path | str) -> None:
    """완전한 JSON을 임시 파일에 먼저 기록한 뒤 원자적으로 교체한다."""
    resolved_path = Path(path)
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=resolved_path.parent,
        prefix=f".{resolved_path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        os.fchmod(descriptor, PRIVATE_FILE_MODE)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, resolved_path)
        _ensure_private_regular_file(resolved_path)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)
        raise
