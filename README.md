# 토스증권 자동매매 봇 — 1~6단계: 인증 + 시세 + 계좌 + 백테스팅 + 수동 확인 매매 + 실시간 스트림 + 유튜브 픽 백테스트

로드맵 1단계(인증·시세), 2단계(계좌·자산), 3단계(백테스팅), 4단계(수동 확인 매매),
5단계(실시간 체결·호가 스트림), 6단계(유튜브 투자 채널 요약본 기반 백테스트) 구현체입니다.

## ⚠️ 4단계부터는 실제 계좌의 실제 돈이 오갑니다

`trade` 명령은 기본적으로 **dry-run**(미리보기만, 주문 안 나감)이에요. 실제로 주문하려면
`--live`를 붙여야 하고, 그다음에도 터미널에서 `y`를 입력해야 최종 주문이 나갑니다.
소액으로 먼저 검증하세요. 토스증권 API는 모의투자(Sandbox) 환경이 없습니다.

## 설치

```bash
python3 -m venv venv && source venv/bin/activate   # 최초 1회 (이후 작업할 때마다 activate만)
pip install -r requirements.txt
cp .env.example .env   # 발급받은 키 입력
```

`.env` 파일에 토스증권 웹(WTS) → 설정 → Open API 에서 발급받은 키를 넣으세요:

```
TOSS_CLIENT_ID=...
TOSS_CLIENT_SECRET=...
```

## 사용법

```bash
python main.py token                     # 인증 테스트
python main.py price 005930 AAPL TSLA    # 현재가 (국내 6자리 / 미국 티커)
python main.py candles 005930            # 삼성전자 일봉 100개
python main.py candles AAPL -i 1m -n 30  # 애플 분봉 30개

python main.py accounts                  # 내 계좌 목록 + accountSeq 확인
python main.py holdings                  # 보유 종목 + 평가금액/손익 (계좌 지정 필요)
python main.py holdings 005930           # 특정 종목만 필터

python main.py backtest 005930           # MA(5,20) 크로스 전략 백테스트 (일봉 300개)
python main.py backtest AAPL -s 10 -l 60 -n 500   # 단기10/장기60, 500개로
python main.py backtest 005930 --fee-bps 5 --slippage-bps 5 --position-pct 0.5
                                          # 편도 수수료·슬리피지 각 0.05%, 매수 시 현금의 50%만 투입
python main.py optimize 005930           # MA(short,long) 조합 그리드서치, 상위 10개 출력
python main.py optimize AAPL --metric sharpe_ratio --top 5 --step 1
python main.py optimize 005930 --robust   # 전체기간 수익률 대신 롤링 구간 승률로 순위(과최적화에 덜 취약)
python main.py validate 005930           # 학습 70%/검증 30% walk-forward 과최적화 점검

python main.py backtest 005930 --strategy ibs      # IBS 평균회귀 (저가 근처 마감 시 매수)
python main.py backtest 005930 --strategy combo    # 추세필터(장기SMA)+RSI(2)+IBS 콤보
python main.py backtest 005930 --strategy vbo -k 0.6  # 변동성 돌파(래리 윌리엄스)
python main.py backtest 005930 --strategy vote --min-votes 3  # 신호투표(3종 만장일치)
python main.py backtest 005930 --strategy portfolio --allocations combo:0.5,vote:0.5
python main.py backtest 005930 --strategy ma --regime-index KOSPI --regime-ma-period 200
                                          # 코스피가 200일선 아래인 날은 신규 매수 차단
python main.py compare 005930            # ma/ibs/combo/vbo/vote/portfolio 한 번에 비교
python main.py stresstest 005930         # 1년 구간을 반년씩 밀어가며 전략별 일관성 진단

python main.py signal 005930             # 지금 MA 크로스 신호 확인 (주문 없음)
python main.py buying-power              # 매수가능금액(KRW/USD) 조회
python main.py sellable 005930           # 매도가능수량 조회
python main.py trade 005930 buy          # 매수 미리보기만 (dry-run, 주문 안 나감)
python main.py trade 005930 buy --live   # 실제 매수 (y/n 확인 후 시장가 주문)
python main.py trade 005930 sell --live  # 보유 전량 시장가 매도 (y/n 확인)
python main.py orders                    # 최근 주문 내역
python main.py orders <orderId>          # 주문 상세
python main.py cancel <orderId>          # 취소 dry-run (요청 안 나감)
python main.py cancel <orderId> --live   # 실제 주문 취소 (y/n 확인)

python main.py watch 005930 AAPL         # 체결가 실시간 스트림 (Ctrl+C 로 종료)
python main.py watch 005930 --orderbook  # 호가까지 함께 구독

python main.py fetch --from-summaries              # summaries/ 등장 종목 캔들 캐시 수집 (로컬 전용)
python main.py fetch --from-summaries --refresh -n 400   # 캐시 무시하고 400개로 다시 수집
python main.py picks                                # 유튜브 픽 이벤트 스터디 리포트
python main.py picks --horizon 20,60,120 --group conviction --json
python main.py picks-strategy --strategy vote        # 픽 단순보유 vs 타이밍전략 vs 지수 (MDD 비교)
python main.py backtest 005930 --strategy rule:rsi2-200ma   # 영상이 설명한 매매 규칙 단독 백테스트
```

