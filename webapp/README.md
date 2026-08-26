# toss_bot 웹 콘솔

CLI로 하던 백테스트·전략비교·신호확인·계좌조회를 브라우저에서 볼 수 있는 로컬 전용 도구예요.

- **읽기 전용**: 실제 주문 기능은 없어요. 신호 확인 화면은 미리보기(수량·예상금액)까지만 지원하고,
  실제 매매는 여전히 `python main.py trade <symbol> buy --live` 로만 해요.
- **로컬 전용**: 인증 없이 `localhost`에서만 열려요. 외부(다른 기기·인터넷)에서는 접근 안 돼요.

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
| 백테스트 | 전략 하나(ma/ibs/combo/vbo/vote/portfolio) 실행 — 수익곡선 차트, 지표, 거래내역 |
| 전략 비교 | 6개 전략 + 바이앤홀드를 한 번에 비교 |
| 파라미터 최적화 | MA(short,long) 그리드서치 — 일반(전체기간 수익률) / 롤링구간(승률 기준) / 학습·검증 분할(walk-forward) 세 모드 |
| 스트레스 테스트 | 겹치는 롤링 구간(예: 1년씩 반년 간격)으로 나눠 전략별 승률·최악손실 등 일관성 진단 |
| 신호 확인 | 지금 시점 매수/매도 신호 + 미리보기 (실주문 없음) |
| 계좌 현황 | 보유 종목·평가손익·매수가능금액 (`.env` 의 `TOSS_ACCOUNT_SEQ` 계좌 기준) |

## 테스트

`backend/test_app.py` 가 모든 엔드포인트를 실제 토스 API 없이(합성 데이터 + 모킹) 검증해요.

```bash
cd webapp/backend
python test_app.py
```
