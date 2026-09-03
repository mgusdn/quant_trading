# 오늘 브리핑 중심 웹 콘솔 재설계 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 웹 콘솔 탭을 9개에서 2개(오늘 브리핑 / 내 계좌)로 줄이고, 보유·관심 종목을 한 표에서 훑는 브리핑 홈을 신설한다.

**Architecture:** 백엔드에 `brief.py` 모듈을 새로 두고 캐시된 캔들만으로 종목별 "오늘 판단"을 계산해 `GET /api/brief` 한 번으로 전체 표를 내려준다(네트워크 호출 0회). 캐시가 없는 종목은 사용자가 명시적으로 누를 때만 `POST /api/brief/fetch`로 수집한다. 프론트는 `BriefPage`(표) + `SymbolDetail`(기존 EasyPage 결과부 추출)로 재구성하고, 전략 상세 6개와 그에 딸린 파일·라우트를 삭제한다.

**Tech Stack:** FastAPI, React 19 + TypeScript + Vite, Recharts. 새 의존성 추가 없음.

**Spec:** `docs/superpowers/specs/2026-09-04-webapp-brief-first-redesign-design.md`

## Global Constraints

- **외부 라이브러리 추가 금지.** 백엔드 의존성은 `requests`, `python-dotenv`, FastAPI 계열만. 프론트는 `react`, `react-dom`, `recharts`만. pandas/numpy/TA-Lib 금지.
- **테스트에서 네트워크 실호출 금지.** 항상 합성 데이터. 백엔드 테스트는 pytest를 쓰지 않고 `test_app.py`의 실행 스크립트 스타일(함수 정의 → 파일 하단에서 호출 → `✅` 출력)을 따른다.
- **주석·에러 메시지·UI 문구는 한국어.**
- **캐시 디렉터리는 항상 절대경로로 넘긴다.** `cache.DEFAULT_CACHE_DIR`은 상대경로 `data/cache`라 실행 위치에 따라 깨진다. 백엔드는 `PROJECT_ROOT / "data" / "cache"`를 명시적으로 전달한다(`app.py:485`가 이미 이 규칙을 따른다).
- **실주문 엔드포인트를 추가하지 않는다.** 웹은 조회 전용.
- **`toss/` 모듈은 삭제하지 않는다.** CLI(`main.py`)가 쓴다. 웹 라우트만 제거한다.
- 캔들은 `list[dict]`, 키는 `timestamp / openPrice / highPrice / lowPrice / closePrice / volume`.
- 커밋 전 `./venv/bin/python test_mock.py`와 `./venv/bin/python webapp/backend/test_app.py`가 모두 통과해야 한다.
- 브랜치: `webapp-brief-first-redesign` (이미 생성됨).

## File Structure

| 파일 | 책임 |
|---|---|
| `webapp/backend/brief.py` (신규) | 보유∪관심 종목 행 계산. 캐시된 캔들만 읽고, 신호·위험·정렬을 결정한다. HTTP를 모른다. |
| `webapp/backend/app.py` (수정) | `/api/brief`, `/api/brief/fetch` 라우트 추가. 계좌·관심목록 조회와 절대 캐시경로 주입 담당. 삭제 라우트 2개 제거. |
| `webapp/backend/test_app.py` (수정) | brief 테스트 추가, 삭제된 라우트 테스트 제거. |
| `webapp/frontend/src/pages/BriefPage.tsx` (신규) | 브리핑 홈 — 검색, 표, 수집 배너, 행 펼침. |
| `webapp/frontend/src/components/SymbolDetail.tsx` (신규) | 종목 상세. 기존 `EasyPage`의 결과 영역을 그대로 옮긴다. |
| `webapp/frontend/src/pages/AccountPage.tsx` (수정) | 리밸런싱 카드 수용, 액션 버튼 연결처 변경. |
| `webapp/frontend/src/App.tsx` (수정) | 탭 2개로 축소. |

---

### Task 1: 백엔드 brief 모듈 — 종목 하나 분석

**Files:**
- Create: `webapp/backend/brief.py`
- Test: `webapp/backend/test_app.py` (하단 호출 목록에 추가)

**Interfaces:**
- Consumes: `toss.cache.load_candles`, `toss.backtest.latest_signal_for`, `toss.backtest.run_buy_and_hold`
- Produces: `brief.analyze_symbol(symbol: str, cache_dir: Path | str) -> dict` — 키는 `action`(str|None), `verdict`(str), `risk_label`(str|None), `max_drawdown_pct`(float|None), `error`(str|None). `brief.VERDICT_ORDER: dict[str,int]`, `brief.MIN_CANDLES: int`

- [ ] **Step 1: 실패하는 테스트 작성**

`webapp/backend/test_app.py`의 마지막 테스트 함수 뒤에 추가:

```python
def test_brief_analyze_symbol_from_cache_only():
    """캐시된 캔들만으로 신호·위험을 계산하고, 캐시가 없으면 error 행을 돌려준다."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("TEST", "1d", _bars(300), cache_dir=td)

        got = brief.analyze_symbol("TEST", cache_dir=td)
        assert got["error"] is None, got
        assert got["action"] in ("BUY", "SELL", "HOLD"), got
        assert got["verdict"] in ("buy", "sell", "watch", "risk"), got
        assert got["risk_label"] in ("낙폭 큼", "주의", "완만"), got
        assert isinstance(got["max_drawdown_pct"], float), got

        missing = brief.analyze_symbol("NOPE", cache_dir=td)
        assert missing["verdict"] == "unknown", missing
        assert missing["action"] is None, missing
        assert "캐시" in missing["error"], missing
    print("✅ brief.analyze_symbol: 캐시만 읽고 없으면 error 행 OK")


def test_brief_analyze_symbol_reports_insufficient_candles():
    """캔들이 부족하면 필요/현재 개수를 담은 에러 문구를 돌려준다(예외로 죽지 않음)."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("SHORT", "1d", _bars(10), cache_dir=td)
        got = brief.analyze_symbol("SHORT", cache_dir=td)
        assert got["verdict"] == "unknown", got
        assert got["error"], got
    print("✅ brief.analyze_symbol: 캔들 부족 시 에러 문구 OK")
```

파일 하단 호출 목록(`print("\n모든 웹 백엔드 테스트 통과 🎉")` 바로 위)에 추가:

