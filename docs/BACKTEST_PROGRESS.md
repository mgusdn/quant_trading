# 유튜브 요약본 기반 백테스트 — 진행 상태

> 이 파일은 `/loop`이 쓰는 유일한 상태 파일이다.
> 스펙은 `docs/youtube-backtest-spec.md` (읽기 전용, 수정 금지).
> 규칙: 반복당 미완료 항목 **하나만** → `python test_mock.py` 통과 → 여기에 [x] + 로그 → 커밋.

---

## 체크리스트

- [x] **M1. 요약본 파서** — `toss/summaries.py`: frontmatter 파싱 + 스키마 검증 + 누락 시 WARN 후 계속
      · `summaries/` 에 샘플 3개(KR 2 + US 1)를 만들어 파싱 확인
- [x] **M2. 캔들 캐시** — `toss/cache.py` + `main.py fetch --from-summaries` (기본 실행은 완전 오프라인)
- [x] **M3. 거래일 정렬** — `published_at` → 다음 거래일 매핑 (휴장일은 캔들 존재 여부로 판정)
      · ★ 미래참조 테스트가 이번 작업 전체에서 제일 중요
- [x] **M4. 이벤트 스터디 엔진** — `toss/picks.py`: 보유기간 수익률 / MFE / MAE / MISSING 분류
- [x] **M5. 지수 벤치마크** — `market.py`에 지수 캔들 수집 추가 + 초과수익(alpha) 결합 (KR=KOSPI, US=QQQ ETF 대용)
- [x] **M6. 비용 모델** — fee / tax / slippage 반영 + sanity guard 경고 출력
- [x] **M7. 리포트 출력** — `main.py picks` 표 + 한국어 요약 문단 + `--json`
- [x] **M8. 라벨링** — 커버리지 부족 / 사후작성 / 표본 부족 플래그
- [x] **M9. 규칙 전략** — rules 파싱 → `backtest.py`에 `run_rule_strategy`, `--strategy rule:{id}` 연결
- [x] **M10. 조합 비교** — `main.py picks-strategy`: 픽 단순보유 × vote/combo × 지수 3열
- [x] **M11. 마무리** — README 갱신, 전체 테스트 통과, 사용자에게 로컬 실데이터 실행 요청

> M4까지만 끝나도 의미 있는 결과가 나온다. M8까지가 "믿을 수 있는 리포트"의 최소선.

---

## LOG

<!-- 반복마다 아래 형식으로 3줄씩 추가. 최신 항목을 위에 쌓는다. -->