`holdings`/`trade`/`buying-power` 등 계좌 관련 명령은 계좌를 지정해야 해요.
`python main.py accounts`로 나온 `accountSeq` 값(계좌번호가 아니라 그 옆의 내부 순번,
보통 `1`처럼 짧은 숫자)을 `.env`의 `TOSS_ACCOUNT_SEQ`에 넣어주세요:

```
TOSS_ACCOUNT_SEQ=1
```

## 4단계 매매 흐름

1. `signal 005930` 으로 지금 매수/매도 신호가 있는지 확인 (주문 안 나감, 완전 안전)
2. 신호가 BUY/SELL로 나오면 `trade 005930 buy` 로 먼저 dry-run 미리보기 확인
   (예상 수량·금액이 맞는지, 매수가능금액이 충분한지 확인)
3. 맞으면 `--live` 를 붙여서 다시 실행 → 터미널에 뜨는 `y/n` 프롬프트에서 `y` 입력
4. `orders <orderId>` 로 체결됐는지 확인

포지션 사이징은 **고정 금액**이에요. `.env`의 `TRADE_AMOUNT_KRW`(국내, 기본 10만원),
`TRADE_AMOUNT_USD`(미국, 기본 $70) 안에서 매수가능금액과 비교해 더 작은 쪽으로 매수합니다.
매도는 항상 **보유 전량**을 매도해요(부분 매도는 아직 미지원).

## 구조

```
toss_bot/
├── main.py            # CLI 진입점
├── toss/
│   ├── config.py      # .env 로드, 서버 주소, 매매 고정 금액 설정
│   ├── auth.py        # 토큰 발급 + 만료 10분 전 자동 갱신 (스레드 안전)
│   ├── client.py      # HTTP 클라이언트: 401 재인증, 429 Retry-After 대기, 5xx 백오프
│   ├── market.py      # 현재가 / 캔들 / 지수 캔들 / 과거 데이터 페이지네이션 수집
│   ├── account.py     # 계좌 목록 / 보유 종목·손익 조회
│   ├── backtest.py    # 전략 6종(ma/ibs/combo/vbo/vote/portfolio) + 영상 규칙(rule:{id}) 시뮬레이션
│   │                  #   + CAGR/샤프/손익비 등 지표 + 그리드서치·walk-forward + 최신 신호 판정
│   ├── order.py       # 매수가능금액/매도가능수량 조회 + 시장가 주문 생성·조회·취소
│   ├── ws.py          # 실시간 체결·호가 WebSocket 스트림 (구독 상태 관리 + 자동 재연결)
│   ├── summaries.py   # 유튜브 요약본(summaries/*.md) frontmatter 파서 (6단계)
│   ├── cache.py       # 캔들 캐시 계층 data/cache/{symbol}_1d.json — 기본 완전 오프라인 (6단계)
│   ├── tradingdays.py # published_at → 다음 거래일 진입 시점 매핑, 미래참조 방지 (6단계)
│   └── picks.py       # 픽 이벤트 스터디: 보유기간 수익률/MFE·MAE/벤치마크(alpha)/비용모델/
│                       #   sanity guard/라벨링/타이밍전략 비교 (6단계, docs/youtube-backtest-spec.md)
├── docs/
│   ├── youtube-backtest-spec.md   # 6단계 작업 지시서 (읽기 전용)
│   └── BACKTEST_PROGRESS.md       # 6단계 마일스톤 진행 상태 + 로그 + BLOCKED
├── summaries/         # 유튜브 영상 요약본 (사람이 작성, summaries.py가 파싱) — README.md 참고
├── data/cache/        # 캔들 캐시 (git 제외, fetch 명령으로 채움)
├── webapp/            # 웹 대시보드 (FastAPI + React) — 읽기 전용, 실주문 없음. webapp/README.md 참고
├── .env.example
├── test_mock.py       # 오프라인 테스트 (API 키 없이 실행 가능)
└── requirements.txt
```

