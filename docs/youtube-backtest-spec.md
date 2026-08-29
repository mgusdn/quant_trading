# 유튜브 요약본 기반 백테스트 — 작업 지시서

> 위치: `05.toss 자동매매봇/docs/youtube-backtest-spec.md`
> 이 문서는 **`/loop`가 매 반복마다 읽는 단일 기준 문서(SSOT)**다. 사람이 관리하며 loop은 이 문서를 수정하지 않는다.
> 진행 상태는 `docs/BACKTEST_PROGRESS.md`에만 기록한다.
> 함께 읽을 것: `../CLAUDE.md`(컨벤션·금지사항), `../ensemblestrategyspec.md`(기존 backtest.py API), `../tossapiguide.md`(엔드포인트·rate limit)

---

## 0. 한 줄 목표

유튜브 투자 채널 영상 요약본에서 **① 종목 픽**과 **② 매매 규칙**을 뽑아,
토스 Open API 일봉으로 *"그 말대로 했으면 어땠는지"* 를 **미래참조 없이** 검증한다.

최종적으로 답해야 할 질문 3개:

1. 이 채널의 픽을 영상 나온 다음 날 사서 N개월 들고 있었으면 **지수 대비** 어땠나?
2. 픽에 기존 타이밍 전략(`vote`/`combo`)을 얹으면 단순 보유보다 **MDD가 줄어드나?**
3. 영상에서 설명한 매매 규칙을 그대로 구현하면 기존 전략 대비 어디쯤인가?

---

## 1. LOOP 진행 규칙 (매 반복 필독)

```
1) docs/BACKTEST_PROGRESS.md 를 읽는다. 없으면 §7 체크리스트를 그대로 복사해 생성한다.
2) 첫 번째 미완료 [ ] 항목 "하나만" 고른다. 여러 개 동시에 하지 않는다.
3) 그 항목만 구현한다. 범위 밖 리팩터링·개선 금지.
4) python test_mock.py 로 전체 테스트 통과를 확인한다. 실패하면 그 반복 안에서 고친다.
5) PROGRESS 파일에 [x] 표시 + 3줄 로그(무엇을 / 왜 그렇게 / 다음 반복이 알아야 할 것)를 남긴다.
6) git add -A && git commit -m "..." 로 커밋한다.
7) 체크리스트가 전부 [x]이고 테스트가 통과하면 "LOOP DONE"을 출력하고 종료한다.
   ★ 남은 항목이 없는데 새 작업을 스스로 만들어내지 말 것.
```

**막혔을 때**: 추측으로 코딩하지 말고 `docs/BACKTEST_PROGRESS.md`의 `## BLOCKED` 섹션에
`- [항목명] 질문 내용 / 내가 가정한 것` 형태로 남긴 뒤, 다음 항목으로 넘어간다.
사용자 확인이 필요한 대표 케이스: 실데이터 호출(허용 IP), 수수료·세율 실제값, 요약본 스키마 변경.

---

## 2. 입력 계약 — `summaries/` 스키마

사용자가 직접 채워 넣는다. **loop은 이 스키마를 바꾸지 말고 파서만 맞춘다.**
파일명: `summaries/{YYYY-MM-DD}_{channel}_{slug}.md`

```markdown
---
video_id: dQw4w9WgXcQ
url: https://www.youtube.com/watch?v=dQw4w9WgXcQ
channel: 소수몽키
title: "반도체 슈퍼사이클, 지금 담아야 할 3종목"
published_at: 2026-08-20T19:30:00+09:00   # ★ 진입 시점 계산의 유일한 기준 (KST, 분 단위까지)
summary_written_at: 2026-08-29             # 요약을 "언제" 썼는지 (사후정보 혼입 점검용)

mentions:
  - symbol: "005930"
    name: 삼성전자
    market: KR              # KR | US
    stance: BULLISH         # BULLISH | BEARISH | NEUTRAL | MENTION_ONLY
    conviction: HIGH        # HIGH | MID | LOW  (영상의 표현 강도. 성과를 보고 매기지 말 것)
    horizon_months: 6       # 영상이 말한 투자기간. 언급 없으면 null
    quote: "지금 이 가격대는 무조건 모아간다"   # 실제 발언. 해석 아닌 인용

rules:                      # 영상이 설명한 매매 규칙. 없으면 []
  - id: rsi2-200ma
    description: "200일선 위 + RSI(2) < 10 매수, RSI(2) > 70 또는 5일 경과 시 매도"
    kind: entry_exit
    params:
      ma_filter: 200
      rsi_period: 2
      rsi_buy: 10
      rsi_sell: 70
      max_hold_days: 5
---

(본문 요약 — 백테스트 로직은 frontmatter만 읽는다. 본문은 사람이 근거를 되짚어보는 용도)
```