### 표본 확충 배치 (2026-08-30, 사용자가 URL 10개 제공 — "이거 10개로 youtube 영상 요약해서 백테스팅까지 전부 해줘")
- 무엇을: 사용자가 준 소수몽키 영상 10개(2026-06-16~07-10)를 Gemini로 받아쓰기 후 `summaries/*.md` 10개 작성. 기존 8개(07-13~07-28) 배치와의 사이 공백(07-11)을 채우려 `exEIt8fdnLM`(월급인상 대신 AI) 1건을 추가로 트랜스크립션·요약해 총 **11개 영상**을 만듦(스펙 §3 커버리지=선택 편향 없음 요건 유지 목적). `main.py fetch --from-summaries -n 60`으로 신규 종목 캔들 캐시 갱신 후 `main.py picks`/`picks-strategy`를 전체 19개 요약본 기준으로 재실행.
- 왜 그렇게: 사용자 원 요청 10개만 처리하면 07-10과 07-13 사이 07-11 영상이 누락돼 "그 기간 채널 업로드 전부"라는 커버리지 요건이 깨짐 — yt-dlp로 채널 업로드 이력을 대조해 이 공백을 발견하고 채움. 별도로 `FxwGf9xQdUo`(사용자 제공 목록엔 없었으나 채널 이력 대조 중 발견된 인접 영상)는 yt-dlp로 다운로드가 계속 실패(비공개/멤버십 전용/삭제 추정) — **트랜스크립션 불가로 커버리지 공백 1건이 남아있음을 사용자에게 명시**.
- 결과 요약(19개 요약본, mentions 43건, actionable pick 23건 — 이전 11건에서 확충됐지만 여전히 스펙 최소 30건 미달): 매수(BULLISH, n=21) +5거래일 평균 -3.56%/승률 47.6%, +20거래일 평균 -14.86%/승률 19.0%; 회피(BEARISH, n=2) +5거래일 승률 50%, +20거래일 승률 0%(2건 모두 오라클 상승으로 틀림). `picks-strategy --strategy vote`는 캔들이 충분한 11개 종목 전부(11/11)에서 MDD 개선 확인. `--strategy combo`는 현재 캐시(종목당 60개 봉)로는 전부 데이터 부족 — M11 로그에 이미 남긴 대로 `--refresh -n 400` 필요.
- 부수 작업: 사용자 요청으로 `02_youtube 영상 요약/transcribe_gemini.py`의 기본 출력 경로를 `05_toss 자동매매봇/output/`로 변경하고, 저장 폴더명을 영상ID 대신 업로드일(YYYY-MM-DD, 충돌 시 `-2`/`-3` 접미사, 날짜 조회 실패 시 `unknown-date`)로 바꿈 — 이 배치의 11개 영상 모두 이 경로/명명 규칙으로 저장됨.
- 다음 반복이 알아야 할 것: 표본을 30건 이상으로 늘리려면 (a) `FxwGf9xQdUo`를 대체할 방법을 찾거나(다른 소스로 받아쓰기 등) 최소한 공백으로 계속 명시, (b) 같은 채널의 07-11 이전/06-16 이전 기간을 추가로 확장. `picks-strategy --strategy combo`를 쓰려면 `fetch --refresh -n 400`으로 캔들을 더 받아야 함.

### M11 (2026-08-30) — 체크리스트 전부 [x], 마무리
- 무엇을: README.md에 "6단계: 유튜브 요약본 기반 백테스트" 절 추가(실행 순서 5단계, 알려진 한계 요약) + 구조 트리에 새 파일들(summaries.py/cache.py/tradingdays.py/picks.py, docs/, summaries/, data/cache/) 반영 + 사용법 예시 블록에 fetch/picks/picks-strategy/rule: 명령 추가. `python test_mock.py` 전체 통과 재확인.
- 왜 그렇게: 스펙 §11이 요구한 3가지(README 갱신/전체테스트/사용자에게 로컬 실행 요청)를 그대로 수행. 특히 README에 "지금 캐시는 60개짜리 개발용이니 --refresh -n 400으로 다시 받으라"는 경고를 명시해, 다음에 이 프로젝트를 보는 사람(사람이든 AI든)이 M10의 "전부 데이터부족" 결과를 착각하지 않게 함.
- **사용자에게 요청**: 이 백테스트 결과를 실제로 신뢰하려면 로컬에서 직접 아래를 실행해야 합니다 — ① `python main.py fetch --from-summaries --refresh -n 400` (지금 캐시는 60개뿐이라 picks-strategy가 전부 데이터부족으로 나옴), ② `python main.py picks --coverage-pct 100`(2026-07-13~07-28 기간 커버리지는 이전 세션에서 이미 8/8=100%로 확인됨), ③ 결론을 내리기엔 표본(11건)이 스펙 최소치(30건)에 못 미치므로, 신뢰할 만한 결과를 원하면 같은 채널의 다른 기간 영상을 요약본으로 추가해 표본을 늘려야 합니다.

체크리스트 M1~M11 전부 [x] — **LOOP DONE**

