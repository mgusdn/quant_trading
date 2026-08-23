# 토스증권 Open API 사용법 정리

> 2026-08-22 기준 · 공식 문서(`openapi.tossinvest.com/openapi-docs`) 기반
> 실전 프로젝트: `toss_bot` (Python) — 이 문서의 내용은 대부분 실제 호출로 검증됨

---

## 0. 시작 전 체크리스트

| 순서 | 할 일 | 안 하면 생기는 일 |
|---|---|---|
| 1 | 토스증권 **PC 웹(WTS)** 로그인 → 설정 → Open API | — |
| 2 | `client_id` / `client_secret` 발급 (지문 승인) | — |
| 3 | **허용 IP 등록** (같은 화면 하단 "허용 IP 관리") | 403 `access_denied` / "IP address not allowed" |
| 4 | 토큰 발급 → 호출 | — |

> ⚠️ **허용 IP는 가장 자주 겪는 함정.** 카페/집/핫스팟 등 네트워크가 바뀌거나 통신사가 IP를 재할당하면 즉시 403이 난다.
> 현재 IP 확인: `curl ifconfig.me` → 그 값을 허용 IP에 등록.
> REST와 WebSocket이 **같은 허용 IP 목록**을 공유한다.

> ⚠️ **모의투자(Sandbox) 환경이 없다.** 주문 테스트는 소액 실거래로만 가능.

---

## 1. 기본 정보

```
REST      https://openapi.tossinvest.com
WebSocket wss://openapi-ws.tossinvest.com/ws/v1
```

| 항목 | 내용 |
|---|---|
| 인증 | OAuth 2.0 Client Credentials Grant |
| 지원 시장 | 국내 KRX(코스피·코스닥) + 미국(NYSE·NASDAQ·AMEX) |
| 미지원 | 파생상품, 채권, 미국 외 해외 시장, 펀더멘털(재무제표) 데이터 |
| 종목 심볼 | 국내 = 6자리 숫자(`005930`), 미국 = 영문 티커(`AAPL`) |
| 캔들 주기 | `1m`, `1d` **두 가지만** |

---

## 2. 인증

### 2-1. 토큰 발급

```bash
curl -X POST 'https://openapi.tossinvest.com/oauth2/token' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d 'grant_type=client_credentials' \
  -d 'client_id=YOUR_ID' \
  -d 'client_secret=YOUR_SECRET'
```

응답:

```json
{ "access_token": "eyJ...", "expires_in": 3600, "token_type": "Bearer" }
```

- 유효기간 약 **1시간**. 만료 10분 전쯤 갱신하는 게 안전.
- 토큰 발급 자체도 rate limit(초당 5회)이 있으니 **매 호출마다 재발급하지 말고 캐시**할 것.

### 2-2. 공통 헤더

| 헤더 | 언제 | 값 |
|---|---|---|
| `Authorization` | **모든 요청** | `Bearer {access_token}` |
| `X-Tossinvest-Account` | 계좌·자산·주문·조건주문 API | `accountSeq` |

> 💡 **`accountSeq`는 계좌번호가 아니다.** `GET /api/v1/accounts` 응답에 있는 짧은 내부 순번(계좌 1개면 보통 `1`)이다.
> 계좌번호(`18201056690` 같은 11자리)를 넣으면 400 `account-not-found`가 난다.

---

## 3. Rate Limit

| 그룹 | 한도 | 해당 API |
|---|---|---|
| AUTH | 5회/초 | 토큰 발급 |
| ACCOUNT | **1회/초** | 계좌 목록 |
| ASSET | 5회/초 | 보유 종목 |
| MARKET_DATA | 15회/초 | 현재가·호가·체결·상하한가 |
| MARKET_DATA_CHART | 20회/초 | 캔들 |
| ORDER | 10회/초 | 주문 생성·정정·취소 |
| ORDER_HISTORY | 5회/초 | 주문 조회 |
| CONDITIONAL_ORDER | 5회/초 | 조건주문 |

429를 받으면 응답의 `Retry-After` 헤더(초)만큼 기다렸다가 재시도.

---

## 4. 엔드포인트 전체 목록

### 4-1. 시세 (MarketData)

