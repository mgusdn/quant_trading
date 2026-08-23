"""OAuth2 토큰 발급 + 자동 갱신 (Client Credentials Grant).

- POST /oauth2/token 으로 액세스 토큰 발급 (rate limit: 초당 5회)
- 토큰은 메모리에 캐시하고, 만료 10분 전에 자동 재발급
- 스레드 안전 (봇이 여러 스레드에서 API를 호출해도 안전)
"""
from __future__ import annotations

import threading
import time

import requests

from .config import BASE_URL, TOKEN_REFRESH_MARGIN_SEC, Credentials

TOKEN_URL = f"{BASE_URL}/oauth2/token"


class TokenManager:
    def __init__(self, creds: Credentials, session: requests.Session | None = None):
        self._creds = creds
        self._session = session or requests.Session()
        self._lock = threading.Lock()
        self._access_token: str | None = None
        self._expires_at: float = 0.0  # epoch seconds

    def get_token(self) -> str:
        """유효한 액세스 토큰을 반환한다. 필요하면 재발급."""
        with self._lock:
            if self._access_token and time.time() < self._expires_at:
                return self._access_token
            return self._issue_token()

    def invalidate(self) -> None:
        """401 응답을 받았을 때 강제로 토큰을 폐기한다."""
        with self._lock:
            self._access_token = None
            self._expires_at = 0.0

    # ── internal ──────────────────────────────────────────────
    def _issue_token(self) -> str:
        resp = self._session.post(
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "client_credentials",
                "client_id": self._creds.client_id,
                "client_secret": self._creds.client_secret,
            },
            timeout=10,
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"토큰 발급 실패 (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        body = resp.json()
        token = body.get("access_token")
        if not token:
            raise RuntimeError(f"토큰 응답에 access_token 이 없어요: {body}")

        expires_in = int(body.get("expires_in", 3600))  # 기본 1시간
        self._access_token = token
        # 만료 여유(기본 10분)를 빼고 캐시. expires_in이 짧으면 절반 지점에서 갱신.
        margin = min(TOKEN_REFRESH_MARGIN_SEC, expires_in // 2)
        self._expires_at = time.time() + expires_in - margin
        return token
