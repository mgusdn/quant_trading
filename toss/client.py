"""토스증권 Open API HTTP 클라이언트.

- Authorization 헤더 자동 첨부
- 401 → 토큰 재발급 후 1회 재시도
- 429 → Retry-After 헤더만큼 대기 후 재시도 (지수 백오프 병행)
- 5xx/네트워크 오류 → 지수 백오프 재시도
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any

import requests

from .auth import TokenManager
from .config import BASE_URL, Credentials, load_credentials

log = logging.getLogger("toss")

LIVE_TRADING_ENV = "TOSS_LIVE_TRADING"
LIVE_TRADING_CONFIRMATION = "I_UNDERSTAND_THIS_USES_REAL_MONEY"
ORDER_MUTATION_PREFIXES = ("/api/v1/orders", "/api/v1/conditional-orders")


class TossApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class TossClient:
    def __init__(
        self,
        creds: Credentials | None = None,
        max_retries: int = 3,
        timeout: float = 10.0,
    ):
        self.creds = creds or load_credentials()
        self.session = requests.Session()
        self.tokens = TokenManager(self.creds, self.session)
        self.max_retries = max_retries
        self.timeout = timeout

    # ── public ────────────────────────────────────────────────
    def get(self, path: str, params: dict[str, Any] | None = None,
            account: bool = False) -> Any:
        return self._request("GET", path, params=params, account=account)

    def post(self, path: str, json: dict[str, Any] | None = None,
             account: bool = False, allow_order_mutation: bool = False) -> Any:
        return self._request(
            "POST", path, json=json, account=account,
            allow_order_mutation=allow_order_mutation,
        )

    # ── internal ──────────────────────────────────────────────
    def _request(self, method: str, path: str, *, params=None, json=None,
                 account: bool = False, allow_order_mutation: bool = False) -> Any:
        is_order_mutation = (
            method.upper() != "GET"
            and path.startswith(ORDER_MUTATION_PREFIXES)
        )
        if is_order_mutation and not (
            allow_order_mutation
            and os.getenv(LIVE_TRADING_ENV) == LIVE_TRADING_CONFIRMATION
        ):
            raise RuntimeError(
                "실거래 주문 변경이 차단되어 있어요. 명시적 사용자 확인과 "
                f"{LIVE_TRADING_ENV} 안전 해제가 모두 필요합니다."
            )

        url = f"{BASE_URL}{path}"
        retried_auth = False
        retry_limit = 0 if is_order_mutation else self.max_retries

        for attempt in range(retry_limit + 1):
            headers = {"Authorization": f"Bearer {self.tokens.get_token()}"}
            if account:
                if not self.creds.account_seq:
                    raise RuntimeError(
                        "이 API는 계좌 지정이 필요해요. .env 에 TOSS_ACCOUNT_SEQ 를 설정하세요."
                    )
                headers["X-Tossinvest-Account"] = self.creds.account_seq

            try:
                resp = self.session.request(
                    method, url, params=params, json=json,
                    headers=headers, timeout=self.timeout,
                )
            except requests.RequestException as e:
                if attempt >= retry_limit:
                    raise
                wait = 2 ** attempt
                log.warning("네트워크 오류(%s) → %ds 후 재시도", e, wait)
                time.sleep(wait)
                continue

            # 성공
            if 200 <= resp.status_code < 300:
                return resp.json() if resp.content else None

            # 토큰 만료 → 1회만 재발급 후 즉시 재시도
            if resp.status_code == 401 and not retried_auth:
                log.info("401 응답 → 토큰 재발급 후 재시도")
                self.tokens.invalidate()
                retried_auth = True
                continue

            # rate limit → Retry-After 만큼 대기
            if resp.status_code == 429 and attempt < retry_limit:
                wait = float(resp.headers.get("Retry-After", 2 ** attempt))
                log.warning("429 rate limit → %.1fs 대기", wait)
                time.sleep(wait)
                continue

            # 일시적 서버 오류 → 백오프 재시도
            if resp.status_code >= 500 and attempt < retry_limit:
                wait = 2 ** attempt
                log.warning("HTTP %d → %ds 후 재시도", resp.status_code, wait)
                time.sleep(wait)
                continue

            raise TossApiError(resp.status_code, resp.text[:500])

        raise TossApiError(-1, "재시도 한도 초과")
