"""토스증권 Open API 설정.

.env 파일(또는 환경변수)에서 인증 정보를 읽어온다.
필요한 값:
    TOSS_CLIENT_ID           토스증권 웹 → 설정 → Open API 에서 발급
    TOSS_CLIENT_SECRET       위와 동일
    TOSS_ACCOUNT_SEQ         (선택) 계좌·주문 API용 계좌 번호. 1단계에서는 불필요.
    TOSS_TELEGRAM_BOT_TOKEN  (선택) 텔레그램 알림용 봇 토큰. 없으면 알림 기능만 조용히 꺼짐.
    TOSS_TELEGRAM_CHAT_ID    (선택) 텔레그램 알림을 받을 챗 ID.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://openapi.tossinvest.com"
WS_URL = "wss://openapi-ws.tossinvest.com/ws/v1"

# 토큰 유효기간은 약 1시간. 만료 전 여유를 두고 갱신한다.
TOKEN_REFRESH_MARGIN_SEC = 600  # 만료 10분 전 갱신

# 4단계: 수동 확인 매매 시 1회 매수 고정 금액 (포지션 사이징)
TRADE_AMOUNT_KRW = int(os.getenv("TRADE_AMOUNT_KRW", "100000"))  # 국내 종목 매수 시 원화 기준
TRADE_AMOUNT_USD = float(os.getenv("TRADE_AMOUNT_USD", "70"))    # 미국 종목 매수 시 달러 기준


@dataclass(frozen=True)
class Credentials:
    client_id: str
    client_secret: str
    account_seq: str | None = None


def load_credentials() -> Credentials:
    client_id = os.getenv("TOSS_CLIENT_ID", "").strip()
    client_secret = os.getenv("TOSS_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError(
            "TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 설정되지 않았어요.\n"
            ".env.example 을 .env 로 복사한 뒤 발급받은 키를 넣어주세요."
        )
    return Credentials(
        client_id=client_id,
        client_secret=client_secret,
        account_seq=os.getenv("TOSS_ACCOUNT_SEQ") or None,
    )


@dataclass(frozen=True)
class TelegramConfig:
    bot_token: str
    chat_id: str


def load_telegram_config() -> TelegramConfig | None:
    """텔레그램 알림 설정(선택 사항)을 읽어온다.

    TOSS_TELEGRAM_BOT_TOKEN / TOSS_TELEGRAM_CHAT_ID 는 필수 인증 정보가 아니라 알림
    기능을 켜고 싶을 때만 넣는 선택 설정이라, load_credentials() 와 달리 없어도
    RuntimeError 를 내지 않고 None 을 반환한다.
    """
    bot_token = os.getenv("TOSS_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TOSS_TELEGRAM_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        return None
    return TelegramConfig(bot_token=bot_token, chat_id=chat_id)
