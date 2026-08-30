"""오프라인 테스트: 실제 토스 API 없이 FastAPI 엔드포인트를 검증한다.

test_mock.py 와 같은 방식(합성 데이터, 실행 스크립트 스타일)을 그대로 따른다 — pytest 는
쓰지 않는다. 실행: `python test_app.py` (webapp/backend 안에서, 또는 절대경로로).
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
import watchlist_store  # noqa: E402
from toss import TossClient, cache, market  # noqa: E402
from toss.config import Credentials  # noqa: E402


def _bars(n: int = 1000, seed: int = 7) -> list[dict]:
    """결정론적 랜덤워크 OHLC — 모든 전략(combo/vote/portfolio 포함)이 워밍업을 채우도록 충분히 길게."""
    start = date(2020, 1, 1)
    rng = random.Random(seed)
    bars = []
    price = 100.0
    for i in range(n):
        o = price
        price += rng.uniform(-1.5, 1.6)
        h = max(o, price) + rng.uniform(0, 1)
        low = min(o, price) - rng.uniform(0, 1)
        bars.append({
            "timestamp": f"{(start + timedelta(days=i)).isoformat()}T00:00:00+09:00",
            "openPrice": o, "highPrice": h, "lowPrice": low, "closePrice": price,
        })
    return bars


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body or {}
        self.content = json.dumps(self._body).encode()
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


def _fake_toss_client() -> TossClient:
    """토큰/계좌/시세 응답을 흉내내는 TossClient. appmod._client 자리에 끼워 넣는다."""
    client = TossClient(creds=Credentials("id", "secret", "12345"))

    def fake_request(method, url, **kw):
        if url.endswith("/oauth2/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/api/v1/accounts"):
            return FakeResp(200, {"result": [
                {"accountNo": "111", "accountSeq": 12345, "accountType": "BROKERAGE"}]})
        if url.endswith("/api/v1/holdings"):
            return FakeResp(200, {"result": {
                "marketValue": {"amount": {"krw": "0", "usd": "1000"}},
                "profitLoss": {"rate": "0.05"},
                "items": [{"symbol": "005930", "name": "삼성전자", "quantity": "1",
                           "lastPrice": "80000", "averagePurchasePrice": "75000",
                           "profitLoss": {"rate": "0.0667"}}],
            }})
        if url.endswith("/api/v1/buying-power"):
            return FakeResp(200, {"result": {"cashBuyingPower": 500000}})
        if url.endswith("/api/v1/prices"):
            return FakeResp(200, {"result": [{"symbol": "005930", "lastPrice": 79000}]})
        if url.endswith("/api/v1/sellable-quantity"):
            return FakeResp(200, {"result": {"sellableQuantity": 3}})
        raise AssertionError(f"예상치 못한 요청: {method} {url}")

    client.session.request = mock.MagicMock(side_effect=fake_request)
    client.session.post = mock.MagicMock(side_effect=lambda url, **kw: fake_request("POST", url, **kw))
    return client


def test_health():
    client = TestClient(appmod.app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    print("✅ /api/health OK")


def test_backtest_ma_with_benchmark():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={"symbol": "TEST", "strategy": "ma", "count": 300})
    assert r.status_code == 200
    body = r.json()
    assert body["result"]["strategy"] == "ma"
    assert "total_return_pct" in body["result"]["metrics"]
    assert "benchmark" in body  # no_benchmark 기본값 False → 바이앤홀드 포함돼야
    print(f"✅ /api/backtest (ma) OK (수익률 {body['result']['metrics']['total_return_pct']:+.2f}%)")


def test_backtest_portfolio_has_correlations():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "portfolio", "count": 1000,
            "allocations": "combo:0.5,vote:0.5", "no_benchmark": True,
        })
    assert r.status_code == 200
    body = r.json()
    assert body["result"]["strategy"] == "portfolio"
    assert body["result"]["correlations"] is not None
    assert "combo-vote" in body["result"]["correlations"]
    assert "benchmark" not in body  # no_benchmark=True 면 생략돼야
    print(f"✅ /api/backtest (portfolio) 상관관계 필드 OK "
          f"({body['result']['correlations']})")


def test_backtest_invalid_strategy_rejected():
    client = TestClient(appmod.app)
    r = client.get("/api/backtest", params={"symbol": "TEST", "strategy": "bogus"})
    assert r.status_code == 422  # FastAPI 쿼리 패턴 검증
    print("✅ /api/backtest 잘못된 strategy 값 거부 OK")


def test_backtest_insufficient_candles_maps_to_400():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=5)):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={"symbol": "TEST", "strategy": "ma", "count": 5})
    assert r.status_code == 400  # backtest.py 의 ValueError → api_error 매핑
    assert "detail" in r.json()
    print("✅ 캔들 부족(ValueError) → HTTP 400 매핑 OK")


def test_backtest_regime_index_reports_coverage():
    stock_bars = _bars(n=300)
    index_bars = _bars(n=150, seed=3)  # 지수 데이터가 더 짧아서 전체 기간을 다 못 덮는다.
    with mock.patch.object(market, "get_all_candles", return_value=stock_bars), \
         mock.patch.object(market, "get_all_index_candles", return_value=index_bars):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "ma", "count": 300,
            "regime_index": "KOSPI", "regime_ma_period": 5, "no_benchmark": True,
        })
    assert r.status_code == 200
    cov = r.json()["regime_coverage"]
    assert cov["index"] == "KOSPI"
    assert cov["total_days"] == 300
    assert 0 < cov["covered_days"] < cov["total_days"]
    assert 0 < cov["coverage_pct"] < 100
    print(f"✅ /api/backtest regime_index 커버리지 정보 포함 OK (커버리지 {cov['coverage_pct']}%)")


def test_backtest_regime_index_unsupported_strategy_rejected():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=1000)):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "portfolio", "count": 1000,
            "allocations": "combo:0.5,vote:0.5", "regime_index": "KOSPI",
        })
    assert r.status_code == 400
    assert "regime_index" in r.json()["detail"]
    print("✅ /api/backtest portfolio+regime_index 조합 거부 OK")


def test_optimize_empty_grid_returns_empty_ranked_not_error():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        # 단기 범위가 전부 장기 범위보다 크거나 같아 유효한 조합이 하나도 없음
        r = client.get("/api/optimize", params={
            "symbol": "TEST", "count": 300,
            "short_min": 30, "short_max": 40, "long_min": 10, "long_max": 20, "step": 5,
        })
    assert r.status_code == 200
    assert r.json()["ranked"] == []
    print("✅ /api/optimize 유효 조합 0건이면 에러 없이 빈 ranked 반환 OK")


def test_compare_includes_all_strategies():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/compare", params={"symbol": "TEST", "count": 1000})
    assert r.status_code == 200
    strategies = {row.get("strategy") for row in r.json()["results"]}
    assert strategies == {"buyhold", "ma", "ibs", "combo", "vbo", "vote", "portfolio"}
    print("✅ /api/compare 전략 7종(바이앤홀드 포함) 전체 응답 OK")


def test_optimize_plain_and_robust():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        plain = client.get("/api/optimize", params={
            "symbol": "TEST", "count": 300, "short_min": 3, "short_max": 8,
            "long_min": 15, "long_max": 30, "step": 5, "top": 3,
        })
        robust = client.get("/api/optimize-robust", params={
            "symbol": "TEST", "count": 1000, "short_min": 3, "short_max": 8,
            "long_min": 15, "long_max": 30, "step": 5, "top": 3,
            "window_days": 252, "step_days": 126,
        })
    assert plain.status_code == 200 and robust.status_code == 200
    assert len(plain.json()["ranked"]) > 0
    assert len(robust.json()["ranked"]) > 0
    assert "win_rate_pct" in robust.json()["ranked"][0]
    print("✅ /api/optimize + /api/optimize-robust 둘 다 결과 반환 OK")


def test_validate_walk_forward():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/validate", params={
            "symbol": "TEST", "count": 600, "train_ratio": 0.7,
            "short_min": 3, "short_max": 8, "long_min": 15, "long_max": 30, "step": 5,
        })
    assert r.status_code == 200
    body = r.json()
    assert "train_result" in body
    assert body["train_result"]["metrics"]["total_return_pct"] is not None
    print("✅ /api/validate walk-forward OK")


def test_stresstest_rolling_windows():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/stresstest", params={
            "symbol": "TEST", "count": 1000, "window_days": 252, "step_days": 126,
        })
    assert r.status_code == 200
    body = r.json()
    assert body["windows_used"] >= 2
    assert "ma" in body["results"]
    assert body["results"]["ma"]["strategy_label"] == "MA 크로스"
    print(f"✅ /api/stresstest OK (구간 {body['windows_used']}개)")


def test_signal_includes_chart_series():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=120)):
        client = TestClient(appmod.app)
        r = client.get("/api/signal", params={"symbol": "TEST", "short": 5, "long": 20})
    assert r.status_code == 200
    body = r.json()
    assert body["signal"] in ("BUY", "SELL", "HOLD")
    assert len(body["dates"]) == len(body["closes"]) == len(body["short_ma"]) == len(body["long_ma"])
    print(f"✅ /api/signal 차트 시계열(종가/이평선) 포함 OK (신호={body['signal']})")


def test_preview_order_invalid_side_rejected():
    client = TestClient(appmod.app)
    r = client.get("/api/preview-order", params={"symbol": "005930", "side": "hold"})
    assert r.status_code == 400
    print("✅ /api/preview-order 잘못된 side 거부 OK")


def test_account_endpoints_with_mocked_client():
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client):
        client = TestClient(appmod.app)
        accounts = client.get("/api/accounts")
        holdings = client.get("/api/holdings")
        buying_power = client.get("/api/buying-power")
        preview = client.get("/api/preview-order", params={"symbol": "005930", "side": "buy"})

    assert accounts.status_code == 200
    assert accounts.json()["accounts"][0]["accountSeq"] == 12345
    assert holdings.status_code == 200
    assert holdings.json()["items"][0]["symbol"] == "005930"
    assert buying_power.status_code == 200
    assert buying_power.json() == {"KRW": 500000.0, "USD": 500000.0}
    assert preview.status_code == 200
    assert preview.json()["side"] == "BUY"
    print("✅ 계좌/보유종목/매수가능금액/미리보기 (모킹된 TossClient) OK")


def test_watchlist_store_add_dedupes_and_remove():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "watchlist.json"
        items = watchlist_store.add({"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}, path=path)
        assert len(items) == 1
        # 같은 symbol 을 다시 추가하면 중복되지 않아야 한다.
        items = watchlist_store.add({"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}, path=path)
        assert len(items) == 1
        items = watchlist_store.add({"symbol": "AAPL", "name": "Apple", "market": "NASDAQ"}, path=path)
        assert len(items) == 2
        items = watchlist_store.remove("005930", path=path)
        assert [i["symbol"] for i in items] == ["AAPL"]
        assert watchlist_store.load(path=path) == items
    print("✅ watchlist_store: 추가(중복 방지)·삭제·로드 OK")


def test_watchlist_store_load_missing_file_returns_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "nope.json"
        assert watchlist_store.load(path=path) == []
    print("✅ watchlist_store.load: 파일 없으면 빈 리스트 OK")


def test_stocks_search_endpoint():
    fake_results = [{"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}]
    with mock.patch.object(cache, "search_stocks", return_value=fake_results) as fake:
        client = TestClient(appmod.app)
        r = client.get("/api/stocks/search", params={"q": "삼성"})
    assert r.status_code == 200
    assert r.json() == {"query": "삼성", "results": fake_results}
    fake.assert_called_once()
    print("✅ /api/stocks/search OK")


def test_stocks_search_blank_query_skips_cache_lookup():
    with mock.patch.object(cache, "search_stocks",
                            side_effect=AssertionError("빈 검색어인데 캐시를 불렀어요")):
        client = TestClient(appmod.app)
        r = client.get("/api/stocks/search", params={"q": "   "})
    assert r.status_code == 200
    assert r.json()["results"] == []
    print("✅ /api/stocks/search 빈 검색어 처리 OK")


def test_watchlist_crud_endpoints():
    store: list[dict] = []

    def fake_load():
        return list(store)

    def fake_add(item):
        if not any(i["symbol"] == item["symbol"] for i in store):
            store.append(item)
        return list(store)

    def fake_remove(symbol):
        store[:] = [i for i in store if i["symbol"] != symbol]
        return list(store)

    with mock.patch.object(watchlist_store, "load", side_effect=fake_load), \
         mock.patch.object(watchlist_store, "add", side_effect=fake_add), \
         mock.patch.object(watchlist_store, "remove", side_effect=fake_remove):
        client = TestClient(appmod.app)
        empty = client.get("/api/watchlist")
        added = client.post("/api/watchlist",
                             json={"symbol": "005930", "name": "삼성전자", "market": "KOSPI"})
        listed = client.get("/api/watchlist")
        removed = client.delete("/api/watchlist/005930")

    assert empty.json() == {"items": []}
    assert added.status_code == 200
    assert added.json()["items"][0]["symbol"] == "005930"
    assert "added_at" in added.json()["items"][0]
    assert listed.json()["items"][0]["symbol"] == "005930"
    assert removed.json() == {"items": []}
    print("✅ /api/watchlist GET/POST/DELETE OK")


if __name__ == "__main__":
    test_health()
    test_backtest_ma_with_benchmark()
    test_backtest_portfolio_has_correlations()
    test_backtest_invalid_strategy_rejected()
    test_backtest_insufficient_candles_maps_to_400()
    test_backtest_regime_index_reports_coverage()
    test_backtest_regime_index_unsupported_strategy_rejected()
    test_optimize_empty_grid_returns_empty_ranked_not_error()
    test_compare_includes_all_strategies()
    test_optimize_plain_and_robust()
    test_validate_walk_forward()
    test_stresstest_rolling_windows()
    test_signal_includes_chart_series()
    test_preview_order_invalid_side_rejected()
    test_account_endpoints_with_mocked_client()
    test_watchlist_store_add_dedupes_and_remove()
    test_watchlist_store_load_missing_file_returns_empty()
    test_stocks_search_endpoint()
    test_stocks_search_blank_query_skips_cache_lookup()
    test_watchlist_crud_endpoints()
    print("\n모든 웹 백엔드 테스트 통과 🎉")