| 메서드 | 경로 | 파라미터 | 비고 |
|---|---|---|---|
| GET | `/api/v1/prices` | `symbols` (콤마구분, 최대 200) | 현재가 |
| GET | `/api/v1/candles` | `symbol`, `interval`(1m\|1d), `count`(≤200, 기본 100), `before`, `adjusted`(기본 true) | 캔들 |
| GET | `/api/v1/orderbook` | `symbol` | 호가 |
| GET | `/api/v1/trades` | `symbol`, `count`(≤50) | 최근 체결 |
| GET | `/api/v1/price-limits` | `symbol` | 상·하한가 |

**응답 필드**

```jsonc
// GET /api/v1/prices
{ "result": [ { "symbol": "005930", "timestamp": "...", "lastPrice": 79000, "currency": "KRW" } ] }

// GET /api/v1/candles
{ "result": [ {
    "candles": [ { "timestamp": "...", "openPrice": 0, "highPrice": 0,
                   "lowPrice": 0, "closePrice": 0, "volume": 0, "currency": "KRW" } ],
    "nextBefore": "2026-01-01T00:00:00+09:00"   // 다음 페이지용. 마지막이면 null
} ] }

// GET /api/v1/orderbook
{ "result": { "timestamp": "...", "currency": "KRW",
              "asks": [...],   // 매도호가 (낮은 가격순)
              "bids": [...] } } // 매수호가 (높은 가격순)
```

**과거 데이터 수집(페이지네이션)**: 한 번에 최대 200개. 응답의 `nextBefore`를 다음 요청의 `before`에 그대로 넣어 반복.
`before`는 ISO 8601이며 URL 인코딩 필요 (`+` → `%2B`).

### 4-2. 종목 정보 (StockInfo)

| 메서드 | 경로 | 파라미터 |
|---|---|---|
| GET | `/api/v1/stocks` | `symbols` (콤마구분, 최대 200) |
| GET | `/api/v1/stocks/all` | `market`\*, `status`, `securityType`, `commonShare` |
| GET | `/api/v1/stocks/{symbol}/warnings` | — (투자유의·경고) |
| GET | `/api/v1/stocks/{symbol}/investor-trading` | 투자자별 매매동향 |
| GET | `/api/v1/stocks/{symbol}/credit-trades` | 신용거래 동향 |
| GET | `/api/v1/stocks/{symbol}/short-selling` | 공매도 동향 |
| GET | `/api/v1/stocks/{symbol}/program-trades` | 프로그램매매 동향 |
| GET | `/api/v1/stocks/{symbol}/securities-lending` | 대차거래 동향 |

\* `market`: `KOSPI` `KOSDAQ` `NYSE` `NASDAQ` `AMEX` `KR_ETC` `US_ETC`
`status`: `SCHEDULED` `ACTIVE`(기본) `DELISTED` · `securityType`: `STOCK` `ETF` `ETN` 등
`/stocks/all`은 **페이지네이션 없이 한 번에 전량 반환**.

### 4-3. 랭킹 (Ranking)

`GET /api/v1/rankings`

| 파라미터 | 값 |
|---|---|
| `type` | `MARKET_TRADING_AMOUNT` `MARKET_TRADING_VOLUME` `TOP_GAINERS` `TOP_LOSERS` `TOSS_SECURITIES_TRADING_AMOUNT` `TOSS_SECURITIES_TRADING_VOLUME` |
| `marketCountry` | `KR` `US` |
| `duration` | `realtime` `1d` `1w` `1mo` `3mo` `6mo` `1y` |
| `excludeInvestmentCaution` | Boolean (기본 false) |
| `count` | ≤100 (기본 100) |

> 💡 종목 스크리닝의 출발점. "오늘 거래량 급등 종목 자동 감시" 같은 걸 만들 때 여기서 후보를 뽑는다.

### 4-4. 시장 정보 / 지표

| 메서드 | 경로 | 용도 |
|---|---|---|
| GET | `/api/v1/market-calendar/KR` | 국내 장 운영·휴장일 |
| GET | `/api/v1/market-calendar/US` | 미국 장 운영·휴장일 |
| GET | `/api/v1/exchange-rate` | 환율 |
| GET | `/api/v1/market-indicators/prices` | 지수 현재가 |
| GET | `/api/v1/market-indicators/{symbol}/candles` | 지수 캔들 |
| GET | `/api/v1/market-indicators/{symbol}/investor-trading` | 투자자별 매매대금 |

