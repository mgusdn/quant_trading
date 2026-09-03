# toss_bot 웹 콘솔

보유·관심 종목의 오늘 브리핑과 개인 상황에 맞는 자산배분·리밸런싱 계획을 보는 로컬 전용 도구예요.

- **읽기 전용**: 실제 주문 기능이나 주문 버튼은 없어요. 포트폴리오는 자산군별 참고금액만 계산해요.
- **로컬 전용**: 인증 없이 `localhost`에서만 열려요. 외부(다른 기기·인터넷)에서는 접근 안 돼요.
- **개인정보 로컬 저장**: 설문·분류·마지막 점검일은 `data/portfolio_profile.json`,
  사용자가 확인한 총수익률 증거는 `data/portfolio_evidence.json`에 저장해요. 두 파일은
  모두 Git에서 제외됩니다.

## 실행 (터미널 2개)

```bash
# 1) 백엔드 — toss_bot 의 .env 를 그대로 읽어요
cd webapp/backend
pip install -r requirements.txt   # 최초 1회
python app.py                     # http://127.0.0.1:8000

# 2) 프론트엔드
cd webapp/frontend
npm install                       # 최초 1회
npm run dev                       # http://localhost:5173
```

브라우저에서 `http://localhost:5173` 을 열면 돼요.

## 화면 구성

| 탭 | 기능 |
|---|---|
| 오늘 브리핑 | 보유 종목과 관심 종목을 합쳐 손익·판단·위험을 한 표에 표시하고 상세 근거를 펼쳐봄 |
| 내 포트폴리오 | 투자 준비 설문 → 위험등급 → 기본·시장조정·최종비중 → 선택적 계좌 분석 → 분기 리밸런싱 제안 |

포트폴리오 화면은 나이만으로 등급을 정하지 않아요. 투자기간·비상금·소득·부채로 계산한
재무 감내능력과 최대 허용손실·하락 대응·경험으로 계산한 심리 성향 중 더 보수적인 등급을
사용합니다. 사용자는 추천 등급을 확인하거나 더 낮출 수만 있습니다.

