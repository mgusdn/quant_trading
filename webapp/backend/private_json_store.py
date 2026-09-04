"""로컬 사용자 JSON을 소유자 전용 권한으로 원자적으로 저장한다."""
from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


PRIVATE_FILE_MODE = 0o600
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}


def _thread_lock_for(path: Path) -> threading.RLock:
    key = str(path.absolute())
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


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


@contextmanager
def private_json_lock(path: Path | str) -> Iterator[None]:
    """한 JSON의 읽기·수정·쓰기를 프로세스 사이에서도 직렬화한다.

    대상 파일은 원자 교체되므로 그 inode 자체를 잠그지 않고, 같은 디렉터리의
    고정 sidecar 파일을 잠근다. lock 파일은 경쟁 중 inode가 갈라지지 않도록
    정상 종료 뒤에도 유지하며 민감 데이터와 같은 0600 권한을 적용한다.
    """
    resolved_path = Path(path)
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = resolved_path.parent / f".{resolved_path.name}.lock"
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    thread_lock = _thread_lock_for(lock_path)
    with thread_lock:
        descriptor = os.open(lock_path, flags, PRIVATE_FILE_MODE)
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError(f"로컬 저장 잠금 경로가 일반 파일이 아니에요: {lock_path}")
            os.fchmod(descriptor, PRIVATE_FILE_MODE)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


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
        directory_descriptor = os.open(resolved_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)
        raise
