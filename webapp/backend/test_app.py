"""오프라인 테스트: 실제 토스 API 없이 FastAPI 엔드포인트를 검증한다.

test_mock.py 와 같은 방식(합성 데이터, 실행 스크립트 스타일)을 그대로 따른다 — pytest 는
쓰지 않는다. 실행: `python test_app.py` (webapp/backend 안에서, 또는 절대경로로).
"""
from __future__ import annotations

import json
import os
import random
import stat
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import account_history_store  # noqa: E402
import app as appmod  # noqa: E402
import portfolio_cash_flow_valuation_store  # noqa: E402
import portfolio_evidence_store  # noqa: E402
import portfolio_observation_store  # noqa: E402
import portfolio_store  # noqa: E402
import watchlist_store  # noqa: E402
from toss import TossClient, account, cache, market, order, portfolio  # noqa: E402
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
            return FakeResp(200, {"result": {
                "currency": kw["params"]["currency"], "cashBuyingPower": 500000,
            }})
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


def test_backend_rejects_untrusted_host_header():
    client = TestClient(appmod.app)
    rejected = client.get("/api/health", headers={"Host": "malicious.example"})
    assert rejected.status_code == 400
    assert rejected.text == "Invalid host header"
    allowed = client.get("/api/health", headers={"Host": "localhost:8000"})
    assert allowed.status_code == 200
    print("✅ 로컬 백엔드: 외부 Host 헤더 거부 + localhost 허용 OK")


def test_telegram_status_reflects_env_configuration():
    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "tok", "TOSS_TELEGRAM_CHAT_ID": "1"}):
        client = TestClient(appmod.app)
        r = client.get("/api/telegram-status")
    assert r.status_code == 200
    assert r.json() == {"configured": True}

    with mock.patch.dict(os.environ, {"TOSS_TELEGRAM_BOT_TOKEN": "", "TOSS_TELEGRAM_CHAT_ID": ""}):
        client = TestClient(appmod.app)
        r = client.get("/api/telegram-status")
    assert r.status_code == 200
    assert r.json() == {"configured": False}
    print("✅ /api/telegram-status configured true/false OK")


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


def test_backtest_ma_trailing_stop_and_minute_interval():
    """trailing_stop/interval 쿼리 파라미터가 에러 없이 동작하는지 확인 — 목킹된 캔들이
    실제 1분 간격 timestamp 가 아니어도 market.get_all_candles 호출에 interval 이 그대로
    전달되고 periods_per_year 연율화가 적용되기만 하면 충분하다(간격 자체 검증은 범위 밖)."""
    with mock.patch.object(market, "get_all_candles", return_value=_bars()) as mocked:
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "ma", "trailing_stop": 3, "interval": "1m",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["result"]["strategy"] == "ma"
    assert mocked.call_args.kwargs.get("interval") == "1m"
    print(f"✅ /api/backtest trailing_stop+interval=1m OK "
          f"(수익률 {body['result']['metrics']['total_return_pct']:+.2f}%)")


def test_backtest_ma_new_exit_params_combo():
    """trailing_take_profit/scale_out/guard 쿼리 파라미터 조합이 에러 없이 동작하는지 확인
    (개별 로직 자체는 test_mock.py 에서 검증하고, 여기서는 웹 API 배선만 확인)."""
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "ma", "count": 300,
            "trailing_take_profit": 3, "trailing_take_profit_activate": 5,
            "scale_out_pct": 5, "scale_out_fraction": 0.5,
            "guard_max_losses": 3, "guard_max_drawdown": 20,
        })
    assert r.status_code == 200
    body = r.json()
    assert body["result"]["strategy"] == "ma"
    print(f"✅ /api/backtest(ma) trailing_take_profit+scale_out+guard 파라미터 조합 OK "
          f"(수익률 {body['result']['metrics']['total_return_pct']:+.2f}%)")


def test_backtest_ma_dca_params():
    """DCA 파라미터(position_pct<1과 함께)가 에러 없이 동작하는지, position_pct=1.0(기본값)과
    같이 쓰면 400 으로 거부되는지 확인 — 개별 로직은 test_mock.py 에서 검증."""
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "ma", "count": 300, "position_pct": 0.5,
            "dca_trigger": 5, "dca_fraction": 0.5, "dca_max_adds": 2,
        })
    assert r.status_code == 200
    assert r.json()["result"]["strategy"] == "ma"

    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r_conflict = client.get("/api/backtest", params={
            "symbol": "TEST", "strategy": "ma", "count": 300,  # position_pct 기본값 1.0
            "dca_trigger": 5, "dca_fraction": 0.5, "dca_max_adds": 2,
        })
    assert r_conflict.status_code == 400, "position_pct=1.0(기본값)에서 DCA 쓰면 400 이어야 해요"
    print("✅ /api/backtest(ma) DCA 파라미터 조합 OK + position_pct=1.0과 동시 사용 시 400 거부 OK")


def test_signal_ma_guard_params_accepted():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=300)):
        client = TestClient(appmod.app)
        r = client.get("/api/signal", params={
            "symbol": "TEST", "strategy": "ma", "short": 5, "long": 20,
            "guard_max_losses": 3, "guard_max_drawdown": 20,
        })
    assert r.status_code == 200
    body = r.json()
    assert body["action"] in ("BUY", "SELL", "HOLD")
    print("✅ /api/signal(ma) guard_max_losses/guard_max_drawdown 파라미터 조합 OK")


def test_backtest_invalid_interval_rejected():
    client = TestClient(appmod.app)
    r = client.get("/api/backtest", params={"symbol": "TEST", "strategy": "ma", "interval": "1h"})
    assert r.status_code == 422  # FastAPI 쿼리 패턴 검증
    print("✅ /api/backtest 잘못된 interval 값 거부 OK")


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


def test_optimize_robust_all_strategies_return_ranked():
    """/api/optimize-robust 는 전략 페이지의 자동 프리셋(백테스트/신호확인)이 의존하는
    핵심 엔드포인트라 6개 전략 전부에서 동작해야 한다. /api/optimize(일반)와 /api/validate
    (walk-forward)는 이걸 쓰는 화면(OptimizeSection)이 없어져서 함께 삭제됐다."""
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        for strategy in ("ma", "ibs", "vbo", "combo", "vote", "portfolio"):
            r = client.get("/api/optimize-robust", params={
                "symbol": "TEST", "strategy": strategy, "count": 1000, "top": 3,
                "window_days": 252, "step_days": 126,
            })
            assert r.status_code == 200, (strategy, r.text)
            assert len(r.json()["ranked"]) > 0, strategy
            assert "win_rate_pct" in r.json()["ranked"][0]
    print("✅ /api/optimize-robust 6개 전략 전부 ranked 반환 OK")


def test_optimize_robust_grid_returns_full_grid_with_axes():
    """/api/optimize-robust-grid 는 optimize-robust 와 달리 top 으로 잘라내지 않고
    STRATEGY_PARAM_GRIDS 의 전체 조합을 axes 와 함께 반환해야 한다(히트맵용)."""
    from toss import backtest

    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)

        r_ma = client.get("/api/optimize-robust-grid", params={
            "symbol": "TEST", "strategy": "ma", "count": 1000,
            "window_days": 252, "step_days": 126,
        })
        assert r_ma.status_code == 200, r_ma.text
        body_ma = r_ma.json()
        assert body_ma["axes"] == ["short_window", "long_window"]
        ma_grid = backtest.STRATEGY_PARAM_GRIDS["ma"]
        max_combos = sum(
            1 for s in ma_grid["short_window"] for l in ma_grid["long_window"] if s < l
        )
        assert 0 < len(body_ma["ranked"]) <= max_combos
        assert "short_window" in body_ma["ranked"][0]
        assert "long_window" in body_ma["ranked"][0]

        r_ibs = client.get("/api/optimize-robust-grid", params={
            "symbol": "TEST", "strategy": "ibs", "count": 1000,
            "window_days": 252, "step_days": 126,
        })
        assert r_ibs.status_code == 200, r_ibs.text
        body_ibs = r_ibs.json()
        assert body_ibs["axes"] == ["buy_threshold", "sell_threshold"]
        ibs_grid = backtest.STRATEGY_PARAM_GRIDS["ibs"]
        expected_ibs_combos = len(ibs_grid["buy_threshold"]) * len(ibs_grid["sell_threshold"])
        assert len(body_ibs["ranked"]) == expected_ibs_combos

    print("✅ /api/optimize-robust-grid ma/ibs 전체 격자 + axes 반환 OK")


def test_optimize_robust_grid_rejects_portfolio_strategy():
    """portfolio 는 배분 비중이라 2차원 격자 개념이 안 맞아 지원하지 않는다 (422 검증)."""
    client = TestClient(appmod.app)
    r = client.get("/api/optimize-robust-grid", params={
        "symbol": "TEST", "strategy": "portfolio", "count": 1000,
    })
    assert r.status_code == 422
    print("✅ /api/optimize-robust-grid portfolio 전략 거부(422) OK")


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
    print(f"✅ /api/stresstest(전체) OK (구간 {body['windows_used']}개)")


def test_stresstest_single_strategy_filter():
    with mock.patch.object(market, "get_all_candles", return_value=_bars()):
        client = TestClient(appmod.app)
        r = client.get("/api/stresstest", params={
            "symbol": "TEST", "strategy": "ibs", "count": 1000, "window_days": 252, "step_days": 126,
        })
    assert r.status_code == 200
    body = r.json()
    assert set(body["results"].keys()) == {"ibs"}
    print("✅ /api/stresstest strategy 필터 시 해당 전략만 반환 OK")


def test_signal_all_strategies():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=1000)):
        client = TestClient(appmod.app)
        for strategy in ("ma", "ibs", "vbo", "combo", "vote", "portfolio"):
            r = client.get("/api/signal", params={"symbol": "TEST", "strategy": strategy})
            assert r.status_code == 200, (strategy, r.text)
            body = r.json()
            assert body["action"] in ("BUY", "SELL", "HOLD", "MIXED"), strategy
            assert len(body["dates"]) == len(body["closes"])
    print("✅ /api/signal 6개 전략 전부 action 반환 OK")


def test_signal_ma_includes_chart_series():
    with mock.patch.object(market, "get_all_candles", return_value=_bars(n=120)):
        client = TestClient(appmod.app)
        r = client.get("/api/signal", params={"symbol": "TEST", "strategy": "ma", "short": 5, "long": 20})
    assert r.status_code == 200
    body = r.json()
    assert body["action"] in ("BUY", "SELL", "HOLD")
    assert len(body["dates"]) == len(body["closes"]) == len(body["short_ma"]) == len(body["long_ma"])
    print(f"✅ /api/signal(ma) 차트 시계열(종가/이평선) 포함 OK (신호={body['action']})")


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


def test_account_history_store_load_missing_file_returns_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "nope.json"
        assert account_history_store.load(path=path) == []
    print("✅ account_history_store.load: 파일 없으면 빈 리스트 OK")


def test_account_history_store_append_accumulates_and_trims():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "account_history.json"
        items = account_history_store.append({"timestamp": "t1"}, path=path)
        assert len(items) == 1
        items = account_history_store.append({"timestamp": "t2"}, path=path)
        assert [i["timestamp"] for i in items] == ["t1", "t2"]
        assert account_history_store.load(path=path) == items

        # max_entries 를 넘으면 오래된 것부터 버려야 한다.
        items = account_history_store.append({"timestamp": "t3"}, path=path, max_entries=2)
        assert [i["timestamp"] for i in items] == ["t2", "t3"]
        assert account_history_store.load(path=path) == items
    print("✅ account_history_store: 누적 저장 + max_entries 초과 시 오래된 것부터 삭제 OK")


def test_account_history_store_same_day_overwrites_instead_of_accumulating():
    """웹 콘솔은 새로고침할 때마다 스냅샷을 기록하므로(하루에도 여러 번), 같은 날짜 안에서는
    새 항목을 추가하지 않고 마지막 항목을 최신 값으로 덮어써야 한다 — 안 그러면 max_entries
    가정("하루 1번 기준 10년치")이 실제로는 훨씬 짧은 기간만 버티게 된다."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "account_history.json"
        account_history_store.append({"timestamp": "2026-09-01T09:00:00+00:00", "profit_loss_rate": 0.01}, path=path)
        items = account_history_store.append(
            {"timestamp": "2026-09-01T15:00:00+00:00", "profit_loss_rate": 0.02}, path=path)
        assert len(items) == 1
        assert items[0]["profit_loss_rate"] == 0.02

        items = account_history_store.append(
            {"timestamp": "2026-09-02T09:00:00+00:00", "profit_loss_rate": 0.03}, path=path)
        assert len(items) == 2
        assert [i["timestamp"][:10] for i in items] == ["2026-09-01", "2026-09-02"]
    print("✅ account_history_store: 같은 날짜 재기록 시 추가 대신 덮어쓰기 OK")


def test_account_history_snapshot_endpoint_accumulates():
    """DEFAULT_PATH 는 함수 기본인자로 이미 바인딩돼 있어 모듈 속성만 바꿔선 안 먹힌다
    (watchlist 엔드포인트 테스트와 같은 이유로) — account_history_store.load/append 자체를
    인메모리 리스트로 모킹한다."""
    store: list[dict] = []

    def fake_load():
        return list(store)

    def fake_append(snapshot):
        store.append(snapshot)
        return list(store)

    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(account_history_store, "load", side_effect=fake_load), \
         mock.patch.object(account_history_store, "append", side_effect=fake_append):
        client = TestClient(appmod.app)
        first = client.post("/api/account-history/snapshot")
        second = client.post("/api/account-history/snapshot")
        listed = client.get("/api/account-history")

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(second.json()["items"]) == 2
    assert len(listed.json()["items"]) == 2
    snap = listed.json()["items"][0]
    assert snap["market_value_usd"] == 1000.0
    assert snap["market_value_krw"] == 0.0
    assert snap["profit_loss_rate"] == 0.05
    assert "timestamp" in snap
    print("✅ /api/account-history/snapshot 누적 + /api/account-history 조회 OK")


def test_account_history_store_round_trips_market_value_krw_converted():
    """market_value_krw_converted 는 선택 필드다 — 저장→로드 라운드트립에서 값이
    그대로 보존돼야 한다(과거 기록에는 이 키가 없을 수도 있는 것과는 별개 관심사)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "account_history.json"
        snapshot = {
            "timestamp": "2026-09-02T09:00:00+00:00",
            "market_value_krw": 1_000_000.0,
            "market_value_usd": 700.0,
            "market_value_krw_converted": 700.0 * 1400.0,
            "profit_loss_rate": 0.05,
        }
        account_history_store.append(snapshot, path=path)
        items = account_history_store.load(path=path)
        assert items[0]["market_value_krw_converted"] == 980_000.0
    print("✅ account_history_store: market_value_krw_converted 라운드트립 OK")


def test_portfolio_observation_store_is_private_and_never_overwrites_same_month():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "portfolio_observations.json"
        first = {
            "recorded_at": "2026-08-01T09:00:00+09:00",
            "policy_fingerprint": "v10-current",
            "total_value_krw": 10_000_000,
        }
        items = portfolio_observation_store.append(first, path=path)
        assert items == [first]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        stored_file = json.loads(path.read_text(encoding="utf-8"))
        assert stored_file["schema_version"] == 1
        assert stored_file["record_integrity_version"] == 1
        assert stored_file["data_source"] == "portfolio_observation_store"
        assert stored_file["record_count"] == 1
        assert stored_file["items"] == [first]
        assert portfolio.verify_account_observation_file(stored_file)["valid"] is True
        assert portfolio_observation_store.metadata(path)["status"] == "sealed"
        try:
            portfolio_observation_store.append({
                **first, "recorded_at": "2026-08-25T09:00:00+09:00",
            }, path=path)
        except ValueError as exc:
            assert "한 달에 한 번" in str(exc)
        else:
            raise AssertionError("같은 정책·같은 달 관찰을 덮어쓰면 안 됩니다.")
        checkpoint = {
            **first,
            "recorded_at": "2026-08-10T09:00:00+09:00",
            "observation_role": "loss_checkpoint",
        }
        items = portfolio_observation_store.append(checkpoint, path=path)
        assert len(items) == 2 and items[-1] == checkpoint
        try:
            portfolio_observation_store.append({
                **checkpoint, "recorded_at": "2026-08-10T17:00:00+09:00",
            }, path=path)
        except ValueError as exc:
            assert "하루에 한 번" in str(exc)
        else:
            raise AssertionError("같은 날 손실 체크포인트를 중복 기록하면 안 됩니다.")
        items = portfolio_observation_store.append({
            **first,
            "recorded_at": "2026-08-25T09:00:00+09:00",
            "policy_fingerprint": "v10-new-policy",
        }, path=path)
        assert len(items) == 3
        items, amended = portfolio_observation_store.amend_external_cash_flows(
            first["recorded_at"], first["policy_fingerprint"],
            [{"occurred_on": "2026-08-01", "amount_krw": 100_000}],
            "누락 입금 추가", "2026-09-01T10:00:00+09:00", path=path,
        )
        assert amended["total_value_krw"] == first["total_value_krw"]
        assert amended["external_cash_flows"][0]["amount_krw"] == 100_000
        audit = amended["amendment_history"][0]
        assert audit["reason"] == "누락 입금 추가"
        assert audit["previous_external_cash_flows"] == []
        assert audit["replacement_external_cash_flows"] == amended["external_cash_flows"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        try:
            portfolio_observation_store.amend_external_cash_flows(
                first["recorded_at"], first["policy_fingerprint"],
                amended["external_cash_flows"], "같은 값", "2026-09-01T11:00:00+09:00",
                path=path,
            )
        except ValueError as exc:
            assert "다른 입·출금" in str(exc)
        else:
            raise AssertionError("같은 값으로 감사이력을 부풀리면 안 됩니다.")
        integrity_path = Path(tmpdir) / "portfolio_observations_integrity.json"
        signed = _signed_pilot_observation({
            "recorded_at": "2026-09-01T09:00:00+09:00",
            "policy_fingerprint": (
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-integrity-store-test"
            ),
            "total_value_krw": 10_000_000,
            "external_cash_flows": [],
        }, role="monthly_observation")
        portfolio_observation_store.append(signed, path=integrity_path)
        tampered = {
            **signed,
            "recorded_at": "2026-10-01T09:00:00+09:00",
            "total_value_krw": 9_000_000,
        }
        try:
            portfolio_observation_store.append(tampered, path=integrity_path)
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("손상된 보호 형식 관찰을 저장하면 안 됩니다.")
        disguised = {
            **signed,
            "recorded_at": "2026-10-01T09:00:00+09:00",
            "policy_fingerprint": "p29-disguised-store-record",
        }
        try:
            portfolio_observation_store.append(disguised, path=integrity_path)
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("보호 형식 관찰의 정책 지문 손상을 저장하면 안 됩니다.")
        _, signed_amended = portfolio_observation_store.amend_external_cash_flows(
            signed["recorded_at"], signed["policy_fingerprint"],
            [{"occurred_on": "2026-09-01", "amount_krw": 100_000}],
            "누락 입금 추가", "2026-09-02T10:00:00+09:00", path=integrity_path,
        )
        assert portfolio.verify_account_observation_record(
            signed_amended, required=True,
        )["valid"] is True
        assert signed_amended["record_sha256"] != signed["record_sha256"]
        sealed_file = json.loads(integrity_path.read_text(encoding="utf-8"))
        assert sealed_file["record_count"] == 1
        assert sealed_file["observations_sha256"] == (
            portfolio.account_observations_fingerprint([signed_amended])
        )
        damaged_file = {**sealed_file, "items": []}
        integrity_path.write_text(json.dumps(damaged_file), encoding="utf-8")
        try:
            portfolio_observation_store.load(integrity_path)
        except ValueError as exc:
            assert "항목 개수" in str(exc) or "SHA-256" in str(exc)
        else:
            raise AssertionError("관찰 행 삭제를 전체 파일 봉인 없이 허용하면 안 됩니다.")
        damaged_row = {**signed_amended, "total_value_krw": 1}
        valid_envelope_with_damaged_row = portfolio.seal_account_observation_file(
            [damaged_row],
        )
        integrity_path.write_text(
            json.dumps(valid_envelope_with_damaged_row), encoding="utf-8",
        )
        try:
            portfolio_observation_store.load(integrity_path)
        except ValueError as exc:
            assert "1번 레코드 무결성" in str(exc)
        else:
            raise AssertionError("파일 봉인만 맞는 손상 관찰 행을 신뢰하면 안 됩니다.")
        portfolio_observation_store.save([signed_amended], integrity_path)

        bare_current_path = Path(tmpdir) / "bare_current_observations.json"
        bare_current_path.write_text(json.dumps([signed_amended]), encoding="utf-8")
        try:
            portfolio_observation_store.load(bare_current_path)
        except ValueError as exc:
            assert "전체 파일 봉인 없이" in str(exc)
        else:
            raise AssertionError("현재 p33 관찰을 미봉인 목록에서 신뢰하면 안 됩니다.")

        legacy_path = Path(tmpdir) / "legacy_observations.json"
        legacy = {
            "recorded_at": "2025-12-01T09:00:00+09:00",
            "policy_fingerprint": "p31-legacy-audit",
            "observation_role": "initial_baseline",
        }
        legacy_path.write_text(json.dumps([legacy]), encoding="utf-8")
        assert portfolio_observation_store.load(legacy_path) == [legacy]
        assert portfolio_observation_store.metadata(legacy_path)["status"] == (
            "legacy_audit_only"
        )
        current_after_legacy = _signed_pilot_observation({
            "recorded_at": "2026-11-01T09:00:00+09:00",
            "policy_fingerprint": (
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-migration-test"
            ),
            "total_value_krw": 10_000_000,
            "external_cash_flows": [],
        }, role="initial_baseline")
        assert portfolio_observation_store.append(
            current_after_legacy, path=legacy_path,
        ) == [legacy, current_after_legacy]
        assert portfolio_observation_store.metadata(legacy_path)["status"] == "sealed"
        reordered_file = json.loads(legacy_path.read_text(encoding="utf-8"))
        reordered_file["items"] = list(reversed(reordered_file["items"]))
        legacy_path.write_text(json.dumps(reordered_file), encoding="utf-8")
        try:
            portfolio_observation_store.load(legacy_path)
        except ValueError as exc:
            assert "목록 SHA-256" in str(exc) or "전체 SHA-256" in str(exc)
        else:
            raise AssertionError("관찰 행 순서 변경을 전체 파일 봉인 없이 허용하면 안 됩니다.")
        capacity_path = Path(tmpdir) / "portfolio_observations_capacity.json"
        kept = [
            {
                "recorded_at": "2026-01-01T09:00:00+09:00",
                "policy_fingerprint": "capacity-a",
                "observation_role": "initial_baseline",
            },
            {
                "recorded_at": "2026-02-01T09:00:00+09:00",
                "policy_fingerprint": "capacity-b",
                "observation_role": "initial_baseline",
            },
        ]
        portfolio_observation_store.append(kept[0], path=capacity_path, max_entries=2)
        portfolio_observation_store.append(kept[1], path=capacity_path, max_entries=2)
        try:
            portfolio_observation_store.append({
                "recorded_at": "2026-03-01T09:00:00+09:00",
                "policy_fingerprint": "capacity-c",
                "observation_role": "initial_baseline",
            }, path=capacity_path, max_entries=2)
        except ValueError as exc:
            assert "자동 삭제하지 않습니다" in str(exc)
        else:
            raise AssertionError("저장 상한에서 과거 관찰을 잘라내면 안 됩니다.")
        assert portfolio_observation_store.load(capacity_path) == kept
        concurrent_path = Path(tmpdir) / "portfolio_observations_concurrent.json"
        original_load = portfolio_observation_store.load

        def slow_load(path=concurrent_path):
            loaded = original_load(path)
            time.sleep(0.005)
            return loaded

        concurrent_items = [
            {
                "recorded_at": "2026-04-01T09:00:00+09:00",
                "policy_fingerprint": f"concurrent-{index}",
                "observation_role": "initial_baseline",
            }
            for index in range(16)
        ]
        with mock.patch.object(
            portfolio_observation_store, "load", side_effect=slow_load,
        ), ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(
                lambda item: portfolio_observation_store.append(
                    item, path=concurrent_path,
                ),
                concurrent_items,
            ))
        loaded_concurrent = original_load(concurrent_path)
        assert len(loaded_concurrent) == len(concurrent_items)
        assert {
            item["policy_fingerprint"] for item in loaded_concurrent
        } == {
            item["policy_fingerprint"] for item in concurrent_items
        }
        lock_path = concurrent_path.parent / f".{concurrent_path.name}.lock"
        assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
    print("✅ portfolio_observation_store: 0600·목록 전체 봉인·동시쓰기·중복/자동삭제 방지·정정 감사이력 OK")