```python
    test_brief_analyze_symbol_from_cache_only()
    test_brief_analyze_symbol_reports_insufficient_candles()
```

- [ ] **Step 2: 테스트가 실패하는지 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'brief'`

- [ ] **Step 3: 최소 구현 작성**

`webapp/backend/brief.py` 생성:

```python
"""오늘 브리핑 — 보유 종목과 관심 종목을 한 표로 합쳐 "오늘 무엇부터 볼지"를 계산한다.

캔들은 **캐시된 것만** 읽는다(네트워크 호출 없음). 캐시가 없는 종목은 error 를 담은 행으로
내려보내고, 실제 수집은 사용자가 명시적으로 /api/brief/fetch 를 눌렀을 때만 한다 —
홈 화면을 여는 것만으로 수십 종목을 수집하면 rate limit 에 걸리고 첫 로딩이 멈춘다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from toss import backtest, cache

# 표 정렬 우선순위 — 낮을수록 위. "오늘 볼 것"부터 올라오게 한다.
VERDICT_ORDER = {"buy": 0, "sell": 1, "risk": 2, "watch": 3, "unknown": 4}

# MA20 신호와 낙폭 계산에 필요한 최소 캔들 수.
MIN_CANDLES = 60

# 키: (symbol, 캔들 캐시 파일의 mtime). 파일이 안 바뀌면 재계산하지 않는다 —
# "시간이 지났다"와 "데이터가 바뀌었다"는 다르고, 재계산의 근거는 후자뿐이다.
_memo: dict[tuple[str, float], dict[str, Any]] = {}


def _risk_label(max_drawdown_pct: float) -> str:
    if max_drawdown_pct >= 35:
        return "낙폭 큼"
    if max_drawdown_pct >= 20:
        return "주의"
    return "완만"


def _unknown(error: str) -> dict[str, Any]:
    return {
        "action": None,
        "verdict": "unknown",
        "risk_label": None,
        "max_drawdown_pct": None,
        "error": error,
    }


def analyze_symbol(symbol: str, cache_dir: Path | str) -> dict[str, Any]:
    """캐시된 캔들만으로 오늘 판단과 위험 라벨을 계산한다.

    네트워크를 절대 타지 않는다(load_candles 에 client=None 을 넘긴다).
    """
    path = Path(cache_dir) / f"{symbol}_1d.json"
    if not path.exists():
        return _unknown("캔들 캐시가 없어요 — 시세를 먼저 받아주세요.")

    key = (symbol, path.stat().st_mtime)
    cached = _memo.get(key)
    if cached is not None:
        return cached

    try:
        candles = cache.load_candles(None, symbol, need=MIN_CANDLES, cache_dir=cache_dir)
        signal = backtest.latest_signal_for("ma", candles, short_window=5, long_window=20)
        benchmark = backtest.run_buy_and_hold(symbol, candles)
        max_drawdown_pct = benchmark.max_drawdown_pct
        risk_label = _risk_label(max_drawdown_pct)
        action = signal["action"]
        # 낙폭이 크면 신호가 무엇이든 위험을 먼저 보여준다 — 수익률만 보고 따라 사는 걸 막는다.
        if risk_label == "낙폭 큼":
            verdict = "risk"
        else:
            verdict = {"BUY": "buy", "SELL": "sell"}.get(action, "watch")
        result = {
            "action": action,
            "verdict": verdict,
            "risk_label": risk_label,
            "max_drawdown_pct": round(max_drawdown_pct, 2),
            "error": None,
        }
    except (ValueError, RuntimeError, KeyError) as e:
        result = _unknown(str(e))

    _memo[key] = result
    return result
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: PASS — 새 테스트 2개에 ✅ 출력, 마지막 줄 "모든 웹 백엔드 테스트 통과 🎉"

- [ ] **Step 5: 커밋**

```bash
git add webapp/backend/brief.py webapp/backend/test_app.py
git commit -m "brief: 캐시된 캔들만으로 종목별 오늘 판단 계산"
```

---

### Task 2: 백엔드 brief 모듈 — 행 합치기와 정렬

**Files:**
- Modify: `webapp/backend/brief.py`
- Test: `webapp/backend/test_app.py`

**Interfaces:**
- Consumes: `brief.analyze_symbol`, `brief.VERDICT_ORDER`
- Produces: `brief.build_rows(holdings_items: list[dict], watchlist_items: list[dict], cache_dir) -> tuple[list[dict], list[str]]` — 행 리스트와 캐시 없는 심볼 목록. 행 키: `symbol`, `name`, `held`, `quantity`, `profit_loss_rate`, `action`, `verdict`, `risk_label`, `max_drawdown_pct`, `error`

- [ ] **Step 1: 실패하는 테스트 작성**

`test_app.py`에 추가:

```python
def test_brief_build_rows_merges_and_sorts():
    """보유∪관심을 중복 없이 합치고, 판단 우선순위 → 보유 → 심볼 순으로 정렬한다."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        for sym in ("HELD", "BOTH", "WATCH"):
            cache.save_candles(sym, "1d", _bars(300), cache_dir=td)

        holdings = [
            {"symbol": "HELD", "name": "보유종목", "quantity": "4",
             "profitLoss": {"rate": "-0.0479"}},
            {"symbol": "BOTH", "name": "겹치는종목", "quantity": "1",
             "profitLoss": {"rate": "0.1"}},
        ]
        watchlist = [
            {"symbol": "BOTH", "name": "겹치는종목"},
            {"symbol": "WATCH", "name": "관심종목"},
            {"symbol": "NOCACHE", "name": "캐시없음"},
        ]

        rows, missing = brief.build_rows(holdings, watchlist, cache_dir=td)

        # BOTH 가 보유·관심 양쪽에 있어도 행은 하나뿐이고, 보유로 표시된다.
        assert len(rows) == 4, rows
        both = [r for r in rows if r["symbol"] == "BOTH"]
        assert len(both) == 1 and both[0]["held"] is True, both

        # 보유 종목만 손익이 채워진다.
        held_row = next(r for r in rows if r["symbol"] == "HELD")
        assert held_row["profit_loss_rate"] == -0.0479, held_row
        watch_row = next(r for r in rows if r["symbol"] == "WATCH")
        assert watch_row["held"] is False and watch_row["profit_loss_rate"] is None, watch_row

        # 캐시 없는 종목은 맨 아래 + missing 에 포함.
        assert missing == ["NOCACHE"], missing
        assert rows[-1]["symbol"] == "NOCACHE", rows[-1]

        # 정렬은 판단 우선순위가 1순위.
        orders = [brief.VERDICT_ORDER[r["verdict"]] for r in rows]
        assert orders == sorted(orders), orders
    print("✅ brief.build_rows: 보유∪관심 병합·손익·정렬·missing OK")


