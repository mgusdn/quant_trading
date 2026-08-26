"""5단계: WebSocket 실시간 체결·호가 스트림.

wss://openapi-ws.tossinvest.com/ws/v1

- 연결 시 REST 와 같은 액세스 토큰을 `Authorization: Bearer {token}` 헤더로 보낸다.
- 구독은 **선언형**이다 — 보낸 배열이 곧 "현재 구독 전체"를 대체한다. 그래서 이 클라이언트는
  내부에 현재 구독 상태를 들고 있다가, subscribe()/unsubscribe() 로 바뀔 때마다 전체 목록을
  다시 전송한다(부분 추가/삭제 API 가 없다).
- 채널: `trade:kr` `trade:us` `orderbook:kr` `orderbook:us` `personal:order`
- 계정당 동시 연결 최대 2개, 구독 선언은 초당 5회까지.
- 연결 유지: 문서상 "클라이언트 수신이 180초 없으면 서버가 끊는다 → 60초 간격 PING" 인데,
  애플리케이션 레벨 PING 의 정확한 요청 형식은 문서에 없다. 임의로 지어낸 JSON 을 보내면
  오히려 `wrong-format` 에러를 유발할 수 있어서, 대신 `websockets` 라이브러리의 프로토콜
  레벨 ping(기본 20초 간격)에 맡긴다 — 180초 요건을 충분히 만족하고 표준 WebSocket
  keepalive라 서버가 이해하지 못할 위험이 없다.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

import websockets

from .client import TossClient
from .config import WS_URL

log = logging.getLogger("toss.ws")

OnMessage = Callable[[dict[str, Any]], "Awaitable[None] | None"]


class TossStream:
    """실시간 체결/호가/내 주문체결 스트림 클라이언트.

    사용 예:
        stream = TossStream(client, on_message=print)
        stream.subscribe("trade:kr", ["005930"])
        asyncio.run(stream.run())   # Ctrl+C 로 멈출 때까지 블록, 끊기면 자동 재연결
    """

    def __init__(self, client: TossClient, on_message: OnMessage | None = None):
        self.client = client
        self.on_message = on_message
        self._subs: dict[str, set[str]] = {}
        self._ws: Any = None

    def subscribe(self, channel: str, codes: list[str]) -> None:
        """channel 예: "trade:kr", "orderbook:us", "personal:order"(codes 에 accountSeq)."""
        self._subs.setdefault(channel, set()).update(codes)

    def unsubscribe(self, channel: str, codes: list[str] | None = None) -> None:
        """codes 를 안 주면 그 채널 전체 구독 해제."""
        if channel not in self._subs:
            return
        if codes is None:
            del self._subs[channel]
        else:
            self._subs[channel].difference_update(codes)
            if not self._subs[channel]:
                del self._subs[channel]

    @property
    def subscriptions(self) -> dict[str, set[str]]:
        return {k: set(v) for k, v in self._subs.items()}

    def _payload(self) -> list[dict[str, Any]]:
        """서버에 보낼 "현재 구독 전체" 배열. 선언형이라 매번 전체를 다시 만든다."""
        return [{"type": ch, "codes": sorted(codes)}
                for ch, codes in self._subs.items() if codes]

    async def run(self, *, max_reconnects: int | None = None) -> None:
        """연결하고 메시지를 계속 받는다. 연결이 끊기면 websockets 라이브러리가 지수
        백오프로 자동 재연결한다 (async-for 이터레이터 패턴). stop() 이나 KeyboardInterrupt
        로 멈출 때까지 블록.

        ⚠️ 재연결 시 최초 연결 때 캡처한 토큰 헤더를 그대로 재사용한다. 토큰 유효기간(약 1시간)
        안에서만 자동 재연결이 온전히 동작하고, 그보다 오래 끊겨 있었다면 새로 run() 을 호출해
        토큰을 다시 발급받아야 한다 — 학습·검증용 5단계 기능이라 이 한계까지는 다루지 않는다.
        """
        if not self._subs:
            raise ValueError("subscribe() 로 최소 1개는 구독한 뒤 run() 을 호출하세요.")
        token = self.client.tokens.get_token()
        headers = {"Authorization": f"Bearer {token}"}

        attempts = 0
        async for ws in websockets.connect(WS_URL, additional_headers=headers):
            self._ws = ws
            attempts += 1
            try:
                await ws.send(json.dumps(self._payload()))
                async for raw in ws:
                    await self._dispatch(raw)
            except websockets.ConnectionClosed as e:
                log.warning("WebSocket 연결이 끊겼어요, 자동 재연결 시도: %s", e)
                if max_reconnects is not None and attempts >= max_reconnects:
                    break
                continue
        self._ws = None

    async def resubscribe(self) -> None:
        """현재 연결된 상태에서 구독 목록이 바뀐 뒤 다시 전체 목록을 전송한다."""
        if self._ws is None:
            raise RuntimeError("아직 연결되지 않았어요 — run() 이 실행 중이어야 해요.")
        await self._ws.send(json.dumps(self._payload()))

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def _dispatch(self, raw: str) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("JSON 파싱 실패: %r", raw[:200])
            return
        if data.get("type") == "error":
            err = data.get("error", {})
            log.error("서버 에러 응답: %s %s", err.get("code"), err.get("message"))
        if self.on_message is None:
            return
        result = self.on_message(data)
        if asyncio.iscoroutine(result):
            await result