def test_portfolio_cash_flow_valuation_store_is_private_and_preserves_rechecks():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "portfolio_cash_flow_valuations.json"
        valuation = {
            "schema_version": 1,
            "valuation_id": "valuation-1",
            "recorded_at": "2026-09-05T09:00:00+09:00",
            "expected_occurrence_on": "2026-09-05",
            "expected_amount_krw": 1_000_000,
            "policy_fingerprint": "p16-current",
            "total_value_krw": 10_500_000,
            "data_source": "toss_account_query",
        }
        items = portfolio_cash_flow_valuation_store.append(valuation, path=path)
        assert items == [valuation]
        assert portfolio_cash_flow_valuation_store.load(path) == [valuation]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        rechecked = {
            **valuation,
            "valuation_id": "valuation-2",
            "recorded_at": "2026-09-05T09:01:00+09:00",
            "total_value_krw": 10_510_000,
        }
        items = portfolio_cash_flow_valuation_store.append(rechecked, path=path)
        assert items == [valuation, rechecked]
        try:
            portfolio_cash_flow_valuation_store.append(valuation, path=path)
        except ValueError as exc:
            assert "이미 있어요" in str(exc)
        else:
            raise AssertionError("같은 평가 식별자를 중복 저장하면 안 됩니다.")
        integrity_path = Path(tmpdir) / "cash_flow_valuation_integrity.json"
        signed = _signed_cash_flow_valuation({
            "valuation_id": "a" * 64,
            "recorded_at": "2026-09-05T09:00:00+09:00",
            "expected_occurrence_on": "2026-09-05",
            "expected_amount_krw": 1_000_000,
            "policy_fingerprint": (
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-valuation-store"
            ),
            "total_value_krw": 10_500_000,
        })
        portfolio_cash_flow_valuation_store.append(signed, path=integrity_path)
        sealed_file = json.loads(integrity_path.read_text(encoding="utf-8"))
        assert sealed_file["record_count"] == 1
        assert sealed_file["valuations_sha256"] == (
            portfolio.account_cash_flow_valuations_fingerprint([signed])
        )
        assert portfolio.verify_account_cash_flow_valuation_file(
            sealed_file,
        )["valid"] is True
        assert portfolio_cash_flow_valuation_store.metadata(
            integrity_path,
        )["status"] == "sealed"
        damaged = {**signed, "total_value_krw": 1}
        try:
            portfolio_cash_flow_valuation_store.append(
                damaged, path=integrity_path,
            )
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("손상된 현금흐름 시점 평가를 저장하면 안 됩니다.")
        disguised = {
            **signed,
            "valuation_id": "b" * 64,
            "policy_fingerprint": "p30-disguised-valuation",
        }
        try:
            portfolio_cash_flow_valuation_store.append(
                disguised, path=integrity_path,
            )
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("보호 스키마의 정책 지문 손상을 저장하면 안 됩니다.")
        damaged_file = {**sealed_file, "items": []}
        integrity_path.write_text(json.dumps(damaged_file), encoding="utf-8")
        try:
            portfolio_cash_flow_valuation_store.load(integrity_path)
        except ValueError as exc:
            assert "항목 개수" in str(exc) or "SHA-256" in str(exc)
        else:
            raise AssertionError("현금흐름 평가 삭제를 전체 파일 봉인 없이 허용하면 안 됩니다.")
        valid_envelope_with_damaged_row = (
            portfolio.seal_account_cash_flow_valuation_file([damaged])
        )
        integrity_path.write_text(
            json.dumps(valid_envelope_with_damaged_row), encoding="utf-8",
        )
        try:
            portfolio_cash_flow_valuation_store.load(integrity_path)
        except ValueError as exc:
            assert "1번 레코드 무결성" in str(exc)
        else:
            raise AssertionError("파일 봉인만 맞는 손상 현금흐름 평가 행을 신뢰하면 안 됩니다.")
        portfolio_cash_flow_valuation_store.save([signed], integrity_path)

        bare_current_path = Path(tmpdir) / "bare_current_valuations.json"
        bare_current_path.write_text(json.dumps([signed]), encoding="utf-8")
        try:
            portfolio_cash_flow_valuation_store.load(bare_current_path)
        except ValueError as exc:
            assert "전체 파일 봉인 없이" in str(exc)
        else:
            raise AssertionError("현재 p33 현금흐름 평가를 미봉인 목록에서 신뢰하면 안 됩니다.")

        legacy_path = Path(tmpdir) / "legacy_cash_flow_valuations.json"
        legacy_signed = _signed_cash_flow_valuation({
            **signed,
            "valuation_id": "c" * 64,
            "policy_fingerprint": "p32-legacy-cash-flow-valuation",
        })
        legacy_path.write_text(json.dumps([legacy_signed]), encoding="utf-8")
        assert portfolio_cash_flow_valuation_store.load(legacy_path) == [
            legacy_signed,
        ]
        assert portfolio_cash_flow_valuation_store.metadata(
            legacy_path,
        )["status"] == "legacy_audit_only"
        current_after_legacy = _signed_cash_flow_valuation({
            **signed,
            "valuation_id": "d" * 64,
            "recorded_at": "2026-09-05T09:02:00+09:00",
            "policy_fingerprint": (
                f"p{portfolio.ACCOUNT_PILOT_POLICY_VERSION}-migration-test"
            ),
        })
        assert portfolio_cash_flow_valuation_store.append(
            current_after_legacy, path=legacy_path,
        ) == [legacy_signed, current_after_legacy]
        assert portfolio_cash_flow_valuation_store.metadata(
            legacy_path,
        )["status"] == "sealed"
        reordered_file = json.loads(legacy_path.read_text(encoding="utf-8"))
        reordered_file["items"] = list(reversed(reordered_file["items"]))
        legacy_path.write_text(json.dumps(reordered_file), encoding="utf-8")
        try:
            portfolio_cash_flow_valuation_store.load(legacy_path)
        except ValueError as exc:
            assert "목록 SHA-256" in str(exc) or "전체 SHA-256" in str(exc)
        else:
            raise AssertionError("현금흐름 평가 순서 변경을 전체 파일 봉인 없이 허용하면 안 됩니다.")
        capacity_path = Path(tmpdir) / "portfolio_cash_flow_valuations_capacity.json"
        portfolio_cash_flow_valuation_store.append(
            valuation, path=capacity_path, max_entries=2,
        )
        portfolio_cash_flow_valuation_store.append(
            rechecked, path=capacity_path, max_entries=2,
        )
        try:
            portfolio_cash_flow_valuation_store.append({
                **valuation,
                "valuation_id": "valuation-3",
                "recorded_at": "2026-09-05T09:02:00+09:00",
            }, path=capacity_path, max_entries=2)
        except ValueError as exc:
            assert "자동 삭제하지 않습니다" in str(exc)
        else:
            raise AssertionError("저장 상한에서 과거 현금흐름 평가를 잘라내면 안 됩니다.")
        assert portfolio_cash_flow_valuation_store.load(capacity_path) == [
            valuation, rechecked,
        ]
        concurrent_path = Path(tmpdir) / "cash_flow_valuations_concurrent.json"
        original_load = portfolio_cash_flow_valuation_store.load

        def slow_load(path=concurrent_path):
            loaded = original_load(path)
            time.sleep(0.005)
            return loaded

        concurrent_items = [
            {
                **valuation,
                "valuation_id": f"concurrent-valuation-{index}",
                "recorded_at": f"2026-09-05T09:{index:02d}:00+09:00",
            }
            for index in range(16)
        ]
        with mock.patch.object(
            portfolio_cash_flow_valuation_store, "load", side_effect=slow_load,
        ), ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(
                lambda item: portfolio_cash_flow_valuation_store.append(
                    item, path=concurrent_path,
                ),
                concurrent_items,
            ))
        loaded_concurrent = original_load(concurrent_path)
        assert len(loaded_concurrent) == len(concurrent_items)
        assert {
            item["valuation_id"] for item in loaded_concurrent
        } == {
            item["valuation_id"] for item in concurrent_items
        }
        assert portfolio_cash_flow_valuation_store.metadata(
            concurrent_path,
        )["status"] == "sealed"
    print("✅ portfolio_cash_flow_valuation_store: 0600·목록 전체 봉인·동시쓰기·재평가·자동삭제 금지·동일 ID 차단 OK")


def test_account_history_snapshot_endpoint_includes_krw_converted_when_exchange_rate_ok():
    """환율 조회(market.get_exchange_rate)는 항상 mock 처리 — 실제 네트워크 호출 금지."""
    store: list[dict] = []

    def fake_load():
        return list(store)

    def fake_append(snapshot):
        store.append(snapshot)
        return list(store)

    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(account_history_store, "load", side_effect=fake_load), \
         mock.patch.object(account_history_store, "append", side_effect=fake_append), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0):
        client = TestClient(appmod.app)
        r = client.post("/api/account-history/snapshot")

    assert r.status_code == 200
    snap = r.json()["items"][0]
    assert snap["market_value_usd"] == 1000.0
    assert snap["market_value_krw_converted"] == 1_400_000.0
    print("✅ /api/account-history/snapshot: 환율 조회 성공 시 market_value_krw_converted 계산 OK")


def test_account_history_snapshot_endpoint_survives_exchange_rate_failure():
    """환율 조회가 실패해도(필드명 불확실성 등으로) 스냅샷 자체는 계속 저장돼야 한다."""
    store: list[dict] = []

    def fake_load():
        return list(store)

    def fake_append(snapshot):
        store.append(snapshot)
        return list(store)

    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(account_history_store, "load", side_effect=fake_load), \
         mock.patch.object(account_history_store, "append", side_effect=fake_append), \
         mock.patch.object(market, "get_exchange_rate", side_effect=RuntimeError("환율 필드를 못 찾음")):
        client = TestClient(appmod.app)
        r = client.post("/api/account-history/snapshot")

    assert r.status_code == 200
    snap = r.json()["items"][0]
    assert snap["market_value_usd"] == 1000.0
    assert snap["market_value_krw_converted"] is None
    print("✅ /api/account-history/snapshot: 환율 조회 실패해도 스냅샷은 저장 OK")


def test_tax_summary_endpoint_computes_unrealized_gain_and_hint():
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0):
        client = TestClient(appmod.app)
        r = client.get("/api/tax-summary")

    assert r.status_code == 200
    body = r.json()
    assert body["exchange_rate_usd_krw"] == 1400.0
    assert body["exchange_rate_error"] is None
    assert "note" in body and len(body["note"]) > 0
    item = body["items"][0]
    assert item["symbol"] == "005930"
    # 고정값(홀딩 mock): quantity=1, lastPrice=80000, averagePurchasePrice=75000, currency 미지정→KRW
    assert item["currency"] == "KRW"
    assert item["unrealized_gain_native"] == 5000.0
    assert item["unrealized_gain_krw"] == 5000.0
    assert item["tax_hint"]["would_be_taxable"] is False
    print("✅ /api/tax-summary: 미실현 손익 계산 + 절세 안내 OK")


def test_tax_summary_endpoint_reports_exchange_rate_error_without_failing():
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(market, "get_exchange_rate", side_effect=RuntimeError("환율 필드를 못 찾음")):
        client = TestClient(appmod.app)
        r = client.get("/api/tax-summary")

    assert r.status_code == 200
    body = r.json()
    assert body["exchange_rate_usd_krw"] is None
    assert body["exchange_rate_error"] is not None
    # 보유 종목이 KRW 라 환율 실패와 무관하게 손익 계산은 그대로 된다.
    assert body["items"][0]["unrealized_gain_krw"] == 5000.0
    print("✅ /api/tax-summary: 환율 조회 실패해도 200 응답 + 에러 사유 노출 OK")


def test_rebalance_plan_endpoint_computes_suggestions():
    """고정값(홀딩 mock): 005930 quantity=1, lastPrice=80000 → 평가금액 80,000원(KRW)뿐.
    목표 50/50 이면 005930 은 과다보유(SELL), 069500 은 아직 안 산 종목(BUY) 제안이 나와야 한다."""
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0):
        client = TestClient(appmod.app)
        r = client.post("/api/rebalance-plan",
                         json={"target_weights": {"005930": 0.5, "069500": 0.5}})

    assert r.status_code == 200
    body = r.json()
    assert body["total_value"] == 80_000.0
    assert body["current_weights"]["005930"] == 100.0
    assert body["current_weights"]["069500"] == 0.0
    by_symbol = {s["symbol"]: s for s in body["suggestions"]}
    assert by_symbol["005930"]["action"] == "SELL"
    assert by_symbol["005930"]["amount"] == 40_000.0
    assert by_symbol["069500"]["action"] == "BUY"
    assert by_symbol["069500"]["amount"] == 40_000.0
    print("✅ /api/rebalance-plan: 과다/과소 보유 종목 리밸런싱 제안 계산 OK")


def test_rebalance_plan_endpoint_rejects_target_weights_not_summing_to_one():
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0):
        client = TestClient(appmod.app)
        r = client.post("/api/rebalance-plan",
                         json={"target_weights": {"005930": 0.4, "069500": 0.4}})

    assert r.status_code == 400
    assert "1.0" in r.json()["detail"]
    print("✅ /api/rebalance-plan: target_weights 합이 1.0이 아니면 400 OK")


def test_rebalance_plan_excludes_symbols_when_exchange_rate_unavailable():
    """환율 조회가 실패하면 해외(비 KRW) 종목은 계산에서 빠지는데, 그 사실이 응답에
    excluded_symbols/note 로 남아야 한다 — 자기점검 중 발견: 안 남기면 "왜 갑자기
    전량 매도 대상으로 나오지" 하고 사용자가 이유 없이 헷갈리게 된다."""
    fake_holdings = {
        "items": [
            {"symbol": "005930", "quantity": "1", "lastPrice": "80000", "currency": "KRW"},
            {"symbol": "AAPL", "quantity": "2", "lastPrice": "200", "currency": "USD"},
        ],
    }
    fake_client = _fake_toss_client()
    with mock.patch.object(appmod, "_client", fake_client), \
         mock.patch.object(account, "get_holdings", return_value=fake_holdings), \
         mock.patch.object(market, "get_exchange_rate", side_effect=RuntimeError("환율 조회 실패")):
        client = TestClient(appmod.app)
        r = client.post("/api/rebalance-plan", json={"target_weights": {"005930": 1.0}})

    assert r.status_code == 200
    body = r.json()
    assert body["excluded_symbols"] == ["AAPL"]
    assert "AAPL" in body["note"]
    assert body["total_value"] == 80_000.0, "AAPL 은 제외되고 005930 평가금액만 잡혀야 해요"
    print("✅ /api/rebalance-plan: 환율 조회 실패 시 해외 종목 제외 + excluded_symbols 안내 OK")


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

        # 같은 판단 내에서 보유가 관심보다 앞에 온다 (not held 타이브레이크).
        both_idx = rows.index(next(r for r in rows if r["symbol"] == "BOTH"))
        watch_idx = rows.index(next(r for r in rows if r["symbol"] == "WATCH"))
        assert both_idx < watch_idx, f"BOTH(보유)가 WATCH(관심)보다 뒤에 있음: {both_idx} vs {watch_idx}"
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


def test_brief_endpoint_returns_rows_without_network():
    """계좌는 목으로, 캔들은 임시 캐시로 — 실네트워크 없이 브리핑이 완성된다."""
    import brief
    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("005930", "1d", _bars(300), cache_dir=td)

        # watchlist_store.load 는 기본인자로 DEFAULT_PATH 를 def 시점에 바인딩한다 —
        # 모듈 속성만 패치하면 안 먹으므로 함수 자체를 목한다
        # (기존 test_watchlist_crud_endpoints 와 같은 방식).
        with mock.patch.object(appmod, "_client", _fake_toss_client()), \
             mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.watchlist_store, "load",
                               return_value=[{"symbol": "005930", "name": "삼성전자"}]), \
             mock.patch.object(appmod.account, "get_holdings", return_value={"items": []}):
            client = TestClient(appmod.app)
            r = client.get("/api/brief")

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

        with mock.patch.object(appmod, "_client", _fake_toss_client()), \
             mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.watchlist_store, "load",
                               return_value=[{"symbol": "AAPL", "name": "애플"}]), \
             mock.patch.object(appmod.account, "get_holdings",
                               side_effect=RuntimeError("계좌 조회 실패")):
            client = TestClient(appmod.app)
            r = client.get("/api/brief")

        assert r.status_code == 200, r.text
        body = r.json()
        assert [row["symbol"] for row in body["rows"]] == ["AAPL"], body
        assert "계좌 조회 실패" in body["account_error"], body
    print("✅ /api/brief: 계좌 조회 실패해도 관심 종목으로 표시 OK")


def test_brief_fetch_endpoint_collects_missing_symbols():
    """수집 요청은 cache.fetch_symbols 에 위임하고, 실패한 종목을 failed 로 알려준다."""
    with tempfile.TemporaryDirectory() as td:
        with mock.patch.object(appmod, "_client", _fake_toss_client()), \
             mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod.cache, "fetch_symbols",
                               return_value={"AAA": 300}) as fetch:
            client = TestClient(appmod.app)
            r = client.post("/api/brief/fetch", json={"symbols": ["AAA", "BBB"]})

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["fetched"] == {"AAA": 300}, body
        assert body["failed"] == ["BBB"], body
        assert fetch.call_args.kwargs["cache_dir"] == Path(td), fetch.call_args
        assert fetch.call_args.kwargs.get("refresh") is True, fetch.call_args
    print("✅ /api/brief/fetch: 수집 위임 + failed 목록 + refresh=True OK")


def test_brief_fetch_endpoint_rejects_empty_and_oversized():
    """빈 목록과 100종목 초과는 400 — 실수로 전체 종목을 긁는 걸 막는다."""
    client = TestClient(appmod.app)
    assert client.post("/api/brief/fetch", json={"symbols": []}).status_code == 400
    too_many = [f"S{i}" for i in range(101)]
    assert client.post("/api/brief/fetch", json={"symbols": too_many}).status_code == 400
    print("✅ /api/brief/fetch: 빈 목록/과다 요청 거부 OK")


def _portfolio_profile(**overrides):
    result = {
        "schema_version": 1,
        "age": 23,
        "primary_goal": "장기 자산 형성",
        "horizon_years": 25,
        "near_term_funds_separated": True,
        "toss_holdings_scope_confirmed": True,
        "emergency_fund_months": 6,
        "income_stability": "stable",
        "debt_status": "none",
        "max_loss_tolerance": "over_25",
        "loss_reaction": "hold",
        "experience_level": "none",
        "target_amount_krw": 100000000,
        "target_amount_basis": "future_nominal",
        "inflation_assumption_pct": 0,
        "monthly_contribution_krw": 300000,
        "monthly_contribution_day": 25,
        "investable_assets_krw": 10000000,
        "total_financial_assets_krw": 19000000,
        "monthly_essential_expenses_krw": 1000000,
        "monthly_net_income_krw": 3000000,
        "monthly_debt_payments_krw": 200000,
        "emergency_reserve_krw": 6000000,
        "near_term_spending_krw": 2000000,
        "near_term_protected_funds_krw": 2000000,
        "planned_lump_sum_krw": 0,
        "max_loss_budget_krw": 2000000,
        "additional_annual_cost_pct": 1,
        "rebalance_cost_bps": 25,
        "confirmed_risk_level": None,
        "classification_overrides": {},
        "updated_at": date.today().isoformat(),
    }
    result.update(overrides)
    return result


def _security_references(*symbols: str) -> dict[str, dict]:
    references: dict[str, dict] = {}
    for symbol in symbols:
        security_type = "STOCK" if symbol == "AAPL" else "ETF"
        references[symbol] = {
            "security_type": security_type,
            "status": "ACTIVE",
            "market": "NASDAQ",
            "currency": "KRW",
            "leverage_factor": "1" if security_type == "ETF" else None,
            "korean_market_detail_present": False,
            "liquidation_trading": None,
            "krx_trading_suspended": None,
            "nxt_supported": None,
            "nxt_trading_suspended": None,
        }
    return references


def _portfolio_evidence_start(count: int) -> tuple[int, int]:
    latest_completed = date.today().replace(day=1) - timedelta(days=1)
    start_index = latest_completed.year * 12 + latest_completed.month - count
    year, zero_based_month = divmod(start_index, 12)
    return year, zero_based_month + 1


def _portfolio_evidence_rows(
    count=120, *, value=1.0, start_year=None, start_month=None,
):
    rows = []
    year, month = (
        _portfolio_evidence_start(count)
        if start_year is None else (start_year, start_month or 1)
    )
    for _ in range(count):
        rows.append({
            "month": f"{year:04d}-{month:02d}",
            "equity": value, "bond": value, "gold": value, "cash": value,
        })
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return rows


def _portfolio_observed_like_evidence_rows(
    count=132, *, start_year=None, start_month=None,
):
    patterns = {
        "equity": [4, -2, 5, 1, 3, -1, 4, 0.5, 2, 3.5, -2.5, 2],
        "bond": [0.6, 0.2, -0.4, 0.5, 0.1, 0.3, -0.2, 0.4, 0.2, 0.5, -0.1, 0.3],
        "gold": [2, -1, 1.5, 0, 2.5, -2, 1, 3, -1.5, 1, 0.5, 2],
        "cash": [0.15, 0.18, 0.2, 0.22, 0.25, 0.23, 0.2, 0.18, 0.16, 0.17, 0.19, 0.21],
    }
    rows = []
    year, month = (
        _portfolio_evidence_start(count)
        if start_year is None else (start_year, start_month or 1)
    )
    for index in range(count):
        rows.append({
            "month": f"{year:04d}-{month:02d}",
            **{asset: values[index % 12] for asset, values in patterns.items()},
        })
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    if count > 54:
        rows[54].update({"equity": -20.0, "bond": -5.0, "gold": 8.0, "cash": 0.1})
    return rows


def _portfolio_asset_sources(rows=None):
    sources = {
        "equity": {
            "series_name": "VT 월별 총수익",
            "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/vt",
        },
        "bond": {
            "series_name": "BND 월별 총수익",
            "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/bnd",
        },
        "gold": {
            "series_name": "IAU 월별 총수익",
            "source_url": "https://www.ishares.com/us/products/239561/ishares-gold-trust-fund",
        },
        "cash": {
            "series_name": "SGOV 월별 총수익",
            "source_url": "https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf",
        },
    }
    if rows is not None:
        for asset in portfolio.ASSET_CLASSES:
            sources[asset]["rows"] = [
                {"month": row["month"], "total_return": row[asset]}
                for row in rows
            ]
    return sources


def _portfolio_market_signal_source(rows):
    value = 100.0
    signal_rows = []
    for row in rows:
        value *= 1 + float(row["equity"]) / 100
        signal_rows.append({"month": row["month"], "close": round(value, 8)})
    return {
        "symbol": "VT",
        "series_name": "VT 테스트 월말 종가",
        "source_url": "https://investor.vanguard.com/investment-products/etfs/profile/vt",
        "rows": signal_rows,
    }


def _signed_pilot_observation(
    observation: dict, *, role: str,
) -> dict:
    signed = {
        **observation,
        "schema_version": portfolio.ACCOUNT_OBSERVATION_SCHEMA_VERSION,
        "record_integrity_version": portfolio.ACCOUNT_OBSERVATION_INTEGRITY_VERSION,
        "data_source": "toss_account_query",
        "observation_role": role,
    }
    signed["record_sha256"] = portfolio.account_observation_record_sha256(signed)
    return signed


def _observation_store_snapshot(items: list[dict]) -> tuple[list[dict], dict]:
    copied = list(items)
    sealed = portfolio.seal_account_observation_file(copied)
    return copied, {
        "status": "sealed",
        "schema_version": sealed["schema_version"],
        "record_integrity_version": sealed["record_integrity_version"],
        "data_source": sealed["data_source"],
        "record_count": sealed["record_count"],
        "observations_sha256": sealed["observations_sha256"],
        "record_sha256": sealed["record_sha256"],
    }


def _cash_flow_valuation_store_snapshot(
    items: list[dict],
) -> tuple[list[dict], dict]:
    copied = list(items)
    sealed = portfolio.seal_account_cash_flow_valuation_file(copied)
    return copied, {
        "status": "sealed",
        "schema_version": sealed["schema_version"],
        "record_integrity_version": sealed["record_integrity_version"],
        "data_source": sealed["data_source"],
        "record_count": sealed["record_count"],
        "valuations_sha256": sealed["valuations_sha256"],
        "record_sha256": sealed["record_sha256"],
    }


def _signed_cash_flow_valuation(valuation: dict) -> dict:
    signed = {
        **valuation,
        "schema_version": portfolio.ACCOUNT_CASH_FLOW_VALUATION_SCHEMA_VERSION,
        "record_integrity_version": (
            portfolio.ACCOUNT_CASH_FLOW_VALUATION_INTEGRITY_VERSION
        ),
        "data_source": "toss_account_query",
        "purpose": "before_external_cash_flow",
        "user_confirmation": True,
    }
    signed["record_sha256"] = (
        portfolio.account_cash_flow_valuation_record_sha256(signed)
    )
    return signed


def _signed_operating_review(review: dict, policy_fingerprint: str) -> dict:
    baseline_only = bool(review.get("baseline_only"))
    rules_followed = bool(review.get("rules_followed"))
    signed = {
        "schema_version": portfolio.OPERATING_REVIEW_SCHEMA_VERSION,
        "record_integrity_version": portfolio.OPERATING_REVIEW_INTEGRITY_VERSION,
        "data_source": "portfolio_review_endpoint",
        "reviewed_at": review["reviewed_at"],
        "no_impulse_trades": review.get(
            "no_impulse_trades", baseline_only or rules_followed,
        ),
        "protected_funds_untouched": review.get(
            "protected_funds_untouched", True,
        ),
        "allocation_based_decisions": review.get(
            "allocation_based_decisions", True,
        ),
        "rules_followed": rules_followed,
        "baseline_only": baseline_only,
        "policy_fingerprint": policy_fingerprint,
    }
    signed["record_sha256"] = portfolio.operating_review_record_sha256(signed)
    return signed


