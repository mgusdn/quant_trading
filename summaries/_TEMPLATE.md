---
video_id: EXAMPLE_0001
url: https://www.youtube.com/watch?v=EXAMPLE_0001
channel: 예시채널
title: "영상 제목 그대로"
published_at: 2026-08-20T19:30:00+09:00
summary_written_at: 2026-08-29

mentions:
  - symbol: "005930"
    name: 삼성전자
    market: KR
    stance: BULLISH
    conviction: HIGH
    horizon_months: 6
    quote: "영상 속 실제 발언을 그대로. 요약자의 해석을 넣지 말 것"

  - symbol: "AAPL"
    name: 애플
    market: US
    stance: NEUTRAL
    conviction: LOW
    horizon_months: null
    quote: "지켜보고는 있다 정도의 언급"

rules: []
---

## 본문 요약

(자유 형식. 백테스트 코드는 위 frontmatter만 읽는다.
 본문은 나중에 사람이 근거를 되짚어볼 때만 쓴다.)

---

## 작성 규칙 — 이거 안 지키면 백테스트 결과가 무의미해짐

1. **`published_at`은 분 단위까지 정확히.** 진입 시점 계산의 유일한 기준이다.
   영상 페이지의 업로드 시각을 그대로 KST로 적는다.
2. **`stance` / `conviction`은 영상 발언만 근거로.** 지금 주가가 올랐다는 이유로 BULLISH·HIGH를 매기면
   그 순간 백테스트는 "결과를 아는 사람의 예측"이 되어 전부 무효다.
3. **기간 안의 영상을 빠짐없이.** 잘 맞은 영상만 골라 넣으면 승률이 의미를 잃는다.
   대상 기간을 정하고(예: 2025-01-01 ~ 2025-12-31) 그 안의 영상은 결과와 무관하게 전부 넣는다.
4. **`quote`는 인용, 요약이 아니다.** 나중에 stance 판정이 맞았는지 검증하는 근거가 된다.
5. 종목 언급이 스치듯 나온 정도면 `stance: MENTION_ONLY` — 픽에서 빠지되 건수는 집계된다.

### 필드 값 목록

| 필드 | 허용값 |
|---|---|
| `market` | `KR` / `US` |
| `stance` | `BULLISH`(매수 의견) / `BEARISH`(회피·부정) / `NEUTRAL`(중립) / `MENTION_ONLY`(단순 언급) |
| `conviction` | `HIGH` / `MID` / `LOW` — 영상의 **표현 강도**. 성과가 아니라 말투로 판단 |
| `horizon_months` | 영상이 말한 투자기간(개월). 언급 없으면 `null` |

### `rules` — 영상이 매매 규칙을 설명한 경우에만

```yaml
rules:
  - id: rsi2-200ma                    # 파일 간 고유. --strategy rule:rsi2-200ma 로 호출됨
    description: "200일선 위 + RSI(2) < 10 매수, RSI(2) > 70 또는 5일 경과 시 매도"
    kind: entry_exit
    params:
      ma_filter: 200
      rsi_period: 2
      rsi_buy: 10
      rsi_sell: 70
      max_hold_days: 5
```

규칙이 모호하면(“분위기 좋을 때 산다” 류) 억지로 수치화하지 말고 `rules: []`로 둔다.