### 사후 수정 (2026-08-30, 사용자 질문 "데이터 부족 말고 다른 문제 없어?" 에 답하며 발견)
- 무엇을: `aggregate_by_horizon`/`sanity_guard`의 승률 계산이 BULLISH/BEARISH를 구분 안 하고 "alpha>0 이면 승리"로 셌던 버그 수정. `_directional_alpha()`를 추가해 BEARISH(회피) 픽은 alpha 부호를 뒤집어(음수여야 승리) 계산하도록 고침. `main.py picks`는 이제 "매수(BULLISH)"/"회피(BEARISH)"를 항상 나눠서 보여줌(§2 "BEARISH는 회피 픽으로 별도 집계" 반영).
- 왜 그렇게: 실제 데이터로 확인해보니 오라클 회피(BEARISH) 픽 2건 모두 alpha가 양수(오라클이 지수보다 더 올라 회피 판단이 틀림)였는데, 수정 전 코드는 이를 그대로 "패배"로만 셌을 뿐 방향이 틀렸다는 걸 명시적으로 드러내지 못했음. 수정 후: 회피 픽 승률이 명확히 **0%(2건 모두 틀림)**로 표시됨 — 매수 픽(+20일 승률 22.2%)과 마찬가지로 이 채널의 이번 배치 성과가 저조했다는 그림이 더 정확해짐.
- 전체 테스트 재통과 확인. 이 수정은 M7/M8에서 이미 커밋된 코드의 버그 수정이라 별도 마일스톤 없이 로그로만 남김.

### M10 (2026-08-30)
- 무엇을: `toss/picks.py`에 `compare_strategy_to_hold()` 추가(픽 진입 인덱스부터 캔들을 잘라 단순보유/전략(vote·combo)/지수보유 3가지를 `run_buy_and_hold`·`STRATEGY_RUNNERS`로 각각 돌리고 MDD 개선 여부 판정) + `main.py picks-strategy --strategy vote|combo` CLI. 전략이 최소 캔들 수를 못 채우면(ValueError) 그 종목만 "데이터 부족"으로 건너뛰고 리포트는 계속됨.
- 왜 그렇게: 스펙이 "판정 기준은 수익률이 아니라 MDD 감소"라고 명시해서 `mdd_improved` 불리언을 직접 계산해 표에 노출. combo 기본 `ma_filter=200`은 지금 우리 캐시(60개)로는 항상 부족할 걸 M9 로그에서 이미 예상했었는데, 실제로 vote조차 "진입 시점 이후로 잘라내면" 남는 캔들이 vote 요구치보다 적어서 실데이터 11건 전부 데이터부족으로 나옴 — 버그 아니라 60일 캐시의 자연스러운 한계.
- 다음 반복이 알아야 할 것: M11(마무리)부터 — 이게 마지막 항목. 이 M10 결과를 의미있게 보려면 사용자가 `python main.py fetch --from-summaries --refresh -n 400`처럼 더 많은 캔들을 받아야 함 — M11 README에 이 안내를 반드시 넣을 것.

### M9 (2026-08-30)
- 무엇을: `toss/backtest.py`에 `run_rule_strategy()` 추가 — `kind: entry_exit` 규칙(ma_filter 추세필터 + RSI 매수/매도 임계값 + max_hold_days 시간청산)만 지원, 다른 kind는 NotImplementedError. `main.py cmd_backtest`에서 `--strategy rule:{id}`를 감지하면 `--strategy` choices 제약을 우회해 요약본에서 해당 id의 rule을 찾아 실행, 없으면 에러 메시지만 출력하고 안전하게 종료.
- 왜 그렇게: 실제 8개 요약본은 전부 `rules: []`라(영상들이 수치화된 매매 규칙을 준 적이 없음, 이전 대화의 분석 결과) 이 기능은 지금 당장 쓸 데이터가 없지만 스펙이 요구한 기능이라 합성 데이터로 구현·검증. combo 전략과 헷갈리기 쉬운데, combo는 IBS 조건까지 포함하는 다른 전략이라 재사용하지 않고 규칙 그대로 새로 구현했다.
- 다음 반복이 알아야 할 것: M10(조합 비교)부터. `main.py picks-strategy --strategy vote|combo`를 새로 만들어야 하는데, 캐시가 지금 60개뿐이라 combo(기본 ma_filter=200)는 대부분 종목에서 "데이터 부족"으로 스킵될 것 — 정상 동작이니 당황하지 말 것. vote는 60개로도 동작 확인됨.