def _signed_total_return_evidence(evidence: dict) -> dict:
    signed = {
        **evidence,
        "record_schema_version": portfolio.EVIDENCE_RECORD_SCHEMA_VERSION,
        "record_integrity_version": portfolio.EVIDENCE_RECORD_INTEGRITY_VERSION,
        "data_source": "portfolio_evidence_endpoint",
    }
    signed["record_sha256"] = portfolio.total_return_evidence_record_sha256(signed)
    return signed


def _official_holdings(payload):
    """테스트 보유자산을 토스 공식 평가액·손익 합계 형식으로 보강한다."""
    totals = {"krw": 0.0, "usd": 0.0}
    profit_loss_totals = {"krw": 0.0, "usd": 0.0}
    items = []
    for source in payload.get("items", []):
        item = dict(source)
        market_value = dict(item.get("marketValue") or {})
        amount = market_value.get("amount")
        if amount is None:
            amount = float(item["quantity"]) * float(item["lastPrice"])
        market_value["amount"] = str(amount)
        item["marketValue"] = market_value
        profit_loss = dict(item.get("profitLoss") or {})
        gross_profit_loss = (
            float(item["quantity"])
            * (float(item["lastPrice"]) - float(item["averagePurchasePrice"]))
        )
        profit_loss.setdefault("amount", str(gross_profit_loss))
        profit_loss.setdefault("amountAfterCost", profit_loss["amount"])
        item["profitLoss"] = profit_loss
        currency = str(item.get("currency") or "").lower()
        if currency in totals:
            totals[currency] += float(amount)
            profit_loss_totals[currency] += float(profit_loss["amountAfterCost"])
        items.append(item)
    return {
        **payload,
        "items": items,
        "marketValue": {
            **dict(payload.get("marketValue") or {}),
            "amount": {
                "krw": str(totals["krw"]),
                "usd": str(totals["usd"]) if totals["usd"] else None,
            },
        },
        "profitLoss": {
            **dict(payload.get("profitLoss") or {}),
            "amountAfterCost": {
                "krw": str(profit_loss_totals["krw"]),
                "usd": (
                    str(profit_loss_totals["usd"])
                    if profit_loss_totals["usd"] else None
                ),
            },
        },
    }


def test_portfolio_account_observation_records_server_valued_baseline_without_orders():
    profile = _portfolio_profile(experience_level="over_3y")
    stored: list[dict] = []

    def load_observations():
        return list(stored)

    def append_observation(value):
        stored.append(value)
        return list(stored)

    holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "80", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "10", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "5", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}

    def buying_power(_client, currency):
        return 500_000 if currency == "KRW" else 0

    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", side_effect=load_observations), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(stored),
         ), \
         mock.patch.object(portfolio_observation_store, "append", side_effect=append_observation), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        checkpoint_without_baseline = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "observation_kind": "loss_checkpoint",
                "external_cash_flows": [],
            },
        )
        spoofed_ceiling = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [],
                "declared_loss_ceiling_pct": 99,
                "loss_budget_ceiling_pct": 99,
                "effective_loss_ceiling_pct": 99,
            },
        )
        baseline = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={"cash_flows_confirmed": True, "external_cash_flows": [], "note": "시작"},
        )
        listed = TestClient(appmod.app).get("/api/portfolio-account-observations")
        zero_flow = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [{"occurred_on": date.today().isoformat(), "amount_krw": 0}],
            },
        )
    assert baseline.status_code == 200, baseline.text
    assert checkpoint_without_baseline.status_code == 400
    assert "첫 기록은 손실 체크포인트가 아니라" in checkpoint_without_baseline.json()["detail"]
    assert spoofed_ceiling.status_code == 422
    body = baseline.json()
    assert body["observation"]["schema_version"] == 5
    assert body["observation"]["record_integrity_version"] == 1
    assert portfolio.verify_account_observation_record(
        body["observation"], required=True,
    )["valid"] is True
    assert body["observation"]["total_value_krw"] == 10_000_000
    assert body["observation"]["values_krw"] == {
        "equity": 8_000_000, "bond": 1_000_000, "gold": 500_000, "cash": 500_000,
    }
    assert body["observation"]["data_source"] == "toss_account_query"
    assert body["observation"]["external_cash_flows"] == []
    assert body["observation"]["declared_loss_ceiling_pct"] is None
    assert body["observation"]["loss_budget_ceiling_pct"] == 20
    assert body["observation"]["effective_loss_ceiling_pct"] == 20
    assert body["observation"]["instrument_eligibility_within_limit"] is True
    assert body["observation"]["restricted_instruments"] == []
    confirmed_level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, confirmed_level)
    assert body["observation"]["policy_fingerprint"] == pilot_fingerprint
    assert body["account_pilot"]["policy_fingerprint"] == pilot_fingerprint
    assert pilot_fingerprint != portfolio.operating_policy_fingerprint(profile, confirmed_level)
    assert body["account_pilot"]["status"] == "observing"
    assert body["account_pilot"]["latest_allocation_within_policy"] is True
    assert body["account_pilot"]["latest_instrument_eligibility_within_policy"] is True
    assert body["account_pilot"]["current_policy_observations"] == 1
    assert body["account_pilot"]["record_integrity_checked_records"] == 1
    assert body["account_pilot"]["record_integrity_verified_records"] == 1
    assert body["account_pilot"]["record_integrity_error_records"] == 0
    assert body["store_integrity"]["status"] == "sealed"
    assert body["store_integrity"]["record_count"] == 1
    assert len(body["store_integrity"]["record_sha256"]) == 64
    assert body["account_pilot"]["observation_store_integrity"] == (
        body["store_integrity"]
    )
    assert body["account_pilot"]["cash_flow_valuation_store_integrity"][
        "status"
    ] == "missing"
    assert body["account_pilot"]["cumulative_return_pct"] is None
    assert listed.status_code == 200 and len(listed.json()["items"]) == 1
    assert listed.json()["store_integrity"]["status"] == "sealed"
    assert listed.json()["cash_flow_store_integrity"]["status"] == "missing"
    assert zero_flow.status_code == 400
    assert "0이 아닌" in zero_flow.json()["detail"]
    create_order.assert_not_called()
    print("✅ /api/portfolio-account-observation: 서버 계좌값 기준점 + 주문 미호출 OK")


def test_portfolio_account_observation_requires_holdings_api_scope_confirmation():
    profile = _portfolio_profile(
        experience_level="over_3y", toss_holdings_scope_confirmed=False,
    )
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", return_value=[]), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={"cash_flows_confirmed": True, "external_cash_flows": []},
        )
    assert response.status_code == 400
    assert "해외 옵션·직접 채권" in response.json()["detail"]
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ 실계좌 관찰: 보유자산 API 미포함 상품 미확인 시 기준점 차단 OK")


def test_portfolio_account_observation_requires_recent_holdings_api_scope_confirmation():
    stale_updated_at = (date.today() - timedelta(days=200)).isoformat()
    profile = _portfolio_profile(
        experience_level="over_3y",
        toss_holdings_scope_confirmed=True,
        updated_at=stale_updated_at,
    )
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", return_value=[]), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={"cash_flows_confirmed": True, "external_cash_flows": []},
        )
    assert response.status_code == 400
    assert "해외 옵션·직접 채권" in response.json()["detail"]
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ 실계좌 관찰: 보유자산 API 미포함 상품 확인이 재무상태 재확인 주기를 넘기면 함께 만료 OK")


def test_portfolio_account_observation_requires_current_instrument_registry():
    profile = _portfolio_profile(experience_level="over_3y")
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    stale_registry = portfolio.assess_instrument_registry(as_of=date(2026, 12, 4))
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", return_value=[]), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(
             portfolio, "assess_instrument_registry", return_value=stale_registry,
         ), \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={"cash_flows_confirmed": True, "external_cash_flows": []},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == stale_registry["message"]
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ 실계좌 관찰: 고정 상품 레지스트리 재확인 주기가 지나면 기준점 기록도 차단 OK")


def test_portfolio_account_observation_retains_ineligible_product_losses_only():
    profile = _portfolio_profile(experience_level="over_3y")
    holdings = {"items": [{
        "symbol": "VT", "name": "VT", "quantity": "95", "lastPrice": "100000",
        "averagePurchasePrice": "100000", "currency": "KRW",
    }]}
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    security_references = _security_references("VT")
    security_references["VT"]["leverage_factor"] = "2"
    observations: list[dict] = []

    def append_observation(value):
        observations.append(value)
        return list(observations)

    def buying_power(_client, currency):
        return 500_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load", side_effect=lambda: list(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "append", side_effect=append_observation,
         ), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=security_references), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={"cash_flows_confirmed": True, "external_cash_flows": []},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["observation"]["instrument_eligibility_within_limit"] is False
    assert body["observation"]["restricted_instruments"][0]["symbol"] == "VT"
    assert body["account_pilot"]["status"] == "instrument_ineligible"
    assert body["account_pilot"]["latest_instrument_eligibility_within_policy"] is False
    assert body["account_pilot"]["current_interval_streak"] == 0
    create_order.assert_not_called()
    print("✅ 실계좌 관찰: 부적격 상품은 손실 기록 보존·준수 월수 제외 OK")


def test_portfolio_account_loss_checkpoint_records_early_drawdown_without_orders():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    target = {"equity": 80, "bond": 10, "gold": 5, "cash": 5}
    baseline_on = date.today() - timedelta(days=10)
    observations = [_signed_pilot_observation({
        "schema_version": 3,
        "recorded_at": f"{baseline_on.isoformat()}T09:00:00+09:00",
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_000_000,
        "values_krw": {
            "equity": 8_000_000, "bond": 1_000_000,
            "gold": 500_000, "cash": 500_000,
        },
        "weights_pct": dict(target),
        "target_weights_pct": dict(target),
        "max_deviation_pct": 0,
        "instrument_eligibility_within_limit": True,
        "restricted_instruments": [],
        "declared_loss_ceiling_pct": None,
        "loss_budget_ceiling_pct": 20,
        "effective_loss_ceiling_pct": 20,
        "cash_flows_confirmed": True,
        "external_cash_flows": [],
        "data_source": "toss_account_query",
    }, role="initial_baseline")]

    def append_observation(value):
        observations.append(value)
        return list(observations)

    holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "56", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "7", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "3.5", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}

    def buying_power(_client, currency):
        return 350_000 if currency == "KRW" else 0

    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load", side_effect=lambda: list(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "append", side_effect=append_observation,
         ), \
         mock.patch.object(portfolio_cash_flow_valuation_store, "load", return_value=[]), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "observation_kind": "loss_checkpoint",
                "external_cash_flows": [],
                "note": "급락 조기 확인",
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["observation"]["observation_role"] == "loss_checkpoint"
    assert body["account_pilot"]["latest_interval_status"] == "loss_checkpoint"
    assert body["account_pilot"]["status"] == "observing"
    assert body["account_pilot"]["current_interval_streak"] == 0
    assert body["account_pilot"]["loss_surveillance_intervals"] == 1
    assert body["account_pilot"]["intervals"][0]["return_pct"] is None
    assert body["account_pilot"]["intervals"][0]["loss_surveillance_return_pct"] == -30
    assert body["account_pilot"]["current_policy_loss_breach"] is True
    assert body["account_pilot"]["loss_breach_drawdown_pct"] == 30
    create_order.assert_not_called()
    print("✅ 조기 손실 체크포인트: 20일 전 낙폭 보존·월간 미집계·주문 미호출 OK")


def test_portfolio_cash_flow_valuation_links_large_flow_without_orders():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    target = {"equity": 80, "bond": 10, "gold": 5, "cash": 5}
    baseline_on = date.today() - timedelta(days=30)
    observations = [_signed_pilot_observation({
        "schema_version": 1,
        "recorded_at": f"{baseline_on.isoformat()}T09:00:00+09:00",
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_000_000,
        "values_krw": {
            "equity": 8_000_000, "bond": 1_000_000,
            "gold": 500_000, "cash": 500_000,
        },
        "weights_pct": dict(target), "target_weights_pct": dict(target),
        "max_deviation_pct": 0,
        "instrument_eligibility_within_limit": True,
        "restricted_instruments": [],
        "declared_loss_ceiling_pct": None,
        "loss_budget_ceiling_pct": 20,
        "effective_loss_ceiling_pct": 20,
        "cash_flows_confirmed": True,
        "external_cash_flows": [], "data_source": "toss_account_query",
    }, role="initial_baseline")]
    valuations: list[dict] = []

    def append_observation(value):
        observations.append(value)
        return list(observations)

    def append_valuation(value):
        valuations.append(value)
        return list(valuations)

    initial_snapshot_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "83.2", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "10.4", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "5.2", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}
    snapshot_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "84", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "10.5", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "5.25", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}
    ending_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "92.4", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "11.55", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "5.775", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}
    stage = {"index": -1}

    def get_holdings(_client):
        stage["index"] += 1
        return _official_holdings(
            [initial_snapshot_holdings, snapshot_holdings, ending_holdings][stage["index"]]
        )

    def buying_power(_client, currency):
        if currency == "USD":
            return 0
        return [520_000, 525_000, 577_500][stage["index"]]

    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load",
             side_effect=lambda: list(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "append", side_effect=append_observation,
         ), \
         mock.patch.object(
             portfolio_cash_flow_valuation_store, "load",
             side_effect=lambda: list(valuations),
         ), \
         mock.patch.object(
             portfolio_cash_flow_valuation_store, "append", side_effect=append_valuation,
         ), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", side_effect=get_holdings), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        client = TestClient(appmod.app)
        before_flow_initial = client.post(
            "/api/portfolio-account-cash-flow-valuation",
            json={"expected_amount_krw": 1_000_000, "confirmation": True},
        )
        before_flow = client.post(
            "/api/portfolio-account-cash-flow-valuation",
            json={"expected_amount_krw": 1_000_000, "confirmation": True},
        )
        observed = client.post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": date.today().isoformat(),
                    "amount_krw": 1_000_000,
                }],
                "note": "큰 입금 뒤 월 관찰",
            },
        )
        forged = client.post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": date.today().isoformat(),
                    "amount_krw": 1_000_000,
                    "valuation_before_krw": 99_999_999,
                    "valuation_source": "toss_account_query",
                }],
                "note": "클라이언트 평가액 위조 시도",
            },
        )
        duplicate_flow = client.post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [
                    {"occurred_on": date.today().isoformat(), "amount_krw": 100_000},
                    {"occurred_on": date.today().isoformat(), "amount_krw": 100_000},
                ],
                "note": "같은 날 같은 금액 중복",
            },
        )

    assert before_flow_initial.status_code == 200, before_flow_initial.text
    assert before_flow.status_code == 200, before_flow.text
    valuation_body = before_flow.json()
    assert valuation_body["valuation"]["schema_version"] == 2
    assert valuation_body["valuation"]["record_integrity_version"] == 1
    assert portfolio.verify_account_cash_flow_valuation_record(
        valuation_body["valuation"], required=True,
    )["valid"] is True
    assert valuation_body["valuation"]["total_value_krw"] == 10_500_000
    assert valuation_body["valuation"]["data_source"] == "toss_account_query"
    assert valuation_body["valuation"]["expected_occurrence_on"] == date.today().isoformat()
    assert valuation_body["pending_cash_flow_valuations"][0]["expected_amount_krw"] == 1_000_000
    assert valuation_body["cash_flow_valuation_records"] == 2
    assert valuation_body["superseded_cash_flow_valuation_records"] == 1
    assert valuation_body["cash_flow_valuation_integrity_checked_records"] == 2
    assert valuation_body["cash_flow_valuation_integrity_verified_records"] == 2
    assert valuation_body["cash_flow_valuation_integrity_error_records"] == 0
    assert valuation_body["store_integrity"]["status"] == "sealed"
    assert valuation_body["store_integrity"]["record_count"] == 2
    assert len(valuation_body["store_integrity"]["valuations_sha256"]) == 64
    assert len(valuation_body["store_integrity"]["record_sha256"]) == 64
    assert len(valuation_body["pending_cash_flow_valuations"]) == 1
    assert observed.status_code == 200, observed.text
    observed_body = observed.json()
    flow = observed_body["observation"]["external_cash_flows"][0]
    assert flow["valuation_id"] == valuation_body["valuation"]["valuation_id"]
    assert flow["valuation_id"] != before_flow_initial.json()["valuation"]["valuation_id"]
    assert flow["valuation_before_krw"] == 10_500_000
    assert flow["valuation_source"] == "toss_account_query"
    assert flow["valuation_record_sha256"] == valuation_body["valuation"]["record_sha256"]
    pilot = observed_body["account_pilot"]
    assert pilot["latest_cash_flow_time_valued"] is True
    assert pilot["latest_large_cash_flow_requires_revaluation"] is False
    assert pilot["current_interval_streak"] == 0
    assert pilot["measurement_qualified_intervals"] == 0
    assert pilot["loss_surveillance_intervals"] == 1
    assert pilot["intervals"][0]["return_method"] == "cash_flow_time_twr"
    assert "연속 횟수는 오늘 계좌값부터 다시 시작" in pilot["message"]
    assert pilot["pending_cash_flow_valuations"] == []
    assert forged.status_code == 422
    assert "extra_forbidden" in forged.text
    assert duplicate_flow.status_code == 400
    assert "시점을 구분할 수 없어요" in duplicate_flow.json()["detail"]
    damaged_valuation = {
        **before_flow_initial.json()["valuation"],
        "total_value_krw": 1,
    }
    damaged_summary = appmod._cash_flow_valuation_summary(
        pilot_fingerprint, observations, [damaged_valuation],
    )
    assert damaged_summary["cash_flow_valuation_records"] == 1
    assert damaged_summary["cash_flow_valuation_integrity_error_records"] == 2
    assert damaged_summary["cash_flow_valuation_missing_linked_records"] == 1
    assert damaged_summary["pending_cash_flow_valuations"] == []
    missing_backing_summary = appmod._cash_flow_valuation_summary(
        pilot_fingerprint, observations, [],
    )
    assert missing_backing_summary["cash_flow_valuation_records"] == 0
    assert missing_backing_summary["cash_flow_valuation_integrity_error_records"] == 1
    assert missing_backing_summary["cash_flow_valuation_missing_linked_records"] == 1
    mismatched_observations = json.loads(json.dumps(observations))
    mismatched_observations[-1]["external_cash_flows"][0][
        "valuation_record_sha256"
    ] = "0" * 64
    mismatched_observations[-1]["record_sha256"] = (
        portfolio.account_observation_record_sha256(
            mismatched_observations[-1],
        )
    )
    mismatched_backing_summary = appmod._cash_flow_valuation_summary(
        pilot_fingerprint, mismatched_observations, valuations,
    )
    assert mismatched_backing_summary[
        "cash_flow_valuation_mismatched_linked_records"
    ] == 1
    assert mismatched_backing_summary[
        "cash_flow_valuation_integrity_error_records"
    ] == 1
    with mock.patch.object(
        portfolio_cash_flow_valuation_store, "load",
        return_value=[damaged_valuation],
    ):
        try:
            appmod._attach_cash_flow_valuations(
                [{
                    "occurred_on": date.today().isoformat(),
                    "amount_krw": 1_000_000,
                }],
                pilot_fingerprint,
                observations,
            )
        except ValueError as exc:
            assert "손상되어 연결할 수 없어요" in str(exc)
        else:
            raise AssertionError("손상된 서버 평가를 현금흐름에 연결하면 안 됩니다.")
    create_order.assert_not_called()
    print("✅ 큰 입출금 직전 서버 평가액: 시간가중 연결·위조/중복사용 방지·무주문 OK")


def test_portfolio_cash_flow_valuation_requires_current_baseline():
    profile = _portfolio_profile(experience_level="over_3y")
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", return_value=[]), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
             "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
         }), \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).post(
            "/api/portfolio-account-cash-flow-valuation",
            json={"expected_amount_krw": 1_000_000, "confirmation": True},
        )
    assert response.status_code == 400
    assert "첫 기준점" in response.json()["detail"]
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ 큰 입출금 직전 평가: 현재 정책 기준점 전 기록·계좌조회·주문 차단 OK")


def test_portfolio_account_observation_recovers_stale_gap_as_new_baseline():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    target = {"equity": 80, "bond": 10, "gold": 5, "cash": 5}
    old_on = date.today() - timedelta(days=60)
    observations = [_signed_pilot_observation({
        "schema_version": 2,
        "recorded_at": f"{old_on.isoformat()}T09:00:00+09:00",
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_000_000,
        "values_krw": {
            "equity": 8_000_000, "bond": 1_000_000,
            "gold": 500_000, "cash": 500_000,
        },
        "weights_pct": dict(target), "target_weights_pct": dict(target),
        "max_deviation_pct": 0,
        "instrument_eligibility_within_limit": True,
        "restricted_instruments": [],
        "declared_loss_ceiling_pct": None,
        "loss_budget_ceiling_pct": 20,
        "effective_loss_ceiling_pct": 20,
        "cash_flows_confirmed": True,
        "external_cash_flows": [], "data_source": "toss_account_query",
    }, role="initial_baseline")]

    def append_observation(value):
        observations.append(value)
        return list(observations)

    holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "84", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "10.5", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "5.25", "lastPrice": "100000",
         "averagePurchasePrice": "100000", "currency": "KRW"},
    ]}

    def buying_power(_client, currency):
        return 525_000 if currency == "KRW" else 0

    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load",
             side_effect=lambda: list(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(observations),
         ), \
         mock.patch.object(
             portfolio_observation_store, "append", side_effect=append_observation,
         ), \
         mock.patch.object(
             portfolio_cash_flow_valuation_store, "load", return_value=[],
         ), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()) as get_client, \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        client = TestClient(appmod.app)
        premature_flow_valuation = client.post(
            "/api/portfolio-account-cash-flow-valuation",
            json={"expected_amount_krw": 1_000_000, "confirmation": True},
        )
        recovered = client.post(
            "/api/portfolio-account-observation",
            json={
                "cash_flows_confirmed": True,
                "external_cash_flows": [],
                "note": "60일 공백 뒤 복구 기준점",
            },
        )

    assert premature_flow_valuation.status_code == 400
    assert "새 기준점으로 먼저 기록" in premature_flow_valuation.json()["detail"]
    assert recovered.status_code == 200, recovered.text
    body = recovered.json()
    assert body["observation"]["observation_role"] == "restart_baseline"
    assert body["account_pilot"]["status"] == "observing"
    assert body["account_pilot"]["latest_interval_status"] == "gap_restart"
    assert body["account_pilot"]["current_interval_streak"] == 0
    assert body["account_pilot"]["intervals"][-1]["return_pct"] is None
    assert "새 기준점" in body["account_pilot"]["message"]
    assert get_client.call_count == 1
    create_order.assert_not_called()
    print("✅ 실계좌 월 관찰: 45일 초과 구간 제외·새 기준점 복구·사전 입출금평가 차단 OK")


def test_portfolio_account_observation_correction_only_amends_confirmed_cash_flows():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    target = {"equity": 80, "bond": 10, "gold": 5, "cash": 5}
    end_on = date.today()
    start_on = end_on - timedelta(days=30)
    flow_on = end_on
    stored = [
        _signed_pilot_observation({
            "schema_version": 1,
            "recorded_at": f"{start_on.isoformat()}T09:00:00+09:00",
            "policy_fingerprint": pilot_fingerprint,
            "total_value_krw": 10_000_000,
            "weights_pct": dict(target), "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "instrument_eligibility_within_limit": True,
            "restricted_instruments": [],
            "declared_loss_ceiling_pct": None,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 20,
            "cash_flows_confirmed": True,
            "external_cash_flows": [], "note": "기준점", "data_source": "toss_account_query",
        }, role="initial_baseline"),
        _signed_pilot_observation({
            "schema_version": 1,
            "recorded_at": f"{end_on.isoformat()}T09:00:00+09:00",
            "policy_fingerprint": pilot_fingerprint,
            "total_value_krw": 10_200_000,
            "weights_pct": dict(target), "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "instrument_eligibility_within_limit": True,
            "restricted_instruments": [],
            "declared_loss_ceiling_pct": None,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 20,
            "cash_flows_confirmed": True,
            "external_cash_flows": [{
                "occurred_on": flow_on.isoformat(), "amount_krw": 100_000,
            }],
            "note": "월 관찰", "data_source": "toss_account_query",
        }, role="monthly_observation"),
    ]

    def load_observations():
        return list(stored)

    def amend_observation(recorded_at, policy_id, flows, reason, amended_at):
        index = next(
            i for i, item in enumerate(stored)
            if item["recorded_at"] == recorded_at and item["policy_fingerprint"] == policy_id
        )
        previous = stored[index]
        updated = {
            **previous,
            "external_cash_flows": flows,
            "amendment_history": [{
                "amended_at": amended_at, "reason": reason,
                "previous_external_cash_flows": previous["external_cash_flows"],
                "replacement_external_cash_flows": flows,
            }],
        }
        updated["record_sha256"] = portfolio.account_observation_record_sha256(
            updated,
        )
        stored[index] = updated
        return list(stored), updated

    later_snapshot = _signed_cash_flow_valuation({
        "valuation_id": "c" * 64,
        "recorded_at": f"{end_on.isoformat()}T12:00:00+09:00",
        "expected_occurrence_on": flow_on.isoformat(),
        "expected_amount_krw": 200_000,
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_100_000,
        "data_source": "toss_account_query",
    })

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", side_effect=load_observations), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(stored),
         ), \
         mock.patch.object(
             portfolio_cash_flow_valuation_store, "load",
             return_value=[later_snapshot],
         ), \
         mock.patch.object(
             portfolio_observation_store, "amend_external_cash_flows",
             side_effect=amend_observation,
         ) as amend, \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        client = TestClient(appmod.app)
        corrected = client.post(
            "/api/portfolio-account-observation-correction",
            json={
                "recorded_at": stored[1]["recorded_at"],
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": flow_on.isoformat(), "amount_krw": 200_000,
                }],
                "reason": "입금액 오기 수정",
            },
        )
        invalid = client.post(
            "/api/portfolio-account-observation-correction",
            json={
                "recorded_at": stored[1]["recorded_at"],
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": start_on.isoformat(), "amount_krw": 300_000,
                }],
                "reason": "범위 밖 날짜",
            },
        )
        stored[1]["total_value_krw"] = 1
        damaged = client.post(
            "/api/portfolio-account-observation-correction",
            json={
                "recorded_at": stored[1]["recorded_at"],
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": flow_on.isoformat(), "amount_krw": 300_000,
                }],
                "reason": "손상 기록 덮어쓰기 시도",
            },
        )

    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["observation"]["total_value_krw"] == 10_200_000
    assert body["observation"]["external_cash_flows"][0]["amount_krw"] == 200_000
    assert "valuation_id" not in body["observation"]["external_cash_flows"][0]
    assert body["observation"]["amendment_history"][0]["reason"] == "입금액 오기 수정"
    assert body["account_pilot"]["latest_amendment_count"] == 1
    assert invalid.status_code == 400
    assert "이전 관찰일 다음" in invalid.json()["detail"]
    assert damaged.status_code == 400
    assert "새 체크섬을 덮어쓸 수 없어요" in damaged.json()["detail"]
    assert amend.call_count == 1
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ /api/portfolio-account-observation-correction: 평가액 불변·입출금 감사정정·주문 미호출 OK")