**파서 규칙**

- frontmatter만 파싱한다. 본문은 무시.
- `stance: MENTION_ONLY`와 `NEUTRAL`은 **픽에서 제외**하되 집계표에는 건수를 남긴다.
- `BEARISH`는 매수 픽이 아니라 **회피 픽**으로 별도 집계 (숏 백테스트는 하지 않는다).
- 필수 키 누락 시 그 파일만 건너뛰고 `WARN: {파일명} — {누락키}`를 stderr로 출력. 전체 실행을 중단하지 않는다.
- 외부 YAML 라이브러리 금지. frontmatter는 단순 파서를 직접 작성한다 (`toss/summaries.py`).

---

## 3. 절대 규칙 — 편향 방지 ★이 문서에서 제일 중요한 절

이 백테스트가 틀리는 이유는 대부분 코드 버그가 아니라 아래 6가지다.
**하나라도 어기면 결과는 전부 무효**다.

| # | 편향 | 반드시 이렇게 |
|---|---|---|
| 1 | **미래참조 (진입 시점)** | 진입은 `published_at` **이후 첫 거래일의 시가**가 기본값. 영상이 장중에 올라왔어도 그날 종가로 사지 않는다. 저녁 업로드를 그날 종가로 처리하면 수익률이 통째로 부풀려진다. 미국 종목은 `published_at`(KST) 이후 첫 **미국** 정규장 개장일 시가. |
| 2 | **미래참조 (지표)** | 모든 지표는 그 시점까지 알 수 있는 값만. 돈치안·신고가류는 **당일 봉 제외**. (`../ensemblestrategyspec.md` §3-1과 동일 원칙) |
| 3 | **선택 편향** | 요약본은 **기간 전체를 빠짐없이** 넣는다. "잘 맞은 영상"만 골라 넣으면 무의미. PROGRESS에 대상 기간과 총 영상 수 대비 요약본 수(커버리지 %)를 기록하고, **80% 미만이면 결과에 `[커버리지 부족]` 라벨**을 붙인다. |
| 4 | **사후 정보 혼입** | `conviction`·`stance`는 영상 발언만 근거로 매긴다. `summary_written_at`이 `published_at`보다 크게 늦은 요약본은 리포트에 `[사후작성]` 플래그를 표시한다. |
| 5 | **생존 편향** | 캔들이 안 잡히는 종목(상폐·티커 변경·데이터 결손)을 조용히 빼지 않는다. `MISSING` 으로 분류해 **건수와 종목을 리포트에 명시**한다. 성과 평균에서 제외하되 "제외했다"는 사실을 반드시 출력. |
| 6 | **벤치마크 부재** | 절대수익률만 보면 상승장에서 뭘 해도 좋아 보인다. 모든 픽은 **같은 날 지수를 샀을 경우와 짝지어** 초과수익(alpha)을 함께 낸다. KR → KOSPI, US → NASDAQ 지수 캔들 (`/api/v1/market-indicators/{symbol}/candles`). |

**비용 반영**: 수수료·세금·슬리피지를 파라미터로 두고 기본값을 적용한다.
`--fee-bps 15 --tax-bps 15 --slippage-bps 10` (매수 시 fee+slippage, 매도 시 fee+tax+slippage).
⚠️ 세율·수수료 **실제값은 하드코딩하지 말고 기본값으로만 두고**, 정확한 값은 BLOCKED에 사용자 확인 요청.