def test_brief_build_rows_survives_bad_profit_loss_rate():
    """토스 API 는 숫자를 문자열로 준다 — 빈 문자열이나 None 이 와도 죽지 않는다."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("A", "1d", _bars(300), cache_dir=td)
        holdings = [{"symbol": "A", "name": "가", "quantity": "1",
                     "profitLoss": {"rate": ""}}]
        rows, _missing = brief.build_rows(holdings, [], cache_dir=td)
        assert rows[0]["profit_loss_rate"] is None, rows[0]
    print("✅ brief.build_rows: 손익률이 빈 값이어도 None 처리 OK")
```

하단 호출 목록에 추가:

```python
    test_brief_build_rows_merges_and_sorts()
    test_brief_build_rows_survives_bad_profit_loss_rate()
```

- [ ] **Step 2: 테스트가 실패하는지 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: FAIL — `AttributeError: module 'brief' has no attribute 'build_rows'`

- [ ] **Step 3: 최소 구현 작성**

`webapp/backend/brief.py` 끝에 추가:

```python
def _to_float(value: Any) -> float | None:
    """토스 API 는 숫자를 문자열로 내려준다 — 빈 값/None/파싱 실패는 전부 None."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _row(symbol: str, name: str | None, held: bool,
         holding: dict[str, Any] | None, cache_dir: Path | str) -> dict[str, Any]:
    analysis = analyze_symbol(symbol, cache_dir)
    return {
        "symbol": symbol,
        "name": name,
        "held": held,
        "quantity": (holding or {}).get("quantity"),
        "profit_loss_rate": _to_float(((holding or {}).get("profitLoss") or {}).get("rate")),
        **analysis,
    }


def build_rows(
    holdings_items: list[dict[str, Any]],
    watchlist_items: list[dict[str, Any]],
    cache_dir: Path | str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """보유 ∪ 관심 종목 행을 만들고, 캐시가 없어 계산하지 못한 심볼 목록을 함께 돌려준다.

    같은 종목이 양쪽에 있으면 보유 쪽 정보를 쓴다(손익을 보여줄 수 있으므로).
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in holdings_items:
        symbol = item.get("symbol")
        if not symbol or symbol in seen:
            continue
        rows.append(_row(symbol, item.get("name"), True, item, cache_dir))
        seen.add(symbol)

    for item in watchlist_items:
        symbol = item.get("symbol")
        if not symbol or symbol in seen:
            continue
        rows.append(_row(symbol, item.get("name"), False, None, cache_dir))
        seen.add(symbol)

    rows.sort(key=lambda r: (VERDICT_ORDER[r["verdict"]], not r["held"], r["symbol"]))
    missing = [r["symbol"] for r in rows if r["verdict"] == "unknown"]
    return rows, missing
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add webapp/backend/brief.py webapp/backend/test_app.py
git commit -m "brief: 보유·관심 종목 병합과 판단 우선순위 정렬"
```

---

### Task 3: `GET /api/brief` 라우트

**Files:**
- Modify: `webapp/backend/app.py`
- Test: `webapp/backend/test_app.py`

**Interfaces:**
- Consumes: `brief.build_rows`, `account.get_holdings`, `watchlist_store.load`
- Produces: `GET /api/brief` → `{"generated_at": str, "rows": [...], "missing_symbols": [...], "account_error": str | None}`

- [ ] **Step 1: 실패하는 테스트 작성**

`test_app.py`에 추가. `_fake_toss_client()`와 `appmod._client` 주입 패턴은 기존 `test_account_endpoints_with_mocked_client()`와 동일하게 쓴다:

```python
def test_brief_endpoint_returns_rows_without_network():
    """계좌는 목으로, 캔들은 임시 캐시로 — 실네트워크 없이 브리핑이 완성된다."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("005930", "1d", _bars(300), cache_dir=td)
        watch_path = Path(td) / "watchlist.json"
        watch_path.write_text(json.dumps([{"symbol": "005930", "name": "삼성전자"}]),
                              encoding="utf-8")

        appmod._client = _fake_toss_client()
        # watchlist_store.load 는 기본인자로 DEFAULT_PATH 를 def 시점에 바인딩한다 —
        # 모듈 속성만 패치하면 안 먹으므로 함수 자체를 목한다
        # (기존 test_watchlist_crud_endpoints 와 같은 방식).
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.watchlist_store, "load",
                               return_value=[{"symbol": "005930", "name": "삼성전자"}]), \
             mock.patch.object(appmod.account, "get_holdings", return_value={"items": []}):
            client = TestClient(appmod.app)
            r = client.get("/api/brief")
        appmod._client = None

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["missing_symbols"] == [], body
        assert [row["symbol"] for row in body["rows"]] == ["005930"], body
        assert body["rows"][0]["error"] is None, body
        assert body["account_error"] is None, body
    print("✅ /api/brief: 네트워크 없이 캐시+관심목록으로 행 생성 OK")


def test_brief_endpoint_survives_account_failure():
    """계좌 조회가 실패해도 관심 종목만으로 브리핑은 떠야 한다."""
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("AAPL", "1d", _bars(300), cache_dir=td)

        appmod._client = _fake_toss_client()
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.watchlist_store, "load",
                               return_value=[{"symbol": "AAPL", "name": "애플"}]), \
             mock.patch.object(appmod.account, "get_holdings",
                               side_effect=RuntimeError("계좌 조회 실패")):
            client = TestClient(appmod.app)
            r = client.get("/api/brief")
        appmod._client = None

        assert r.status_code == 200, r.text
        body = r.json()
        assert [row["symbol"] for row in body["rows"]] == ["AAPL"], body
        assert "계좌 조회 실패" in body["account_error"], body
    print("✅ /api/brief: 계좌 조회 실패해도 관심 종목으로 표시 OK")