이 도구는 수익률을 보장한다고 표현하지 않습니다. 주식·채권·금 포트폴리오의 원금과 연평균
수익률은 보장할 수 없기 때문입니다. 대신 비상금·3년 내 사용할 돈을 제외한 `투자 가능 자산`의
경계를 먼저 고정하고, 월 적립일과 금액, 분기·5%p 리밸런싱, 손실 한도 초과 시 재평가,
최근 수익률로 규칙을 바꾸지 않는 조건을 개인 운용 규칙으로 보여줍니다. 분기 점검 때 충동매매·
보호자금 사용·목표비중 기준 준수 여부를 로컬에 기록해, 수익 예측이 아니라 실제 행동 기록으로
신뢰를 쌓는 구조입니다. 정기적으로 같은 금액을 투자하는 접근은
[Investor.gov의 적립식 투자 설명](https://www.investor.gov/introduction-investing/investing-basics/glossary/dollar-cost-averaging)을
참고했습니다. 투자 수익 보장 표현의 위험은
[Investor.gov 투자 사기 예방 안내](https://www.investor.gov/protect-your-investments/fraud/protect-your-money)도
함께 참고했습니다.

설문에 투자 가능 자산을 입력하면 최종 목표비중에 세 가지 고정 충격(주식 조정, 주식·채권 동반
하락, 분산효과 약화)을 적용해 비중 손실률과 원화 평가손실을 보여줍니다. 이는 예측이나 발생확률,
최대손실 보장이 아니며 실제 손실은 더 클 수 있습니다.

### 과거 총수익 증거 CSV

배당·이자·분배금 재투자를 포함한 자산군별 월 수익률이 있다면 `내 포트폴리오 > 과거 총수익
증거`에 CSV로 넣을 수 있습니다. ETF의 가격과 NAV는 분배 후 낮아질 수 있어 가격만으로는 수익을
완전히 표현하지 못하며, 총수익이 더 적합한 성과 지표라는
[Investor.gov 펀드 분배 안내](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/fund-distributions-investor-bulletin)를
기준으로 토스 원시 종가는 이 검증에 사용하지 않습니다.

```csv
month,equity,bond,gold,cash
2016-01,1.2,0.4,-2.1,0.1
2016-02,-3.4,0.7,4.2,0.1
```

- `month`는 `YYYY-MM`, 수익률은 `%` 단위이고 중복·빈 달 없이 연속해야 합니다. 현재 진행 중인 달과
  미래 달은 거부합니다.
- 12개월부터 기술 통계를 계산하지만, **120개월 이상이고 KRW 총수익률**일 때만 제품 내부의
  `검증 자료 충분`으로 표시합니다. 120개월은 일정 길이의 상승·하락 국면을 보기 위한 **제품 정책**이지
  안전성을 인증하는 법적·통계적 기준은 아닙니다. USD 자료는 원화 생활자의 환율 위험이 빠져 제한 자료로
  표시합니다.
- 확정한 기본비중으로 시작해 분기 말 5%p 이탈에서만 되돌린 가상 경로의 CAGR, 연환산 변동성,
  최대낙폭, 최악의 12개월, 12개월 손실 구간 비율, 회복 대기기간을 계산합니다. 또한 1·3·5·10년
  중첩 구간별 최악·하위 10%·중앙 연환산 수익률과 손실 구간 비율을 보여줍니다. 12개 미만의
  구간만 생기는 장기 결과는 `구간 적음`으로 표시해 반복 검증처럼 해석하지 않도록 합니다.
  이 구간들은 서로 겹치므로 독립적인 시험 횟수가 아닙니다. 세금·거래비용과 시장 국면 조정은
  반영하지 않으며, 이 결과로 비중이나 파라미터를 최적화하지 않습니다.
- 같은 CSV와 같은 분기 5%p 규칙으로 방어형·중간형·공격형의 **고정 기본비중**을 나란히
  계산해 CAGR, 변동성, 최대낙폭, 최악 5년, 5년 손실 구간을 비교합니다. 확정한 등급만
  “내 선택”으로 표시하며 과거 CAGR가 높은 행을 추천·순위화하거나 비중을 최적화하지 않습니다.
  잠재 수익과 위험을 함께 비교하고 자산배분은 투자기간과 위험감내도에 맞춰야 한다는
  [Investor.gov 자산배분 안내](https://www.investor.gov/introduction-investing/getting-started/asset-allocation)와
  분산·재조정을 위험 관리의 일부로 설명하는
  [FINRA 자산배분 안내](https://www.finra.org/investors/investing/investing-basics/asset-allocation-diversification)를
  해석 경계로 삼습니다.
- 충분한 자료에서 관측한 MDD를 투자 가능 자산의 원화 손실로 환산했을 때 설문 손실률 또는
  손실예산을 넘으면 신규 적립과 계좌 리밸런싱 금액 제안을 보류합니다.

백테스트와 이 CSV 분석은 가상의 과거 성과일 뿐입니다. 과거 성과가 미래 결과를 예측하지 않는다는
[Investor.gov 성과표시 안내](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47)를
방법론 경계로 삼았습니다. 좋은 과거 결과도 수익, 원금, 미래 최대손실을 보장하지 않습니다.

`견딜 수 있는 원화 평가손실`도 사용자가 직접 정합니다. 가장 강한 고정 충격의 평가손실이 이
손실예산을 넘으면 화면은 `전체 투입 보류`로 표시하고, 위험등급 하향이나 투자 원금 축소를 먼저
검토하도록 안내합니다. 손실예산으로 나눈 원금은 고정 충격을 단순 역산한 비교값일 뿐 추천금액이나
안전한도가 아닙니다. 설문에서 정한 최대 손실률도 함께 검사하며, 원금을 줄여도 투자된 포트폴리오의
손실률은 바뀌지 않는다는 점을 별도로 안내합니다. 두 기준 중 하나라도 넘으면 전체 투입을 보류합니다.
위험감내도는 손실을 받아들일 의향과 실제 감당할 능력을 함께 뜻하고 투자금에
생활이 의존하는지도 고려해야 한다는 [FINRA 위험감내도 안내](https://www.finra.org/investors/insights/know-your-risk-tolerance)를
기준으로 삼았습니다.

손실 가드가 `입력 필요`, `투자 준비 먼저`, `전체 투입 보류`인 동안에는 월 적립금의 자산군별
배분을 0원으로 두고, 계좌를 연결해도 리밸런싱 참고금액을 만들지 않습니다. 목표비중과 ETF 예시는
계속 볼 수 있지만 실행 가능한 금액 제안은 두 손실 기준이 모두 범위 안일 때만 열립니다.

`큰 비중 투입 검토 게이트`는 일반적인 월 적립과 별개입니다. 다음 다섯 조건을 모두 통과해야만
`별도 검토 가능`으로 표시합니다.

1. 비상금·3년 내 사용 자금·고금리 부채·투자기간 준비 조건 통과
2. 고정 충격의 원화 평가손실이 설문 손실률과 손실예산 안에 있음
3. 120개월 이상의 KRW 월별 총수익률 자료
4. 관측 최대낙폭을 원화로 환산한 손실이 사용자 기준 안에 있음
5. 최근 4회 연속 분기 점검에서 충동매매 금지·보호자금 분리·목표비중 기준 준수

4회 연속 준수는 한 해 동안 자신의 행동을 점검하기 위한 **제품 내부 정책**입니다. 수익이나 안전을
입증하지 않으며, 다섯 조건을 모두 통과해도 투입 권고가 아니라 별도 판단을 시작할 수 있다는 뜻뿐입니다.
각 기록에는 위험등급·기본비중·손실한도·보호자금 조건·적립 규칙·자산 분류를 묶은 운용정책 지문을
저장합니다. 중요한 조건이 바뀌면 새 지문으로 시작하며, 이전 정책의 기록은 삭제하지 않지만 현재
정책의 4분기 연속 기록에는 포함하지 않습니다. 지문은 기록 혼용을 막는 식별자이지 전자서명이나
수익·안전성 인증이 아닙니다. 목표·기간과 손실을 감당할 능력·의향에 맞춰 자산배분을 정해야 한다는
[Investor.gov 자산배분 안내](https://www.investor.gov/introduction-investing/getting-started/asset-allocation)와,
투자자금에 생활이 의존하는지를 함께 봐야 한다는
[FINRA 위험감내도 안내](https://www.finra.org/investors/insights/know-your-risk-tolerance)를 판정 경계로 삼았습니다.

시장 조정은 캐시된 `VT` 일봉의 마지막 두 완료 월을 각 10개월 이동평균과 비교해 주식 비중을
최대 ±5%p만 조정합니다. 진행 중인 달이나 오래된 데이터는 사용하지 않으며, 네트워크 갱신은
`시장 데이터 업데이트` 버튼을 눌렀을 때만 일어납니다. 이 규칙은 후행하며 횡보장에서 휩쏘가
생길 수 있어 시장 예측이나 수익 보장으로 사용하지 않습니다. 갱신 응답에는 이 고정 규칙을
기본비중과 같은 `VT` 구간에서 비교한 최대낙폭·회전율 진단도 포함합니다. 이는 비주식 자산의
수익률을 0%로 둔 정책 회귀검사이며, 결과에 맞춰 조정 폭을 최적화하지 않습니다.

토스 계좌 연결은 선택사항입니다. 연결하면 원화·달러 보유자산과 매수가능금액을 원화로 환산해
주식·채권·금·현금으로 집계합니다. 목표에서 5%p 이상 벗어난 자산군만 분기 점검 대상으로
표시하며, 미등록 ETF는 사용자가 자산군을 정할 때까지 금액 제안을 차단합니다.

## 포트폴리오 API

| 메서드 | 경로 | 기능 |
|---|---|---|
| `GET` | `/api/portfolio-profile` | 저장된 설문과 판정 조회 |
| `PUT` | `/api/portfolio-profile` | 설문·확정 등급·분류 저장 및 재판정 |
| `GET` | `/api/portfolio-plan?include_account=true` | 목표비중, 시장 국면, 상품 예시, 선택적 계좌 분석 |
| `GET` | `/api/portfolio-evidence` | 저장된 총수익률 증거와 과거 위험 지표 조회 |
| `PUT` | `/api/portfolio-evidence` | 사용자가 확인한 월별 총수익률 검증·로컬 저장 |
| `DELETE` | `/api/portfolio-evidence` | 로컬 총수익률 증거 삭제 |
| `POST` | `/api/portfolio-market/refresh` | 사용자 요청으로만 `VT` 일봉 캐시 갱신 |
| `POST` | `/api/portfolio-review-completed` | 마지막 분기 점검일 기록 |

등급과 리밸런싱 정책은 개인 연구용 내부 기준입니다. 공개·영리 서비스로 확장하기 전에는
개인별 상품·매매 추천에 관한 별도 법률 검토가 필요합니다. 설계 근거는
[Investor.gov 자산배분](https://www.investor.gov/introduction-investing/getting-started/asset-allocation),
[FINRA 위험감내도](https://www.finra.org/investors/insights/know-your-risk-tolerance),
[Faber 10개월 추세 연구](https://papers.ssrn.com/sol3/Delivery.cfm/SSRN_ID2403936_code649342.pdf?abstractid=962461&mirid=1),
[Vanguard 리밸런싱 연구](https://corporate.vanguard.com/content/dam/corp/research/pdf/rational_rebalancing_analytical_approach_to_multiasset_portfolio_rebalancing.pdf)를 참고했습니다.

## 테스트

`backend/test_app.py`와 루트 `test_mock.py`가 모든 포트폴리오 경계값과 엔드포인트를 실제 토스
API 없이(합성 데이터 + 모킹) 검증해요.

```bash
cd webapp/backend
python test_app.py

cd ../..
python test_mock.py
```