> 💡 지수 캔들은 **레짐 필터**에 쓴다 — "코스피가 자기 200일선 아래면 신규 매수 정지" 같은 안전장치.

### 4-5. 계좌·자산

| 메서드 | 경로 | 계좌 헤더 | 응답 |
|---|---|---|---|
| GET | `/api/v1/accounts` | **불필요** | `accountNo`, `accountSeq`, `accountType` |
| GET | `/api/v1/holdings` | 필요 | 보유 종목 + 손익 개요 |

```jsonc
// GET /api/v1/holdings  (symbol 파라미터로 특정 종목 필터 가능)
{ "result": {
  "totalPurchaseAmount": {...},                    // 투자원금
  "marketValue":  { "purchaseAmount": 0, "amount": 0, "amountAfterCost": 0 },
  "profitLoss":   { "amount": 0, "rate": 0.1077,   // rate는 소수비율 (0.1077 = 10.77%)
                    "amountAfterCost": 0, "rateAfterCost": 0 },
  "dailyProfitLoss": {...},
  "items": [ { "symbol": "005930", "name": "삼성전자", "quantity": 10,
               "lastPrice": 0, "averagePurchasePrice": 0,
               "currency": "KRW", "marketValue": {...}, "profitLoss": {...},
               "dailyProfitLoss": {...}, "cost": {...} } ]
} }
```

### 4-6. 주문 정보 (OrderInfo) — 주문 전 확인용

| 메서드 | 경로 | 파라미터 | 응답 핵심 |
|---|---|---|---|
| GET | `/api/v1/buying-power` | `currency` (`KRW`\|`USD`) | `cashBuyingPower` |
| GET | `/api/v1/sellable-quantity` | `symbol` | `sellableQuantity` |
| GET | `/api/v1/commissions` | — | 수수료 정보 |

### 4-7. 주문 (Order)

| 메서드 | 경로 |
|---|---|
| POST | `/api/v1/orders` (생성) |
| POST | `/api/v1/orders/{orderId}/modify` (정정) |
| POST | `/api/v1/orders/{orderId}/cancel` (취소) |
| GET | `/api/v1/orders` (목록) |
| GET | `/api/v1/orders/{orderId}` (상세) |

**주문 생성 요청 바디**

```jsonc
{
  "symbol": "005930",
  "side": "BUY",              // BUY | SELL
  "orderType": "MARKET",      // MARKET | LIMIT
  "quantity": 10,             // quantity 또는 orderAmount 중 "정확히 하나"
  "orderAmount": null,        // 달러 금액 주문 — US 전용, MARKET만 가능
  "price": null,              // LIMIT일 때 필수
  "timeInForce": "DAY",       // DAY(기본) | CLS
  "clientOrderId": "my-key-1",// 멱등키 (중복 주문 방지)
  "confirmHighValueOrder": false // 1억원 이상 주문 시 true
}
```

응답: `{ "result": { "orderId": "...", "clientOrderId": "..." } }`

**주의사항**

- `quantity`와 `orderAmount`는 **둘 중 하나만**. 국내 종목은 `orderAmount` 불가(수량으로 환산해야 함).
- 소수점 수량은 **미국 시장가 매도**만 허용.
- 금액 주문·소수점 수량 주문은 **정규장 시작 ~ 종료 1시간 전**까지만 접수.
- 정정: 국내는 `quantity` 필수, 미국은 가격 변경만 가능.

**주문 목록 조회** `GET /api/v1/orders`

| 파라미터 | 설명 |
|---|---|
| `status` (필수) | `OPEN` = PENDING·PARTIAL_FILLED·PENDING_CANCEL·PENDING_REPLACE / `CLOSED` = FILLED·CANCELED·REJECTED·REPLACED 등 |
| `symbol`, `from`, `to` | 선택 (날짜는 KST 기준) |
| `cursor`, `limit` | 페이지네이션 (기본 20, 최대 100) |

> `status=OPEN`은 전량 반환하며 `limit`/`cursor`를 무시한다. `CLOSED`만 페이지네이션이 적용된다.

### 4-8. 조건주문 (ConditionalOrder) — 손절·익절 자동화

