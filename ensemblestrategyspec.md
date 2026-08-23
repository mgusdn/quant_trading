# 앙상블 전략 구현 스펙 — toss_bot

> Claude Code 전달용 작업 지시서 · 2026-08-22
> 대상 프로젝트: `toss_bot` (토스증권 Open API 자동매매 봇, Python, 외부 의존성 최소)

---

## 0. 이 문서의 목적

토스증권 Open API 기반 백테스트 엔진에 **앙상블(다중 전략 결합) 기법**을 추가하는 작업 명세다.
전략 리서치는 이미 끝났고, 이 문서는 **무엇을 어떤 규칙으로 구현할지**를 코드 수준으로 지정한다.

읽는 순서: `1. 현재 상태` → `2. 데이터 제약` → `3. 구현 대상` → `4. 검증 기준`

---

## 1. 현재 코드 상태 (이미 구현된 것)

### 파일 구조

```
toss_bot/
├── main.py              # CLI 진입점 (argparse 서브커맨드)
└── toss/
    ├── config.py        # .env 로드, BASE_URL, 매매 고정금액
    ├── auth.py          # OAuth2 토큰 발급 + 자동 갱신
    ├── client.py        # HTTP: 401 재인증 / 429 Retry-After / 5xx 백오프
    ├── market.py        # get_prices, get_candles, get_all_candles
    ├── account.py       # get_accounts, get_holdings
    ├── order.py         # buying_power, sellable, create_market_order, cancel
    └── backtest.py      # ★ 이번 작업 대상
```

### `backtest.py` 기존 공개 API

```python
# 지표
sma(values: list[float], window: int) -> list[float | None]
rsi(values: list[float], period: int = 14) -> list[float | None]   # Wilder 방식
ibs_value(candle: dict) -> float | None                            # (종가-저가)/(고가-저가)

# 데이터 구조
@dataclass Trade:
    entry_time: str; entry_price: float
    exit_time: str | None; exit_price: float | None
    return_pct -> float | None            # property

@dataclass BacktestResult:
    symbol: str; short_window: int; long_window: int; strategy: str
    trades: list[Trade]; equity_curve: list[float]; start_capital: float = 1.0
    final_equity / total_return_pct / closed_trades / win_rate_pct / max_drawdown_pct  # property

# 전략 러너 (모두 BacktestResult 반환)
run_ma_crossover(symbol, candles, short_window=5, long_window=20)
run_ibs(symbol, candles, buy_threshold=0.2, sell_threshold=0.8)
run_trend_meanrev_combo(symbol, candles, ma_filter=200, rsi_period=2,
                        rsi_buy=10.0, rsi_sell=70.0, ibs_buy=0.2,
                        max_hold_days=5, stop_loss_pct=-4.0)
run_volatility_breakout(symbol, candles, k=0.5)
latest_signal(candles, short_window=5, long_window=20) -> "BUY"|"SELL"|"HOLD"

# 레지스트리
STRATEGY_RUNNERS: dict[str, Callable]   # "ma" | "ibs" | "combo" | "vbo"
STRATEGY_LABELS:  dict[str, str]        # 한글 표시명
```

### 코딩 컨벤션 (반드시 유지)

- **외부 라이브러리 금지** — pandas/numpy 없이 순수 Python. 현재 의존성은 `requests`, `python-dotenv` 뿐.
- 캔들은 `list[dict]`, 각 dict는 `timestamp / openPrice / highPrice / lowPrice / closePrice / volume` 키를 가진다.
- 러너 진입부에서 `sorted(candles, key=lambda c: str(c.get("timestamp", "")))`로 항상 정렬.
- 데이터 부족 시 `ValueError`에 **필요한 개수와 현재 개수를 함께** 담아 던진다.
- 주석·에러 메시지는 한국어.
- 테스트는 `test_mock.py`에 합성 데이터로 추가 (네트워크 불필요).

### 앙상블 4방식 중 현재 진행도

| 방식 | 상태 |
|---|---|
| ① 필터 스태킹 | ✅ `run_trend_meanrev_combo`로 구현 완료 |
| ② 신호 투표 (Voting) | ❌ **이번 작업 대상** |
| ③ 레짐 스위칭 | ⛔ 보류 (과최적화 위험, 우선순위 낮음) |
| ④ 자본 분할 포트폴리오 | ❌ **이번 작업 대상** |

---

## 2. 데이터 제약 (전략 설계의 전제)

