"""토스증권 Open API 설정.

.env 파일(또는 환경변수)에서 인증 정보를 읽어온다.
필요한 값:
    TOSS_CLIENT_ID      토스증권 웹 → 설정 → Open API 에서 발급
    TOSS_CLIENT_SECRET  위와 동일
    TOSS_ACCOUNT_SEQ    (선택) 계좌·주문 API용 계좌 번호. 1단계에서는 불필요.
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
