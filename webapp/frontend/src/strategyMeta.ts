import type { Strategy } from "./types"

/** 전략 페이지 사이드바에 나열되는 순서. */
export const STRATEGY_ORDER: Strategy[] = ["ma", "ibs", "combo", "vbo", "vote", "portfolio"]

export const STRATEGY_LABEL: Record<Strategy, string> = {
  ma: "MA 크로스",
  ibs: "IBS 평균회귀",
  combo: "추세추종 콤보",
  vbo: "변동성 돌파",
  vote: "투표 앙상블",
  portfolio: "포트폴리오",
}

export const STRATEGY_HELP: Record<Strategy, string> = {
  ma: "단기/장기 이동평균이 교차할 때 매매해요. 신호는 빠르지만 횡보장에서 가짜 신호(휩쏘)가 잦아요.",
  ibs: "종가가 그날 저가 근처면 매수, 고가 근처면 매도하는 평균회귀예요. 추세장보다 박스권에서 잘 맞아요.",
  combo: "장기 추세가 살아있을 때만 단기 되돌림을 노려요. 필터를 통과한 신호만 쓰니 매매는 줄고 신중해져요.",
  vbo: "전일 변동폭에 계수를 곱한 목표가를 당일 돌파하면 매수, 다음날 시가에 항상 청산하는 단타형이에요.",
  vote: "MA·MACD·돈치안 3개 추세 신호를 투표시켜 과반이 동의할 때만 매매해요. 단독 전략보다 가짜 신호가 줄어요.",
  portfolio: "성격이 반대인 전략들에 자본을 나눠 동시에 운용해요. 한쪽이 부진해도 다른 쪽이 메꿔 낙폭이 줄어요.",
}

/** 자동 프리셋이 뒤에서 어떤 격자를 훑는지 알려주는 안내문 (backtest.STRATEGY_PARAM_GRIDS 와 대응).
 * "직접 설정" 없이도 뭘 근거로 이 파라미터가 나왔는지 보여주기 위한 문구. */
export const STRATEGY_OPTIMIZE_HINT: Record<Strategy, string> = {
  ma: "단기 MA(3~13) × 장기 MA(15~60) 조합을 탐색해요.",
  ibs: "매수 임계값(0.1~0.3) × 매도 임계값(0.7~0.9) 조합을 탐색해요.",
  vbo: "돌파 계수 k(0.3~0.8)를 탐색해요.",
  combo: "RSI 매수 임계값(5~20) × RSI 매도 임계값(60~80) 조합을 탐색해요 (나머지 파라미터는 기본값 고정).",
  vote: "필요 투표 수(1~3)를 탐색해요 (MA·MACD·돈치안 세부 기간은 기본값 고정).",
  portfolio: "combo 비중을 0.2~0.8 사이에서 탐색하고 vote 비중은 1-combo 로 맞춰요.",
}

// 자동 프리셋 파이프라인 공용 상수 — "쉬운 모드"가 이미 검증한 기본값을 그대로 쓴다.
/** 롤링 구간 탐색(/api/optimize-robust)에 쓰는 캔들 개수 — 여러 구간을 자르려면 넉넉해야 함. */
export const ROBUST_COUNT = 1000
/** 최종 백테스트/신호확인에 쓰는 캔들 개수. */
export const DEFAULT_COUNT = 400

/** /api/optimize-robust 가 돌려주는 ranked[0] 항목(전략별로 키가 다름)을
 * /api/backtest, /api/signal 이 기대하는 쿼리 파라미터명으로 바꾼다.
 * (예: ma 는 short_window/long_window → short/long, portfolio 는
 * combo_weight/vote_weight → allocations="combo:X,vote:Y" 문자열) */
export function mapRobustParamsToApiParams(
  strategy: Strategy,
  params: Record<string, unknown>,
): Record<string, unknown> {
  switch (strategy) {
    case "ma":
      return { short: params.short_window, long: params.long_window }
    case "ibs":
      return { ibs_buy: params.buy_threshold, ibs_sell: params.sell_threshold }
    case "vbo":
      return { k: params.k }
    case "combo":
      return { rsi_buy: params.rsi_buy, rsi_sell: params.rsi_sell }
    case "vote":
      return { min_votes: params.min_votes }
    case "portfolio":
      return { allocations: `combo:${params.combo_weight},vote:${params.vote_weight}` }
  }
}

/** /api/optimize-robust-grid 의 axes(파라미터명)를 히트맵 축 레이블로 보여줄 때 쓰는
 * 한국어 이름 — 없으면 파라미터명을 그대로 보여준다. */
export const PARAM_LABEL: Record<string, string> = {
  short_window: "단기 MA",
  long_window: "장기 MA",
  buy_threshold: "매수 임계값",
  sell_threshold: "매도 임계값",
  k: "돌파 계수 k",
  rsi_buy: "RSI 매수",
  rsi_sell: "RSI 매도",
  min_votes: "필요 투표 수",
}

/** 자동으로 고른 파라미터를 사람이 읽을 한 줄 설명으로 바꾼다 — 숫자 입력 화면 대신
 * 결과 카드에 "왜 이 값인지"를 보여주는 용도. */
export function describeRobustParams(strategy: Strategy, params: Record<string, unknown>): string {
  switch (strategy) {
    case "ma":
      return `단기 ${params.short_window}일 / 장기 ${params.long_window}일`
    case "ibs":
      return `매수 임계값 ${params.buy_threshold} / 매도 임계값 ${params.sell_threshold}`
    case "vbo":
      return `돌파 계수 k = ${params.k}`
    case "combo":
      return `RSI 매수 임계값 ${params.rsi_buy} / RSI 매도 임계값 ${params.rsi_sell}`
    case "vote":
      return `필요 투표 수 ${params.min_votes}`
    case "portfolio":
      return `콤보 비중 ${params.combo_weight} / 투표 비중 ${params.vote_weight}`
  }
}