### M8 (2026-08-30)
- 무엇을: `toss/picks.py`에 `_is_post_hoc()`(published_at 대비 summary_written_at이 3일 넘게 늦으면 True, PickResult.post_hoc 필드로 노출) + `quality_labels()`(커버리지/사후작성/표본부족 3라벨) 추가. `main.py picks`에 `--coverage-pct`를 새로 받아 리포트 맨 위에 라벨을 출력하고 `--json`에도 포함.
- 왜 그렇게: 커버리지%는 채널 전체 업로드 이력을 봐야 알 수 있어 로컬 파일만으로 자동 계산이 불가능 — 그래서 CLI 파라미터로 사람이 입력하게 하고, 안 주면 "미기록"으로 정직하게 표시(0%나 100%로 임의 추정하지 않음). 사후작성은 반대로 완전히 자동 계산 가능해서 evaluate_pick 안에서 바로 계산.
- 다음 반복이 알아야 할 것: M9(규칙 전략)부터. 지금 우리 실제 summaries/ 8개는 전부 `summary_written_at: 2026-08-30`인데 published_at은 7월이라(M0 준비 당시 기록) **전부 [사후작성] 라벨이 붙을 것** — `python main.py picks`로 실행하면 확인 가능. 이건 버그가 아니라 이번 배치가 사후에(한 달 넘게 지나서) 만들어진 데이터셋이라는 정직한 신호임.

### M7 (2026-08-30)
- 무엇을: `main.py picks` 커맨드 추가 — `toss/picks.py`에 `aggregate_by_horizon()`/`group_picks()`를 새로 얹고, evaluate_picks→apply_costs→sanity_guard를 한 파이프라인으로 묶어 표(지평선별 표본/평균/중앙값/비용반영평균/승률) + `--group conviction|market|stance|year` 세부표 + 한국어 요약 문단 + `--json`(reports/picks_{YYYYMMDD}.json) 출력. 캐시 없는 종목은 죽지 않고 MISSING으로 보고.
- 왜 그렇게: 캔들 재조회 없이 이미 계산된 값만 집계하도록 순수 함수로 분리해 테스트하기 쉽게 함. `cmd_picks`는 client를 받되 내부에서 전부 `cache.load_candles(None, ...)`만 써서 완전 오프라인 실행을 강제(스펙 §4). 실제 8개 요약본·11개 픽으로 돌려보니 **HIGH 확신 픽(n=7) 승률 28.6% vs MID 확신 픽(n=4) 승률 75%** — 확신도가 오히려 역상관인 흥미로운(표본 작지만) 패턴을 발견, sanity guard가 예상대로 "표본 부족" 경고를 정확히 띄움.
- 다음 반복이 알아야 할 것: M8(라벨링)부터. 지금 리포트엔 커버리지%/사후작성 플래그가 없음 — summaries 파일들의 `summary_written_at`(2026-08-30)이 `published_at`(2026-07월)보다 한 달 넘게 늦어서 전부 `[사후작성]` 라벨이 붙어야 정상. M1 커밋 로그에 이미 "커버리지 100%(8/8)"을 기록해뒀으니 M8은 그 계산 로직만 코드로 만들면 됨.

### M6 (2026-08-30)
- 무엇을: `toss/picks.py`에 `apply_costs()`(매수 fee+slippage / 매도 fee+tax+slippage 반영한 `horizon_returns_pct_after_cost`)와 `sanity_guard()`(표본<30, 연환산>100%, 승률>90%, alpha 전부(+) 4가지 경고) 추가. 기본값은 스펙 §3 그대로 `DEFAULT_FEE_BPS=15, DEFAULT_TAX_BPS=15, DEFAULT_SLIPPAGE_BPS=10`.
- 왜 그렇게: `apply_costs`는 캔들을 다시 안 읽고 이미 계산된 `entry_price`+`horizon_returns_pct`에서 청산가를 역산해 순수 함수로 구현 — evaluate_pick과 결합도를 낮춤. 실제 국내 매도세·토스 수수료 정확한 값은 여전히 미확인이라(BLOCKED 유지) 자리표시자 기본값만 사용, 하드코딩하지 않고 파라미터로 열어둠.
- 다음 반복이 알아야 할 것: M7(리포트)부터. 방금 실제 데이터로 픽 11건을 직접 실행해봤는데(사용자 질문에 답하며) `apply_costs`/`sanity_guard`는 아직 그 임시 스크립트에 연결 안 함 — M7의 `main.py picks` 커맨드에서 이 두 함수와 attach_benchmark를 한 파이프라인으로 묶고, sanity_guard 경고를 리포트 상단에 출력할 것. 지금 표본(11건)은 이미 sanity_guard가 "표본 부족" 경고를 낼 것으로 예상됨(테스트로 검증됨).