| 메서드 | 경로 |
|---|---|
| POST | `/api/v1/conditional-orders` |
| POST | `/api/v1/conditional-orders/{id}/modify` |
| DELETE | `/api/v1/conditional-orders/{id}` |
| GET | `/api/v1/conditional-orders` (+ `/{id}`) |

```jsonc
{
  "symbol": "005930",
  "type": "OCO",            // SINGLE | OCO | OTO
  "quantity": 10,
  "orderType": "LIMIT",     // LIMIT | MARKET
  "expireDate": "2026-12-31",
  "first":  { "orderSide": "SELL", "triggerPrice": 90000, "orderPrice": 89900 },
  "second": { "orderSide": "SELL", "triggerPrice": 70000, "orderPrice": 69900 },
  "clientOrderId": "stop-1",
  "confirmHighValueOrder": false
}
```

- `SINGLE`: 조건 1개 감시 (`second` 생략)
- `OCO`: 두 조건 동시 감시, 하나 체결되면 나머지 자동 취소 → **익절+손절 동시 설정**
- `OTO`: `first` 체결 후 `second` 감시 시작 → **매수 후 자동 손절 세팅**
- 정정하면 **새 ID가 발급**되므로 응답의 새 ID를 저장해야 한다.

> 💡 조건주문의 진짜 가치: 내 컴퓨터가 꺼져 있어도 **토스 서버가 대신 감시**한다. 봇을 24시간 돌리지 않아도 손절이 작동.

---

## 5. WebSocket 실시간

```
wss://openapi-ws.tossinvest.com/ws/v1
연결 시 헤더: Authorization: Bearer {access_token}
```

- TLS 필수, **계정당 동시 연결 2개**까지 (초과 시 가장 오래된 연결 종료)
- 구독은 **선언형**: 보낸 배열이 곧 "현재 구독 전체". 새 배열을 보내면 이전 구독은 대체되고, 빠진 항목은 자동 해제된다.

```json
[
  {"type": "trade:kr",      "codes": ["005930"]},
  {"type": "orderbook:us",  "codes": ["AAPL"]},
  {"type": "personal:order","codes": ["1"]}
]
```

| 채널 | 내용 |
|---|---|
| `trade:{kr\|us}` | 실시간 체결가·체결량 |
| `orderbook:{kr\|us}` | 실시간 호가 |
| `personal:order` | 본인 주문 체결 이벤트 (codes에 accountSeq) |

**수신 프레임**

```jsonc
{"type":"subscriptions","subscribed":[...],"rejected":[...]}      // 구독 확인
{"type":"message","topic":"trade:kr:005930","data":{...}}         // 데이터
{"type":"error","error":{"code":"...","message":"..."},"id":"..."}// 에러
{"type":"pong"}                                                    // PING 응답
```

**연결 유지**: 서버는 클라이언트 수신이 **180초** 없으면 끊는다 → 60초 간격으로 PING 전송.

**WebSocket 에러 코드**: `wrong-format` `no-type` `invalid-type` `no-codes` `too-many-topics`(100건 초과) `rate-limit-exceeded`(구독 선언 5회/초) `stock-not-found`

---

## 6. 에러 처리

모든 에러는 동일한 구조:

```jsonc
{ "error": {
    "requestId": "01HXYZ...",     // 응답 헤더 X-Request-Id 와 동일. CS 문의 시 첨부
    "code": "invalid-request",
    "message": "주문 방향이 올바르지 않습니다.",
    "data": { "field": "side", "allowedValues": ["BUY","SELL"] }  // 해결 힌트
} }
```

| 상태 | 코드 | 의미 / 대응 |
|---|---|---|
| 400 | `invalid-request` | 파라미터 오류 — `data.field` 확인 |
| 400 | `account-header-required` | `X-Tossinvest-Account` 누락 |
| 400 | `account-not-found` | accountSeq 잘못됨 (계좌번호를 넣은 경우가 대부분) |
| 401 | `invalid-token` / `expired-token` | 토큰 재발급 후 1회 재시도 |
| 403 | `access_denied` (IP) | **허용 IP 미등록** — 현재 IP 재등록 |
| 403 | `forbidden` | 권한 부족 |
| 404 | `stock-not-found` / `order-not-found` | 심볼·주문 ID 확인 |
| 409 | `already-filled` | 정정/취소하려는 주문이 이미 체결됨 |
| 422 | `insufficient-buying-power` | 매수가능금액 부족 |
| 422 | `order-hours-closed` | 주문 접수 불가 시간 |
| 429 | `rate-limit-exceeded` | `Retry-After` 만큼 대기 |
| 500 | `internal-error` | 지수 백오프로 재시도 |

