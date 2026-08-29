# CLAUDE.md — 토스 자동매매봇 프로젝트

> Claude Code가 이 폴더에서 작업할 때 매번 읽는 파일. **작업 시작 전 아래를 그대로 따를 것.**

## 프로젝트

토스증권 Open API 기반 자동매매 봇 + 백테스트 엔진 (Python, 외부 의존성 최소).
현재 진행 중인 작업: **유튜브 투자 영상 요약본 기반 백테스트** (`docs/youtube-backtest-spec.md`)

## 폴더 지도

```
toss_bot/
├── CLAUDE.md                        # 이 파일
├── main.py                          # CLI 진입점 (argparse 서브커맨드)
├── test_mock.py                     # 합성 데이터 테스트 (네트워크 불필요)
├── toss/
│   ├── config.py  auth.py  client.py
│   ├── market.py  account.py  order.py
│   └── backtest.py                  # 지표 + 전략 러너 + BacktestResult
├── docs/
│   ├── youtube-backtest-spec.md     # ★ 현재 작업 스펙 (읽기 전용, 수정 금지)
│   └── BACKTEST_PROGRESS.md         # ★ 진행 상태 (여기에만 기록)
├── ensemblestrategyspec.md          # 앙상블 전략 스펙 + backtest.py 공개 API 목록
├── tossapiguide.md                  # 엔드포인트·인증·rate limit·에러 코드
├── summaries/                       # 유튜브 영상 요약본 (사람이 작성, 코드가 파싱)
│   └── _TEMPLATE.md
└── data/cache/                      # 캔들 캐시 (git 제외)
```

## 언제 무엇을 읽나

| 상황 | 먼저 읽을 문서 |
|---|---|
| API 엔드포인트·응답 필드·에러 코드가 필요할 때 | `tossapiguide.md` |
| `backtest.py`의 기존 함수 시그니처가 필요할 때 | `ensemblestrategyspec.md` §1 |
| 백테스트 작업을 이어갈 때 | `docs/youtube-backtest-spec.md` → `docs/BACKTEST_PROGRESS.md` |

**추측 금지**: 엔드포인트·파라미터·응답 필드를 기억으로 지어내지 말고 위 문서에서 확인한다.
문서에 없으면 `https://openapi.tossinvest.com/openapi-docs/latest/openapi.json` 을 확인하거나 BLOCKED에 남긴다.

## 코딩 컨벤션 (반드시 유지)

- **외부 라이브러리 추가 금지** — pandas / numpy / PyYAML / TA-Lib 전부 안 됨.
  현재 의존성은 `requests`, `python-dotenv` 뿐. YAML frontmatter도 직접 파싱한다.
- 캔들은 `list[dict]`, 키는 `timestamp / openPrice / highPrice / lowPrice / closePrice / volume`
- 러너·분석 함수 진입부에서 항상 `sorted(candles, key=lambda c: str(c.get("timestamp", "")))`
- 데이터 부족 시 `ValueError`에 **필요한 개수와 현재 개수를 함께** 담는다
- 주석·에러 메시지·리포트 출력은 **한국어**
- 테스트는 `test_mock.py`에 합성 데이터로 추가. 실행: `python test_mock.py`

## 절대 금지

- ❌ **실주문 실행** — `order.py`를 호출하는 코드를 새로 실행하지 않는다. 토스는 **모의투자 환경이 없어 전부 실거래**다.
- ❌ **미래참조(look-ahead)** — 지표·수익률 계산에 그 시점 이후 데이터 사용 금지. 돈치안·신고가류는 당일 봉 제외.
- ❌ **파라미터 과최적화** — 특정 종목·구간 수익률이 최대가 되게 숫자를 깎지 않는다. 문헌 표준값 유지.
- ❌ **테스트에서 네트워크 실호출** — 항상 합성 데이터. 캐시가 없으면 실패시키고 사용자에게 수집을 요청한다.
- ❌ 스펙 체크리스트에 없는 기능 추가 (대시보드·알림·웹서버 등).

## API 함정 3가지 (매번 걸리는 것들)

1. **허용 IP 제한** — 등록되지 않은 IP는 403 `access_denied`. 클라우드·CI에서는 실데이터 호출이 **불가능**하다.
   실데이터 검증은 사용자 로컬에서만. 그래서 캔들은 반드시 `data/cache/`에 캐시하고 기본 실행은 오프라인으로 돈다.
2. **`accountSeq`는 계좌번호가 아니다** — `GET /api/v1/accounts` 응답의 짧은 내부 순번(보통 `1`).
   11자리 계좌번호를 넣으면 400 `account-not-found`.
3. **Rate limit** — 캔들 20회/초, 계좌 1회/초. 여러 종목 수집 시 요청 사이 최소 60ms 간격.
   429는 `Retry-After` 헤더만큼 대기 후 재시도.

## 커밋

- 한 작업 단위 = 한 커밋. 커밋 전 `python test_mock.py` 전체 통과 확인.
- `.gitignore`에 `.env`, `data/cache/`, `reports/`가 들어있는지 확인할 것.