**결과 의심 규칙 (sanity guard)**: 아래에 해당하면 리포트 상단에 `⚠️ 검증 필요`를 출력하고,
PROGRESS의 BLOCKED에 원인 조사 항목을 추가한다.

```
- 연환산 수익률 > 100%
- 승률 > 90%
- 픽 표본 수 < 30건  → "표본 부족, 결론 내리지 말 것"
- 지수 대비 초과수익이 모든 구간에서 (+)  → 미래참조 의심
```

---

## 4. 데이터 계층 — 캐시 필수

> ⚠️ 토스 API는 **허용 IP 제한** 때문에 클라우드·CI에서 실데이터 호출이 403이다.
> 백테스트는 같은 캔들을 수십 번 다시 읽으므로 **API를 매번 때리면 안 된다.**

`toss/cache.py` 를 새로 만든다.

```python
def load_candles(symbol: str, interval: str = "1d", need: int = 800,
                 refresh: bool = False) -> list[dict]:
    """data/cache/{symbol}_{interval}.json 에서 읽는다.
    파일이 없거나 refresh=True일 때만 market.get_all_candles()로 수집 후 저장.
    캐시가 need보다 짧으면 부족 개수와 함께 ValueError."""
```

- 캐시 파일에는 `{"symbol", "interval", "fetched_at", "candles": [...]}` 형태로 저장.
- `--refresh` 플래그가 붙은 실행에서만 네트워크를 쓴다. 기본 실행은 **완전 오프라인**.
- 수집은 `adjusted=true`(기본값) 유지 — 액면분할·배당 조정된 값이어야 장기 수익률이 맞는다.
- rate limit: 캔들 20회/초. 여러 종목 수집 시 요청 사이 최소 60ms 간격.
- `main.py fetch --from-summaries` 서브커맨드로 요약본에 등장한 모든 종목 + 지수를 한 번에 수집.

---

## 5. 성과 지표 정의

**픽 단위 (이벤트 스터디)** — 각 (영상, 종목)마다:

| 지표 | 정의 |
|---|---|
| 보유기간 수익률 | 진입가 대비 +5 / +20 / +60 / +120 거래일 종가 수익률 (비용 차감 후) |
| 벤치마크 수익률 | 같은 진입일·같은 보유기간의 지수 수익률 |
| 초과수익 (alpha) | 종목 수익률 − 벤치마크 수익률 |
| MFE / MAE | 보유 중 최대 상승폭 / 최대 하락폭 (손절 설계용) |

**전체 집계**: 표본 수 n, 평균·**중앙값**(이상치 때문에 중앙값 필수), 승률(초과수익 > 0 비율),
`conviction`별·`market`별·연도별 분해, MISSING 건수.

**픽 + 타이밍 전략 조합**: 픽 종목 유니버스에 `run_voting_ensemble` / `run_trend_meanrev_combo`를 적용해
`단순 보유` vs `전략 적용` vs `지수 보유` 3열 비교표. 판정 기준은 **수익률이 아니라 MDD 감소**.

---

## 6. CLI

```bash
python main.py fetch --from-summaries [--refresh]     # 요약본 종목 캔들 캐시 수집 (로컬 전용)
python main.py picks --horizon 20,60,120              # 픽 이벤트 스터디 리포트
python main.py picks --group conviction               # HIGH/MID/LOW 분해
python main.py picks-strategy --strategy vote         # 픽 유니버스 + 타이밍 전략 비교
python main.py backtest 005930 --strategy rule:rsi2-200ma   # 영상 규칙 전략 단독 실행
```

출력은 기존 `compare` 표 스타일을 유지하고, 마지막에 요약 한 문단(한국어)을 붙인다.
`--json` 옵션으로 `reports/picks_{YYYYMMDD}.json` 저장도 지원.

---

## 7. 마일스톤 체크리스트 (loop이 하나씩 소화)

`docs/BACKTEST_PROGRESS.md`에 이미 생성되어 있다. 그 파일이 없을 때만 이 절을 복사해 만들 것.