def test_prior_policy_loss_warning_can_be_cash_flow_corrected_with_audit():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    current_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    prior_fingerprint = "p15-prior-correction"
    target = {"equity": 80, "bond": 10, "gold": 5, "cash": 5}
    prior_end = date.today() - timedelta(days=30)
    prior_start = prior_end - timedelta(days=30)
    stored = [
        {
            "schema_version": 3,
            "recorded_at": f"{prior_start.isoformat()}T09:00:00+09:00",
            "policy_fingerprint": prior_fingerprint,
            "total_value_krw": 10_000_000,
            "weights_pct": dict(target), "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 10,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
            "data_source": "toss_account_query",
        },
        {
            "schema_version": 3,
            "recorded_at": f"{prior_end.isoformat()}T09:00:00+09:00",
            "policy_fingerprint": prior_fingerprint,
            "total_value_krw": 8_000_000,
            "weights_pct": dict(target), "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 10,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
            "data_source": "toss_account_query",
            "observation_role": "loss_checkpoint",
        },
        _signed_pilot_observation({
            "schema_version": 3,
            "recorded_at": f"{date.today().isoformat()}T09:00:00+09:00",
            "policy_fingerprint": current_fingerprint,
            "total_value_krw": 8_000_000,
            "weights_pct": dict(target), "target_weights_pct": dict(target),
            "max_deviation_pct": 0,
            "declared_loss_ceiling_pct": None,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 20,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
            "data_source": "toss_account_query",
        }, role="initial_baseline"),
    ]
    before = portfolio.summarize_prior_account_loss_experience(
        stored, current_fingerprint,
    )
    assert before["prior_policy_loss_breach"] is True

    def load_observations():
        return list(stored)

    def amend_observation(recorded_at, policy_id, flows, reason, amended_at):
        index = next(
            i for i, item in enumerate(stored)
            if item["recorded_at"] == recorded_at
            and item["policy_fingerprint"] == policy_id
        )
        previous = stored[index]
        updated = {
            **previous,
            "external_cash_flows": flows,
            "amendment_history": [
                *(previous.get("amendment_history") or []),
                {
                    "amended_at": amended_at,
                    "reason": reason,
                    "previous_external_cash_flows": previous["external_cash_flows"],
                    "replacement_external_cash_flows": flows,
                },
            ],
        }
        stored[index] = updated
        return list(stored), updated

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_observation_store, "load", side_effect=load_observations), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             side_effect=lambda *_: _observation_store_snapshot(stored),
         ), \
         mock.patch.object(portfolio_cash_flow_valuation_store, "load", return_value=[]), \
         mock.patch.object(
             portfolio_observation_store, "amend_external_cash_flows",
             side_effect=amend_observation,
         ) as amend, \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        corrected = TestClient(appmod.app).post(
            "/api/portfolio-account-observation-correction",
            json={
                "recorded_at": stored[1]["recorded_at"],
                "cash_flows_confirmed": True,
                "external_cash_flows": [{
                    "occurred_on": prior_end.isoformat(),
                    "amount_krw": -2_000_000,
                }],
                "reason": "누락 출금 복원",
            },
        )

    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["observation"]["policy_fingerprint"] == prior_fingerprint
    assert body["observation"]["total_value_krw"] == 8_000_000
    assert body["observation"]["effective_loss_ceiling_pct"] == 10
    assert body["observation"]["external_cash_flows"][0]["amount_krw"] == -2_000_000
    audit = body["observation"]["amendment_history"][0]
    assert audit["previous_external_cash_flows"] == []
    assert audit["replacement_external_cash_flows"][0]["amount_krw"] == -2_000_000
    assert audit["reason"] == "누락 출금 복원"
    assert body["account_pilot"]["policy_fingerprint"] == current_fingerprint
    assert body["account_pilot"]["current_policy_observations"] == 1
    assert body["account_pilot"]["prior_policy_loss_breach"] is False
    assert body["account_pilot"]["prior_policy_returns_linked"] is False
    assert body["account_pilot"]["loss_breach_amendment_records"] == 1
    assert body["account_pilot"]["superseded_loss_breach"] is True
    assert body["account_pilot"]["superseded_loss_breach_count"] == 1
    assert body["account_pilot"]["current_policy_superseded_loss_breach"] is False
    assert body["account_pilot"]["current_policy_loss_amendment_recheck_required"] is False
    assert body["account_pilot"]["superseded_worst_breach_drawdown_pct"] == 20
    assert body["account_pilot"]["superseded_worst_breach_ceiling_pct"] == 10
    assert body["account_pilot"]["superseded_worst_breach_reason"] == "누락 출금 복원"
    assert (
        body["account_pilot"]["superseded_loss_breach_effect"]
        == "audit_notice_only_not_active_breach"
    )
    assert "실제 손실을 확정" in body["account_pilot"]["superseded_loss_breach_note"]
    assert amend.call_args.args[1] == prior_fingerprint
    get_client.assert_not_called()
    create_order.assert_not_called()
    print("✅ 이전 정책 손실 경고: 입출금 감사정정·평가액/비중/기준 불변·무주문 OK")


def test_portfolio_account_observations_export_is_read_only_and_reproducible():
    profile = _portfolio_profile(experience_level="over_3y")
    level = portfolio.assess_profile(profile)["confirmed_risk_level"]
    pilot_fingerprint = portfolio.account_pilot_policy_fingerprint(profile, level)
    target = {
        asset: float(weight)
        for asset, weight in portfolio.BASE_ALLOCATIONS[level].items()
    }
    current_observation = _signed_pilot_observation({
        "schema_version": 4,
        "recorded_at": f"{date.today().isoformat()}T09:00:00+09:00",
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_000_000,
        "weights_pct": dict(target),
        "target_weights_pct": dict(target),
        "max_deviation_pct": 0,
        "instrument_eligibility_within_limit": True,
        "restricted_instruments": [],
        "declared_loss_ceiling_pct": None,
        "loss_budget_ceiling_pct": 20,
        "effective_loss_ceiling_pct": 20,
        "cash_flows_confirmed": True,
        "external_cash_flows": [],
        "note": "감사 기준점",
        "data_source": "toss_account_query",
    }, role="initial_baseline")
    prior_fingerprint = "p15-export-prior-loss"
    prior_target = dict(target)
    observations = [
        {
            "schema_version": 3,
            "recorded_at": f"{(date.today() - timedelta(days=60)).isoformat()}T09:00:00+09:00",
            "policy_fingerprint": prior_fingerprint,
            "total_value_krw": 10_000_000,
            "weights_pct": prior_target,
            "target_weights_pct": prior_target,
            "max_deviation_pct": 0,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 10,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
            "data_source": "toss_account_query",
        },
        {
            "schema_version": 3,
            "recorded_at": f"{(date.today() - timedelta(days=30)).isoformat()}T09:00:00+09:00",
            "policy_fingerprint": prior_fingerprint,
            "total_value_krw": 8_000_000,
            "weights_pct": prior_target,
            "target_weights_pct": prior_target,
            "max_deviation_pct": 0,
            "declared_loss_ceiling_pct": 10,
            "loss_budget_ceiling_pct": 20,
            "effective_loss_ceiling_pct": 10,
            "cash_flows_confirmed": True,
            "external_cash_flows": [],
            "data_source": "toss_account_query",
        },
        current_observation,
    ]
    cash_flow_valuations = [_signed_cash_flow_valuation({
        "schema_version": 1,
        "valuation_id": "d" * 64,
        "recorded_at": f"{date.today().isoformat()}T11:00:00+09:00",
        "expected_occurrence_on": date.today().isoformat(),
        "expected_amount_krw": 1_000_000,
        "policy_fingerprint": pilot_fingerprint,
        "total_value_krw": 10_000_000,
        "data_source": "toss_account_query",
    })]

    store_snapshot = _observation_store_snapshot(observations)
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             return_value=store_snapshot,
         ), \
         mock.patch.object(
             portfolio_cash_flow_valuation_store, "load_with_metadata",
             return_value=_cash_flow_valuation_store_snapshot(
                 cash_flow_valuations,
             ),
         ), \
         mock.patch.object(appmod, "get_client") as get_client, \
         mock.patch.object(order, "create_market_order") as create_order:
        exported = TestClient(appmod.app).get(
            "/api/portfolio-account-observations/export",
        )

    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/json")
    assert (
        'filename="portfolio_account_observations_bundle.json"'
        in exported.headers["content-disposition"]
    )
    assert exported.headers["cache-control"] == "no-store"
    assert exported.headers["x-content-type-options"] == "nosniff"
    body = exported.json()
    assert body["schema_version"] == 4
    assert body["items"] == observations
    assert body["observations_sha256"] == portfolio.account_observations_fingerprint(
        observations,
    )
    assert body["observation_store_integrity"] == store_snapshot[1]
    assert body["cash_flow_valuation_store_integrity"] == (
        _cash_flow_valuation_store_snapshot(cash_flow_valuations)[1]
    )
    assert body["cash_flow_valuations"] == cash_flow_valuations
    assert body["cash_flow_valuations_sha256"] == (
        portfolio.account_cash_flow_valuations_fingerprint(cash_flow_valuations)
    )
    assert body["current_policy_fingerprint"] == pilot_fingerprint
    assert body["methodology_fingerprint"].startswith("pm35-")
    assert body["methodology"] == portfolio.account_pilot_methodology()
    assert body["account_pilot"]["current_policy_observations"] == 1
    assert body["account_pilot"]["status"] == "observing"
    assert body["account_pilot"]["prior_policy_loss_breach"] is True
    assert body["account_pilot"]["prior_policy_loss_breach_count"] == 1
    assert body["account_pilot"]["prior_policy_worst_breach_drawdown_pct"] == 20
    assert body["account_pilot"]["prior_policy_returns_linked"] is False
    assert (
        body["account_pilot"]["prior_policy_loss_experience_effect"]
        == "warning_only_not_current_policy_performance"
    )
    assert body["account_pilot"]["latest_amendment_count"] == 0
    assert len(body["account_pilot"]["pending_cash_flow_valuations"]) == 1
    assert (
        body["account_pilot"]["cash_flow_valuation_integrity_checked_records"]
        == 1
    )
    assert (
        body["account_pilot"]["cash_flow_valuation_integrity_verified_records"]
        == 1
    )
    assert body["account_pilot"]["cash_flow_valuation_integrity_error_records"] == 0
    assert body["account_pilot"]["cash_flow_valuation_store_integrity"] == (
        body["cash_flow_valuation_store_integrity"]
    )
    assert body["import_supported"] is False
    assert "다시 가져오거나" in body["boundary"]
    assert "인증" in body["boundary"]
    get_client.assert_not_called()
    create_order.assert_not_called()

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_observation_store, "load_with_metadata",
             return_value=_observation_store_snapshot([]),
         ):
        empty = TestClient(appmod.app).get(
            "/api/portfolio-account-observations/export",
        )
    assert empty.status_code == 400
    assert "관찰 기록이 없어요" in empty.json()["detail"]
    print("✅ /api/portfolio-account-observations/export: 감사 묶음·SHA-256·가져오기 금지·무주문 OK")


def test_portfolio_store_round_trip_and_review_date():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "profile.json"
        saved = portfolio_store.save(_portfolio_profile(
            updated_at="2026-09-04T10:00:00+09:00",
        ), path)
        assert portfolio_store.load(path) == saved
        assert saved["profile_record_schema_version"] == 1
        assert saved["profile_record_integrity_version"] == 1
        assert saved["profile_data_source"] == "portfolio_profile_store"
        assert portfolio.verify_profile_record(saved, required=True)["valid"] is True
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

        path.chmod(0o644)
        assert portfolio_store.load(path) == saved
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

        before_failed_save = path.read_text(encoding="utf-8")
        try:
            portfolio_store.save({"not_json": object()}, path)
            raise AssertionError("JSON 직렬화 실패로 기존 프로필을 덮으면 안 돼요")
        except (TypeError, ValueError):
            pass
        assert path.read_text(encoding="utf-8") == before_failed_save
        assert list(Path(td).glob(".profile.json.*.tmp")) == []

        damaged_amount = json.loads(json.dumps(saved))
        damaged_amount["max_loss_budget_krw"] += 1
        try:
            portfolio_store.save(damaged_amount, path)
            raise AssertionError("손상된 보호 형식 프로필을 다시 저장하면 안 돼요")
        except ValueError as error:
            assert "무결성" in str(error)
        path.write_text(json.dumps(damaged_amount), encoding="utf-8")
        try:
            portfolio_store.load(path)
            raise AssertionError("앱 밖에서 바뀐 프로필을 읽으면 안 돼요")
        except ValueError as error:
            assert "SHA-256" in str(error)
        try:
            portfolio_store.load_for_replacement(path)
            raise AssertionError("손상된 보호 프로필을 재저장용으로 읽으면 안 돼요")
        except ValueError as error:
            assert "SHA-256" in str(error)
        portfolio_store.save(saved, path)

        legacy_path = Path(td) / "legacy-profile.json"
        legacy = _portfolio_profile(updated_at="2026-09-04T10:00:00+09:00")
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
        try:
            portfolio_store.load(legacy_path)
            raise AssertionError("미보호 기존 프로필로 계획을 계산하면 안 돼요")
        except ValueError as error:
            assert "스키마" in str(error)
        assert portfolio_store.load_for_replacement(legacy_path) == legacy
        migrated = portfolio_store.replace_preserving_operational_state(
            legacy, legacy_path,
        )
        assert portfolio.verify_profile_record(migrated, required=True)["valid"] is True
        assert portfolio_store.load(legacy_path) == migrated

        symlink_path = Path(td) / "profile-link.json"
        symlink_path.symlink_to(path)
        try:
            portfolio_store.load(symlink_path)
            raise AssertionError("민감한 저장 파일의 심볼릭은 거부해야 해요")
        except ValueError as error:
            assert "일반 파일" in str(error)
        for invalid in (None, {"no_impulse_trades": True}, {
            "no_impulse_trades": 1,
            "protected_funds_untouched": True,
            "allocation_based_decisions": True,
        }):
            try:
                portfolio_store.mark_reviewed(
                    "2026-09-03", path, adherence=invalid,
                )
                raise AssertionError("불완전하거나 비불리언인 점검값은 거부해야 해요")
            except ValueError as error:
                assert "분기 점검" in str(error)
        assert portfolio_store.load(path) == saved

        test_policy_fingerprint = f"v1-{'a' * 64}"
        reviewed = portfolio_store.mark_reviewed(
            "2026-09-04", path,
            adherence={
                "no_impulse_trades": True,
                "protected_funds_untouched": True,
                "allocation_based_decisions": True,
            },
        )
        assert reviewed["last_reviewed_at"] == "2026-09-04"
        assert reviewed["review_history"][0]["rules_followed"] is True
        reviewed = portfolio_store.mark_reviewed(
            "2026-09-04", path,
            adherence={
                "no_impulse_trades": True,
                "protected_funds_untouched": True,
                "allocation_based_decisions": True,
            },
            policy_fingerprint=test_policy_fingerprint,
            baseline_only=True,
        )
        assert len(reviewed["review_history"]) == 1
        assert reviewed["review_history"][0]["rules_followed"] is False
        assert reviewed["review_history"][0]["baseline_only"] is True
        assert reviewed["review_history"][0]["policy_fingerprint"] == test_policy_fingerprint
        assert portfolio.verify_operating_review_record(
            reviewed["review_history"][0], required=True,
        )["valid"] is True
        assert portfolio_store.load(path)["last_reviewed_at"] == "2026-09-04"
        reviewed = portfolio_store.mark_reviewed(
            "2026-12-04", path,
            adherence={
                "no_impulse_trades": False,
                "protected_funds_untouched": True,
                "allocation_based_decisions": True,
            },
            policy_fingerprint=test_policy_fingerprint,
        )
        assert reviewed["review_history"][-1]["rules_followed"] is False
        assert reviewed["last_reviewed_at"] == "2026-12-04"
        before_rejected = portfolio_store.load(path)
        try:
            portfolio_store.mark_reviewed(
                "2026-09-05", path,
                adherence={
                    "no_impulse_trades": False,
                    "protected_funds_untouched": True,
                    "allocation_based_decisions": True,
                },
                policy_fingerprint=test_policy_fingerprint, baseline_only=True,
            )
            raise AssertionError("확인하지 않은 규칙이 있는 시작 기준점은 거부해야 해요")
        except ValueError as error:
            assert "모두 확인" in str(error)
        assert portfolio_store.load(path) == before_rejected

        damaged_profile = portfolio_store.load(path)
        assert damaged_profile is not None
        damaged_profile["review_history"][0]["no_impulse_trades"] = False
        damaged_profile["profile_record_sha256"] = portfolio.profile_record_sha256(
            damaged_profile,
        )
        try:
            portfolio_store.save(damaged_profile, path)
            raise AssertionError("내부 점검이 손상된 프로필을 저장하면 안 돼요")
        except ValueError as error:
            assert "분기 점검 기록 무결성" in str(error)
        path.write_text(json.dumps(damaged_profile), encoding="utf-8")
        try:
            portfolio_store.mark_reviewed(
                "2027-03-04", path,
                adherence={
                    "no_impulse_trades": True,
                    "protected_funds_untouched": True,
                    "allocation_based_decisions": True,
                },
                policy_fingerprint=test_policy_fingerprint,
            )
            raise AssertionError("손상된 점검 뒤에 새 기록을 추가하면 안 돼요")
        except ValueError as error:
            assert "무결성" in str(error)

        concurrent_path = Path(td) / "profile-concurrent.json"
        concurrent_profile = {
            **_portfolio_profile(updated_at="2026-09-05T09:00:00+09:00"),
            "evidence_revision": 7,
        }
        portfolio_store.save(concurrent_profile, concurrent_path)
        original_load_unlocked = portfolio_store._load_unlocked

        def slow_load_unlocked(target, require_integrity=True):
            loaded = original_load_unlocked(target, require_integrity)
            time.sleep(0.005)
            return loaded

        review_dates = [f"2025-{month:02d}-15" for month in range(1, 13)]
        checks = {
            "no_impulse_trades": True,
            "protected_funds_untouched": True,
            "allocation_based_decisions": True,
        }

        def replace_profile(index):
            replacement = {
                **_portfolio_profile(),
                "age": 20 + index,
                "updated_at": f"2026-09-05T09:{index:02d}:00+09:00",
            }
            return portfolio_store.replace_preserving_operational_state(
                replacement, concurrent_path,
            )

        concurrent_policy_fingerprint = f"v14-{'b' * 64}"

        def append_review(index):
            return portfolio_store.mark_reviewed(
                review_dates[index], concurrent_path,
                adherence=checks,
                policy_fingerprint=concurrent_policy_fingerprint,
            )

        operations = [
            *(lambda index=index: replace_profile(index) for index in range(12)),
            *(lambda index=index: append_review(index) for index in range(12)),
        ]
        with mock.patch.object(
            portfolio_store, "_load_unlocked", side_effect=slow_load_unlocked,
        ), ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(lambda operation: operation(), operations))
        concurrent_saved = portfolio_store.load(concurrent_path)
        assert concurrent_saved is not None
        assert concurrent_saved["evidence_revision"] == 7
        assert {
            row["reviewed_at"] for row in concurrent_saved["review_history"]
        } == set(review_dates)
        assert portfolio.verify_profile_record(
            concurrent_saved, required=True,
        )["valid"] is True
        profile_lock_path = concurrent_path.parent / f".{concurrent_path.name}.lock"
        assert stat.S_IMODE(profile_lock_path.stat().st_mode) == 0o600
    print("✅ portfolio_store: 0600·프로필/점검 동시쓰기 직렬화·저장/조회 OK")


def test_portfolio_evidence_store_round_trip_clear_and_invalid_file():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "evidence.json"
        payload = {
            "source_name": "합성 자료", "return_currency": "KRW",
            "source_url": "", "evidence_kind": "hypothetical",
            "includes_distributions": True, "rows": _portfolio_evidence_rows(12),
        }
        assert portfolio_evidence_store.load(path) is None
        assert portfolio_evidence_store.save(payload, path) == payload
        assert portfolio_evidence_store.load(path) == payload
        lock_path = path.parent / f".{path.name}.lock"
        assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
        protected = _signed_total_return_evidence({
            **payload,
            "saved_at": "2026-09-04T10:00:00+09:00",
            "profile_binding": {"schema_version": 1, "evidence_revision": 0},
        })
        assert portfolio_evidence_store.save(protected, path) == protected
        damaged = json.loads(json.dumps(protected))
        damaged["profile_binding"]["evidence_revision"] = 1
        try:
            portfolio_evidence_store.save(damaged, path)
            raise AssertionError("손상된 보호 형식 총수익 증거를 저장하면 안 돼요")
        except ValueError as error:
            assert "무결성" in str(error)
        assert portfolio_evidence_store.load(path) == protected
        wrong_version = json.loads(json.dumps(protected))
        wrong_version["record_schema_version"] = 999
        wrong_version.pop("record_sha256")
        try:
            portfolio_evidence_store.save(wrong_version, path)
            raise AssertionError("알 수 없는 보호 버전의 총수익 증거를 저장하면 안 돼요")
        except ValueError as error:
            assert "스키마" in str(error)
        assert portfolio_evidence_store.load(path) == protected
        path.write_text('{"rows": "not-a-list"}', encoding="utf-8")
        try:
            portfolio_evidence_store.load(path)
            raise AssertionError("잘못된 총수익 저장 형식을 거부해야 해요")
        except ValueError as error:
            assert "올바르지" in str(error)
        assert portfolio_evidence_store.clear(path) is True
        assert portfolio_evidence_store.clear(path) is False
    print("✅ portfolio_evidence_store: 0600 잠금·총수익 자료 저장·삭제·오류 검증 OK")