**권장 재시도 정책** (toss_bot `client.py` 구현 기준)

```
401 → 토큰 폐기 후 재발급, 1회만 즉시 재시도
429 → Retry-After 헤더만큼 대기 후 재시도
5xx / 네트워크 오류 → 지수 백오프(1s, 2s, 4s) 최대 3회
그 외 4xx → 재시도 금지 (요청 자체가 잘못됨)
```

---

## 7. 최소 동작 예제 (Python)

```python
import requests

BASE = "https://openapi.tossinvest.com"

# 1) 토큰
tok = requests.post(f"{BASE}/oauth2/token", data={
    "grant_type": "client_credentials",
    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
}).json()["access_token"]

H = {"Authorization": f"Bearer {tok}"}

# 2) 현재가
r = requests.get(f"{BASE}/api/v1/prices", params={"symbols": "005930,AAPL"}, headers=H)
print(r.json()["result"])

# 3) accountSeq 확인 (계좌 헤더 불필요)
seq = requests.get(f"{BASE}/api/v1/accounts", headers=H).json()["result"][0]["accountSeq"]

# 4) 계좌 API는 헤더 추가
HA = {**H, "X-Tossinvest-Account": str(seq)}
print(requests.get(f"{BASE}/api/v1/holdings", headers=HA).json()["result"])

# 5) 시장가 매수 (실제 체결됩니다!)
# requests.post(f"{BASE}/api/v1/orders", headers=HA, json={
#     "symbol": "005930", "side": "BUY", "orderType": "MARKET", "quantity": 1})
```

---

## 8. 실전 팁 모음

**데이터 관련**
- 캔들은 `1m`/`1d`만 지원. 주봉·월봉이 필요하면 일봉을 직접 집계해야 한다.
- 손익률(`rate`)은 **소수비율**이다. `0.1077` = 10.77% — 100을 곱해야 퍼센트.
- `amountAfterCost` / `rateAfterCost`는 세금·수수료 차감 후 값. 실질 수익률은 이쪽을 봐야 한다.
- 미국 주식 원화 환산 수익률은 `/api/v1/exchange-rate`와 조합해서 직접 계산.

**주문 관련**
- `clientOrderId`(멱등키)를 넣으면 네트워크 오류로 재시도할 때 중복 주문을 막을 수 있다. 자동매매에선 사실상 필수.
- 주문 전 `buying-power` / `sellable-quantity`로 검증하면 422 에러를 미리 피할 수 있다.
- 휴장일엔 `market-calendar`로 먼저 확인 → 불필요한 호출·에러 방지.

**운영 관련**
- 토큰은 캐시하고 만료 10분 전 갱신. 매 호출마다 발급하면 AUTH rate limit(5회/초)에 걸린다.
- WebSocket 동시 연결 2개 제한 → 개발 중 좀비 연결이 남으면 새 연결이 기존 걸 끊는다.
- 자동매매 봇에는 **일일 최대 주문 금액·횟수 제한**을 코드로 강제할 것. Sandbox가 없어서 버그 = 실제 손실.

---

## 9. 참고 링크

| 자료 | URL |
|---|---|
| 개발자센터 | https://developers.tossinvest.com/docs |
| LLM용 문서 인덱스 | https://developers.tossinvest.com/llms.txt |
| 개요(인증·rate limit·에러) | https://openapi.tossinvest.com/openapi-docs/overview.md |
| API 레퍼런스(마크다운) | https://openapi.tossinvest.com/openapi-docs/latest/api-reference/README.md |
| OpenAPI JSON (정규 스펙) | https://openapi.tossinvest.com/openapi-docs/latest/openapi.json |
| AsyncAPI JSON (WebSocket) | https://openapi.tossinvest.com/openapi-docs/latest/asyncapi.json |
| 인터랙티브 레퍼런스 | https://openapi.tossinvest.com/docs |

> 개별 모델의 정확한 필드는 `.../api-reference/Models/{ModelName}.md` 로 직접 조회 가능
> (예: `Models/HoldingsItem.md`, `Models/OrderCreateRequest.md`)