### 웹 대시보드

CLI 대신 브라우저로 백테스트·전략비교·신호확인·계좌현황을 보고 싶다면 `webapp/` 를 쓰세요
(`webapp/README.md` 에 실행법이 있어요). 로컬 전용·인증 없음·실주문 기능 없음(미리보기까지만)을
전제로 만들었어요.

## 코드에서 쓰기 (다음 단계 재사용)

```python
from toss import TossClient, market, account, backtest, order

client = TossClient()
prices = market.get_prices(client, ["005930", "AAPL"])
candles = market.get_all_candles(client, "005930", interval="1d", limit=500)  # 백테스팅용

accounts = account.get_accounts(client)                 # accountSeq 확인
holdings = account.get_holdings(client)                 # .env 의 TOSS_ACCOUNT_SEQ 사용

result = backtest.run_ma_crossover(
    "005930", candles, short_window=5, long_window=20,
    fee_bps=5, slippage_bps=5, position_pct=0.5,      # 전부 선택사항, 기본값은 미반영(0, 전액매수)
    stop_loss_pct=5, take_profit_pct=10,              # 진입가 대비 -5%/+10%에서 종가 기준 즉시 청산
)
print(result.total_return_pct, result.cagr_pct, result.sharpe_ratio, result.max_drawdown_pct)

bench = backtest.run_buy_and_hold("005930", candles)  # 그냥 사서 들고만 있었을 때와 비교
print(result.total_return_pct - bench.total_return_pct, "%p 초과 성과")

ranked = backtest.optimize_ma_crossover("005930", candles, metric="sharpe_ratio")
best_short, best_long, best_result = ranked[0]  # 격자 탐색 상위 조합 (과최적화 주의)

out = backtest.walk_forward_validate("005930", candles, train_ratio=0.7)
# out["train_result"]/out["test_result"] 성과가 크게 벌어지면 과최적화 신호

sig = backtest.latest_signal(candles, short_window=5, long_window=20)  # "BUY"/"SELL"/"HOLD"

vote = backtest.run_voting_ensemble("005930", candles)      # MA+MACD+돈치안 투표 앙상블
port = backtest.run_portfolio("005930", candles)             # combo+vote 50:50 (기본값)

index_candles = market.get_all_index_candles(client, "KOSPI", limit=500)
filtered_runner = backtest.apply_index_regime_filter(
    backtest.run_ma_crossover, index_candles, ma_period=200)
regime_result = filtered_runner("005930", candles)  # 지수 약세 구간엔 신규 매수 안 함

stress = backtest.evaluate_strategy_windows("005930", candles, window_days=252, step_days=126)
# stress["results"]["ma"]["win_rate_pct"] 처럼 전략별 구간 승률 확인 (일관성 진단)

cash = order.get_buying_power(client, "KRW")
res = order.create_market_order(client, "005930", "BUY", quantity=1)   # 실제 주문!
```

## 백테스팅 전략 설명

`--strategy` 로 4가지 전략을 고를 수 있어요 (`compare 005930` 으로 한 번에 비교 가능).

| 전략 | 성격 | 핵심 규칙 |
|---|---|---|
| `ma` (기본) | 추세추종 | 단기 MA가 장기 MA 상향 돌파 시 다음 봉 시가 매수, 하향 돌파 시 다음 봉 시가 매도 |
| `ibs` | 평균회귀 | 종가가 그날 저가 근처(IBS 낮음)면 다음 봉 시가 매수, 고가 근처면 다음 봉 시가 매도 |
| `combo` | 필터 스태킹 | 장기 SMA 위(상승추세) + RSI(2) 과매도 + IBS 확인이 겹칠 때만 진입, RSI 회복/최대보유일/손절 중 먼저 오는 조건에서 청산 |
| `vbo` | 변동성 돌파 | 당일 시가+k×전일 레인지를 목표가로, 돌파 시 매수·익일 시가에 항상 청산(래리 윌리엄스) |
| `vote` | 신호 투표 앙상블 | MA/MACD/돈치안 3종이 현재 상태를 +1/-1/0 로 투표, 과반(`--min-votes`, 기본 2)이 동의할 때만 진입/청산 — 단독 전략의 횡보장 휩쏘를 줄이는 게 목적 |
| `portfolio` | 자본 분할 포트폴리오 | 서로 다른 전략들에 자본을 나눠 동시 운용, 각 equity_curve 를 정규화 후 가중 합산 — 상관관계 낮은 전략을 섞을수록 MDD가 줄어드는 효과 (`--allocations combo:0.5,vote:0.5` 형식으로 구성) |