def test_portfolio_evidence_endpoints_validate_and_never_fetch_market_data():
    profile = _portfolio_profile(experience_level="over_3y", max_loss_budget_krw=4_000_000)
    payload = {
        "source_name": "관측형 테스트 월별 총수익률",
        "source_url": "https://www.portfoliovisualizer.com/",
        "evidence_kind": "observed",
        "asset_sources": _portfolio_asset_sources(),
        "return_currency": "KRW",
        "includes_distributions": True,
        "rows": _portfolio_observed_like_evidence_rows(120),
    }
    payload["asset_sources"] = _portfolio_asset_sources(payload["rows"])
    payload["market_signal_source"] = _portfolio_market_signal_source(payload["rows"])
    captured = {}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "save",
                           side_effect=lambda value: captured.update(value) or value), \
         mock.patch.object(market, "get_all_candles") as fetch:
        client = TestClient(appmod.app)
        response = client.put("/api/portfolio-evidence", json=payload)
    assert response.status_code == 200, response.text
    evidence_body = response.json()["evidence"]
    assert evidence_body["data_quality"] == "sufficient"
    assert evidence_body["evidence_integrity"]["status"] == "source_matched_observed"
    assert evidence_body["evidence_integrity"]["source_snapshots_complete"] is True
    assert evidence_body["evidence_integrity"]["source_values_match"] is True
    assert evidence_body["evidence_integrity"]["market_signal_complete"] is True
    assert evidence_body["evidence_integrity"]["asset_sources_complete"] is True
    assert evidence_body["evidence_integrity"]["fingerprint_status"] == "match"
    assert evidence_body["evidence_integrity"]["provenance_manifest_status"] == "match"
    assert evidence_body["profile_binding_status"] == "match"
    assert evidence_body["record_integrity_status"] == "match"
    assert evidence_body["profile_evidence_revision"] == 0
    assert evidence_body["stored_evidence_revision"] == 0
    assert len(evidence_body["dataset_sha256"]) == 64
    assert len(evidence_body["provenance_manifest"]["manifest_sha256"]) == 64
    overlay = evidence_body["market_overlay_history"]
    assert overlay["status"] == "evaluated"
    assert overlay["signal_basis"] == "vt_month_end_price"
    assert overlay["signal_observation_months"] == 109
    assert sum(overlay["regime_months"].values()) == 109
    assert overlay["strategic"] is not None and overlay["dynamic_overlay"] is not None
    assert overlay["cost_assumptions"]["additional_annual_cost_pct"] == 1
    assert overlay["cost_assumptions"]["rebalance_cost_bps"] == 25
    assert overlay["cost_stressed"]["strategic"]["cagr_pct"] < overlay["strategic"]["cagr_pct"]
    assert overlay["cost_stressed"]["dynamic_overlay"]["cagr_pct"] < overlay["dynamic_overlay"]["cagr_pct"]
    assert overlay["policy_guard"]["status"] == "within_observed_history"
    assert overlay["relative_policy_guard"]["status"] == "tradeoff_or_better"
    assert overlay["quarterly_decisions"]
    assert all(
        row["signal_cutoff_month"] < row["applied_month"]
        and row["threshold_triggered"] is row["rebalanced"]
        for row in overlay["quarterly_decisions"]
    )
    coverage = evidence_body["stress_coverage"]
    assert coverage["status"] == "sufficient"
    assert coverage["meets_large_allocation_standard"] is True
    assert all(row["passed"] for row in coverage["criteria"])
    uncertainty = evidence_body["path_uncertainty"]
    assert uncertainty["status"] == "evaluated"
    assert uncertainty["path_count"] == 300 and uncertainty["block_months"] == 12
    assert uncertainty["policy_guard"]["status"] == "within_resampled_range"
    assert uncertainty["relative_policy_guard"]["status"] == "not_dominated_across_resamples"
    assert uncertainty["comparison"]["dynamic_dominated_paths"] <= 300
    assert uncertainty["dynamic_cost_stressed"]["max_drawdown_pct"]["p90"] <= uncertainty["dynamic_cost_stressed"]["max_drawdown_pct"]["worst"]
    assert uncertainty["goal_guard"]["status"] == "insufficient_horizon"
    assert uncertainty["goal_guard"]["target_amount_krw"] == 100_000_000
    assert [row["risk_level"] for row in evidence_body["allocation_comparison"]] == [
        "defensive", "moderate", "aggressive",
    ]
    assert [
        row["risk_level"] for row in evidence_body["allocation_comparison"] if row["selected"]
    ] == ["aggressive"]
    assert evidence_body["goal_history"]["status"] == "insufficient_horizon"
    assert evidence_body["goal_history"]["goal_horizon_months"] == 300
    assert "자동 선택" in evidence_body["comparison_note"]
    assert captured["includes_distributions"] is True and "saved_at" in captured
    assert captured["dataset_sha256"] == evidence_body["dataset_sha256"]
    assert captured["provenance_manifest"] == evidence_body["provenance_manifest"]
    assert captured["profile_binding"] == {
        "schema_version": 1, "evidence_revision": 0,
    }
    assert captured["record_schema_version"] == 1
    assert captured["record_integrity_version"] == 1
    assert captured["data_source"] == "portfolio_evidence_endpoint"
    assert portfolio.verify_total_return_evidence_record(
        captured, required=True,
    )["valid"] is True
    fetch.assert_not_called()

    with mock.patch.object(portfolio_evidence_store, "load", return_value=captured):
        export_response = TestClient(appmod.app).get("/api/portfolio-evidence/export")
    assert export_response.status_code == 200, export_response.text
    assert "portfolio_evidence_bundle.json" in export_response.headers["content-disposition"]
    assert export_response.json()["provenance_manifest"] == captured["provenance_manifest"]

    record_tampered = json.loads(json.dumps(captured))
    record_tampered["saved_at"] = "2026-09-05T10:00:00+09:00"
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=record_tampered), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    record_tampered_body = response.json()["evidence"]
    assert record_tampered_body["record_integrity_status"] == "mismatch"
    assert (
        record_tampered_body["evidence_integrity"]["status"]
        == "record_integrity_mismatch"
    )
    assert record_tampered_body["data_quality"] == "invalid"
    with mock.patch.object(
        portfolio_evidence_store, "load", return_value=record_tampered,
    ):
        rejected_export = TestClient(appmod.app).get("/api/portfolio-evidence/export")
    assert rejected_export.status_code == 400

    tampered = json.loads(json.dumps(captured))
    tampered["rows"][0]["equity"] += 0.01
    tampered["record_sha256"] = portfolio.total_return_evidence_record_sha256(tampered)
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=tampered), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    tampered_body = response.json()["evidence"]
    assert tampered_body["data_quality"] == "sufficient"
    assert tampered_body["evidence_integrity"]["status"] == "fingerprint_mismatch"
    assert tampered_body["evidence_integrity"]["meets_large_allocation_standard"] is False
    assert tampered_body["stored_dataset_sha256"] == captured["dataset_sha256"]
    assert tampered_body["dataset_sha256"] != captured["dataset_sha256"]

    provenance_changed = json.loads(json.dumps(captured))
    provenance_changed["asset_sources"]["equity"]["series_name"] += " 수정"
    provenance_changed["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(provenance_changed)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=provenance_changed), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    provenance_changed_body = response.json()["evidence"]
    assert provenance_changed_body["evidence_integrity"]["status"] == "provenance_manifest_mismatch"
    assert provenance_changed_body["evidence_integrity"]["provenance_manifest_status"] == "mismatch"
    assert provenance_changed_body["evidence_integrity"]["meets_large_allocation_standard"] is False

    signal_changed = json.loads(json.dumps(captured))
    signal_changed["market_signal_source"]["rows"][0]["close"] += 0.01
    signal_changed["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(signal_changed)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=signal_changed), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    signal_changed_body = response.json()["evidence"]
    assert signal_changed_body["evidence_integrity"]["market_signal_complete"] is True
    assert signal_changed_body["evidence_integrity"]["status"] == "provenance_manifest_mismatch"
    assert signal_changed_body["evidence_integrity"]["provenance_manifest_status"] == "mismatch"
    assert signal_changed_body["evidence_integrity"]["meets_large_allocation_standard"] is False

    manifest_missing = json.loads(json.dumps(captured))
    manifest_missing.pop("provenance_manifest")
    manifest_missing["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(manifest_missing)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=manifest_missing), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    manifest_missing_body = response.json()["evidence"]
    assert manifest_missing_body["evidence_integrity"]["status"] == "provenance_manifest_missing"
    assert manifest_missing_body["evidence_integrity"]["meets_large_allocation_standard"] is False

    unsealed_observed = json.loads(json.dumps(captured))
    unsealed_observed.pop("dataset_sha256")
    unsealed_observed["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(unsealed_observed)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=unsealed_observed), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    unsealed_body = response.json()["evidence"]
    assert unsealed_body["evidence_integrity"]["status"] == "unsealed_observed"
    assert unsealed_body["evidence_integrity"]["fingerprint_status"] == "missing"
    assert unsealed_body["evidence_integrity"]["meets_large_allocation_standard"] is False

    revision_mismatch = json.loads(json.dumps(captured))
    revision_mismatch["profile_binding"]["evidence_revision"] = 1
    revision_mismatch["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(revision_mismatch)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=revision_mismatch), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    mismatch_body = response.json()["evidence"]
    assert mismatch_body["data_quality"] == "invalid"
    assert mismatch_body["profile_binding_status"] == "mismatch"
    assert mismatch_body["profile_evidence_revision"] == 0
    assert mismatch_body["stored_evidence_revision"] == 1
    assert mismatch_body["metrics"] is None
    assert mismatch_body["evidence_integrity"]["status"] == "profile_revision_mismatch"
    assert mismatch_body["evidence_integrity"]["meets_large_allocation_standard"] is False
    assert "큰 비중 판단에 사용하지 않고" in mismatch_body["evidence_integrity"]["message"]

    unbound = json.loads(json.dumps(captured))
    unbound.pop("profile_binding")
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=unbound), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200, response.text
    unbound_body = response.json()["evidence"]
    assert unbound_body["data_quality"] == "invalid"
    assert unbound_body["record_integrity_status"] == "mismatch"
    assert unbound_body["evidence_integrity"]["status"] == "record_integrity_mismatch"
    assert "프로필 연결 정보" in unbound_body["quality_issues"][0]

    missing_asset_sources = {**payload, "asset_sources": {}}
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=missing_asset_sources,
        )
    assert response.status_code == 400
    assert "주식 시계열" in response.json()["detail"]

    missing_market_signal = {**payload, "market_signal_source": None}
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=missing_market_signal,
        )
    assert response.status_code == 400
    assert "VT 월말 가격" in response.json()["detail"]

    mismatched_market_signal = json.loads(json.dumps(payload))
    mismatched_market_signal["market_signal_source"]["rows"].pop()
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=mismatched_market_signal,
        )
    assert response.status_code == 400
    assert "월 목록" in response.json()["detail"]

    placeholder_source = {
        **payload,
        "asset_sources": {
            **payload["asset_sources"],
            "cash": {
                "series_name": "예시 현금 자료",
                "source_url": "https://example.com/cash",
            },
        },
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=placeholder_source,
        )
    assert response.status_code == 400
    assert "현금 출처" in response.json()["detail"]

    missing_source_snapshots = {
        **payload,
        "asset_sources": _portfolio_asset_sources(),
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=missing_source_snapshots,
        )
    assert response.status_code == 400
    assert "원본 스냅샷" in response.json()["detail"]

    mismatched_source_snapshot = json.loads(json.dumps(payload))
    mismatched_source_snapshot["asset_sources"]["equity"]["rows"][0]["total_return"] += 0.01
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=mismatched_source_snapshot,
        )
    assert response.status_code == 400
    assert "1개월 달라" in response.json()["detail"]

    rejected = dict(payload)
    rejected["includes_distributions"] = False
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put("/api/portfolio-evidence", json=rejected)
    assert response.status_code == 422

    invalid_kind = {**payload, "evidence_kind": "guaranteed"}
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put("/api/portfolio-evidence", json=invalid_kind)
    assert response.status_code == 422

    stale_payload = {
        **payload,
        "rows": _portfolio_observed_like_evidence_rows(120, start_year=2010),
    }
    stale_payload["asset_sources"] = _portfolio_asset_sources(stale_payload["rows"])
    stale_payload["market_signal_source"] = _portfolio_market_signal_source(stale_payload["rows"])
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "save", side_effect=lambda value: value), \
         mock.patch.object(appmod, "_load_market_regime", return_value={
             "regime": "neutral", "data_as_of": None, "is_stale": True,
             "reason": "테스트", "policy_note": "테스트", "evidence": [],
         }):
        response = TestClient(appmod.app).put("/api/portfolio-evidence", json=stale_payload)
    assert response.status_code == 200, response.text
    stale_body = response.json()["evidence"]
    assert stale_body["status"] == "limited" and stale_body["is_stale"] is True
    assert stale_body["historical_guard"]["status"] == "insufficient_evidence"
    assert any("최신 완료월" in issue for issue in stale_body["quality_issues"])

    legacy_payload = dict(payload)
    legacy_payload.pop("evidence_kind")
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "save", side_effect=lambda value: value):
        response = TestClient(appmod.app).put("/api/portfolio-evidence", json=legacy_payload)
    assert response.status_code == 200
    assert response.json()["evidence"]["evidence_integrity"]["status"] == "hypothetical"

    too_short = {**payload, "rows": payload["rows"][:11]}
    with mock.patch.object(portfolio_store, "load", return_value=profile):
        response = TestClient(appmod.app).put("/api/portfolio-evidence", json=too_short)
    assert response.status_code == 400 and "최소 12개" in response.json()["detail"]

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load",
                           side_effect=ValueError("손상된 저장 파일")):
        response = TestClient(appmod.app).get("/api/portfolio-evidence")
    assert response.status_code == 200
    assert response.json()["evidence"]["status"] == "invalid"

    with mock.patch.object(portfolio_store, "load", return_value=None), \
         mock.patch.object(portfolio_evidence_store, "clear", return_value=True) as clear:
        response = TestClient(appmod.app).delete("/api/portfolio-evidence")
    assert response.status_code == 200
    assert response.json()["evidence"]["status"] == "missing"
    clear.assert_called_once()
    print("✅ /api/portfolio-evidence: 총수익 확인·120개월·최신성·오프라인 저장 API OK")


def test_portfolio_evidence_revision_resets_policy_only_for_replacement():
    candidate_rows = _portfolio_observed_like_evidence_rows(120)

    def evidence(rows):
        value = {
            "source_name": "전진 관찰 증거",
            "source_url": "https://www.portfoliovisualizer.com/",
            "evidence_kind": "observed",
            "asset_sources": _portfolio_asset_sources(rows),
            "market_signal_source": _portfolio_market_signal_source(rows),
            "return_currency": "KRW",
            "includes_distributions": True,
            "rows": rows,
        }
        return value

    previous = evidence(candidate_rows[:-1])
    previous["dataset_sha256"] = portfolio.total_return_dataset_sha256(previous["rows"])
    previous["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(previous)
    profile = _portfolio_profile(evidence_revision=0)
    previous.update({
        "saved_at": "2026-08-04T10:00:00+09:00",
        "profile_binding": {"schema_version": 1, "evidence_revision": 0},
    })
    previous = _signed_total_return_evidence(previous)
    policy_fingerprint = portfolio.operating_policy_fingerprint(profile, "moderate")
    profile["review_history"] = [_signed_operating_review({
        "reviewed_at": "2026-07-01",
        "rules_followed": False,
        "baseline_only": True,
    }, policy_fingerprint)]
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_store, "update_profile") as update_profile, \
         mock.patch.object(portfolio_evidence_store, "load", return_value=previous), \
         mock.patch.object(portfolio_evidence_store, "save", side_effect=lambda value: value), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime):
        appended = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=evidence(candidate_rows),
        )
    assert appended.status_code == 200, appended.text
    append_update = appended.json()["evidence"]["evidence_update"]
    assert append_update["mode"] == "append_only"
    assert append_update["requires_policy_reset"] is False
    assert append_update["evidence_revision"] == 0
    assert appended.json()["evidence"]["forward_observation"]["baseline_recorded_at"] == "2026-07-01"
    update_profile.assert_not_called()

    corrected_rows = json.loads(json.dumps(candidate_rows))
    corrected_rows[0]["equity"] += 0.01
    reset_profile = {}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_store, "update_profile",
             side_effect=lambda transform: (
                 reset_profile.update(transform(profile.copy())) or reset_profile
             ),
         ), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=previous), \
         mock.patch.object(portfolio_evidence_store, "save", side_effect=lambda value: value), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime):
        replaced = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=evidence(corrected_rows),
        )
    assert replaced.status_code == 200, replaced.text
    replace_update = replaced.json()["evidence"]["evidence_update"]
    assert replace_update["mode"] == "replacement"
    assert replace_update["requires_policy_reset"] is True
    assert replace_update["evidence_revision"] == 1
    assert reset_profile["evidence_revision"] == 1
    assert replaced.json()["evidence"]["forward_observation"]["status"] == "baseline_needed"

    changed_profile = {**profile, "horizon_years": profile["horizon_years"] + 1}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_store, "update_profile",
             side_effect=lambda transform: transform(changed_profile.copy()),
         ), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=previous), \
         mock.patch.object(portfolio_evidence_store, "save") as save_changed, \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime):
        changed_during_validation = TestClient(appmod.app).put(
            "/api/portfolio-evidence", json=evidence(corrected_rows),
        )
    assert changed_during_validation.status_code == 400
    assert "최신 화면에서 다시 저장" in changed_during_validation.json()["detail"]
    save_changed.assert_not_called()

    cleared_profile = {}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_store, "update_profile",
             side_effect=lambda transform: (
                 cleared_profile.update(transform(profile.copy())) or cleared_profile
             ),
         ), \
         mock.patch.object(portfolio_evidence_store, "clear", return_value=True):
        cleared = TestClient(appmod.app).delete("/api/portfolio-evidence")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["policy_reset"] is True
    assert cleared.json()["evidence_revision"] == 1
    assert cleared_profile["evidence_revision"] == 1
    print("✅ /api/portfolio-evidence: 완료 월 추가는 연속, 교체·삭제는 정책 기록 재시작 OK")


def test_portfolio_profile_endpoints_save_assessment_and_reject_upward_level():
    captured = {}
    with mock.patch.object(portfolio_store, "load_for_replacement", return_value=None):
        missing = TestClient(appmod.app).get("/api/portfolio-profile")
    assert missing.status_code == 200
    assert missing.json()["profile"] is None
    assert missing.json()["profile_freshness"]["status"] == "missing"
    assert missing.json()["profile_integrity"]["status"] == "missing"

    with mock.patch.object(
        portfolio_store, "replace_preserving_operational_state",
        side_effect=lambda value: (
            captured.update(portfolio.seal_profile_record(value)) or captured
        ),
    ):
        client = TestClient(appmod.app)
        response = client.put("/api/portfolio-profile", json=_portfolio_profile())
    assert response.status_code == 200, response.text
    assert response.json()["assessment"]["recommended_risk_level"] == "moderate"
    assert response.json()["profile_freshness"]["status"] == "current"
    assert response.json()["profile_integrity"]["status"] == "match"
    assert response.json()["profile_integrity"]["verified"] is True
    assert captured["schema_version"] == 1 and "updated_at" in captured
    assert captured["confirmed_risk_level"] == "moderate"
    assert portfolio.verify_profile_record(captured, required=True)["valid"] is True

    preserved = {}
    existing = _portfolio_profile(evidence_revision=3)

    def preserve_evidence_revision(value):
        sealed = portfolio.seal_profile_record({
            **value, "evidence_revision": existing["evidence_revision"],
        })
        preserved.update(sealed)
        return preserved

    with mock.patch.object(
        portfolio_store, "replace_preserving_operational_state",
        side_effect=preserve_evidence_revision,
    ):
        response = TestClient(appmod.app).put(
            "/api/portfolio-profile", json=_portfolio_profile(),
        )
    assert response.status_code == 200, response.text
    assert preserved["evidence_revision"] == 3

    stale_profile = portfolio.seal_profile_record(
        _portfolio_profile(updated_at="2025-01-01T09:00:00+09:00"),
    )
    with mock.patch.object(
        portfolio_store, "load_for_replacement", return_value=stale_profile,
    ):
        stale = TestClient(appmod.app).get("/api/portfolio-profile")
    assert stale.status_code == 200
    assert stale.json()["profile_freshness"]["status"] == "stale"
    assert stale.json()["profile_integrity"]["status"] == "match"

    legacy_profile = _portfolio_profile(updated_at="2026-09-04T10:00:00+09:00")
    with mock.patch.object(
        portfolio_store, "load_for_replacement", return_value=legacy_profile,
    ):
        legacy_response = TestClient(appmod.app).get("/api/portfolio-profile")
    assert legacy_response.status_code == 200, legacy_response.text
    assert legacy_response.json()["profile"] == legacy_profile
    assert legacy_response.json()["profile_integrity"]["status"] == "migration_required"
    assert legacy_response.json()["profile_integrity"]["verified"] is False
    assert "다시 저장" in legacy_response.json()["profile_integrity"]["message"]

    damaged_profile = json.loads(json.dumps(stale_profile))
    damaged_profile["max_loss_budget_krw"] += 1
    with mock.patch.object(
        portfolio_store, "load_for_replacement", return_value=damaged_profile,
    ):
        damaged_response = TestClient(appmod.app).get("/api/portfolio-profile")
    assert damaged_response.status_code == 400
    assert "SHA-256" in damaged_response.json()["detail"]

    with mock.patch.object(portfolio_store, "load", return_value=None):
        client = TestClient(appmod.app)
        rejected = client.put(
            "/api/portfolio-profile",
            json=_portfolio_profile(confirmed_risk_level="aggressive"),
        )
    assert rejected.status_code == 400
    assert "올릴 수 없" in rejected.json()["detail"]

    invalid_contribution = _portfolio_profile(monthly_contribution_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_contribution)
    assert rejected.status_code == 422

    invalid_scope_confirmation = _portfolio_profile(toss_holdings_scope_confirmed="yes")
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put(
            "/api/portfolio-profile", json=invalid_scope_confirmation,
        )
    assert rejected.status_code == 422

    invalid_assets = _portfolio_profile(investable_assets_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_assets)
    assert rejected.status_code == 422

    invalid_protected_amount = _portfolio_profile(emergency_reserve_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put(
            "/api/portfolio-profile", json=invalid_protected_amount,
        )
    assert rejected.status_code == 422

    invalid_debt_payment = _portfolio_profile(monthly_debt_payments_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put(
            "/api/portfolio-profile", json=invalid_debt_payment,
        )
    assert rejected.status_code == 422

    invalid_lump_sum = _portfolio_profile(planned_lump_sum_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_lump_sum)
    assert rejected.status_code == 422

    oversized_lump_sum = _portfolio_profile(planned_lump_sum_krw=10_000_001)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=oversized_lump_sum)
    assert rejected.status_code == 400
    assert "투자 가능 자산보다" in rejected.json()["detail"]

    invalid_loss_budget = _portfolio_profile(max_loss_budget_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_loss_budget)
    assert rejected.status_code == 422
    with mock.patch.object(
        portfolio_store, "replace_preserving_operational_state",
    ) as replace_invalid_number:
        for field in (
            "emergency_fund_months", "monthly_contribution_krw", "max_loss_budget_krw",
        ):
            for invalid_value in ("Infinity", "NaN"):
                non_finite = _portfolio_profile(**{field: invalid_value})
                rejected = TestClient(appmod.app).put(
                    "/api/portfolio-profile", json=non_finite,
                )
                assert rejected.status_code == 422
    replace_invalid_number.assert_not_called()
    invalid_target = _portfolio_profile(target_amount_krw=-1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_target)
    assert rejected.status_code == 422
    invalid_basis = _portfolio_profile(target_amount_basis="unknown")
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_basis)
    assert rejected.status_code == 422
    invalid_inflation = _portfolio_profile(inflation_assumption_pct=20.1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_inflation)
    assert rejected.status_code == 422
    invalid_annual_cost = _portfolio_profile(additional_annual_cost_pct=20.1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_annual_cost)
    assert rejected.status_code == 422
    invalid_rebalance_cost = _portfolio_profile(rebalance_cost_bps=500.1)
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put("/api/portfolio-profile", json=invalid_rebalance_cost)
    assert rejected.status_code == 422

    invalid_override_symbol = _portfolio_profile(
        classification_overrides={"   ": "equity"},
    )
    with mock.patch.object(portfolio_store, "load", return_value=None):
        rejected = TestClient(appmod.app).put(
            "/api/portfolio-profile", json=invalid_override_symbol,
        )
    assert rejected.status_code == 400
    assert "종목 코드는 비어 있을 수 없" in rejected.json()["detail"]

    normalized_overrides = {}
    with mock.patch.object(
        portfolio_store, "replace_preserving_operational_state",
        side_effect=lambda value: (
            normalized_overrides.update(portfolio.seal_profile_record(value))
            or normalized_overrides
        ),
    ):
        normalized = TestClient(appmod.app).put(
            "/api/portfolio-profile",
            json=_portfolio_profile(classification_overrides={"  mystery  ": "gold"}),
        )
    assert normalized.status_code == 200, normalized.text
    assert normalized_overrides["classification_overrides"] == {"MYSTERY": "gold"}
    print("✅ /api/portfolio-profile: 저장+판정, 상향 등급·금액·물가·비용 범위 검증 OK")