| 항목 | 제약 |
|---|---|
| 캔들 주기 | `1d`, `1m` **두 가지만**. 주봉·월봉은 일봉에서 직접 집계해야 함 |
| 제공 필드 | OHLCV만. **재무제표·PER 등 펀더멘털 없음** → 기술적 전략만 가능 |
| 수집량 | 요청당 최대 200개, `nextBefore` 커서로 페이지네이션 (`market.get_all_candles(limit=N)`) |
| 지원 시장 | 국내 KRX + 미국. 심볼: 국내 6자리 숫자 / 미국 영문 티커 |
| Rate limit | 캔들 20회/초 |

> 200일선 필터를 쓰는 전략은 **최소 300개 이상**의 일봉이 필요하다. `main.py`의 `cmd_backtest`는
> `--strategy combo`일 때 자동으로 수집량을 400개로 올리는 처리가 이미 들어 있으니, 새 전략도 같은 패턴을 따를 것.

---

## 3. 구현 대상

### 3-1. 선행 작업: 지표 3종 추가

`backtest.py`에 아래 지표를 추가한다. 모두 기존 `sma`/`rsi`와 동일한 스타일(리스트 in → `list[float|None]` out).

```python
def ema(values: list[float], period: int) -> list[float | None]:
    """지수이동평균. 첫 유효값은 앞 period개의 SMA로 시드하고 이후 승수 2/(period+1) 적용."""

def macd(values: list[float], fast: int = 12, slow: int = 26, signal: int = 9
         ) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """(macd_line, signal_line, histogram) 반환.
    macd_line = EMA(fast) - EMA(slow), signal_line = EMA(macd_line, signal)"""

def atr(candles: list[dict], period: int = 14) -> list[float | None]:
    """Average True Range. TR = max(고가-저가, |고가-전일종가|, |저가-전일종가|),
    Wilder 평활(rsi와 동일 방식) 적용."""

def donchian(candles: list[dict], period: int = 20
             ) -> tuple[list[float | None], list[float | None]]:
    """(upper, lower) = 직전 period개 봉의 최고가·최저가.
    ⚠️ 당일 봉을 포함하면 미래참조가 되므로 반드시 '직전 period개'(당일 제외)로 계산할 것."""
```

> ⚠️ **미래참조(look-ahead bias) 주의**: 모든 지표는 "해당 시점까지 알 수 있는 정보"만 사용해야 한다.
> 돈치안 상단을 당일 고가 포함으로 계산하면 백테스트 수익률이 비현실적으로 좋아진다.

---

### 3-2. 【우선순위 1】 신호 투표 앙상블 — `run_voting_ensemble`

**아이디어**: 성격이 비슷하지만 신호 타이밍이 다른 추세추종 3종을 투표시켜, 과반이 동의할 때만 진입한다.
단독 전략의 고질병인 **횡보장 휩쏘(가짜 신호)** 를 줄이는 게 목적.

**참여 전략 (각각 매 시점 `+1`(강세) / `-1`(약세) / `0`(판단불가) 투표)**

| # | 전략 | 강세(+1) 조건 | 약세(−1) 조건 |
|---|---|---|---|
| 1 | MA 크로스 | 단기 SMA(5) > 장기 SMA(20) | 단기 SMA < 장기 SMA |
| 2 | MACD | macd_line > signal_line | macd_line < signal_line |
| 3 | 돈치안 | 종가 > 직전 20일 최고가 (돌파 후 유지 상태로 판정) | 종가 < 직전 10일 최저가 |

> 투표는 **크로스 이벤트가 아니라 "현재 상태"** 로 매긴다. 이벤트로 하면 세 전략의 크로스 시점이
> 겹치는 날이 거의 없어 과반이 성립하지 않는다. 돈치안도 "돌파한 날"이 아니라
> "직전 돌파 이후 아직 하단을 깨지 않은 상태"를 강세로 본다 (내부 상태 플래그로 관리).

**매매 규칙**

```
매수: 포지션 없음 AND (강세 투표 수 ≥ 2)         → 당일 종가 전액 매수
매도: 포지션 있음 AND (약세 투표 수 ≥ 2)         → 당일 종가 전량 매도
그 외: 유지
```

**시그니처**

```python
def run_voting_ensemble(
    symbol: str,
    candles: list[dict[str, Any]],
    min_votes: int = 2,          # 과반 기준 (참여 3개 중 2)
    ma_short: int = 5,
    ma_long: int = 20,
    macd_fast: int = 12, macd_slow: int = 26, macd_signal: int = 9,
    donchian_entry: int = 20, donchian_exit: int = 10,
) -> BacktestResult:
```