`ma`/`ibs`/`combo`/`vbo`/`vote` 5개 전략에는 `--regime-index KOSPI` 처럼 **지수 레짐 필터**를
얹을 수 있어요. 지정한 지수가 자기 이평선(`--regime-ma-period`, 기본 200일) 아래인 날은
신규 매수만 건너뛰고(보유 중인 포지션 청산은 그대로 허용) 시장 전체가 약세일 때 진입을
자제해 MDD를 줄이는 게 목적이에요. `portfolio` 에는 적용할 수 없어요(내부적으로 여러 전략을
합산하는 방식이라 단일 필터를 끼워 넣을 지점이 없음).

기본 전략(`ma`)은 **이동평균(MA) 골든/데드크로스**예요. 가장 널리 쓰이는 추세추종 전략이라
기준선 삼기 좋습니다.

- 단기 이평선이 장기 이평선을 **상향 돌파**(골든크로스) → 매수 (롱온리, 1종목만 보유)
- 단기 이평선이 장기 이평선을 **하향 돌파**(데드크로스) → 전량 매도

`-s`(단기)/`-l`(장기) 옵션으로 기간을 바꿔가며 여러 종목·구간에 대해 결과를 비교해보세요.
`optimize` 명령으로 (short, long) 조합을 자동으로 그리드서치할 수도 있어요.

결과에는 총수익률·CAGR(연환산)·최대낙폭(MDD)·샤프비율·승률·손익비(Profit Factor)·
평균 수익/손실 거래율이 포함되고, 기본적으로 **바이앤홀드(그냥 사서 들고만 있기) 대비 성과**도
함께 출력돼요(`--no-benchmark`로 생략 가능) — 전략이 그냥 들고만 있는 것보다 나은지가 핵심
질문이라서요. `--fee-bps`/`--slippage-bps`로 편도 수수료·슬리피지를, `--position-pct`로 분할
매수 비율(기본 1.0 = 전액매수)을, `--stop-loss`/`--take-profit`으로 진입가 대비 손절/익절
라인(종가 기준 판정)을 반영할 수 있어요 — 기본값은 모두 미반영(옛 동작과 동일)이라 켜지
않으면 이전과 똑같이 동작합니다.

아래 항목은 아직 **반영되어 있지 않아요** — 실전 감안 전 참고하세요.

- 국내 매도세 등 세금, 호가 단위 반올림, 체결 실패 가능성
- 손절/익절은 종가 기준이라 일중 급락에는 반응하지 못함, 복수 종목 동시 보유(5단계에서 다룰 예정)
- `optimize` 로 고른 파라미터는 같은 데이터에 대한 과최적화(overfitting) 위험이 있어요 —
  `validate` 명령(학습/검증 구간 분할)으로 다른 구간에서도 통하는지 교차 검증하세요.
- 전체 기간 한 번의 백테스트는 우연히 있었던 상승장/하락장 하나에 결과가 좌우될 수 있어요 —
  `stresstest` 명령으로 겹치는 롤링 구간마다 승률·최악손실을 확인해 일관성을 점검하세요.
  `run_portfolio` 결과의 `correlations` 필드는 구성 전략 간 실제 상관계수도 보여줘요
  (문서로만 "상관관계 낮은 전략을 섞으라"고 하지 않고 직접 측정).

## 6단계: 유튜브 요약본 기반 백테스트

유튜브 투자 채널이 영상에서 말한 종목 픽·매매 규칙을 토스 일봉으로 "그 말대로 했으면
어땠는지" 미래참조 없이 검증하는 기능이에요. 전체 설계는 `docs/youtube-backtest-spec.md`,
진행 상태·의사결정 로그는 `docs/BACKTEST_PROGRESS.md`에 있어요.

### 실행 순서