```

하단 호출 목록에 추가:

```python
    test_brief_endpoint_returns_rows_without_network()
    test_brief_endpoint_survives_account_failure()
```

- [ ] **Step 2: 테스트가 실패하는지 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: FAIL — `AttributeError: module 'app' has no attribute 'CACHE_DIR'`

- [ ] **Step 3: 최소 구현 작성**

`webapp/backend/app.py`의 import 블록에 `brief`를 추가한다(기존 `import watchlist_store` 줄 아래):

```python
import brief  # noqa: E402
```

`_client: TossClient | None = None` 선언 바로 위에 절대 캐시 경로 상수를 추가한다:

```python
# cache.DEFAULT_CACHE_DIR 은 상대경로라 실행 위치에 따라 깨진다 — 항상 절대경로로 넘긴다.
CACHE_DIR = PROJECT_ROOT / "data" / "cache"
```

`/api/holdings` 라우트 아래에 추가:

```python
@app.get("/api/brief")
def api_brief() -> dict[str, Any]:
    """오늘 브리핑 — 보유∪관심 종목을 한 번에 계산해서 돌려준다.

    캔들은 캐시된 것만 읽으므로 이 엔드포인트는 시세 네트워크 호출을 하지 않는다
    (계좌 조회만 예외). 계좌가 실패해도 관심 종목만으로 화면은 떠야 하므로
    에러를 응답에 담아 보내고 200 을 유지한다.
    """
    account_error: str | None = None
    holdings_items: list[dict[str, Any]] = []
    try:
        holdings_items = account.get_holdings(get_client()).get("items", [])
    except Exception as e:  # noqa: BLE001
        account_error = str(e)

    rows, missing = brief.build_rows(holdings_items, watchlist_store.load(), CACHE_DIR)
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "rows": rows,
        "missing_symbols": missing,
        "account_error": account_error,
    }
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add webapp/backend/app.py webapp/backend/test_app.py
git commit -m "brief: GET /api/brief 라우트 추가"
```

---

### Task 4: `POST /api/brief/fetch` — 캐시 없는 종목 수집

**Files:**
- Modify: `webapp/backend/app.py`
- Test: `webapp/backend/test_app.py`

**Interfaces:**
- Consumes: `cache.fetch_symbols(client, symbols, cache_dir=..., sleep_seconds=0.06)` — 이미 rate limit(60ms 간격)과 404 스킵을 처리한다
- Produces: `POST /api/brief/fetch` body `{"symbols": [str]}` → `{"fetched": {symbol: 개수}, "failed": [symbol]}`

- [ ] **Step 1: 실패하는 테스트 작성**

`test_app.py`에 추가:

```python
def test_brief_fetch_endpoint_collects_missing_symbols():
    """수집 요청은 cache.fetch_symbols 에 위임하고, 실패한 종목을 failed 로 알려준다."""
    with tempfile.TemporaryDirectory() as td:
        appmod._client = _fake_toss_client()
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.cache, "fetch_symbols",
                               return_value={"AAA": 300}) as fetch:
            client = TestClient(appmod.app)
            r = client.post("/api/brief/fetch", json={"symbols": ["AAA", "BBB"]})
        appmod._client = None

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["fetched"] == {"AAA": 300}, body
        assert body["failed"] == ["BBB"], body
        assert fetch.call_args.kwargs["cache_dir"] == Path(td), fetch.call_args
    print("✅ /api/brief/fetch: 수집 위임 + failed 목록 OK")


def test_brief_fetch_endpoint_rejects_empty_and_oversized():
    """빈 목록과 100종목 초과는 400 — 실수로 전체 종목을 긁는 걸 막는다."""
    client = TestClient(appmod.app)
    assert client.post("/api/brief/fetch", json={"symbols": []}).status_code == 400
    too_many = [f"S{i}" for i in range(101)]
    assert client.post("/api/brief/fetch", json={"symbols": too_many}).status_code == 400
    print("✅ /api/brief/fetch: 빈 목록/과다 요청 거부 OK")
```

하단 호출 목록에 추가:

```python
    test_brief_fetch_endpoint_collects_missing_symbols()
    test_brief_fetch_endpoint_rejects_empty_and_oversized()
```

- [ ] **Step 2: 테스트가 실패하는지 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: FAIL — 404 (라우트 없음)

- [ ] **Step 3: 최소 구현 작성**

`app.py`의 `/api/brief` 라우트 아래에 추가:

```python
class BriefFetchRequest(BaseModel):
    symbols: list[str]


@app.post("/api/brief/fetch")
def api_brief_fetch(req: BriefFetchRequest) -> dict[str, Any]:
    """브리핑에서 "지금 받기"를 눌렀을 때만 호출되는 명시적 시세 수집.

    홈을 여는 것만으로 수십 종목을 긁지 않기 위해, 수집은 항상 사용자 행동으로만 시작한다.
    종목 사이 간격·429 재시도·404 스킵은 cache.fetch_symbols 가 이미 처리한다.
    """
    if not req.symbols:
        raise HTTPException(status_code=400, detail="수집할 종목이 없어요.")
    if len(req.symbols) > 100:
        raise HTTPException(status_code=400, detail="한 번에 100종목까지만 수집할 수 있어요.")
    try:
        fetched = cache.fetch_symbols(get_client(), req.symbols, cache_dir=CACHE_DIR)
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from e
    return {
        "fetched": fetched,
        "failed": [s for s in req.symbols if s not in fetched],
    }
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `cd "$(git rev-parse --show-toplevel)" && ./venv/bin/python webapp/backend/test_app.py`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add webapp/backend/app.py webapp/backend/test_app.py
git commit -m "brief: POST /api/brief/fetch 로 캐시 없는 종목 수집"
```

---

### Task 5: 프론트 타입 + API 클라이언트

**Files:**
- Modify: `webapp/frontend/src/types.ts`
- Modify: `webapp/frontend/src/api.ts`

**Interfaces:**
- Produces: `BriefRow`, `BriefResponse` 타입, `api.brief(): Promise<BriefResponse>`, `api.briefFetch(symbols: string[]): Promise<BriefFetchResponse>`

프론트에는 테스트 러너가 없다(package.json에 test 스크립트 없음, 새 의존성 추가 금지). 따라서 프론트 태스크의 검증은 `npx tsc --noEmit` + `npm run lint` + 브라우저 확인으로 한다.

- [ ] **Step 1: 타입 추가**

`webapp/frontend/src/types.ts` 끝에 추가:

```typescript
/** 오늘 브리핑 표의 행 하나 — /api/brief 응답. */
export interface BriefRow {
  symbol: string
  name: string | null
  held: boolean
  quantity: string | null
  profit_loss_rate: number | null
  action: "BUY" | "SELL" | "HOLD" | "MIXED" | null
  verdict: "buy" | "sell" | "watch" | "risk" | "unknown"
  risk_label: string | null
  max_drawdown_pct: number | null
  error: string | null
}