- `BacktestResult.strategy = "vote"`
- 필요 캔들 수 검증: `max(ma_long, macd_slow + macd_signal, donchian_entry) + 5` 이상
- `STRATEGY_RUNNERS["vote"]`, `STRATEGY_LABELS["vote"] = "투표 앙상블 (MA+MACD+돈치안)"` 등록

**옵션(여유 되면)**: `--min-votes 3`으로 만장일치 모드도 실험할 수 있게 CLI 노출.

---

### 3-3. 【우선순위 2】 지수 레짐 필터 — `apply_index_regime_filter`

**아이디어**: 시장 전체가 약세일 땐 개별 종목 신호가 좋아 보여도 대부분 실패한다.
지수가 자기 200일선 아래면 **신규 매수만 차단**(보유분 청산은 그대로 허용)해서 MDD를 줄인다.

**구현 방식**: 별도 전략이 아니라, 기존 러너에 끼워 넣는 **래퍼**로 만든다.

```python
def apply_index_regime_filter(
    result_runner: Callable[..., BacktestResult],
    index_candles: list[dict[str, Any]],   # 코스피/나스닥 등 지수 캔들
    ma_period: int = 200,
) -> Callable[..., BacktestResult]:
    """러너를 감싸, 지수가 ma_period일선 아래인 날의 '신규 매수'를 무효화한다."""
```

- 지수 캔들은 `GET /api/v1/market-indicators/{symbol}/candles`로 수집 (`market.py`에 함수 추가 필요)
- 종목 캔들과 지수 캔들의 **날짜 정렬·매칭**이 핵심. 지수 데이터가 없는 날은 "필터 통과(매수 허용)"로 처리해 데이터 결손이 전략을 왜곡하지 않게 한다.
- 래퍼 구현이 복잡하면, 대신 각 러너에 `index_filter: dict[str, bool] | None = None`
  (날짜 → 매수허용여부 맵) 파라미터를 추가하는 방식도 허용. **더 단순한 쪽을 택할 것.**

---

### 3-4. 【우선순위 3】 자본 분할 포트폴리오 — `run_portfolio`

**아이디어**: 성격이 반대인 전략들에 자본을 나눠 동시 운용하면, 한쪽이 부진할 때 다른 쪽이 메워
**수익곡선이 매끄러워지고 MDD가 감소**한다. 앙상블 효과가 가장 확실하게 나타나는 방식.

```python
def run_portfolio(
    symbol: str,
    candles: list[dict[str, Any]],
    allocations: dict[str, float],   # 예: {"combo": 0.5, "vote": 0.5}
) -> BacktestResult:
    """각 전략을 독립 실행한 뒤 자본 비중으로 가중 합산한 수익곡선을 만든다."""
```

**구현 규칙**

1. `allocations`의 합이 1.0이 아니면 `ValueError` (부동소수 오차 허용 ±1e-6)
2. 각 전략을 개별 실행 → 각각의 `equity_curve`를 얻음
3. **길이 정렬 문제**: 러너마다 `equity_curve` 길이가 다르다 (`run_ma_crossover`는 인덱스 1부터, `run_ibs`는 0부터 기록). 합산 전 **뒤에서부터 맞추거나**(가장 짧은 길이에 맞춰 끝을 기준으로 절단), 각 곡선을 시작값 1.0 기준 **정규화**한 뒤 합산할 것.
4. 합산: `portfolio_equity[i] = Σ (weight_k × normalized_equity_k[i])`
5. `trades`는 각 전략의 거래를 모두 합쳐 시간순 정렬 (어느 전략의 거래인지 알 수 있으면 더 좋음)
6. `BacktestResult.strategy = "portfolio"`

**추천 기본 조합** (성격이 반대여서 상관관계가 낮음):

```
{"combo": 0.5, "vote": 0.5}     # 평균회귀 진입 50% + 추세추종 투표 50%
```

---

### 3-5. CLI 확장 (`main.py`)

```bash
# 기존
python main.py backtest 005930 --strategy {ma,ibs,combo,vbo}
python main.py compare 005930

# 추가
python main.py backtest 005930 --strategy vote
python main.py backtest 005930 --strategy portfolio
python main.py compare 005930                      # ← vote/portfolio도 표에 포함되도록 갱신
```