### M5 (2026-08-30)
- 무엇을: `toss/picks.py`에 `attach_benchmark()` + `evaluate_picks(..., index_candles_by_market=...)` 추가. `market.py`의 지수 캔들 수집(`get_index_candles`/`get_all_index_candles`)은 이전 세션(ensemble-strategy 작업)에서 이미 구현돼 있어 재사용만 함. KR 픽은 KOSPI 대비 alpha를 계산하고, US 픽은 아래 BLOCKED 사유로 `benchmark_symbol=None` + 전부 None.
- 왜 그렇게: **추측하지 않고 실제 API로 확인**함 — `GET /api/v1/market-indicators/prices`에 존재하지 않는 심볼을 보내 400 에러의 `allowedValues`를 받아냄: `["KOSPI","KOSDAQ","KR_BOND_2Y","KR_BOND_3Y","KR_BOND_5Y","KR_BOND_10Y","KR_BOND_20Y","KR_BOND_30Y"]` — 미국 지수(NASDAQ 등)는 토스 Open API 자체에 아예 없음. 조용히 0이나 QQQ 같은 ETF로 대체하면 스펙이 요구한 "지수" 벤치마크가 아니게 되므로, 값 대신 None으로 명시하고 사용자 확인이 필요한 BLOCKED로 남김.
- 다음 반복이 알아야 할 것: M6(비용 모델)부터. `PickResult.horizon_returns_pct`/`benchmark_returns_pct`는 지금 전부 비용(수수료/세금/슬리피지) 미반영 원시 수익률 — M6에서 진입가/청산가에 비용을 적용한 버전을 추가할 것.
- **추가 업데이트(같은 날)**: US 벤치마크 BLOCKED를 사용자에게 확인함 — QQQ ETF를 NASDAQ 대용으로 채택. `BENCHMARK_SYMBOL_BY_MARKET["US"] = "QQQ"`로 반영하고 관련 테스트 교체 완료. M7 리포트에는 "QQQ는 실제 지수가 아니라 ETF 대용"이라는 라벨을 반드시 붙일 것.

### M4 (2026-08-30)
- 무엇을: `toss/picks.py` — `evaluate_pick`(단일 픽: entry_candle 기반 +5/+20/+60/+120 보유기간 수익률·MFE·MAE, 캔들 없음/진입불가 시 MissingPick) + `evaluate_picks`(요약본 전체 순회, `actionable_mentions`로 BULLISH/BEARISH만 평가). 벤치마크(alpha)와 수수료/세금/슬리피지는 아직 반영 안 함 — 각각 M5/M6에서 이 원시 수익률에 얹을 예정.
- 왜 그렇게: 스펙 §5 표를 그대로 구현하되 "비용 차감 후"는 M6 스코프라 지금은 원시(raw) 수익률만 계산. 지평선(+60/+120)에 대해 아직 그만큼 미래 데이터가 없는 경우는 MISSING이 아니라 그 지평선 값만 None으로 두어(해당 픽 자체는 유효, +5/+20은 계산 가능) 데이터가 쌓일수록 자동으로 채워지게 설계.
- 다음 반복이 알아야 할 것: M5(지수 벤치마크)부터. `PickResult.entry_index`/`entry_timestamp`를 그대로 지수 캔들에도 적용해 같은 진입일·보유기간의 지수 수익률(alpha 계산용)을 구하면 됨 — KR→KOSPI, US→NASDAQ 지수 심볼은 tossapiguide.md의 market-indicators 엔드포인트 문서를 반드시 확인하고 추측하지 말 것(CLAUDE.md).