export interface BriefResponse {
  generated_at: string
  rows: BriefRow[]
  missing_symbols: string[]
  account_error: string | null
}

export interface BriefFetchResponse {
  fetched: Record<string, number>
  failed: string[]
}
```

- [ ] **Step 2: API 클라이언트 추가**

`webapp/frontend/src/api.ts`의 `api` 객체에 추가(기존 `getJson`/`postJson` 헬퍼 사용 — 파일 안의 기존 호출 형태를 그대로 따를 것):

```typescript
  brief: (): Promise<BriefResponse> => getJson<BriefResponse>("/api/brief"),

  briefFetch: (symbols: string[]): Promise<BriefFetchResponse> =>
    postJson<BriefFetchResponse>("/api/brief/fetch", { symbols }),
```

`types.ts`에서 `BriefResponse`, `BriefFetchResponse`를 import 목록에 추가한다. POST 헬퍼 이름이 `postJson`이 아니면 파일에 이미 있는 POST 호출(`addToWatchlist`, `rebalancePlan`)과 같은 방식을 쓴다.

- [ ] **Step 3: 타입체크·린트 통과 확인**

Run: `cd webapp/frontend && npx tsc --noEmit && npm run lint`
Expected: 출력 없음(둘 다 통과)

- [ ] **Step 4: 커밋**

```bash
git add webapp/frontend/src/types.ts webapp/frontend/src/api.ts
git commit -m "brief: 프론트 타입과 API 클라이언트 추가"
```

---

### Task 6: `SymbolDetail` 컴포넌트 추출

**Files:**
- Create: `webapp/frontend/src/components/SymbolDetail.tsx`
- Read for reference: `webapp/frontend/src/pages/EasyPage.tsx`

**Interfaces:**
- Produces: `<SymbolDetail symbol={string} />` — 마운트되면 스스로 분석을 실행하고 결과를 렌더링한다

- [ ] **Step 1: EasyPage의 결과 영역을 그대로 옮기기**

`EasyPage.tsx`에서 아래를 `SymbolDetail.tsx`로 옮긴다. **로직을 재작성하지 말고 이동시킨다** — 판단 문구·임계값·차트 구성은 이미 검증된 것이다.

옮길 것:
- 상태: `compareCall`, `signalCall`, `stressCall`, `optimizeCall` (`useAsync` 사용)
- 파생값: `rows`, `skipped`, `chartData`, `best`, `bench`, `isBench`, `stressRow`, `stressEvaluated`, `optimizeBest`, `benchmarkDiff`, `drawdownLabel`, `stressLabel`, `drawdownBadgeTone`, `highRisk`, `verdictTone`, `verdictLabel`, `signalPhrase`, `perfPhrase`, `riskPhrase`, `verdictDesc`, `progressSteps`, `running`
- JSX: 오늘의 판단 카드, 추천 전략 카드(요약·배지·차트·`자세히 보기`), 수익 곡선, 오늘의 신호, 일관성 체크, MA 크로스 참고

컴포넌트 시그니처:

```tsx
export function SymbolDetail({ symbol }: { symbol: string }) {
```

`EasyPage`에 있던 `handleRun`은 버튼 대신 마운트 시 자동 실행으로 바꾼다(행을 펼치는 행위가 곧 실행 의사이므로):

```tsx
  useEffect(() => {
    if (!symbol) return
    signalCall.run({ symbol, strategy: "ma", short: 5, long: 20 })
    stressCall.run({
      symbol, count: ROBUST_COUNT, window_days: 252, step_days: 126, fee_bps: 5, slippage_bps: 5,
    })
    optimizeCall.run({
      symbol, strategy: "ma", count: ROBUST_COUNT, top: 1, metric: "win_rate_pct",
      window_days: 252, step_days: 126, fee_bps: 0, slippage_bps: 0,
    })
    compareCall.run(symbol, DEFAULT_COUNT)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol])
```

`onStudy` prop과 그것을 쓰는 "…에서 조정해보기 →" 링크 버튼 4개는 **전부 제거**한다(전략 페이지가 사라지므로 갈 곳이 없다).

- [ ] **Step 2: 진행 표시 버그 함께 고치기**

기존 `progressSteps`는 `!!compareCall.data`로 완료를 판정하는데, `useAsync`는 재실행 중에도 이전 `data`를 유지한다(`useAsync.ts` 참고). 그래서 두 번째 실행부터는 로딩 중인데도 전부 "완료"로 보인다. 각 호출의 `loading`만으로 판정하도록 바꾼다:

```tsx
  // useAsync 는 재실행 중에도 직전 data 를 들고 있다 — data 로 완료를 판정하면
  // 두 번째 실행부터 "이미 다 끝난 것"처럼 보인다. loading 만으로 판정한다.
  const running = compareCall.loading || signalCall.loading || stressCall.loading || optimizeCall.loading
  const progressSteps = [
    { label: "전략 비교 중", loading: compareCall.loading },
    { label: "오늘 신호 확인 중", loading: signalCall.loading },
    { label: "구간 검증 중", loading: stressCall.loading || optimizeCall.loading },
  ].map((s) => ({ label: s.label, active: s.loading, done: !s.loading }))
```

- [ ] **Step 3: 판단 문구의 접속사 어긋남 고치기**

`perfPhrase`가 "과거 성과는 좋았지만"인데 뒤에 "중간 낙폭은 완만한 편이었어요"가 붙으면 역접이 어색하다. 위험이 낮을 때는 순접으로 바꾼다:

```tsx
  const goodPerf = !!best && best.metrics.total_return_pct >= 0
  const lowRisk = drawdownLabel === "완만"
  const perfPhrase = goodPerf
    ? (lowRisk ? "과거 성과도 좋았고" : "과거 성과는 좋았지만")
    : "과거 성과도 아쉬웠고"
```

- [ ] **Step 4: 타입체크·린트 통과 확인**

Run: `cd webapp/frontend && npx tsc --noEmit && npm run lint`
Expected: 통과. 이 시점에 `EasyPage.tsx`는 아직 남아 있어도 되지만, 옮긴 코드가 중복이면 `EasyPage`는 Task 8에서 삭제된다.

- [ ] **Step 5: 커밋**

```bash
git add webapp/frontend/src/components/SymbolDetail.tsx
git commit -m "brief: 종목 상세 컴포넌트 추출 + 진행표시/문구 버그 수정"
```

---

### Task 7: `BriefPage` 신설

**Files:**
- Create: `webapp/frontend/src/pages/BriefPage.tsx`

**Interfaces:**
- Consumes: `api.brief`, `api.briefFetch`, `api.addToWatchlist`, `api.removeFromWatchlist`, `useStockSearch`, `<SymbolDetail>`
- Produces: `<BriefPage />` — props 없음

- [ ] **Step 1: 컴포넌트 작성**

`webapp/frontend/src/pages/BriefPage.tsx`:

```tsx
import { useCallback, useEffect, useState } from "react"
import { api } from "../api"
import { SymbolDetail } from "../components/SymbolDetail"
import { SymbolPicker } from "../components/SymbolPicker"
import { PctTick } from "../components/PctTick"
import { useAsync } from "../useAsync"
import type { BriefRow } from "../types"

const VERDICT_LABEL: Record<BriefRow["verdict"], string> = {
  buy: "매수 후보",
  sell: "매도 검토",
  risk: "위험 높음",
  watch: "관망",
  unknown: "데이터 없음",
}

const VERDICT_TONE: Record<BriefRow["verdict"], string> = {
  buy: "badge rise",
  sell: "badge fall",
  risk: "badge warning",
  watch: "badge",
  unknown: "badge neutral",
}

export function BriefPage() {
  const briefCall = useAsync(api.brief)
  const [openSymbol, setOpenSymbol] = useState<string | null>(null)
  const [fetching, setFetching] = useState(false)
  const [busySymbol, setBusySymbol] = useState<string | null>(null)

  const reload = useCallback(() => { briefCall.run() }, [briefCall])

  useEffect(() => {
    briefCall.run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const rows = briefCall.data?.rows ?? []
  const missing = briefCall.data?.missing_symbols ?? []

  const handleFetchMissing = async () => {
    setFetching(true)
    try {
      await api.briefFetch(missing)
      await briefCall.run()
    } finally {
      setFetching(false)
    }
  }

  const handleRemove = async (symbol: string) => {
    setBusySymbol(symbol)
    try {
      await api.removeFromWatchlist(symbol)
      await briefCall.run()
    } finally {
      setBusySymbol(null)
    }
  }

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">오늘 브리핑</span>
          <h1>오늘 뭘 볼까요</h1>
          <div className="page-sub">
            보유 종목과 관심 종목을 한 곳에 모아, 오늘 먼저 확인할 것부터 위에 보여드려요.
          </div>
        </div>
        <button className="btn btn-secondary" onClick={reload} disabled={briefCall.loading}>
          {briefCall.loading ? <span className="spinner" /> : "새로고침"}
        </button>
      </div>

      <div className="card">
        <div className="card-title">
          <span>종목 추가</span>
          <span className="hint">회사 이름으로 검색해서 관심 목록에 담아요</span>
        </div>
        <SymbolPicker
          value=""
          onChange={async (symbol) => {
            if (!symbol) return
            setBusySymbol(symbol)
            try {
              await api.addToWatchlist({ symbol, name: symbol, market: "" })
              await briefCall.run()
            } finally {
              setBusySymbol(null)
            }
          }}
          placeholder="회사 이름 또는 종목 코드"
        />
      </div>

      {briefCall.error && <div className="error-box">{briefCall.error}</div>}
      {briefCall.data?.account_error && (
        <div className="surface-note">
          <span className="surface-note-dot" />
          <span>계좌를 불러오지 못해 보유 종목은 빠져 있어요 — {briefCall.data.account_error}</span>
        </div>
      )}

      {missing.length > 0 && (
        <div className="surface-note" style={{ marginBottom: 12 }}>
          <span className="surface-note-dot" />
          <span>
            {missing.length}개 종목은 아직 시세를 받지 않아 판단할 수 없어요.
          </span>
          <button className="btn btn-secondary" onClick={handleFetchMissing} disabled={fetching}>
            {fetching ? <span className="spinner" /> : "지금 받기"}
          </button>
        </div>
      )}

      <div className="card">
        <div className="card-title">
          <span>내 종목 {rows.length}개</span>
          <span className="hint">간단 판정 — 자세한 건 행을 눌러 확인하세요</span>
        </div>

        {briefCall.loading && rows.length === 0 && <div className="empty">불러오는 중…</div>}
        {!briefCall.loading && rows.length === 0 && (
          <div className="empty">
            아직 담은 종목이 없어요. 위에서 회사 이름을 검색해 담아보세요.
          </div>
        )}

        {rows.length > 0 && (
          <div className="table-wrap mobile-cards">
            <table>
              <thead>
                <tr>
                  <th>종목</th>
                  <th>손익</th>
                  <th>오늘</th>
                  <th>위험</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.symbol}>
                    <td data-label="종목">
                      <button
                        className="study-link"
                        onClick={() => setOpenSymbol(openSymbol === row.symbol ? null : row.symbol)}
                      >
                        {row.name ?? row.symbol}
                      </button>{" "}
                      <span className="mono hint">{row.symbol}</span>
                      {row.held && <span className="badge accent" style={{ marginLeft: 6 }}>보유</span>}
                    </td>
                    <td data-label="손익">
                      {row.profit_loss_rate !== null
                        ? <PctTick value={row.profit_loss_rate * 100} />
                        : <span className="hint">—</span>}
                    </td>
                    <td data-label="오늘">
                      <span className={VERDICT_TONE[row.verdict]} title={row.error ?? ""}>
                        {VERDICT_LABEL[row.verdict]}
                      </span>
                    </td>
                    <td data-label="위험">
                      {row.risk_label
                        ? <span className="hint">{row.risk_label} ({row.max_drawdown_pct}%)</span>
                        : <span className="hint">—</span>}
                    </td>
                    <td data-label="관리">
                      {!row.held && (
                        <button
                          className="btn btn-secondary"
                          disabled={busySymbol === row.symbol}
                          onClick={() => handleRemove(row.symbol)}
                        >
                          빼기
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {openSymbol && (
        <div className="card">
          <div className="card-title">
            <span>{openSymbol} 자세히</span>
            <button className="study-link" onClick={() => setOpenSymbol(null)}>닫기 ✕</button>
          </div>
          <SymbolDetail symbol={openSymbol} />
        </div>
      )}
    </div>
  )
}
```

- [ ] **Step 2: SymbolPicker 사용법 확인**

`SymbolPicker`의 `onChange`가 심볼 문자열만 주는지, 종목 객체(이름·시장 포함)를 주는지 파일을 열어 확인한다. 이름과 시장을 함께 주면 `addToWatchlist`에 그대로 넘겨 `name: symbol` 임시값을 없앤다. `WatchlistPage.tsx`가 삭제되기 전이므로, 그 파일의 `handleAdd`가 쓰는 형태를 그대로 참고하면 된다.

- [ ] **Step 3: 타입체크·린트 통과 확인**

Run: `cd webapp/frontend && npx tsc --noEmit && npm run lint`
Expected: 통과

- [ ] **Step 4: 커밋**

```bash
git add webapp/frontend/src/pages/BriefPage.tsx
git commit -m "brief: 오늘 브리핑 홈 화면 추가"
```

---

### Task 8: 탭 2개로 축소 + 리밸런싱 이동 + 고아 페이지 삭제

> **Pre-flight 판정 반영:** tsc 는 도달 불가 파일도 검사한다. App.tsx 에서 `StudyTarget`
> export 를 지우는 순간 잔존 `EasyPage.tsx` 가 컴파일 에러를 내므로, 고아가 되는 페이지 파일
> 삭제와 `TERMS` 이동을 이 태스크 안에서 함께 끝낸다(원래 Task 9에 있던 작업을 당겨온 것).

**Files:**
- Modify: `webapp/frontend/src/App.tsx`
- Modify: `webapp/frontend/src/pages/AccountPage.tsx`
- Modify: `webapp/frontend/src/pages/BriefPage.tsx` (용어 사전 추가)
- Modify: `webapp/frontend/src/components/NavIcons.tsx`
- Delete: `pages/EasyPage.tsx`, `pages/StrategyPage.tsx`, `pages/WatchlistPage.tsx`, `pages/GuidePage.tsx`, `pages/strategy-sections/BacktestSection.tsx`, `pages/strategy-sections/SignalSection.tsx`

**Interfaces:**
- Consumes: `<BriefPage />`, `<AccountPage />`
- Produces: 탭 `"brief" | "account"`

- [ ] **Step 1: App.tsx 축소**

`TABS`를 두 개로 줄이고, 전략 관련 상태(`handoff`, `openStudy`, `clearHandoff`, `easySeed`, `openEasy`, `clearEasySeed`, `StudyTarget` export)와 `STRATEGY_ORDER`/`STRATEGY_LABEL` import, `StrategyPage`/`EasyPage`/`WatchlistPage`/`GuidePage` import를 모두 제거한다:

```tsx
type Tab = "brief" | "account"

const TABS: { id: Tab; label: string; Icon: (props: { className?: string }) => ReactElement }[] = [
  { id: "brief", label: "오늘 브리핑", Icon: IconEasy },
  { id: "account", label: "내 계좌", Icon: IconAccount },
]
```

`<main>` 안은 다음 두 줄만 남긴다:

```tsx
        {tab === "brief" && <BriefPage />}
        {tab === "account" && <AccountPage />}
```

`NavIcons`에서 안 쓰게 된 아이콘(`IconBacktest`, `IconWatchlist`, `IconGuide`)은 import에서 빼고, `NavIcons.tsx` 안의 정의도 함께 지운다.

- [ ] **Step 2: AccountPage에서 onOpenEasy/onStudy prop 제거**

전략 페이지와 쉬운 모드가 사라지므로 `AccountPage`의 `onOpenEasy`/`onStudy` prop과 보유 종목 행의 "쉬운 모드 보기"/"신호 확인" 버튼을 제거한다. 시그니처를 `export function AccountPage()`로 되돌린다.

- [ ] **Step 3: 리밸런싱 카드 이동**

`StrategyPage.tsx`의 `RebalanceCard` 컴포넌트와 `parseTargetWeights` 함수를 통째로 `AccountPage.tsx`로 옮기고, `절세 참고` 카드 바로 위에 `<RebalanceCard />`를 렌더링한다. 필요한 import(`Field`, `Num`, `PctTick`, `useAsync`, `api`)를 `AccountPage.tsx`에 추가한다.

- [ ] **Step 4: 용어 사전을 BriefPage로 옮기기 (GuidePage 삭제 전에 먼저)**

`GuidePage.tsx`의 `TERMS` 배열을 그대로 복사해 `BriefPage.tsx` 맨 아래(표 카드 뒤)에 접이식으로 넣는다:

```tsx
      <details className="card">
        <summary>용어 짧게 보기</summary>
        <div className="stat-grid" style={{ marginTop: 12 }}>
          {TERMS.map((t) => (
            <div key={t.term}>
              <strong>{t.term}</strong>
              <div className="term-note">{t.plain}</div>
            </div>
          ))}
        </div>
      </details>
```

`TERMS` 배열의 필드명(`term`/`plain` 등)은 `GuidePage.tsx`의 실제 정의를 그대로 따를 것 — 위 코드의 필드명이 다르면 실제 정의에 맞춘다.

- [ ] **Step 5: 고아가 된 페이지 파일 삭제**

```bash
cd webapp/frontend/src
git rm pages/EasyPage.tsx pages/StrategyPage.tsx pages/WatchlistPage.tsx pages/GuidePage.tsx
git rm pages/strategy-sections/BacktestSection.tsx pages/strategy-sections/SignalSection.tsx
```

- [ ] **Step 6: 타입체크·린트 통과 확인**

Run: `cd webapp/frontend && npx tsc --noEmit && npm run lint`
Expected: 통과. 남은 참조가 있으면 여기서 에러로 잡히므로, 에러가 가리키는 import 를 제거하고 통과할 때까지 반복한다.

- [ ] **Step 7: 커밋**

```bash
git add -A
git commit -m "brief: 탭 2개로 축소, 리밸런싱 이동, 전략 페이지 삭제"
```

---

### Task 9: 삭제 — 안 쓰는 컴포넌트·라우트·죽은 코드

> **Pre-flight 판정 반영:** 페이지 파일 삭제와 `TERMS` 이동은 Task 8로 옮겨갔다.
> `StrategyResultsTable.tsx`는 **삭제하지 않는다** — 스펙이 "전략별 세부 지표는 기존
> 자세히 보기 접이식 유지"를 명시하고 `SymbolDetail`이 이를 렌더링한다.

**Files:**
- Delete: `webapp/frontend/src/components/TradesTable.tsx`, `components/SensitivityHeatmap.tsx`
- Modify: `webapp/backend/app.py`, `webapp/backend/test_app.py`, `webapp/frontend/src/api.ts`, `webapp/frontend/src/strategyMeta.ts`, `webapp/frontend/src/types.ts`, `webapp/frontend/src/index.css`

- [ ] **Step 1: 안 쓰는 컴포넌트 삭제**

```bash
cd webapp/frontend/src && git rm components/TradesTable.tsx components/SensitivityHeatmap.tsx
```

- [ ] **Step 2: 남은 참조 확인**

Run: `cd webapp/frontend && npx tsc --noEmit`
Expected: 삭제한 파일을 아직 import 하는 곳이 있으면 여기서 에러로 잡힌다. 에러가 가리키는 import를 제거한다. 통과할 때까지 반복.

- [ ] **Step 3: 백엔드 라우트 삭제**

`app.py`에서 `/api/preview-order`와 `/api/optimize-robust-grid` 라우트 함수를 통째로 지운다. `test_app.py`에서 대응 테스트(`test_preview_order_invalid_side_rejected`, `test_optimize_robust_grid_*`)를 정의와 하단 호출부 양쪽에서 지운다.

`order`/`market` import가 다른 라우트에서 계속 쓰이는지 확인하고(`/api/buying-power`가 `order.get_buying_power`를 쓴다), 안 쓰이는 것만 import에서 뺀다.

- [ ] **Step 4: 죽은 프론트 코드 정리**

`api.ts`에서 `previewOrder`, `optimizeRobustGrid`를 지운다. `stresstest`, `optimizeRobust`, `compareAll`, `backtest`, `signal`은 `SymbolDetail`이 계속 쓰므로 남긴다.

`strategyMeta.ts`에서 `PARAM_LABEL`, `STRATEGY_OPTIMIZE_HINT`, `mapRobustParamsToApiParams`, `describeRobustParams`를 지운다. `STRATEGY_LABEL`, `DEFAULT_COUNT`, `ROBUST_COUNT`는 남긴다(각각 어디서 쓰이는지 `grep -rn` 으로 확인 후 판단).

`types.ts`에서 삭제한 응답 타입(`PreviewOrderResponse`, `OptimizeRobustGridResponse`, `Trade` 등)이 더 이상 참조되지 않으면 함께 지운다.

`index.css`에서 삭제된 화면 전용 클래스를 지운다. 판단 기준: `grep -rn "클래스명" src/` 로 참조가 0건인 것만.

- [ ] **Step 5: 전체 검증**

```bash
cd "$(git rev-parse --show-toplevel)"
./venv/bin/python test_mock.py
./venv/bin/python webapp/backend/test_app.py
cd webapp/frontend && npx tsc --noEmit && npm run lint && npm run build
```
Expected: 넷 다 통과

- [ ] **Step 6: 브라우저 확인**

백엔드(`./venv/bin/python webapp/backend/app.py`)와 프론트(`cd webapp/frontend && npm run dev`)를 띄우고 확인한다:
- 오늘 브리핑에 보유 3종목 + 관심 종목이 한 표에 뜨는지, 정렬이 판단 우선순위 순인지
- `지금 받기` 배너가 뜨고, 누르면 수집 후 표가 채워지는지
- 행을 누르면 상세가 펼쳐지고 차트가 그려지는지
- 내 계좌에 리밸런싱 카드가 있는지
- 모바일 폭에서 표가 카드로 바뀌는지

- [ ] **Step 7: 커밋**

```bash
git add -A
git commit -m "brief: 전략 상세 관련 파일·라우트·죽은 코드 삭제"
```

---

## Self-Review 결과

**스펙 커버리지**

| 스펙 요구사항 | 구현 태스크 |
|---|---|
| 탭 2개로 축소 | Task 8 |
| 브리핑 표(보유∪관심, 4컬럼, 정렬) | Task 2, 7 |
| 행 클릭 → 상세 펼침 | Task 6, 7 |
| 관심 종목 제거(보유는 불가) | Task 7 |
| 모바일 카드 전환 | Task 7 (`table-wrap mobile-cards` + `data-label`) |
| `GET /api/brief` | Task 3 |
| mtime 메모이제이션 | Task 1 |
| 캐시 없는 종목 배너 + `POST /api/brief/fetch` | Task 4, 7 |
| 일관성 체크 유지 | Task 6 |
| 내 계좌 + 리밸런싱 승격 | Task 8 |
| 삭제 목록 | Task 8(페이지) + Task 9(컴포넌트·라우트) |
| 용어 사전 이동 | Task 8 Step 4 |

**용어 사전 이동:** Task 8 Step 4에서 `GuidePage.tsx`의 `TERMS` 배열을 `BriefPage` 하단 접이식으로 옮긴 뒤, Step 5에서 파일을 삭제한다.

**타입 일관성 확인**
- `analyze_symbol` 반환 키(`action`/`verdict`/`risk_label`/`max_drawdown_pct`/`error`)가 `_row`의 `**analysis` 전개, `BriefRow` 타입, `BriefPage`의 사용처에서 모두 일치한다.
- `verdict` 값 집합(`buy`/`sell`/`watch`/`risk`/`unknown`)이 백엔드 `VERDICT_ORDER`, 프론트 `VERDICT_LABEL`/`VERDICT_TONE`에서 동일하다.
- `CACHE_DIR`은 `app.py`에 정의하고 Task 3·4 양쪽에서 같은 이름으로 참조한다.
