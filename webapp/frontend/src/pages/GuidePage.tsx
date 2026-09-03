import { useEffect, useState } from "react"
import { api } from "../api"

const STEPS: string[] = [
  "관심 종목에서 회사 이름을 검색해 담아보세요.",
  "쉬운 모드에서 종목을 선택하고 결과를 확인하세요.",
  "오늘 판단이 관망 / 매수 후보 / 매도 검토 중 무엇인지 확인하세요.",
  "궁금하면 전략 상세에서 근거(백테스트 결과)를 살펴보세요.",
  "실제 주문은 웹에서 나가지 않아요 — 터미널에서 별도로 확인한 뒤 직접 실행하세요.",
]

const SECTIONS: { title: string; body: string }[] = [
  {
    title: "전략 페이지 (MA 크로스 / IBS 평균회귀 / 추세추종 콤보 / 변동성 돌파 / 투표 앙상블 / 포트폴리오)",
    body: "사이드바의 전략 6개는 각자 페이지가 있어요. 종목 코드를 한 번 입력하면 백테스트·신호 확인 " +
      "두 탭에서 같은 종목으로 이어서 볼 수 있어요.",
  },
  {
    title: "└ 백테스트",
    body: "버튼 하나로 최근 여러 구간에서 성적이 가장 좋았던 파라미터를 자동으로 찾아 바로 돌려요. " +
      "\"롤링 구간 일관성\"으로 우연히 잘 맞은 값인지도 확인할 수 있어요. 숫자를 직접 만지고 싶으면 " +
      "\"직접 설정(고급)\"을 열면 돼요.",
  },
  {
    title: "└ 신호 확인",
    body: "지금 이 전략 기준으로 매수/매도/관망 중 어떤 신호인지 보여줘요. 실제 주문은 나가지 않는 " +
      "미리보기라서 \"오늘 액션이 필요한지\" 감을 잡는 용도예요.",
  },
  {
    title: "계좌 현황",
    body: "백테스트가 아니라 실제 계좌의 보유 종목·평가손익·매수가능금액을 그대로 보여줘요.",
  },
  {
    title: "관심 종목",
    body: "종목 코드를 몰라도 회사 이름으로 검색해 담아둘 수 있어요. 여기서 확인한 심볼을 다른 탭의 " +
      "\"종목 코드\" 입력에 그대로 써먹으면 돼요.",
  },
]

const TERMS: { term: string; desc: string }[] = [
  { term: "백테스트", desc: "과거 데이터로 미리 실험" },
  { term: "바이앤홀드", desc: "사서 계속 보유" },
  { term: "총수익률", desc: "전체 기간 수익" },
  { term: "CAGR", desc: "1년 기준 평균 수익" },
  { term: "MDD / 최대낙폭", desc: "중간에 가장 크게 떨어진 폭" },
  { term: "샤프비율", desc: "수익 대비 흔들림 점수" },
  { term: "손익비 / PF", desc: "이길 때 번 돈과 질 때 잃은 돈의 비율" },
  { term: "캔들", desc: "하루/1분 단위 가격 기록" },
  { term: "MA", desc: "평균 가격선" },
  { term: "IBS", desc: "하루 중 종가 위치" },
  { term: "VBO", desc: "가격이 강하게 뚫고 올라갈 때 사는 전략" },
  { term: "레짐", desc: "시장 전체 분위기" },
  { term: "슬리피지", desc: "예상가와 실제 체결가 차이" },
  { term: "bp", desc: "0.01% 단위" },
  { term: "파라미터", desc: "사고팔기 기준값" },
]

export function GuidePage() {
  const [telegramConfigured, setTelegramConfigured] = useState<boolean | null>(null)

  useEffect(() => {
    api.telegramStatus()
      .then((r) => setTelegramConfigured(r.configured))
      .catch(() => setTelegramConfigured(null))
  }, [])

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">가이드</span>
          <h1>사용법</h1>
          <div className="page-sub">각 탭에서 무엇을 확인할 수 있고, 어떤 판단에 도움이 되는지 정리했어요.</div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">처음이라면 이렇게 보세요</div>
        <ol style={{ listStyle: "none", padding: 0, margin: "14px 0 0", display: "flex", flexDirection: "column", gap: 14 }}>
          {STEPS.map((text, i) => (
            <li key={text} style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
              <span
                style={{
                  flex: "0 0 auto",
                  width: 24,
                  height: 24,
                  borderRadius: "50%",
                  background: "var(--accent-dim)",
                  color: "var(--accent)",
                  fontSize: 12,
                  fontWeight: 800,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                }}
              >
                {i + 1}
              </span>
              <span className="hint" style={{ marginTop: 3 }}>{text}</span>
            </li>
          ))}
        </ol>
      </div>

      <div className="card">
        {SECTIONS.map((s, i) => (
          <div key={s.title}>
            {i > 0 && <hr className="divider" />}
            <div className="card-title">{s.title}</div>
            <p className="hint" style={{ marginTop: 4 }}>{s.body}</p>
          </div>
        ))}
        {telegramConfigured !== null && (
          <>
            <hr className="divider" />
            <div className="card-title">텔레그램 알림 (CLI 전용)</div>
            <p className="hint" style={{ marginTop: 4 }}>
              {telegramConfigured
                ? "📱 텔레그램 알림: 설정됨 — CLI에서 signal --telegram, trade --live --telegram-confirm " +
                  "옵션으로 알림을 받을 수 있어요."
                : "텔레그램 알림이 아직 설정 안 됐어요. .env에 TOSS_TELEGRAM_BOT_TOKEN / " +
                  "TOSS_TELEGRAM_CHAT_ID를 추가하면 CLI에서 --telegram 플래그로 알림을 받을 수 있어요."}
            </p>
          </>
        )}
      </div>

      <div className="card">
        <div className="card-title">용어 짧게 보기</div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "8px 24px", marginTop: 10 }}>
          {TERMS.map((t) => (
            <div key={t.term} className="term-note" style={{ marginTop: 0 }}>
              <strong style={{ color: "var(--text)" }}>{t.term}</strong> — {t.desc}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