1. `summaries/{YYYY-MM-DD}_{채널}_{제목}.md` 로 요약본을 작성해요 (`summaries/_TEMPLATE.md` 참고,
   `stance`/`conviction`은 **영상 발언만** 근거로, 결과를 보고 사후에 바꾸지 마세요).
2. `python main.py fetch --from-summaries --refresh -n 400` 로 요약본에 등장한 모든 종목 +
   벤치마크(코스피/QQQ) 캔들을 캐시에 채워요. **⚠️ 지금 저장소의 `data/cache/`에는 개발 중에
   받아둔 60개짜리 캐시만 있어요 — `picks-strategy`의 vote/combo 비교는 캔들이 더 필요하니
   실제로 결론을 내리려면 반드시 `--refresh -n 400` 이상으로 직접 다시 받으세요.**
3. `python main.py picks --horizon 5,20,60,120 --group conviction` 로 픽별 보유기간 수익률·
   지수 대비 alpha·승률을 확인해요. 리포트 맨 위 커버리지/사후작성/표본부족 라벨과
   sanity guard 경고를 꼭 읽으세요 — 경고가 있으면 결론을 내리면 안 돼요.
4. `python main.py picks-strategy --strategy vote` 로 "그냥 픽만 사서 들고 있기"보다 타이밍
   전략을 얹었을 때 MDD가 줄어드는지 비교해요.
5. 영상이 구체적인 매매 규칙(RSI·이평선 조건 등)을 말했다면 요약본 `rules:`에 적어두고
   `python main.py backtest 005930 --strategy rule:{그 id}` 로 단독 검증할 수 있어요.

### 알려진 한계 (BLOCKED, `docs/BACKTEST_PROGRESS.md` 참고)

- **미국 벤치마크는 진짜 지수가 아니라 QQQ ETF 대용이에요** — 토스 Open API의
  `market-indicators`가 지원하는 심볼이 `KOSPI`/`KOSDAQ`/국채뿐이라 NASDAQ을 못 가져와요.
- **국내 매도 거래세·토스 실제 수수료율은 아직 미확인**이라 `apply_costs`는 자리표시자
  기본값(`--fee-bps 15 --tax-bps 15 --slippage-bps 10`)만 써요.
- **커버리지%는 자동 계산이 안 돼요** — 대상 기간에 채널이 올린 영상 수 대비 요약본 비율을
  사람이 직접 확인해서 `python main.py picks --coverage-pct 값` 으로 넘겨야 라벨이 정확해요.
  안 넘기면 "미기록"으로 정직하게 표시돼요(0%나 100%로 임의 추정하지 않음).
- 지금 이 저장소의 `summaries/` 8개는 표본이 11건(BULLISH/BEARISH 기준)뿐이라 스펙의
  최소 30건에 못 미쳐요 — `picks` 실행 시 항상 `[표본 부족]` 라벨이 뜨는 게 정상이고,
  더 많은 기간의 영상을 요약본으로 추가하기 전까지는 통계적 결론을 내리면 안 돼요.

## 알아두기

- rate limit: 시세 15회/초, 캔들 20회/초, 계좌 조회 1회/초, 자산 조회 5회/초, 토큰 발급 5회/초,
  주문 생성/정정/취소 10회/초, 주문 조회 5회/초 — 클라이언트가 429를 받으면 자동 대기 후 재시도합니다.
- 캔들 interval은 현재 `1m`, `1d` 두 가지만 지원됩니다.
- `accounts` API는 계좌 지정 헤더가 필요 없지만, `holdings`/`trade`/`orders`/`buying-power`
  등은 `X-Tossinvest-Account` 헤더(`TOSS_ACCOUNT_SEQ`)가 반드시 필요합니다.
- 주문 `side`("BUY"/"SELL") 값은 공식 문서에 리터럴로 명시되어 있지 않아 업계 관례를 따라
  구현했어요. 만약 `trade --live` 실행 시 400 에러가 나면 에러 메시지에 힌트가 있을 거예요 —
  그 메시지 그대로 알려주시면 바로 고쳐드릴게요.
- 국내(KR) 종목은 금액 기반 주문(`orderAmount`)을 지원하지 않아 수량으로 환산해서 주문해요.
  미국(US) 종목은 금액 기반 주문이 가능해서 달러 금액을 그대로 사용해요.
- `python test_mock.py` 로 API 키 없이도 인증·재시도·백테스트·주문 검증 로직을 확인할 수 있어요.
