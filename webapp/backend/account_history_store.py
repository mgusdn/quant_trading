"""계좌 스냅샷 히스토리 로컬 저장 — data/account_history.json.

사용자의 개인 데이터라 git 에는 올리지 않는다(.gitignore 참고). 재발급 가능한
data/cache/ 와 달리 재생성이 안 되는 실제 사용자 상태라서 별도 파일로 둔다.
watchlist_store.py 와 같은 패턴: 파일 하나에 리스트를 통째로 읽고 쓴다.

스냅샷 딕셔너리는 스키마를 강제하지 않는다(app.py 가 만드는 그대로 저장). 현재 필드:
    timestamp, market_value_krw, market_value_usd, profit_loss_rate,
    market_value_krw_converted (선택 — market_value_usd 를 그날의 환율로 원화 환산한
    값. 환율 조회가 실패하면 None. 과거에 기록된 스냅샷에는 이 키 자체가 없을 수 있으니
    읽는 쪽은 항상 .get() 으로 접근할 것)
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
    커지지 않게 한다(하루 1번 기록 기준 약 10년치).

    가장 최근 항목이 오늘(timestamp 앞 10자 "YYYY-MM-DD" 기준)과 같은 날짜면 새로 추가하지
    않고 그 항목을 덮어쓴다 — 웹 콘솔이 새로고침할 때마다(하루에도 여러 번) 이 함수를 부르므로,
    그대로 매번 추가하면 "하루 1번" 가정이 깨져서 max_entries 가 실제로는 몇 달치밖에 못
    버틴다.
    """
    items = load(path)
    today = str(snapshot.get("timestamp", ""))[:10]
    if items and str(items[-1].get("timestamp", ""))[:10] == today:
        items[-1] = snapshot
    else:
        items.append(snapshot)
    if len(items) > max_entries:
        items = items[-max_entries:]
    save(items, path)
    return items