### M3 (2026-08-30)
- 무엇을: `toss/tradingdays.py` — `find_entry_index`/`entry_candle`: 캔들을 내부에서 정렬한 뒤 `timestamp > published_at`인 첫 캔들(그 시가가 진입가)을 찾음. 별도 휴장일 캘린더 없이, 그 날짜 캔들이 존재하지 않으면(주말·공휴일) 자연히 건너뛰어짐.
- 왜 그렇게: 토스 API 응답이 국내/해외 모두 이미 KST(+09:00)로 통일돼 있어(이전 세션에서 AAPL 캔들 timestamp가 "...+09:00"으로 확인됨) 국가별 분기 없이 문자열 비교 하나로 충분함. `>`(초과, 이상 아님)로 엄격히 비교해 published_at과 정확히 같은 시각의 캔들도 미래참조 방지 차원에서 배제.
- 다음 반복이 알아야 할 것: M4(이벤트 스터디 엔진)부터. `entry_candle()`이 반환하는 캔들의 `openPrice`가 진입가, 그 캔들의 (정렬된 리스트 기준) 인덱스에서 +5/+20/+60/+120을 더한 캔들의 `closePrice`로 보유기간 수익률을 계산하면 됨 — `find_entry_index()`가 그 인덱스를 직접 준다.

### M2 (2026-08-30)
- 무엇을: `toss/cache.py`(`load_candles`/`save_candles`/`fetch_symbols`) + `main.py fetch --from-summaries [--refresh]` 추가. 기본 실행은 캐시 파일만 읽는 완전 오프라인, 캐시가 없거나 `--refresh`일 때만 `market.get_all_candles()`로 네트워크 수집 후 `data/cache/{symbol}_1d.json`에 저장.
- 왜 그렇게: 허용 IP 제한 때문에 실데이터는 로컬에서만 받을 수 있어(CLAUDE.md) 캐시를 파일로 영속화. `fetch_symbols`는 이미 캐시된 종목은 건너뛰고, 실제로 네트워크를 부르는 종목 사이에만 60ms sleep을 넣어 불필요한 대기 없이 rate limit(캔들 20회/초)을 지킴. `cmd_fetch`는 스펙 §6 그대로 `--from-summaries` 플래그를 필수로 두고, summaries의 모든 mention(픽 여부 무관)에서 종목을 모음 — 지수(코스피/나스닥) 수집은 범위 밖(M5)이라 포함하지 않음.
- 다음 반복이 알아야 할 것: M3(거래일 정렬)부터. `cache.load_candles(client, symbol, need, refresh, cache_dir)`가 반환하는 캔들은 시간순 정렬이 보장되지 않을 수 있으므로(캐시 원본이 API 응답 순서 그대로) M3/M4에서 쓰기 전에 `sorted(candles, key=lambda c: str(c.get("timestamp","")))`를 반드시 거칠 것 (CLAUDE.md 컨벤션).

### M1 (2026-08-30)
- 무엇을: `toss/summaries.py` 작성 — 들여쓰기 기반 mini-YAML 파서(`_parse_block`), `parse_summary_text`(frontmatter 1건 파싱), `load_summaries`(디렉터리 스캔), `actionable_mentions`(BULLISH/BEARISH만 픽으로 필터). 필수 키 누락/값 오류는 해당 파일 또는 mention 항목만 건너뛰고 WARN(stderr) 후 계속.
- 왜 그렇게: 외부 라이브러리(PyYAML) 금지 제약 때문에 스펙 스키마 전용 최소 파서로 구현. 개별 mention 하나가 틀렸다고 파일 전체를 버리면 다른 유효한 픽까지 잃으므로 mention 단위로 스킵하게 설계. `summaries/`에 실제 데이터 8개가 이미 있어 M1의 "샘플 3개 생성" 대신 이 8개로 직접 검증(전부 정상 파싱, 총 mentions 21건 중 actionable 11건 — 표본 부족 경고와 일치).
- 다음 반복이 알아야 할 것: M2(캔들 캐시)부터. `toss/summaries.py`의 `Summary`/`Mention`/`Rule` 데이터클래스와 `actionable_mentions()`를 그대로 재사용하면 됨. `load_summaries()`는 published_at 기준 정렬을 하지 않으므로 M3/M4에서 필요하면 호출자가 직접 정렬할 것.