```
[ ] M1. toss/summaries.py — frontmatter 파서 + 스키마 검증 + WARN 처리
       · summaries/ 에 샘플 3개(KR 2 + US 1)를 직접 만들어 넣고 파싱 테스트
[ ] M2. toss/cache.py — 캔들 캐시 레이어 + main.py fetch --from-summaries
[ ] M3. 거래일 정렬 유틸 — published_at → "다음 거래일" 매핑 (휴장일은 캔들 존재 여부로 판정)
       · ★ 이 함수의 미래참조 테스트가 이번 작업 전체에서 제일 중요
[ ] M4. toss/picks.py — 이벤트 스터디 엔진 (보유기간 수익률 / MFE / MAE / MISSING 분류)
[ ] M5. 지수 벤치마크 — market.py에 지수 캔들 수집 추가, 초과수익 계산 결합
[ ] M6. 비용 모델 (fee/tax/slippage) 반영 + sanity guard 경고 출력
[ ] M7. main.py picks 리포트 출력 (표 + 요약 문단 + --json)
[ ] M8. 커버리지·사후작성·표본부족 라벨링
[ ] M9. rules 파싱 → backtest.py에 run_rule_strategy 추가, --strategy rule:{id} 연결
[ ] M10. main.py picks-strategy — 픽 유니버스 × vote/combo × 지수 3열 비교
[ ] M11. README 갱신 + 전체 테스트 통과 + 사용자에게 로컬 실데이터 실행 요청
```

M4까지만 끝나도 의미 있는 결과가 나온다. M8까지가 "믿을 수 있는 리포트"의 최소선.

---

## 8. 검증 기준 (`test_mock.py`, 합성 데이터·네트워크 불필요)

| 테스트 | 검증 내용 |
|---|---|
| `test_summary_parser` | 필수 키 누락 파일을 건너뛰고 나머지는 정상 파싱 / MENTION_ONLY 제외 |
| `test_entry_next_trading_day` | 장 마감 후 업로드 → **다음 거래일 시가** 진입. 당일 종가로 잡히면 실패 |
| `test_entry_skips_holiday` | 금요일 저녁 업로드 → 월요일 진입 (캔들 없는 날 건너뜀) |
| `test_no_lookahead_horizon` | +20일 수익률 계산에 21번째 봉 값이 절대 쓰이지 않음 |
| `test_missing_symbol_reported` | 캔들 없는 종목이 평균에서 빠지되 MISSING 건수에 잡힘 |
| `test_benchmark_alpha` | 종목·지수가 동일 수익률이면 초과수익 0 |
| `test_cost_model` | 비용 0일 때와 비교해 왕복 비용만큼 정확히 차감 |
| `test_sanity_guard` | 승률 95% 합성 결과를 넣으면 ⚠️ 경고가 출력됨 |

기존 테스트 **전부 통과 유지**. 실행: `python test_mock.py`

**실데이터 검증(사용자 수행)**: 허용 IP가 등록된 로컬에서만 가능.
`python main.py fetch --from-summaries --refresh` → `python main.py picks`

---

## 9. 하지 말 것

- ❌ **외부 라이브러리 추가** — pandas/numpy/PyYAML/TA-Lib 전부 금지. 순수 Python + 기존 `requests`, `python-dotenv`만.
- ❌ **order.py 수정 / 실주문 코드 작성** — 이번 작업은 백테스트·리포트 전용.
- ❌ **파라미터 과최적화** — 보유기간·임계값을 수익률이 최대가 되게 깎지 말 것. 기본값 고정.
- ❌ **요약본 내용 창작·보정** — 요약본에 없는 종목을 추론해 넣거나 stance를 성과 보고 바꾸지 말 것.
- ❌ **네트워크 실호출로 테스트** — 테스트는 항상 합성 데이터. 캐시 없으면 실패시키고 사용자에게 요청.
- ❌ 체크리스트에 없는 기능 추가(웹 대시보드, 알림 등).

---

## 10. 코딩 컨벤션

`../CLAUDE.md`의 「코딩 컨벤션」·「절대 금지」 절을 따른다. 이 문서에 중복 기재하지 않는다.
(요약: 외부 라이브러리 금지 · 캔들 dict 키 고정 · 진입부 정렬 · ValueError에 필요/현재 개수 · 한국어 출력)