- `compare`의 전략 목록에 `vote`, `portfolio` 추가
- `vote`/`portfolio`는 200일선·장기 지표를 쓰므로 `combo`와 동일하게 **수집량 자동 상향(400개)** 처리
- 출력 표 형식은 기존 유지: `전략 | 수익률 | MDD | 거래수 | 승률`

---

## 4. 검증 기준 (완료 조건)

### 4-1. 필수 단위 테스트 (`test_mock.py`, 합성 데이터)

| 테스트 | 검증 내용 |
|---|---|
| `test_ema_macd` | 연속 상승 데이터에서 EMA가 SMA보다 최신값에 민감하게 반응 / MACD 히스토그램 부호 전환 확인 |
| `test_atr` | 레인지가 일정한 데이터에서 ATR이 그 값으로 수렴 |
| `test_donchian_no_lookahead` | **당일 고가를 상단 계산에 포함하지 않는지** — 당일에만 급등한 봉을 넣고 그날 상단이 오르지 않음을 확인 |
| `test_voting_requires_majority` | 1표만 강세인 구간에서 진입하지 않고, 2표 이상에서 진입함 |
| `test_portfolio_weights` | 가중치 합 ≠ 1.0이면 `ValueError` / 동일 전략 50:50 합산 시 단독 실행과 수익률 일치 |
| `test_regime_filter_blocks_buy` | 지수가 200일선 아래인 구간에서 신규 매수가 발생하지 않음 |

기존 12개 테스트도 **전부 통과 유지**할 것. 실행: `python test_mock.py`

### 4-2. 실데이터 검증 (사용자가 수행)

> ⚠️ **중요**: 토스 API는 **허용 IP 제한**이 있어 개발 환경(클라우드/CI)에서는 실데이터 호출이 **403으로 차단**된다.
> 실데이터 백테스트는 사용자 로컬에서만 가능하므로, 구현 후 아래를 사용자에게 요청할 것:

```bash
python main.py compare 005930     # 국내 대형주
python main.py compare AAPL       # 미국 대형주
```

기대: `vote`가 `ma` 단독보다 **거래 수는 적고 승률은 높게**, `portfolio`가 개별 전략보다 **MDD가 낮게** 나오면 앙상블이 의도대로 작동하는 것.

---

## 5. 하지 말아야 할 것

- ❌ **파라미터 과최적화**: 특정 종목·구간에서 수익률이 최대가 되도록 숫자를 깎지 말 것. 기본값은 문헌상 표준값(MA 5/20, MACD 12/26/9, 돈치안 20/10)을 유지한다.
- ❌ **미래참조**: 지표 계산에 당일 이후 데이터 사용 금지. 특히 돈치안 채널.
- ❌ **레짐 스위칭 구현**: 시장 상태를 판별해 전략 자체를 바꾸는 방식은 이번 범위에서 제외 (과최적화 위험).
- ❌ **외부 라이브러리 추가**: pandas/numpy/TA-Lib 도입 금지.
- ❌ 실주문 코드(`order.py`) 수정: 이번 작업은 **백테스트 전용**. 실매매 로직은 건드리지 않는다.

---

## 6. 배경 자료

- 전략 리서치 원문: 노션 `경제 → 자동매매 전략 백테스팅 노트`
  https://app.notion.com/p/3c446772df6a81e99367f6464081cf23
- 토스 API 사용법: `toss-api-guide.md` (같은 프로젝트에 있음)
- 앙상블 핵심 원칙: **상관관계가 낮은 전략끼리 합쳐야 효과가 있다.**
  추세추종 + 추세추종은 그냥 같은 전략이고, 추세추종 + 평균회귀처럼 성격이 반대여야 수익곡선이 매끈해진다.

---

## 7. 작업 순서 제안

```
1. 지표 추가 (ema, macd, atr, donchian) + 단위 테스트
2. run_voting_ensemble 구현 + 테스트          ← 여기까지만 해도 의미 있는 성과
3. CLI --strategy vote 연결, compare에 추가
4. run_portfolio 구현 + 테스트
5. 지수 레짐 필터 (market.py에 지수 캔들 수집 함수 추가 필요)
6. README 갱신 + 전체 테스트 통과 확인
```

각 단계가 끝날 때마다 `python test_mock.py`로 회귀 확인. 2번까지 완료되면 사용자에게
`compare` 실행을 요청해 실데이터 결과를 받아본 뒤 다음 단계로 진행하는 걸 권장한다.