def test_portfolio_plan_and_evidence_use_purchasing_power_adjusted_goal():
    profile = _portfolio_profile(
        experience_level="over_3y",
        horizon_years=10,
        target_amount_krw=100_000_000,
        target_amount_basis="today",
        inflation_assumption_pct=2,
        max_loss_budget_krw=4_000_000,
    )
    evidence = {
        "source_name": "관측형 구매력 검사", "return_currency": "KRW",
        "source_url": "https://www.portfoliovisualizer.com/",
        "asset_sources": _portfolio_asset_sources(),
        "evidence_kind": "observed", "includes_distributions": True,
        "rows": _portfolio_observed_like_evidence_rows(),
        "saved_at": "2026-09-04T10:00:00+09:00",
    }
    evidence["profile_binding"] = {
        "schema_version": 1,
        "evidence_revision": int(profile.get("evidence_revision", 0)),
    }
    evidence["asset_sources"] = _portfolio_asset_sources(evidence["rows"])
    evidence["market_signal_source"] = _portfolio_market_signal_source(evidence["rows"])
    evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(evidence["rows"])
    evidence["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(evidence)
    evidence = _signed_total_return_evidence(evidence)
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["goal_funding"]["input_target_amount_krw"] == 100_000_000
    assert body["goal_funding"]["target_amount_basis"] == "today"
    assert body["goal_funding"]["effective_target_amount_krw"] == 121_899_442
    assert body["goal_funding"]["target_amount_krw"] == 121_899_442
    assert body["historical_evidence"]["goal_history"]["goal_target_krw"] == 121_899_442
    assert "물가 예측이나 보장" in body["goal_funding"]["method_note"]
    create_order.assert_not_called()

    payload = {
        "source_name": evidence["source_name"],
        "source_url": evidence["source_url"],
        "asset_sources": evidence["asset_sources"],
        "market_signal_source": evidence["market_signal_source"],
        "evidence_kind": "observed", "return_currency": "KRW",
        "includes_distributions": True, "rows": evidence["rows"],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio_evidence_store, "save", side_effect=lambda value: value), \
         mock.patch.object(
             portfolio, "analyze_total_return_history",
             wraps=portfolio.analyze_total_return_history,
         ) as analyze:
        saved = TestClient(appmod.app).put("/api/portfolio-evidence", json=payload)
    assert saved.status_code == 200, saved.text
    goal_calls = [
        call for call in analyze.call_args_list
        if call.kwargs.get("goal_target_krw") == 121_899_442
    ]
    assert len(goal_calls) == 1
    print("✅ 목표자금·저장/조회 과거경로: 오늘 구매력 목표를 동일한 미래 명목금액으로 검사 OK")


def test_portfolio_plan_without_account_returns_target_and_no_orders():
    profile = _portfolio_profile(horizon_years=20)
    regime = {
        "regime": "risk_on", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 위험선호", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        client = TestClient(appmod.app)
        response = client.get("/api/portfolio-plan", params={"include_account": False})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assessment"]["confirmed_risk_level"] == "moderate"
    assert body["profile_integrity"]["status"] == "match"
    assert body["profile_integrity"]["verified"] is True
    assert body["allocation"]["final"] == {"equity": 65.0, "bond": 22.0, "gold": 8.0, "cash": 5.0}
    assert body["account"] is None
    assert body["contribution_plan"]["monthly_amount_krw"] == 300000
    assert body["contribution_plan"]["status"] == "blocked"
    assert body["entry_plan_comparison"]["status"] == "locked"
    assert body["entry_plan_comparison"]["options"] == []
    assert sum(body["contribution_plan"]["allocations_krw"].values()) == 0
    assert "전체 금액 투입은 보류" in body["contribution_plan"]["reason"]
    assert body["adherence"]["completed_reviews"] == 0
    assert "보장하지 않" in body["operating_policy"]["guarantee_boundary"]
    assert body["operating_policy"]["methodology_fingerprint"].startswith("m42-")
    assert body["goal_funding"]["status"] == "return_required"
    assert body["goal_funding"]["zero_return_amount_krw"] == 82000000
    assert body["goal_funding"]["required_monthly_at_zero_return_krw"] == 375000
    assert "예상" in body["goal_funding"]["method_note"]
    assert "위험등급" in body["goal_funding"]["method_note"]
    stress = {row["id"]: row for row in body["stress_test"]["scenarios"]}
    assert body["stress_test"]["investable_assets_krw"] == 10000000
    assert stress["diversification_failure"]["portfolio_return_pct"] == -26.85
    assert stress["diversification_failure"]["loss_amount_krw"] == 2685000
    assert body["stress_test"]["worst_scenario_id"] == "diversification_failure"
    assert "최대손실 보장" in body["stress_test"]["method_note"]
    assert body["stress_test"]["capital_guard"]["status"] == "over_limits"
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["large_allocation_readiness"]["can_consider_large_allocation"] is False
    assert body["stress_test"]["capital_guard"]["fixed_shock_reference_principal_krw"] == 7448789
    assert any("전체 금액 투입은 보류" in warning for warning in body["warnings"])
    assert len(body["instruments"]) == 7
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 계좌 없이 목표비중/상품 예시 + 주문 호출 없음 OK")


def test_portfolio_plan_stale_instrument_registry_blocks_all_amounts():
    profile = _portfolio_profile(
        experience_level="over_3y", max_loss_budget_krw=4_000_000,
    )
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    stale_registry = portfolio.assess_instrument_registry(as_of=date(2026, 12, 4))
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(
             portfolio, "assess_instrument_registry", return_value=stale_registry,
         ), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    criterion = next(
        row for row in body["large_allocation_readiness"]["criteria"]
        if row["id"] == "instrument_registry"
    )
    assert body["instrument_registry_guard"]["status"] == "blocked"
    assert criterion["status"] == "blocked"
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["contribution_plan"]["status"] == "blocked"
    assert sum(body["contribution_plan"]["allocations_krw"].values()) == 0
    assert stale_registry["message"] in body["warnings"]
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 상품 레지스트리 기한 만료 시 모든 금액·주문 차단 OK")


def test_portfolio_plan_accepts_legacy_profile_without_loss_budget():
    profile = _portfolio_profile()
    profile.pop("max_loss_budget_krw")
    profile.pop("target_amount_krw")
    profile.pop("target_amount_basis")
    profile.pop("inflation_assumption_pct")
    profile.pop("additional_annual_cost_pct")
    profile.pop("rebalance_cost_bps")
    profile.pop("total_financial_assets_krw")
    profile.pop("monthly_essential_expenses_krw")
    profile.pop("monthly_net_income_krw")
    profile.pop("monthly_debt_payments_krw")
    profile.pop("emergency_reserve_krw")
    profile.pop("near_term_spending_krw")
    profile.pop("near_term_protected_funds_krw")
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime):
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    guard = response.json()["stress_test"]["capital_guard"]
    assert guard["status"] == "needs_inputs"
    assert guard["loss_budget_krw"] == 0
    assert response.json()["contribution_plan"]["status"] == "blocked"
    assert sum(response.json()["contribution_plan"]["allocations_krw"].values()) == 0
    assert response.json()["goal_funding"]["status"] == "setup_needed"
    assert response.json()["protected_capital_guard"]["status"] == "needs_inputs"
    print("✅ /api/portfolio-plan: 기존 프로필의 손실예산·목표 기준 누락 호환 OK")


def test_portfolio_plan_blocks_all_amounts_when_protected_capital_does_not_reconcile():
    profile = _portfolio_profile(
        experience_level="over_3y",
        max_loss_budget_krw=4_000_000,
        total_financial_assets_krw=17_000_000,
    )
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    guard = body["protected_capital_guard"]
    assert guard["status"] == "overallocated"
    assert guard["unallocated_financial_assets_krw"] == -1_000_000
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["contribution_plan"]["status"] == "blocked"
    assert sum(body["contribution_plan"]["allocations_krw"].values()) == 0
    assert body["entry_plan_comparison"]["status"] == "locked"
    assert any("중복 계산" in warning for warning in body["warnings"])
    create_order.assert_not_called()

    cashflow_profile = _portfolio_profile(monthly_net_income_krw=1_400_000)
    with mock.patch.object(portfolio_store, "load", return_value=cashflow_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    guard = body["protected_capital_guard"]
    assert guard["status"] == "cashflow_shortfall"
    assert guard["monthly_cashflow_after_contribution_krw"] == -100_000
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["contribution_plan"]["status"] == "blocked"
    assert any("월 적립금" in warning for warning in body["warnings"])
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 보호자금 중복·월 현금흐름 적자 시 모든 금액 제안 차단 OK")


def test_portfolio_security_types_use_fresh_official_metadata_in_batches():
    account_client = object()
    symbols = [f"SYM{i:03d}" for i in range(201)] + ["sym000"]

    def stock_infos(_client, requested):
        rows = []
        for symbol in requested:
            is_korean = symbol == "SYM199"
            rows.append({
                "symbol": symbol,
                "securityType": "ETF" if symbol == "SYM200" else "STOCK",
                "status": "ACTIVE", "market": "KOSPI" if is_korean else "NASDAQ",
                "currency": "KRW",
                "leverageFactor": "1" if symbol == "SYM200" else None,
                "koreanMarketDetail": {
                    "liquidationTrading": False, "krxTradingSuspended": False,
                    "nxtSupported": False, "nxtTradingSuspended": None,
                } if is_korean else None,
            })
        return rows

    with mock.patch.object(market, "get_stock_infos", side_effect=stock_infos) as lookup, \
         mock.patch.object(
             market, "get_stock_warnings",
             return_value=[{"warningType": "INVESTMENT_WARNING"}],
         ) as warning_lookup, \
         mock.patch.object(cache, "load_all_stocks") as stale_cache:
        security_types = appmod._load_security_types(
            account_client, symbols, include_metadata=True,
        )

    assert lookup.call_count == 2
    assert lookup.call_args_list[0].args == (account_client, symbols[:200])
    assert lookup.call_args_list[1].args == (account_client, ["SYM200"])
    assert security_types["SYM000"]["security_type"] == "STOCK"
    assert security_types["SYM200"]["security_type"] == "ETF"
    assert security_types["SYM200"]["leverage_factor"] == "1"
    warning_lookup.assert_called_once_with(account_client, "SYM199")
    assert security_types["SYM199"]["active_warnings_checked"] is True
    assert security_types["SYM199"]["active_warning_types"] == ["INVESTMENT_WARNING"]
    stale_cache.assert_not_called()
    print("✅ 계좌 종목유형: 현재 보유 심볼만 공식 API에서 200개씩 조회 OK")


def test_portfolio_plan_connected_account_classifies_and_suggests():
    profile = _portfolio_profile(
        experience_level="over_3y", investable_assets_krw=100_000,
        max_loss_budget_krw=40_000,
    )
    holdings = {
        "items": [
            {"symbol": "VT", "name": "VT", "quantity": "7", "lastPrice": "10000",
             "averagePurchasePrice": "10000", "currency": "KRW"},
            {"symbol": "AAPL", "name": "Apple", "quantity": "1", "lastPrice": "10000",
             "averagePurchasePrice": "10000", "currency": "KRW"},
            {"symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "10000",
             "averagePurchasePrice": "10000", "currency": "KRW"},
        ]
    }
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }

    def buying_power(_client, currency):
        return 10000 if currency == "KRW" else 0

    account_client = object()
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(
             appmod, "_load_security_types",
             return_value=_security_references("VT", "AAPL", "BND"),
         ) as load_security_types, \
         mock.patch.object(appmod, "get_client", return_value=account_client), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        client = TestClient(appmod.app)
        response = client.get("/api/portfolio-plan")

    assert response.status_code == 200, response.text
    account_body = response.json()["account"]
    assert response.json()["stress_test"]["capital_guard"]["status"] == "within_limits"
    assert response.json()["large_allocation_readiness"]["status"] == "evidence_needed"
    account_checks = {
        row["id"]: row for row in response.json()["large_allocation_readiness"]["criteria"]
        if row["id"].startswith("account_")
    }
    assert set(account_checks) == {
        "account_connection", "account_product_scope", "account_scope",
        "account_cash_continuity", "account_scale_continuity", "account_loss",
        "account_interim_loss",
        "account_reference_loss",
        "account_current_loss", "account_classification", "account_instrument_eligibility",
        "account_concentration",
        "account_pilot",
    }
    assert all(
        row["status"] == "passed" for key, row in account_checks.items()
        if key not in {
            "account_cash_continuity", "account_scale_continuity",
            "account_interim_loss", "account_reference_loss", "account_pilot",
        }
    )
    assert account_checks["account_cash_continuity"]["status"] == "pending"
    assert account_checks["account_scale_continuity"]["status"] == "pending"
    assert account_checks["account_interim_loss"]["status"] == "pending"
    assert account_checks["account_reference_loss"]["status"] == "pending"
    assert account_checks["account_pilot"]["status"] == "pending"
    assert account_body["connected"] is True and account_body["actionable"] is True
    assert account_body["scope_guard"]["status"] == "aligned"
    assert account_body["loss_guard"]["status"] == "within_limits"
    assert account_body["reference_loss_guard"]["status"] == "needs_evidence"
    assert account_body["current_loss_guard"]["status"] == "within_limits"
    assert account_body["concentration_guard"]["status"] == "within_limit"
    assert account_body["current_weights"]["equity"] == 80.0
    assert any(row["asset_class"] == "gold" for row in account_body["suggestions"])
    assert account_body["rebalance_sequence"]["status"] == "review"
    assert account_body["rebalance_sequence"]["full_target_rebalance_after_trigger"] is True
    load_security_types.assert_called_once_with(
        account_client, ["VT", "AAPL", "BND"], include_metadata=True,
    )
    create_order.assert_not_called()

    unconfirmed_profile = {**profile, "toss_holdings_scope_confirmed": False}
    with mock.patch.object(portfolio_store, "load", return_value=unconfirmed_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as unconfirmed_order:
        unconfirmed_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert unconfirmed_response.status_code == 200, unconfirmed_response.text
    unconfirmed_body = unconfirmed_response.json()
    unconfirmed_checks = {
        row["id"]: row for row in unconfirmed_body["large_allocation_readiness"]["criteria"]
    }
    assert unconfirmed_body["account"]["connected"] is True
    assert unconfirmed_body["account"]["holdings_api_scope_confirmed"] is False
    assert unconfirmed_body["account"]["actionable"] is False
    assert unconfirmed_body["account"]["suggestions"] == []
    assert unconfirmed_checks["account_product_scope"]["status"] == "blocked"
    assert unconfirmed_body["large_allocation_readiness"]["status"] == "blocked"
    assert unconfirmed_body["entry_plan_comparison"]["status"] == "locked"
    assert "해외 옵션·직접 채권" in unconfirmed_body["account"]["holdings_api_scope_note"]
    unconfirmed_order.assert_not_called()

    stale_profile = {**profile, "updated_at": "2025-01-01T09:00:00+09:00"}
    with mock.patch.object(portfolio_store, "load", return_value=stale_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as stale_order:
        stale_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert stale_response.status_code == 200, stale_response.text
    stale_body = stale_response.json()
    assert stale_body["profile_freshness"]["status"] == "stale"
    assert stale_body["account"]["actionable"] is False
    assert stale_body["account"]["suggestions"] == []
    assert stale_body["contribution_plan"]["status"] == "blocked"
    stale_order.assert_not_called()
    print("✅ /api/portfolio-plan: 연결 계좌 자산군 집계/제안 + 주문 호출 없음 OK")


def test_portfolio_plan_blocks_mismatched_toss_market_value_without_orders():
    profile = _portfolio_profile(
        experience_level="over_3y", investable_assets_krw=100_000,
        max_loss_budget_krw=40_000,
    )
    holdings = _official_holdings({
        "items": [
            {
                "symbol": "VT", "name": "VT", "quantity": "8", "lastPrice": "10000",
                "averagePurchasePrice": "10000", "currency": "KRW",
            },
            {
                "symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "10000",
                "averagePurchasePrice": "10000", "currency": "KRW",
            },
        ],
    })
    holdings["marketValue"]["amount"]["krw"] = "100000"
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }

    def buying_power(_client, currency):
        return 10_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=holdings), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")

    assert response.status_code == 200, response.text
    account_body = response.json()["account"]
    assert account_body["connected"] is True
    assert account_body["valuation_reconciliation"]["status"] == "mismatch"
    assert account_body["account_complete"] is False
    assert account_body["actionable"] is False
    assert account_body["suggestions"] == []
    assert account_body["scope_guard"]["can_use_account_amounts"] is False
    assert response.json()["large_allocation_readiness"]["can_consider_large_allocation"] is False
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 토스 종목별·계좌 평가액 불일치 시 금액 제안·주문 차단 OK")


def test_portfolio_plan_blocks_amounts_when_connected_account_scope_is_larger():
    profile = _portfolio_profile(
        experience_level="over_3y", investable_assets_krw=10_000_000,
        max_loss_budget_krw=4_000_000,
    )
    holdings = {"items": [
        {"symbol": "AAPL", "name": "Apple", "quantity": "8000",
         "lastPrice": "10000", "averagePurchasePrice": "10000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1000",
         "lastPrice": "10000", "averagePurchasePrice": "10000", "currency": "KRW"},
    ]}
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }

    def buying_power(_client, currency):
        return 10_000_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stress_test"]["capital_guard"]["status"] == "within_limits"
    assert body["account"]["total_value_krw"] == 100_000_000
    assert body["account"]["scope_guard"]["status"] == "above_declared"
    assert body["account"]["scope_guard"]["can_use_account_amounts"] is False
    assert body["account"]["loss_guard"]["status"] == "over_limits"
    gate = body["large_allocation_readiness"]
    assert gate["status"] == "blocked"
    assert gate["can_consider_large_allocation"] is False
    gate_checks = {row["id"]: row["status"] for row in gate["criteria"]}
    assert gate_checks["account_scope"] == "blocked"
    assert gate_checks["account_loss"] == "blocked"
    assert body["account"]["actionable"] is False
    assert body["account"]["suggestions"] == []
    assert "분석 범위를 맞추기 전" in body["account"]["note"]
    assert body["contribution_plan"]["status"] == "blocked"
    assert sum(body["contribution_plan"]["allocations_krw"].values()) == 0
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 작은 원금 검사 후 큰 계좌 금액 제안 우회 차단 OK")


def test_portfolio_plan_loss_guard_blocks_account_amount_suggestions():
    profile = _portfolio_profile(experience_level="over_3y", max_loss_budget_krw=2_000_000)
    holdings = {"items": [
        {"symbol": "AAPL", "name": "Apple", "quantity": "8", "lastPrice": "10000",
         "averagePurchasePrice": "10000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "10000",
         "averagePurchasePrice": "10000", "currency": "KRW"},
    ]}
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", return_value=0), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stress_test"]["capital_guard"]["status"] == "over_limits"
    assert body["contribution_plan"]["status"] == "blocked"
    assert body["account"]["actionable"] is False
    assert body["account"]["suggestions"] == []
    assert "전체 금액 투입은 보류" in body["account"]["note"]
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 손실 가드 미통과 시 월 적립·계좌 금액 제안 동시 차단 OK")


def test_portfolio_plan_current_unrealized_loss_blocks_new_amounts():
    profile = _portfolio_profile(
        experience_level="over_3y", investable_assets_krw=10_000_000,
        max_loss_budget_krw=4_000_000,
    )
    holdings = {"items": [
        {
            "symbol": "VT", "name": "VT", "quantity": "8", "lastPrice": "1000000",
            "averagePurchasePrice": "1600000", "currency": "KRW",
            "profitLoss": {"amount": "-4800000", "amountAfterCost": "-5000000"},
        },
        {
            "symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "1000000",
            "averagePurchasePrice": "1000000", "currency": "KRW",
        },
    ]}
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }

    def buying_power(_client, currency):
        return 1_000_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert response.status_code == 200, response.text
    body = response.json()
    current_loss = body["account"]["current_loss_guard"]
    assert body["stress_test"]["capital_guard"]["status"] == "within_limits"
    assert body["account"]["loss_guard"]["status"] == "within_limits"
    assert current_loss["status"] == "over_limits"
    assert current_loss["current_unrealized_loss_krw"] == 5_000_000
    assert current_loss["loss_budget_krw"] == 4_000_000
    assert current_loss["profit_loss_source"] == "toss_profit_loss_amount_after_cost"
    assert current_loss["profit_loss_reconciliation"]["status"] == "matched"
    assert body["account"]["actionable"] is False
    assert body["account"]["suggestions"] == []
    assert body["contribution_plan"]["status"] == "blocked"
    assert sum(body["contribution_plan"]["allocations_krw"].values()) == 0
    gate = body["large_allocation_readiness"]
    checks = {row["id"]: row["status"] for row in gate["criteria"]}
    assert gate["status"] == "blocked" and gate["can_consider_large_allocation"] is False
    assert checks["account_current_loss"] == "blocked"
    assert "5,000,000원" in body["account"]["note"]
    create_order.assert_not_called()

    mismatched_holdings = _official_holdings(holdings)
    mismatched_holdings["profitLoss"]["amountAfterCost"]["krw"] = "-4900000"
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=mismatched_holdings), \
         mock.patch.object(order, "get_buying_power", side_effect=buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as mismatch_order:
        mismatch_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert mismatch_response.status_code == 200, mismatch_response.text
    mismatch_body = mismatch_response.json()
    mismatch_guard = mismatch_body["account"]["current_loss_guard"]
    assert mismatch_guard["status"] == "incomplete"
    assert mismatch_guard["profit_loss_reconciliation"]["status"] == "mismatch"
    assert mismatch_body["account"]["actionable"] is False
    assert mismatch_body["account"]["suggestions"] == []
    mismatch_order.assert_not_called()
    print("✅ /api/portfolio-plan: 공식 비용 후 손실 초과·합계 불일치 시 신규 금액·주문 차단 OK")


def test_portfolio_plan_preparation_blockers_suppress_suggestions():
    profile = _portfolio_profile(
        horizon_years=2, emergency_fund_months=1,
        near_term_funds_separated=False, debt_status="high_interest",
    )
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    holdings = {"items": [
        {"symbol": "AAPL", "name": "Apple", "quantity": "100", "lastPrice": "1000",
         "averagePurchasePrice": "1000", "currency": "KRW"},
    ]}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=None), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", return_value=0), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assessment"]["status"] == "action_required"
    assert body["instruments"] == []
    assert body["account"]["actionable"] is False
    assert body["account"]["suggestions"] == []
    assert body["stress_test"]["capital_guard"]["status"] == "blocked"
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 투자 준비 단계에서는 ETF·금액 제안 모두 차단 OK")


