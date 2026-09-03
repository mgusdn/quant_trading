"""텔레그램 알림 — 신호/체결/손절 알림을 봇 메시지로 보낸다.

외부 패키지 없이 표준 라이브러리(urllib.request)만 사용한다. 토큰/챗ID가 .env에
없으면 조용히 비활성화(알림 기능이 없어도 봇의 나머지 기능은 정상 동작해야 함).

.env 에서 읽는 값(선택 설정 — 둘 다 있어야 활성화됨):
    TOSS_TELEGRAM_BOT_TOKEN  @BotFather 로 발급받은 봇 토큰
    TOSS_TELEGRAM_CHAT_ID    알림을 받을 챗 ID (본인 계정 또는 그룹)
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from .config import load_telegram_config

log = logging.getLogger("toss.telegram")

API_BASE = "https://api.telegram.org"


def is_configured() -> bool:
    """TOSS_TELEGRAM_BOT_TOKEN / TOSS_TELEGRAM_CHAT_ID 가 .env에 설정돼 있는지."""
    return load_telegram_config() is not None


def send_message(text: str, *, timeout: float = 5.0) -> bool:
    """텔레그램으로 메시지를 보낸다.

    설정 안 돼있으면 즉시 False(조용히 스킵, 네트워크 호출 자체를 안 함). 전송 실패해도
    예외를 올리지 않고 로그만 남기고 False 반환 — 알림 실패가 매매 흐름을 막으면 안 된다.
    """
    cfg = load_telegram_config()
    if cfg is None:
        return False

    url = f"{API_BASE}/bot{cfg.bot_token}/sendMessage"
    payload = json.dumps({"chat_id": cfg.chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                log.warning("텔레그램 알림 전송 실패: HTTP %s", resp.status)
                return False
        return True
    except urllib.error.URLError as e:
        log.warning("텔레그램 알림 전송 실패(네트워크 오류): %s", e)
        return False
    except Exception as e:  # noqa: BLE001 — 알림 실패가 매매 흐름을 막으면 안 된다.
        log.warning("텔레그램 알림 전송 실패: %s", e)
        return False