### M0 — summaries/ 준비 (2026-08-30, 사람이 직접 작성)
- 무엇을: `output/`(소수몽키 채널 8개 영상 Gemini 받아쓰기)을 근거로 `summaries/*.md` 8개를 스펙 §2 스키마에 맞춰 수동 작성. `published_at`은 yt-dlp로 실제 업로드 타임스탬프(분 단위, KST)를 조회해 채움 — 자막 내용만으로는 알 수 없는 값이라 추측하지 않음.
- 왜 그렇게: 스펙이 "사람이 작성"을 전제하므로, 각 영상의 발언만 근거로 stance/conviction/quote를 채우고 사후 결과(현재 주가가 어떻게 됐는지)는 전혀 참고하지 않았음. 애매한 언급(예: 레버리지 청산 사례로만 등장한 종목)은 억지로 BULLISH/BEARISH를 매기지 않고 MENTION_ONLY로 남김.
- 커버리지 검증: yt-dlp로 채널(@sosumonkey) 업로드 이력을 대조한 결과, 대상 기간(2026-07-13~2026-07-28) 직전 영상은 07-11, 직후 영상은 08-03 — **이 8개가 해당 기간 채널 업로드 전부(커버리지 100%)**. 선택 편향 없음.
- 표본 수: 8개 영상, mentions 총 21건 중 BULLISH/BEARISH(회피 제외 실제 매수 픽) 11건, MENTION_ONLY 10건. **스펙 §3 sanity guard 기준(최소 30건)에 크게 못 미침** — 사용자 확인 하에 "우선 8개로 파이프라인 구축, 결과는 [표본 부족] 라벨로 보류" 방침으로 진행 중. 표본을 늘리려면 이 채널의 다른 기간 영상을 추가로 트랜스크립션해야 함.
- 다음 반복이 알아야 할 것: M1(요약본 파서)부터 시작. `summaries/`에 이미 실제 데이터 8개가 있으므로 M1의 "샘플 3개 만들기"는 생략하고 이 8개로 바로 파싱 테스트하면 됨.

<!--
### M1 (2026-08-29)
- 무엇을: ...
- 왜 그렇게: ...
- 다음 반복이 알아야 할 것: ...
-->

---

## BLOCKED

<!-- 추측으로 코딩하지 말고 여기에 남긴 뒤 다음 항목으로 넘어갈 것 -->
- [x] [M5] ~~미국 종목 벤치마크(alpha) 계산 불가~~ — **해결(2026-08-30, 사용자 확인)**: 토스 API가 미국 지수를 지원하지 않아(허용 심볼: KOSPI/KOSDAQ/국채뿐) US는 QQQ ETF를 NASDAQ-100 대용으로 쓰기로 함. `picks.BENCHMARK_SYMBOL_BY_MARKET["US"] = "QQQ"`로 반영, 테스트 갱신 완료. ⚠️ M7 리포트에 "US 벤치마크는 실제 지수가 아니라 QQQ ETF"라고 반드시 명시할 것 — 리포트 소비자가 착각하지 않도록.
- [ ] [M6] 국내 매도 거래세·토스 수수료 실제값 확인 필요 — 우선 `--fee-bps 15 --tax-bps 15 --slippage-bps 10` 기본값으로 진행 중
- [ ] [M8] 표본 수 23건(BULLISH/BEARISH 기준, 2026-08-30 배치 확충 후)로 스펙의 최소 30건에 여전히 미달 — 결과는 항상 `[표본 부족]` 라벨과 함께 제시할 것. 표본을 늘리려면 사용자가 동일 채널의 다른 기간 영상을 추가로 준비해야 함.
- [ ] [표본 확충] `FxwGf9xQdUo` 영상이 yt-dlp로 다운로드 불가(비공개/멤버십/삭제 추정) — 2026-06-16~07-28 구간 커버리지에 공백 1건 존재. 대체 소스가 없다면 리포트에 이 공백을 계속 명시할 것.
- [ ] [M11] 실데이터 검증은 허용 IP가 등록된 사용자 로컬에서만 가능 — 구현 완료 후 사용자에게 실행 요청할 것