def test_portfolio_plan_large_allocation_gate_opens_only_after_four_compliant_reviews():
    profile = _portfolio_profile(
        experience_level="over_3y", max_loss_budget_krw=4_000_000,
        horizon_years=10, target_amount_krw=90_000_000,
        planned_lump_sum_krw=2_000_000,
    )
    policy_fingerprint = portfolio.operating_policy_fingerprint(profile, "aggressive")
    profile["review_history"] = [
        _signed_operating_review({
            "reviewed_at": "2025-07-01", "rules_followed": False,
            "baseline_only": True,
        }, policy_fingerprint),
        *[
            _signed_operating_review({
                "reviewed_at": reviewed_at, "rules_followed": True,
            }, policy_fingerprint)
            for reviewed_at in (
                "2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01",
            )
        ],
    ]
    profile["last_reviewed_at"] = "2026-07-01"
    evidence = {
        "source_name": "관측형 안정 경로", "return_currency": "KRW",
        "source_url": "https://www.portfoliovisualizer.com/",
        "asset_sources": _portfolio_asset_sources(),
        "evidence_kind": "observed",
        "includes_distributions": True,
        "rows": _portfolio_observed_like_evidence_rows(),
        "saved_at": "2026-09-04T10:00:00+09:00",
    }
    evidence["profile_binding"] = {
        "schema_version": 1,
        "evidence_revision": int(profile.get("evidence_revision", 0)),
    }
    evidence["asset_sources"] = _portfolio_asset_sources(evidence["rows"])
    evidence["market_signal_source"] = _portfolio_market_signal_source(evidence["rows"])
    evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(evidence["rows"])
    evidence["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(evidence)
    evidence = _signed_total_return_evidence(evidence)
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    sufficient_account_pilot = {
        "status": "sufficient", "meets_large_allocation_standard": True,
        "stored_observations": 13,
        "current_policy_observations": 13,
        "observation_store_integrity": {
            "status": "sealed",
            "data_source": portfolio.ACCOUNT_OBSERVATION_FILE_DATA_SOURCE,
            "record_count": 13,
            "observations_sha256": "a" * 64,
            "record_sha256": "b" * 64,
        },
        "message": "실계좌 연속 12개월 관찰 완료",
        "latest_total_value_krw": 10_000_000,
        "latest_cash_value_krw": 500_000,
        "effective_loss_ceiling_pct": 40.0,
        "latest_recorded_effective_loss_ceiling_pct": 40.0,
        "large_cash_flow_pct": 10.0,
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    gate = response.json()["large_allocation_readiness"]
    assert gate["status"] == "evidence_needed"
    assert gate["can_consider_large_allocation"] is False
    assert gate["checks_passed"] == 14
    assert gate["checks_total"] == 16
    no_account_checks = {row["id"]: row for row in gate["criteria"]}
    assert no_account_checks["account_connection"]["status"] == "pending"
    assert no_account_checks["account_pilot"]["status"] == "pending"
    assert response.json()["historical_evidence"]["forward_observation"]["status"] == "evaluated"
    assert response.json()["historical_evidence"]["forward_observation"]["observation_months"] >= 12
    assert response.json()["historical_evidence"]["forward_observation"]["meets_large_allocation_standard"] is True
    assert gate["current_review_streak"] == gate["required_review_streak"] == 4
    assert response.json()["adherence"]["baseline_recorded_at"] == "2025-07-01"
    assert response.json()["adherence"]["completed_reviews"] == 4
    assert response.json()["adherence"]["record_integrity_checked_records"] == 5
    assert response.json()["adherence"]["record_integrity_verified_records"] == 5
    assert response.json()["adherence"]["record_integrity_error_records"] == 0
    assert response.json()["historical_evidence"]["goal_history"]["status"] == "evaluated"
    assert response.json()["historical_evidence"]["goal_history"]["missed_windows"] == 0
    assert response.json()["historical_evidence"]["goal_history"]["cost_headroom_passed"] is True
    assert response.json()["historical_evidence"]["path_uncertainty"]["goal_guard"]["status"] == "within_resampled_goal"
    assert response.json()["historical_evidence"]["evidence_integrity"]["status"] == "source_matched_observed"
    entry = response.json()["entry_plan_comparison"]
    assert entry["status"] == "locked" and entry["options"] == []
    assert entry["portfolio_scope_amount_krw"] == 10_000_000
    assert entry["total_amount_krw"] == 2_000_000
    assert entry["cash_check_status"] == "not_checked"
    assert "현재 계좌 조회가 필요" in entry["message"]
    assert "보장하지 않" in gate["guarantee_boundary"]
    create_order.assert_not_called()

    damaged_profile = json.loads(json.dumps(profile))
    damaged_profile["review_history"][-1]["no_impulse_trades"] = False
    with mock.patch.object(portfolio_store, "load", return_value=damaged_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        damaged_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert damaged_response.status_code == 200, damaged_response.text
    damaged_body = damaged_response.json()
    damaged_checks = {
        row["id"]: row["status"]
        for row in damaged_body["large_allocation_readiness"]["criteria"]
    }
    assert damaged_body["adherence"]["record_integrity_error_records"] == 1
    assert damaged_body["adherence"]["completed_reviews"] == 3
    assert damaged_checks["behavior_record"] == "blocked"
    assert damaged_body["large_allocation_readiness"]["status"] == "blocked"
    assert damaged_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    damaged_evidence_record = json.loads(json.dumps(evidence))
    damaged_evidence_record["profile_binding"]["evidence_revision"] = 1
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(
             portfolio_evidence_store, "load", return_value=damaged_evidence_record,
         ), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        damaged_evidence_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert damaged_evidence_response.status_code == 200, damaged_evidence_response.text
    damaged_evidence_body = damaged_evidence_response.json()
    damaged_evidence_checks = {
        row["id"]: row["status"]
        for row in damaged_evidence_body["large_allocation_readiness"]["criteria"]
    }
    assert (
        damaged_evidence_body["historical_evidence"]["evidence_integrity"]["status"]
        == "record_integrity_mismatch"
    )
    assert damaged_evidence_checks["evidence_integrity"] == "blocked"
    assert damaged_evidence_body["large_allocation_readiness"]["status"] == "blocked"
    assert damaged_evidence_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=sufficient_account_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(appmod, "get_client", side_effect=RuntimeError("계좌 연결 실패")), \
         mock.patch.object(order, "create_market_order") as create_order:
        failed_account_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert failed_account_response.status_code == 200, failed_account_response.text
    failed_account_body = failed_account_response.json()
    failed_account_gate = failed_account_body["large_allocation_readiness"]
    failed_account_checks = {
        row["id"]: row for row in failed_account_gate["criteria"]
    }
    assert failed_account_body["account"]["connected"] is False
    assert failed_account_gate["status"] == "evidence_needed"
    assert failed_account_gate["can_consider_large_allocation"] is False
    assert failed_account_checks["account_connection"]["status"] == "pending"
    assert failed_account_checks["account_pilot"]["status"] == "passed"
    assert failed_account_body["entry_plan_comparison"]["status"] == "locked"
    assert "계좌를 현재 검증하지 못" in failed_account_body["entry_plan_comparison"]["message"]
    create_order.assert_not_called()

    mismatched_evidence = json.loads(json.dumps(evidence))
    mismatched_evidence["profile_binding"]["evidence_revision"] = 1
    mismatched_evidence["record_sha256"] = (
        portfolio.total_return_evidence_record_sha256(mismatched_evidence)
    )
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=mismatched_evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        mismatched_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert mismatched_response.status_code == 200, mismatched_response.text
    mismatched_body = mismatched_response.json()
    mismatched_checks = {
        row["id"]: row["status"]
        for row in mismatched_body["large_allocation_readiness"]["criteria"]
    }
    assert mismatched_body["historical_evidence"]["data_quality"] == "invalid"
    assert mismatched_body["large_allocation_readiness"]["status"] == "blocked"
    assert mismatched_body["large_allocation_readiness"]["can_consider_large_allocation"] is False
    assert mismatched_checks["evidence_integrity"] == "blocked"
    assert mismatched_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    stale_profile = {**profile, "updated_at": "2025-01-01T09:00:00+09:00"}
    with mock.patch.object(portfolio_store, "load", return_value=stale_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        stale_profile_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert stale_profile_response.status_code == 200, stale_profile_response.text
    stale_profile_body = stale_profile_response.json()
    assert stale_profile_body["profile_freshness"]["status"] == "stale"
    assert stale_profile_body["large_allocation_readiness"]["status"] == "blocked"
    assert stale_profile_body["entry_plan_comparison"]["status"] == "locked"
    assert stale_profile_body["contribution_plan"]["status"] == "blocked"
    assert sum(stale_profile_body["contribution_plan"]["allocations_krw"].values()) == 0
    assert any(
        row["id"] == "profile_freshness" and row["status"] == "blocked"
        for row in stale_profile_body["large_allocation_readiness"]["criteria"]
    )
    create_order.assert_not_called()

    lagged_evidence = json.loads(json.dumps(evidence))
    lagged_evidence["rows"] = lagged_evidence["rows"][:-1]
    lagged_evidence["asset_sources"] = _portfolio_asset_sources(lagged_evidence["rows"])
    lagged_evidence["market_signal_source"] = _portfolio_market_signal_source(
        lagged_evidence["rows"],
    )
    lagged_evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(
        lagged_evidence["rows"],
    )
    lagged_evidence["provenance_manifest"] = (
        portfolio.build_total_return_provenance_manifest(lagged_evidence)
    )
    lagged_evidence = _signed_total_return_evidence(lagged_evidence)
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=lagged_evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        lagged_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert lagged_response.status_code == 200, lagged_response.text
    lagged_body = lagged_response.json()
    assert lagged_body["historical_evidence"]["data_quality"] == "sufficient"
    assert lagged_body["historical_evidence"]["data_lag_months"] == 1
    assert lagged_body["historical_evidence"]["forward_observation"]["status"] == "stale"
    assert lagged_body["large_allocation_readiness"]["status"] == "evidence_needed"
    assert lagged_body["entry_plan_comparison"]["status"] == "locked"
    assert any(
        row["id"] == "forward_observation" and row["status"] == "pending"
        for row in lagged_body["large_allocation_readiness"]["criteria"]
    )
    create_order.assert_not_called()

    no_baseline_profile = {
        **profile,
        "review_history": [
            row for row in profile["review_history"] if not row.get("baseline_only")
        ],
    }
    with mock.patch.object(portfolio_store, "load", return_value=no_baseline_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        no_baseline_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert no_baseline_response.status_code == 200, no_baseline_response.text
    no_baseline_body = no_baseline_response.json()
    assert no_baseline_body["large_allocation_readiness"]["status"] == "evidence_needed"
    assert no_baseline_body["entry_plan_comparison"]["status"] == "locked"
    assert no_baseline_body["historical_evidence"]["forward_observation"]["status"] == "baseline_needed"
    assert any(
        row["id"] == "forward_observation" and row["status"] == "pending"
        for row in no_baseline_body["large_allocation_readiness"]["criteria"]
    )
    create_order.assert_not_called()

    cash_limited_profile = {**profile, "planned_lump_sum_krw": 2_100_000}
    diversified_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "6.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}

    def diversified_buying_power(_client, currency):
        return 2_500_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value={
             "status": "baseline_needed", "meets_large_allocation_standard": False,
             "message": "토스 계좌의 첫 기준점을 기록하세요.",
         }), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(diversified_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=diversified_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        no_pilot_response = TestClient(appmod.app).get("/api/portfolio-plan")
    no_pilot_body = no_pilot_response.json()
    assert no_pilot_body["large_allocation_readiness"]["status"] == "evidence_needed"
    assert no_pilot_body["large_allocation_readiness"]["can_consider_large_allocation"] is False
    assert any(
        row["id"] == "account_pilot" and row["status"] == "pending"
        for row in no_pilot_body["large_allocation_readiness"]["criteria"]
    )
    assert no_pilot_body["entry_plan_comparison"]["status"] == "locked"
    assert "첫 기준점" in no_pilot_body["entry_plan_comparison"]["message"]
    create_order.assert_not_called()

    active_loss_pilot = {
        **sufficient_account_pilot,
        "status": "stale",
        "meets_large_allocation_standard": False,
        "current_policy_loss_breach": True,
        "loss_breach_drawdown_pct": 45.0,
        "loss_breach_ceiling_pct": 40.0,
        "latest_cash_value_krw": 2_500_000,
        "message": "관찰된 실계좌 손실 기준 초과 기록",
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=active_loss_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(diversified_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=diversified_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": True,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        active_loss_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert active_loss_response.status_code == 200, active_loss_response.text
    active_loss_body = active_loss_response.json()
    pilot_loss_guard = active_loss_body["account"]["account_pilot_loss_guard"]
    assert active_loss_body["account_pilot_loss_guard"] == pilot_loss_guard
    assert pilot_loss_guard["status"] == "over_limits"
    assert pilot_loss_guard["blocks_amounts"] is True
    assert pilot_loss_guard["loss_breach_drawdown_pct"] == 45
    assert pilot_loss_guard["loss_breach_ceiling_pct"] == 40
    assert active_loss_body["account"]["current_loss_guard"]["status"] == "within_limits"
    assert active_loss_body["account"]["actionable"] is False
    assert active_loss_body["account"]["suggestions"] == []
    assert "45.0%" in active_loss_body["account"]["note"]
    assert active_loss_body["contribution_plan"]["status"] == "blocked"
    assert active_loss_body["large_allocation_readiness"]["status"] == "blocked"
    assert active_loss_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=active_loss_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": True,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        skipped_account_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert skipped_account_response.status_code == 200, skipped_account_response.text
    skipped_account_body = skipped_account_response.json()
    assert skipped_account_body["account"] is None
    assert skipped_account_body["account_pilot_loss_guard"]["status"] == "over_limits"
    assert skipped_account_body["account_pilot_loss_guard"]["blocks_amounts"] is True
    assert skipped_account_body["contribution_plan"]["status"] == "blocked"
    assert sum(skipped_account_body["contribution_plan"]["allocations_krw"].values()) == 0
    assert "45.0%" in skipped_account_body["contribution_plan"]["reason"]
    assert skipped_account_body["large_allocation_readiness"]["status"] == "blocked"
    assert skipped_account_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=active_loss_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", side_effect=RuntimeError("account unavailable")), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": True,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        failed_account_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert failed_account_response.status_code == 200, failed_account_response.text
    failed_account_body = failed_account_response.json()
    assert failed_account_body["account"]["connected"] is False
    assert failed_account_body["account_pilot_loss_guard"]["status"] == "over_limits"
    assert failed_account_body["contribution_plan"]["status"] == "blocked"
    assert sum(failed_account_body["contribution_plan"]["allocations_krw"].values()) == 0
    assert "45.0%" in failed_account_body["contribution_plan"]["reason"]
    assert failed_account_body["large_allocation_readiness"]["status"] == "blocked"
    assert failed_account_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    corrected_loss_pilot = {
        **sufficient_account_pilot,
        "current_policy_loss_breach": False,
        "current_policy_superseded_loss_breach": True,
        "current_policy_superseded_loss_breach_count": 1,
        "current_policy_loss_amendment_recheck_required": True,
        "current_policy_loss_amendment_integrity_blocked": False,
        "current_policy_latest_superseded_breach_amended_at": (
            "2026-09-04T10:00:00+09:00"
        ),
        "current_policy_post_amendment_observation_at": None,
        "current_policy_loss_amendment_note": (
            "현재 정책의 손실 계산 정정 뒤 정규 계좌 관찰을 다시 기록하세요."
        ),
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=corrected_loss_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": True,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        corrected_loss_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert corrected_loss_response.status_code == 200, corrected_loss_response.text
    corrected_loss_body = corrected_loss_response.json()
    correction_guard = corrected_loss_body["account_pilot_loss_guard"]
    assert correction_guard["status"] == "amendment_recheck_required"
    assert correction_guard["blocks_amounts"] is True
    assert correction_guard["current_policy_loss_breach"] is False
    assert correction_guard["current_policy_loss_amendment_recheck_required"] is True
    assert corrected_loss_body["contribution_plan"]["status"] == "blocked"
    assert sum(corrected_loss_body["contribution_plan"]["allocations_krw"].values()) == 0
    assert "정규 계좌 관찰" in corrected_loss_body["contribution_plan"]["reason"]
    assert corrected_loss_body["large_allocation_readiness"]["status"] == "blocked"
    assert corrected_loss_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    damaged_record_pilot = {
        **sufficient_account_pilot,
        "current_policy_loss_breach": False,
        "record_integrity_required": True,
        "record_integrity_error_records": 0,
        "cash_flow_valuation_integrity_required": True,
        "cash_flow_valuation_integrity_error_records": 1,
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(
             appmod, "_account_pilot_analysis", return_value=damaged_record_pilot,
         ), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01",
             "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        damaged_record_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert damaged_record_response.status_code == 200, damaged_record_response.text
    damaged_record_body = damaged_record_response.json()
    assert damaged_record_body["account"] is None
    assert (
        damaged_record_body["account_pilot_loss_guard"]["status"]
        == "record_integrity_failed"
    )
    assert "입·출금 직전 평가 1건" in (
        damaged_record_body["account_pilot_loss_guard"]["message"]
    )
    assert damaged_record_body["contribution_plan"]["status"] == "blocked"
    assert sum(
        damaged_record_body["contribution_plan"]["allocations_krw"].values()
    ) == 0
    assert damaged_record_body["large_allocation_readiness"]["status"] == "blocked"
    assert damaged_record_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    with mock.patch.object(portfolio_store, "load", return_value=cash_limited_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=sufficient_account_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(diversified_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=diversified_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        cash_limited_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert cash_limited_response.status_code == 200, cash_limited_response.text
    cash_limited_body = cash_limited_response.json()
    assert cash_limited_body["large_allocation_readiness"]["status"] == "blocked"
    assert cash_limited_body["large_allocation_readiness"]["checks_total"] == 27
    assert any(
        row["id"] == "account_pilot" and row["status"] == "passed"
        for row in cash_limited_body["large_allocation_readiness"]["criteria"]
    )
    assert any(
        row["id"] == "account_cash_continuity" and row["status"] == "blocked"
        for row in cash_limited_body["large_allocation_readiness"]["criteria"]
    )
    continuity_guard = cash_limited_body["account"]["cash_continuity_guard"]
    assert continuity_guard["status"] == "over_limit"
    assert continuity_guard["latest_cash_value_krw"] == 500_000
    assert continuity_guard["current_cash_value_krw"] == 2_500_000
    assert continuity_guard["unobserved_cash_increase_krw"] == 2_000_000
    assert continuity_guard["unobserved_cash_increase_pct"] == 20
    assert continuity_guard["maximum_continuity_preserving_increase_krw"] == 999_999
    assert cash_limited_body["account"]["actionable"] is False
    assert cash_limited_body["account"]["suggestions"] == []
    assert cash_limited_body["contribution_plan"]["status"] == "blocked"
    cash_entry = cash_limited_body["entry_plan_comparison"]
    assert cash_entry["status"] == "locked"
    assert cash_entry["cash_check_status"] == "not_checked"
    create_order.assert_not_called()

    invested_growth_pilot = {
        **sufficient_account_pilot,
        "latest_total_value_krw": 8_000_000,
    }
    invested_growth_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "8", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}

    def invested_growth_buying_power(_client, currency):
        return 500_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=invested_growth_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(invested_growth_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=invested_growth_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        invested_growth_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert invested_growth_response.status_code == 200, invested_growth_response.text
    invested_growth_body = invested_growth_response.json()
    assert invested_growth_body["account"]["cash_continuity_guard"]["status"] == "within_limit"
    scale_guard = invested_growth_body["account"]["scale_continuity_guard"]
    assert scale_guard["status"] == "over_limit"
    assert scale_guard["latest_total_value_krw"] == 8_000_000
    assert scale_guard["current_total_value_krw"] == 10_000_000
    assert scale_guard["unobserved_total_increase_krw"] == 2_000_000
    assert scale_guard["unobserved_total_increase_pct"] == 25
    assert invested_growth_body["account"]["actionable"] is False
    assert invested_growth_body["account"]["suggestions"] == []
    assert invested_growth_body["contribution_plan"]["status"] == "blocked"
    assert invested_growth_body["large_allocation_readiness"]["status"] == "blocked"
    assert any(
        row["id"] == "account_scale_continuity" and row["status"] == "blocked"
        for row in invested_growth_body["large_allocation_readiness"]["criteria"]
    )
    assert invested_growth_body["entry_plan_comparison"]["status"] == "locked"
    create_order.assert_not_called()

    interim_loss_pilot = {
        **sufficient_account_pilot,
        "effective_loss_ceiling_pct": 4.0,
        "latest_recorded_effective_loss_ceiling_pct": 4.0,
    }
    interim_loss_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "7.6", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "0.95", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "0.475", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}

    def interim_loss_buying_power(_client, currency):
        return 475_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=interim_loss_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(interim_loss_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=interim_loss_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        interim_loss_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert interim_loss_response.status_code == 200, interim_loss_response.text
    interim_loss_body = interim_loss_response.json()
    assert interim_loss_body["account"]["current_loss_guard"]["status"] == "within_limits"
    assert interim_loss_body["account"]["cash_continuity_guard"]["status"] == "within_limit"
    assert interim_loss_body["account"]["scale_continuity_guard"]["status"] == "within_limit"
    live_loss_guard = interim_loss_body["account"]["interim_loss_guard"]
    assert live_loss_guard["status"] == "over_limits"
    assert live_loss_guard["interim_decrease_krw"] == 500_000
    assert live_loss_guard["interim_decrease_pct"] == 5
    assert live_loss_guard["applied_loss_ceiling_pct"] == 4
    assert live_loss_guard["percentage_limit_exceeded"] is True
    assert live_loss_guard["krw_budget_exceeded"] is False
    assert interim_loss_body["account"]["actionable"] is False
    assert interim_loss_body["account"]["suggestions"] == []
    assert interim_loss_body["contribution_plan"]["status"] == "blocked"
    assert interim_loss_body["large_allocation_readiness"]["status"] == "blocked"
    assert any(
        row["id"] == "account_interim_loss" and row["status"] == "blocked"
        for row in interim_loss_body["large_allocation_readiness"]["criteria"]
    )
    assert interim_loss_body["entry_plan_comparison"]["status"] == "locked"
    assert "손실 체크포인트" in interim_loss_body["account"]["note"]
    create_order.assert_not_called()

    scale_safe_profile = {**profile, "planned_lump_sum_krw": 999_999}
    scale_safe_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "7.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}

    def scale_safe_buying_power(_client, currency):
        return 1_499_999 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=scale_safe_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=sufficient_account_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(scale_safe_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=scale_safe_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        scale_safe_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert scale_safe_response.status_code == 200, scale_safe_response.text
    scale_safe_body = scale_safe_response.json()
    scale_safe_readiness = scale_safe_body["large_allocation_readiness"]
    assert scale_safe_readiness["status"] == "eligible_for_review"
    assert scale_safe_readiness["checks_passed"] == scale_safe_readiness["checks_total"] == 27
    assert scale_safe_body["account"]["cash_continuity_guard"]["status"] == "within_limit"
    scale_safe_entry = scale_safe_body["entry_plan_comparison"]
    assert scale_safe_entry["status"] == "review_options"
    assert scale_safe_entry["pilot_scale_check_status"] == "within_step"
    assert scale_safe_entry["step_recheck_required"] is True
    assert scale_safe_entry["schedule_kind"] == "rolling_example"
    assert all(
        step["requires_live_recheck"] and step["automatic"] is False
        for option in scale_safe_entry["options"] for step in option["steps"]
    )
    assert [row["id"] for row in scale_safe_entry["options"]] == [
        "immediate", "three_month_cost_averaging",
    ]
    assert sum(
        row["amount_krw"] for row in scale_safe_entry["options"][1]["steps"]
    ) == 999_999
    create_order.assert_not_called()

    cash_equivalent_only_holdings = {"items": [
        {"symbol": "VT", "name": "VT", "quantity": "5.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "IAU", "name": "IAU", "quantity": "0.5", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "SGOV", "name": "SGOV", "quantity": "3", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}
    cash_equivalent_observed_pilot = {
        **sufficient_account_pilot,
        "latest_cash_value_krw": 2_500_000,
    }

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=cash_equivalent_observed_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU", "SGOV")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(
             account, "get_holdings",
             return_value=_official_holdings(cash_equivalent_only_holdings),
         ), \
         mock.patch.object(order, "get_buying_power", return_value=0), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        cash_equivalent_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert cash_equivalent_response.status_code == 200, cash_equivalent_response.text
    cash_equivalent_body = cash_equivalent_response.json()
    cash_equivalent_entry = cash_equivalent_body["entry_plan_comparison"]
    assert cash_equivalent_body["large_allocation_readiness"]["status"] == "eligible_for_review"
    assert cash_equivalent_entry["account_cash_krw"] == 3_000_000
    assert cash_equivalent_entry["cash_class_excess_krw"] == 2_500_000
    assert cash_equivalent_entry["account_buying_power_krw"] == 0
    assert cash_equivalent_entry["available_excess_cash_krw"] == 0
    assert cash_equivalent_entry["status"] == "locked"
    assert "현금성 ETF" in cash_equivalent_entry["message"]
    create_order.assert_not_called()

    actual_principal_over_guard = {
        "status": "over_limits", "within_limit": False,
        "account_total_value_krw": 10_000_000,
        "loss_budget_krw": 4_000_000,
        "reference_inputs": [], "reference_inputs_complete": True,
        "reference_loss_source": "재표본 MDD 90백분위",
        "reference_loss_pct": 41.0,
        "reference_loss_amount_krw": 4_100_000,
        "message": "실제 계좌 복합 환산손실 4,100,000원이 예산을 초과해요.",
        "method_boundary": "미래 손실 상한이 아닌 단순 환산",
    }
    current_cash_observed_pilot = {
        **sufficient_account_pilot,
        "latest_cash_value_krw": 2_500_000,
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_account_pilot_analysis", return_value=current_cash_observed_pilot), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("VT", "BND", "IAU")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(diversified_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=diversified_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "build_account_reference_loss_guard",
                           return_value=actual_principal_over_guard) as reference_guard, \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        actual_principal_over_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert actual_principal_over_response.status_code == 200
    actual_principal_over_body = actual_principal_over_response.json()
    assert actual_principal_over_body["account"]["actionable"] is False
    assert actual_principal_over_body["account"]["suggestions"] == []
    assert actual_principal_over_body["contribution_plan"]["status"] == "blocked"
    assert actual_principal_over_body["large_allocation_readiness"]["status"] == "blocked"
    assert actual_principal_over_body["entry_plan_comparison"]["status"] == "locked"
    assert any(
        row["id"] == "account_reference_loss" and row["status"] == "blocked"
        for row in actual_principal_over_body["large_allocation_readiness"]["criteria"]
    )
    assert "4,100,000원" in actual_principal_over_body["account"]["note"]
    reference_guard.assert_called_once()
    create_order.assert_not_called()

    stale_regime = {
        "regime": "unavailable", "data_as_of": "2026-07-31", "is_stale": True,
        "reason": "최신 완료월 VT 데이터가 없어요.",
        "policy_note": "테스트 정책", "evidence": [],
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=stale_regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        stale_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert stale_response.status_code == 200, stale_response.text
    stale_body = stale_response.json()
    assert stale_body["large_allocation_readiness"]["status"] == "evidence_needed"
    assert stale_body["entry_plan_comparison"]["status"] == "locked"
    assert any(
        row["id"] == "current_market_data" and row["status"] == "pending"
        for row in stale_body["large_allocation_readiness"]["criteria"]
    )
    create_order.assert_not_called()

    higher_goal_profile = {**profile, "target_amount_krw": 100_000_000}
    with mock.patch.object(portfolio_store, "load", return_value=higher_goal_profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        higher_goal_response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert higher_goal_response.status_code == 200, higher_goal_response.text
    higher_goal_body = higher_goal_response.json()
    assert higher_goal_body["historical_evidence"]["goal_history"]["cost_headroom_passed"] is True
    assert higher_goal_body["historical_evidence"]["path_uncertainty"]["goal_guard"]["status"] == "below_resampled_goal"
    assert higher_goal_body["large_allocation_readiness"]["status"] == "blocked"
    assert any(
        row["id"] == "path_uncertainty" and row["status"] == "blocked"
        for row in higher_goal_body["large_allocation_readiness"]["criteria"]
    )
    create_order.assert_not_called()

    concentrated_holdings = {"items": [
        {"symbol": "AAPL", "name": "Apple", "quantity": "8", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1", "lastPrice": "1000000",
         "averagePurchasePrice": "1000000", "currency": "KRW"},
    ]}

    def concentrated_buying_power(_client, currency):
        return 1_000_000 if currency == "KRW" else 0

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value=_security_references("AAPL", "BND")), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(concentrated_holdings)), \
         mock.patch.object(order, "get_buying_power", side_effect=concentrated_buying_power), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(portfolio, "next_quarterly_review", return_value={
             "last_reviewed_at": "2026-07-01", "next_review_date": "2026-10-01", "is_due": False,
         }), \
         mock.patch.object(order, "create_market_order") as create_order:
        concentrated_response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert concentrated_response.status_code == 200, concentrated_response.text
    concentrated_body = concentrated_response.json()
    concentrated_gate = concentrated_body["large_allocation_readiness"]
    concentrated_checks = {row["id"]: row["status"] for row in concentrated_gate["criteria"]}
    assert concentrated_gate["status"] == "blocked"
    assert concentrated_gate["can_consider_large_allocation"] is False
    assert concentrated_gate["checks_passed"] == 21
    assert concentrated_gate["checks_total"] == 27
    assert concentrated_checks["account_connection"] == "passed"
    assert concentrated_checks["account_scope"] == "passed"
    assert concentrated_checks["account_loss"] == "passed"
    assert concentrated_checks["account_reference_loss"] == "passed"
    assert concentrated_checks["account_current_loss"] == "passed"
    assert concentrated_checks["account_classification"] == "passed"
    assert concentrated_checks["account_instrument_eligibility"] == "blocked"
    assert concentrated_checks["account_concentration"] == "blocked"
    assert concentrated_body["account"]["concentration_guard"]["status"] == "over_limit"
    assert concentrated_body["entry_plan_comparison"]["status"] == "locked"
    assert "AAPL 80.0%" in concentrated_body["account"]["concentration_guard"]["message"]
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 4회 준수 후에도 개별 종목 10% 초과 시 큰 비중 검토 차단 OK")


def test_portfolio_plan_changed_policy_excludes_old_reviews_and_allows_new_baseline():
    profile = _portfolio_profile(
        experience_level="over_3y", max_loss_budget_krw=4_000_000,
        horizon_years=10, target_amount_krw=90_000_000,
    )
    old_profile = {**profile, "monthly_contribution_krw": 200_000}
    old_fingerprint = portfolio.operating_policy_fingerprint(old_profile, "aggressive")
    current_fingerprint = portfolio.operating_policy_fingerprint(profile, "aggressive")
    assert old_fingerprint != current_fingerprint
    profile["review_history"] = [
        _signed_operating_review({
            "reviewed_at": reviewed_at, "rules_followed": True,
        }, old_fingerprint)
        for reviewed_at in ("2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01")
    ]
    profile["last_reviewed_at"] = "2026-07-01"
    evidence = {
        "source_name": "관측형 안정 경로", "return_currency": "KRW",
        "source_url": "https://www.portfoliovisualizer.com/",
        "asset_sources": _portfolio_asset_sources(),
        "evidence_kind": "observed",
        "includes_distributions": True,
        "rows": _portfolio_observed_like_evidence_rows(),
        "saved_at": "2026-09-04T10:00:00+09:00",
    }
    evidence["profile_binding"] = {
        "schema_version": 1,
        "evidence_revision": int(profile.get("evidence_revision", 0)),
    }
    evidence["asset_sources"] = _portfolio_asset_sources(evidence["rows"])
    evidence["market_signal_source"] = _portfolio_market_signal_source(evidence["rows"])
    evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(evidence["rows"])
    evidence["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(evidence)
    evidence = _signed_total_return_evidence(evidence)
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    new_schedule = {
        "last_reviewed_at": None, "next_review_date": "2026-09-04", "is_due": True,
    }
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(portfolio, "next_quarterly_review",
                           return_value=new_schedule) as schedule, \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["operating_policy"]["policy_fingerprint"] == current_fingerprint
    assert body["adherence"]["completed_reviews"] == 0
    assert body["adherence"]["stored_reviews"] == 4
    assert body["adherence"]["excluded_policy_reviews"] == 4
    assert body["adherence"]["latest_reviewed_at"] is None
    assert body["large_allocation_readiness"]["status"] == "practice_period"
    assert body["large_allocation_readiness"]["current_review_streak"] == 0
    assert "시작 기준점" in body["large_allocation_readiness"]["next_action"]
    assert "이전 정책 점검 4회" in body["large_allocation_readiness"]["next_action"]
    schedule.assert_called_once_with(None)
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 정책 변경 시 이전 4분기 제외 + 새 기준점 즉시 기록 가능 OK")


def test_portfolio_plan_historical_evidence_uses_market_adjusted_final_weights():
    profile = _portfolio_profile(
        experience_level="over_3y", max_loss_budget_krw=3_500_000,
        horizon_years=10,
    )
    evidence_rows = _portfolio_observed_like_evidence_rows()
    # 이 테스트의 한 번의 충격으로 스트레스 커버리지도 충족하고,
    # 기본 80% 주식은 손실예산 안·조정 후 85% 주식은 밖이 되게 고정한다.
    evidence_rows[54].update({"equity": 4.0, "bond": -0.2, "gold": 1.0, "cash": 0.2})
    evidence_rows[60].update({"equity": -40.0, "bond": -5.0})
    evidence = {
        "source_name": "관측형 최종비중 검사", "return_currency": "KRW",
        "source_url": "https://www.portfoliovisualizer.com/",
        "asset_sources": _portfolio_asset_sources(),
        "evidence_kind": "observed", "includes_distributions": True,
        "rows": evidence_rows, "saved_at": "2026-09-04T10:00:00+09:00",
    }
    evidence["profile_binding"] = {
        "schema_version": 1,
        "evidence_revision": int(profile.get("evidence_revision", 0)),
    }
    evidence["asset_sources"] = _portfolio_asset_sources(evidence["rows"])
    evidence["market_signal_source"] = _portfolio_market_signal_source(evidence["rows"])
    evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(evidence["rows"])
    evidence["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(evidence)
    evidence = _signed_total_return_evidence(evidence)
    regime = {
        "regime": "risk_on", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 위험선호", "policy_note": "테스트 정책", "evidence": [],
    }
    strategic = portfolio.BASE_ALLOCATIONS["aggressive"]
    final_weights = portfolio.target_allocation("aggressive", "risk_on")["final"]
    strategic_history = portfolio.analyze_total_return_history(
        evidence_rows, strategic, source_name=evidence["source_name"],
        source_url=evidence["source_url"], evidence_kind="observed",
        asset_sources=evidence["asset_sources"],
        includes_distributions=True, return_currency="KRW",
        investable_assets_krw=10_000_000, max_loss_budget_krw=3_500_000,
        declared_loss_tolerance="over_25", as_of=date(2026, 9, 4),
        evaluation_basis="strategic",
    )
    assert strategic_history["historical_guard"]["status"] == "within_observed_history"

    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get(
            "/api/portfolio-plan", params={"include_account": False},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    history = body["historical_evidence"]
    assert body["allocation"]["strategic"] == strategic
    assert body["allocation"]["final"] == final_weights
    assert history["evaluation_basis"] == "final_target"
    assert history["evaluated_weights"] == final_weights
    assert history["metrics"]["max_drawdown_pct"] > strategic_history["metrics"]["max_drawdown_pct"]
    assert history["historical_guard"]["status"] == "over_observed_limits"
    assert body["stress_test"]["capital_guard"]["status"] == "within_limits"
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["contribution_plan"]["status"] == "blocked"
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 시장 조정 후 최종비중으로 과거 손실·목표 경로 검증 OK")


def test_portfolio_plan_historical_loss_conflict_blocks_all_amount_suggestions():
    profile = _portfolio_profile(experience_level="over_3y", max_loss_budget_krw=4_000_000)
    evidence_rows = _portfolio_observed_like_evidence_rows(120)
    for asset in portfolio.ASSET_CLASSES:
        evidence_rows[60][asset] = -50.0
    evidence = {
        "source_name": "관측형 손실 경로", "return_currency": "KRW",
        "source_url": "https://www.portfoliovisualizer.com/",
        "asset_sources": _portfolio_asset_sources(),
        "evidence_kind": "observed",
        "includes_distributions": True, "rows": evidence_rows,
        "saved_at": "2026-09-04T10:00:00+09:00",
    }
    evidence["profile_binding"] = {
        "schema_version": 1,
        "evidence_revision": int(profile.get("evidence_revision", 0)),
    }
    evidence["asset_sources"] = _portfolio_asset_sources(evidence["rows"])
    evidence["market_signal_source"] = _portfolio_market_signal_source(evidence["rows"])
    evidence["dataset_sha256"] = portfolio.total_return_dataset_sha256(evidence["rows"])
    evidence["provenance_manifest"] = portfolio.build_total_return_provenance_manifest(evidence)
    evidence = _signed_total_return_evidence(evidence)
    regime = {
        "regime": "neutral", "data_as_of": "2026-08-31", "is_stale": False,
        "reason": "테스트 중립", "policy_note": "테스트 정책", "evidence": [],
    }
    holdings = {"items": [
        {"symbol": "AAPL", "name": "Apple", "quantity": "8",
         "lastPrice": "10000", "averagePurchasePrice": "10000", "currency": "KRW"},
        {"symbol": "BND", "name": "BND", "quantity": "1",
         "lastPrice": "10000", "averagePurchasePrice": "10000", "currency": "KRW"},
    ]}
    with mock.patch.object(portfolio_store, "load", return_value=profile), \
         mock.patch.object(portfolio_evidence_store, "load", return_value=evidence), \
         mock.patch.object(appmod, "_load_market_regime", return_value=regime), \
         mock.patch.object(appmod, "_load_security_types", return_value={"AAPL": "STOCK"}), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(account, "get_holdings", return_value=_official_holdings(holdings)), \
         mock.patch.object(order, "get_buying_power", return_value=0), \
         mock.patch.object(market, "get_exchange_rate", return_value=1400.0), \
         mock.patch.object(order, "create_market_order") as create_order:
        response = TestClient(appmod.app).get("/api/portfolio-plan")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stress_test"]["capital_guard"]["status"] == "within_limits"
    assert body["historical_evidence"]["historical_guard"]["status"] == "over_observed_limits"
    assert len(body["historical_evidence"]["allocation_comparison"]) == 3
    assert sum(
        row["selected"] for row in body["historical_evidence"]["allocation_comparison"]
    ) == 1
    assert body["large_allocation_readiness"]["status"] == "blocked"
    assert body["large_allocation_readiness"]["can_consider_large_allocation"] is False
    observed_loss = body["historical_evidence"]["historical_guard"]["observed_loss_amount_krw"]
    assert observed_loss > 4_000_000
    rounded_metric_loss = round(
        body["historical_evidence"]["metrics"]["max_drawdown_pct"] / 100 * 10_000_000
    )
    assert abs(observed_loss - rounded_metric_loss) <= 10
    assert body["contribution_plan"]["status"] == "blocked"
    assert body["account"]["actionable"] is False and body["account"]["suggestions"] == []
    assert "관측 평가손실" in body["account"]["note"]
    assert any("관측 평가손실" in warning for warning in body["warnings"])
    create_order.assert_not_called()
    print("✅ /api/portfolio-plan: 과거 관측 손실 초과 시 적립·계좌 금액 제안 차단 OK")


def test_portfolio_market_refresh_is_explicit_and_review_endpoint_records_date():
    rising = []
    for index, (year, month) in enumerate([
        (2025, 7), (2025, 8), (2025, 9), (2025, 10), (2025, 11), (2025, 12),
        (2026, 1), (2026, 2), (2026, 3),
        (2026, 4), (2026, 5), (2026, 6), (2026, 7), (2026, 8),
    ]):
        rising.append({
            "timestamp": f"{year:04d}-{month:02d}-28T00:00:00+00:00",
            "closePrice": 100 + index,
        })
    with tempfile.TemporaryDirectory() as refresh_dir, \
         mock.patch.object(appmod, "CACHE_DIR", Path(refresh_dir)), \
         mock.patch.object(appmod, "get_client", return_value=object()), \
         mock.patch.object(market, "get_all_candles", return_value=rising) as fetch, \
         mock.patch.object(cache, "save_candles", wraps=cache.save_candles) as save:
        refreshed = TestClient(appmod.app).post("/api/portfolio-market/refresh")
    assert refreshed.status_code == 200, refreshed.text
    fetch.assert_called_once()
    save.assert_called_once()
    assert refreshed.json()["market_regime"]["cache_metadata"]["symbol"] == "VT"
    assert refreshed.json()["market_regime"]["cache_metadata"]["interval"] == "1d"
    assert refreshed.json()["market_regime"]["cache_metadata"]["schema_version"] == 2
    assert (
        refreshed.json()["market_regime"]["cache_metadata"]["data_source"]
        == cache.CANDLE_CACHE_TOSS_DATA_SOURCE
    )
    assert len(refreshed.json()["market_regime"]["cache_metadata"]["candles_sha256"]) == 64
    assert len(refreshed.json()["market_regime"]["cache_metadata"]["record_sha256"]) == 64
    assert refreshed.json()["cache_update"] == {
        "mode": "initial",
        "previous_data_as_of": None,
        "current_data_as_of": "2026-08-28",
        "completed_month_rollback_blocked": True,
    }
    assert save.call_args.kwargs["data_source"] == cache.CANDLE_CACHE_TOSS_DATA_SOURCE
    assert set(refreshed.json()["policy_diagnostics"]) == set(portfolio.RISK_LEVELS)
    assert refreshed.json()["policy_diagnostics"]["moderate"]["baseline"]["turnover_pct"] == 0

    with tempfile.TemporaryDirectory() as td:
        cache.save_candles("VT", "1d", rising, cache_dir=td)
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)):
            untrusted_source = appmod._load_market_regime()
        assert untrusted_source["regime"] == "unavailable"
        assert "토스 시장 API 수집 기록" in untrusted_source["reason"]

        cache_path = cache.save_candles(
            "VT", "1d", rising, cache_dir=td,
            data_source=cache.CANDLE_CACHE_TOSS_DATA_SOURCE,
        )
        previous_cache = cache_path.read_bytes()
        future_only = [{
            "timestamp": f"{date.today().isoformat()}T09:00:00+09:00",
            "closePrice": 200,
        }]
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod, "get_client", return_value=object()), \
             mock.patch.object(market, "get_all_candles", return_value=future_only), \
             mock.patch.object(cache, "save_candles", wraps=cache.save_candles) as save_invalid:
            rejected_refresh = TestClient(appmod.app).post("/api/portfolio-market/refresh")
        assert rejected_refresh.status_code == 400
        assert "기존 캐시를 유지" in rejected_refresh.json()["detail"]
        save_invalid.assert_not_called()
        assert cache_path.read_bytes() == previous_cache

        rolled_back = [
            row for row in rising
            if not str(row["timestamp"]).startswith("2026-08-")
        ]
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod, "get_client", return_value=object()), \
             mock.patch.object(market, "get_all_candles", return_value=rolled_back), \
             mock.patch.object(cache, "save_candles", wraps=cache.save_candles) as save_rollback:
            rejected_rollback = TestClient(appmod.app).post(
                "/api/portfolio-market/refresh",
            )
        assert rejected_rollback.status_code == 400
        assert "기존 캐시보다 과거" in rejected_rollback.json()["detail"]
        assert "기존 캐시를 유지" in rejected_rollback.json()["detail"]
        save_rollback.assert_not_called()
        assert cache_path.read_bytes() == previous_cache

        missing_month = [
            row for row in rising
            if not str(row["timestamp"]).startswith("2026-01-")
        ]
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)), \
             mock.patch.object(appmod, "get_client", return_value=object()), \
             mock.patch.object(market, "get_all_candles", return_value=missing_month), \
             mock.patch.object(cache, "save_candles", wraps=cache.save_candles) as save_gap:
            rejected_gap = TestClient(appmod.app).post("/api/portfolio-market/refresh")
        assert rejected_gap.status_code == 400
        assert "연속되지 않아요" in rejected_gap.json()["detail"]
        assert "기존 캐시를 유지" in rejected_gap.json()["detail"]
        save_gap.assert_not_called()
        assert cache_path.read_bytes() == previous_cache

        with mock.patch.object(appmod, "CACHE_DIR", Path(td)):
            cached_regime = appmod._load_market_regime()
        assert cached_regime["regime"] == "risk_on"
        assert cached_regime["cache_metadata"]["candle_count"] == len(rising)
        assert len(cached_regime["cache_metadata"]["candles_sha256"]) == 64

        tampered_payload = json.loads(cache_path.read_text(encoding="utf-8"))
        tampered_payload["candles"][0]["closePrice"] += 1
        cache_path.write_text(json.dumps(tampered_payload), encoding="utf-8")
        with mock.patch.object(appmod, "CACHE_DIR", Path(td)):
            rejected_cache = appmod._load_market_regime()
        assert rejected_cache["regime"] == "unavailable"
        assert rejected_cache["cache_metadata"] is None
        assert "내용 지문" in rejected_cache["reason"]

    profile = _portfolio_profile()
    policy_fingerprint = portfolio.operating_policy_fingerprint(profile, "moderate")
    with mock.patch.object(
        portfolio_store, "update_profile",
        side_effect=lambda transform: transform(profile.copy()),
    ) as update:
        client = TestClient(appmod.app)
        reviewed = client.post("/api/portfolio-review-completed", json={
            "no_impulse_trades": True,
            "protected_funds_untouched": True,
            "allocation_based_decisions": True,
        })
    assert reviewed.status_code == 200
    update.assert_called_once()
    assert reviewed.json()["profile"]["review_history"][0]["no_impulse_trades"] is True
    assert reviewed.json()["profile"]["review_history"][0]["policy_fingerprint"] == policy_fingerprint
    assert reviewed.json()["profile"]["review_history"][0]["baseline_only"] is True
    assert reviewed.json()["profile"]["review_history"][0]["schema_version"] == 1
    assert reviewed.json()["profile"]["review_history"][0]["record_integrity_version"] == 1
    assert (
        reviewed.json()["profile"]["review_history"][0]["data_source"]
        == "portfolio_review_endpoint"
    )
    assert portfolio.verify_operating_review_record(
        reviewed.json()["profile"]["review_history"][0], required=True,
    )["valid"] is True
    assert reviewed.json()["review"]["last_reviewed_at"] is not None
    assert reviewed.json()["adherence"]["current_streak"] == 0
    assert reviewed.json()["adherence"]["policy_records"] == 1
    assert reviewed.json()["adherence"]["completed_reviews"] == 0
    assert reviewed.json()["adherence"]["baseline_recorded_at"] == date.today().isoformat()
    assert reviewed.json()["adherence"]["excluded_policy_reviews"] == 0
    assert reviewed.json()["adherence"]["record_integrity_verified_records"] == 1
    print("✅ 포트폴리오 시장 수동 갱신 + 분기 점검 완료 기록 OK")


def test_portfolio_review_endpoint_requires_explicit_boolean_checks():
    with mock.patch.object(portfolio_store, "update_profile") as update:
        client = TestClient(appmod.app)
        responses = [
            client.post("/api/portfolio-review-completed"),
            client.post("/api/portfolio-review-completed", json={}),
            client.post("/api/portfolio-review-completed", json={
                "no_impulse_trades": True,
                "protected_funds_untouched": True,
            }),
            client.post("/api/portfolio-review-completed", json={
                "no_impulse_trades": "true",
                "protected_funds_untouched": True,
                "allocation_based_decisions": True,
            }),
        ]
    assert all(response.status_code == 422 for response in responses)
    update.assert_not_called()
    print("✅ /api/portfolio-review-completed: 빈·부분·문자열 점검값으로 준수 기록 우회 차단 OK")


def test_portfolio_review_endpoint_rejects_records_before_next_quarter():
    profile = _portfolio_profile()
    policy_fingerprint = portfolio.operating_policy_fingerprint(profile, "moderate")
    profile["review_history"] = [_signed_operating_review({
        "reviewed_at": "2026-09-04", "rules_followed": False,
        "baseline_only": True,
    }, policy_fingerprint)]
    profile["last_reviewed_at"] = "2026-09-04"
    with mock.patch.object(
        portfolio_store, "update_profile",
        side_effect=lambda transform: transform(profile.copy()),
    ) as update:
        response = TestClient(appmod.app).post("/api/portfolio-review-completed", json={
            "no_impulse_trades": True,
            "protected_funds_untouched": True,
            "allocation_based_decisions": True,
        })
    assert response.status_code == 400
    assert "다음 정책 점검일은 2026-12-04" in response.json()["detail"]
    update.assert_called_once()
    print("✅ /api/portfolio-review-completed: 시작점은 미집계 + 예정일 전 우회 기록 거부 OK")


if __name__ == "__main__":
    test_health()
    test_backend_rejects_untrusted_host_header()
    test_telegram_status_reflects_env_configuration()
    test_backtest_ma_with_benchmark()
    test_backtest_ma_trailing_stop_and_minute_interval()
    test_backtest_ma_new_exit_params_combo()
    test_backtest_ma_dca_params()
    test_signal_ma_guard_params_accepted()
    test_backtest_invalid_interval_rejected()
    test_backtest_portfolio_has_correlations()
    test_backtest_invalid_strategy_rejected()
    test_backtest_insufficient_candles_maps_to_400()
    test_backtest_regime_index_reports_coverage()
    test_backtest_regime_index_unsupported_strategy_rejected()
    test_optimize_robust_all_strategies_return_ranked()
    test_optimize_robust_grid_returns_full_grid_with_axes()
    test_optimize_robust_grid_rejects_portfolio_strategy()
    test_stresstest_rolling_windows()
    test_stresstest_single_strategy_filter()
    test_signal_all_strategies()
    test_signal_ma_includes_chart_series()
    test_preview_order_invalid_side_rejected()
    test_account_endpoints_with_mocked_client()
    test_watchlist_store_add_dedupes_and_remove()
    test_watchlist_store_load_missing_file_returns_empty()
    test_account_history_store_load_missing_file_returns_empty()
    test_account_history_store_append_accumulates_and_trims()
    test_account_history_store_same_day_overwrites_instead_of_accumulating()
    test_account_history_snapshot_endpoint_accumulates()
    test_account_history_store_round_trips_market_value_krw_converted()
    test_portfolio_observation_store_is_private_and_never_overwrites_same_month()
    test_portfolio_cash_flow_valuation_store_is_private_and_preserves_rechecks()
    test_account_history_snapshot_endpoint_includes_krw_converted_when_exchange_rate_ok()
    test_account_history_snapshot_endpoint_survives_exchange_rate_failure()
    test_tax_summary_endpoint_computes_unrealized_gain_and_hint()
    test_tax_summary_endpoint_reports_exchange_rate_error_without_failing()
    test_rebalance_plan_endpoint_computes_suggestions()
    test_rebalance_plan_endpoint_rejects_target_weights_not_summing_to_one()
    test_rebalance_plan_excludes_symbols_when_exchange_rate_unavailable()
    test_stocks_search_endpoint()
    test_stocks_search_blank_query_skips_cache_lookup()
    test_watchlist_crud_endpoints()
    test_brief_analyze_symbol_from_cache_only()
    test_brief_analyze_symbol_reports_insufficient_candles()
    test_brief_build_rows_merges_and_sorts()
    test_brief_build_rows_survives_bad_profit_loss_rate()
    test_brief_endpoint_returns_rows_without_network()
    test_brief_endpoint_survives_account_failure()
    test_brief_fetch_endpoint_collects_missing_symbols()
    test_brief_fetch_endpoint_rejects_empty_and_oversized()
    test_portfolio_account_observation_records_server_valued_baseline_without_orders()
    test_portfolio_account_observation_requires_holdings_api_scope_confirmation()
    test_portfolio_account_observation_requires_recent_holdings_api_scope_confirmation()
    test_portfolio_account_observation_requires_current_instrument_registry()
    test_portfolio_account_observation_retains_ineligible_product_losses_only()
    test_portfolio_account_loss_checkpoint_records_early_drawdown_without_orders()
    test_portfolio_cash_flow_valuation_links_large_flow_without_orders()
    test_portfolio_cash_flow_valuation_requires_current_baseline()
    test_portfolio_account_observation_recovers_stale_gap_as_new_baseline()
    test_portfolio_account_observation_correction_only_amends_confirmed_cash_flows()
    test_prior_policy_loss_warning_can_be_cash_flow_corrected_with_audit()
    test_portfolio_account_observations_export_is_read_only_and_reproducible()
    test_portfolio_store_round_trip_and_review_date()
    test_portfolio_evidence_store_round_trip_clear_and_invalid_file()
    test_portfolio_evidence_endpoints_validate_and_never_fetch_market_data()
    test_portfolio_evidence_revision_resets_policy_only_for_replacement()
    test_portfolio_profile_endpoints_save_assessment_and_reject_upward_level()
    test_portfolio_plan_and_evidence_use_purchasing_power_adjusted_goal()
    test_portfolio_plan_without_account_returns_target_and_no_orders()
    test_portfolio_plan_stale_instrument_registry_blocks_all_amounts()
    test_portfolio_plan_accepts_legacy_profile_without_loss_budget()
    test_portfolio_plan_blocks_all_amounts_when_protected_capital_does_not_reconcile()
    test_portfolio_security_types_use_fresh_official_metadata_in_batches()
    test_portfolio_plan_connected_account_classifies_and_suggests()
    test_portfolio_plan_blocks_mismatched_toss_market_value_without_orders()
    test_portfolio_plan_blocks_amounts_when_connected_account_scope_is_larger()
    test_portfolio_plan_loss_guard_blocks_account_amount_suggestions()
    test_portfolio_plan_current_unrealized_loss_blocks_new_amounts()
    test_portfolio_plan_preparation_blockers_suppress_suggestions()
    test_portfolio_plan_large_allocation_gate_opens_only_after_four_compliant_reviews()
    test_portfolio_plan_changed_policy_excludes_old_reviews_and_allows_new_baseline()
    test_portfolio_plan_historical_evidence_uses_market_adjusted_final_weights()
    test_portfolio_plan_historical_loss_conflict_blocks_all_amount_suggestions()
    test_portfolio_market_refresh_is_explicit_and_review_endpoint_records_date()
    test_portfolio_review_endpoint_requires_explicit_boolean_checks()
    test_portfolio_review_endpoint_rejects_records_before_next_quarter()
    print("\n모든 웹 백엔드 테스트 통과 🎉")
