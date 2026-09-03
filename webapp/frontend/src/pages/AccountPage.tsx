import { useEffect } from "react"
import { api } from "../api"
import { AccountHistoryChart } from "../components/AccountHistoryChart"
import { Num, PctTick } from "../components/PctTick"
import { useAsync } from "../useAsync"
import type { CurrencyAmount, HoldingItem, Strategy, StudyHandoff } from "../types"

/** 토스 API는 숫자를 문자열로 내려준다 — 렌더링 전에 항상 이걸 거친다. */
function toNum(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined || v === "") return null
  const n = Number(v)
  return Number.isNaN(n) ? null : n
}

/** 수량처럼 소수점 자리수가 들쭉날쭉한 값(예: 미국 소수점 매매 "0.001445")을 위한 포맷. */
function fmtQty(v: string | number | null | undefined): string {
  const n = toNum(v)
  if (n === null) return "—"
  return n.toLocaleString("ko-KR", { maximumFractionDigits: 6 })
}

function fmtCurrencyAmount(a: CurrencyAmount | undefined): string {
  if (!a) return "—"
  const krw = toNum(a.krw)
  const usd = toNum(a.usd)
  const parts: string[] = []
  if (krw) parts.push(`${krw.toLocaleString("ko-KR")}원`)
  if (usd) parts.push(`$${usd.toLocaleString("ko-KR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)
  return parts.length > 0 ? parts.join(" · ") : "0"
}

/** 손익률 기준 위험/상태 배지 — 표를 장부가 아니라 "한눈에 보이는 신호"로 만들기 위한 임계값(재량). */
function riskBadge(rate: number | null): { cls: string; label: string } | null {
  if (rate === null) return null
  if (rate <= -0.15) return { cls: "badge fall", label: "손실 큼" }
  if (rate >= 0.15) return { cls: "badge rise", label: "수익 중" }
  if (Math.abs(rate) <= 0.02) return { cls: "badge neutral", label: "평단 근처" }
  return null
}

/** 보유 현황을 규칙 기반으로 요약한 진단 문장 목록 — 새 API 호출 없이 이미 로드된 데이터만 사용. */
function buildDiagnosis(items: HoldingItem[], buyingPower: { KRW: number; USD: number } | undefined, marketValue: CurrencyAmount | undefined): string[] {
  if (items.length === 0) return []

  const notes: string[] = []

  const lossItems = items.filter((it) => (toNum(it.profitLoss?.rate) ?? 0) < 0)
  const bigLossItems = items.filter((it) => (toNum(it.profitLoss?.rate) ?? 0) <= -0.15)
  if (bigLossItems.length > 0) {
    notes.push(
      `보유 종목 중 ${bigLossItems.length}개가 -15% 이상 손실 중이에요. 새 매수보다 손실 종목의 위험도를 먼저 확인하는 편이 좋아요.`
    )
  } else if (lossItems.length > 0) {
    notes.push("보유 종목 중 손실 종목이 있어요. 새 매수보다 기존 보유 종목의 위험도를 먼저 확인하는 편이 좋아요.")
  }

  // 통화가 섞여 있을 수 있어 원화/달러 각각 "현금 ÷ 평가금액" 비율로 판단한다.
  const mvKrw = toNum(marketValue?.krw) ?? 0
  const mvUsd = toNum(marketValue?.usd) ?? 0
  const cashKrw = buyingPower?.KRW ?? 0
  const cashUsd = buyingPower?.USD ?? 0
  const ratio = mvKrw > 0 ? cashKrw / mvKrw : mvUsd > 0 ? cashUsd / mvUsd : null
  if (ratio !== null && ratio < 0.1) {
    notes.push("현금(매수가능금액)이 평가금액 대비 적은 편이에요. 급할 때 대응할 여력을 남겨두는 게 좋아요.")
  }

  if (notes.length === 0) {
    notes.push("보유 종목이 대체로 수익권이고 현금 여유도 있어요. 지금 흐름을 유지해도 좋아요.")
  }

  return notes
}

export function AccountPage({
  onOpenEasy,
  onStudy,
}: {
  onOpenEasy: (symbol: string) => void
  onStudy: (target: Strategy, handoff: StudyHandoff) => void
}) {
  const holdings = useAsync(api.holdings)
  const buyingPower = useAsync(api.buyingPower)
  const history = useAsync(api.accountHistory)
  const taxSummary = useAsync(api.taxSummary)

  const refresh = () => {
    holdings.run(undefined)
    buyingPower.run()
    taxSummary.run()
    // 스냅샷 기록은 화면을 막으면 안 되는 부가 동작 — 실패해도 조용히 무시하고,
    // 성공/실패와 무관하게 최신 히스토리를 다시 불러온다.
    api.recordAccountSnapshot()
      .catch(() => {})
      .finally(() => history.run())
  }

  useEffect(() => {
    refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const items = holdings.data?.items ?? []
  const anyLoading = holdings.loading || buyingPower.loading
  const anyError = holdings.error || buyingPower.error
  const diagnosis = buildDiagnosis(items, buyingPower.data ?? undefined, holdings.data?.marketValue?.amount)

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">내 계좌</span>
          <h1>계좌 현황</h1>
          <div className="page-sub">.env 의 TOSS_ACCOUNT_SEQ 계좌 기준 실시간 조회예요.</div>
        </div>
        <button className="btn btn-secondary" onClick={refresh} disabled={anyLoading}>
          {anyLoading ? <span className="spinner" /> : "새로고침"}
        </button>
      </div>

      {anyError && <div className="error-box">{anyError}</div>}

      <div className="surface-note" style={{ marginBottom: 16 }}>
        <span className="surface-note-dot" />
        <span>계좌 현황은 조회 전용입니다. 이 화면에서 주문은 생성되지 않습니다.</span>
      </div>

      {diagnosis.length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-title">
            <span>계좌 진단</span>
          </div>
          {diagnosis.map((note, i) => (
            <div className="surface-note" key={i} style={i > 0 ? { marginTop: 8 } : undefined}>
              <span className="surface-note-dot" />
              <span>{note}</span>
            </div>
          ))}
        </div>
      )}

      <div className="stat-grid">
        <div className="stat">
          <div className="stat-label">매수가능금액 (KRW)</div>
          <div className="stat-value">
            <Num value={buyingPower.data?.KRW} digits={0} />원
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">매수가능금액 (USD)</div>
          <div className="stat-value">
            $<Num value={buyingPower.data?.USD} digits={2} />
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">평가금액</div>
          <div className="stat-value" style={{ fontSize: 16 }}>
            {fmtCurrencyAmount(holdings.data?.marketValue?.amount)}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">평가손익</div>
          <div className="stat-value">
            <PctTick value={toNum(holdings.data?.profitLoss?.rate) !== null ? toNum(holdings.data?.profitLoss?.rate)! * 100 : null} />
          </div>
          {holdings.data?.profitLoss?.amount && (
            <div className="hint" style={{ marginTop: 4 }}>
              {fmtCurrencyAmount(holdings.data.profitLoss.amount)}
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>손익 추이</span>
        </div>
        <AccountHistoryChart items={history.data?.items ?? []} />
      </div>

      <div className="card">
        <div className="card-title">
          <span>보유 종목</span>
          <span className="hint">{items.length}개</span>
        </div>
        {items.length === 0 ? (
          <div className="empty">{holdings.loading ? "불러오는 중..." : "보유 종목이 없어요."}</div>
        ) : (
          <div className="table-wrap mobile-cards">
            <table>
              <thead>
                <tr>
                  <th>종목</th>
                  <th>종목명</th>
                  <th>수량</th>
                  <th>현재가</th>
                  <th>평단가</th>
                  <th>손익률</th>
                  <th>액션</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => {
                  const rate = toNum(it.profitLoss?.rate)
                  const badge = riskBadge(rate)
                  return (
                    <tr key={it.symbol}>
                      <td className="mono" data-label="종목">
                        {it.symbol}
                      </td>
                      <td data-label="종목명">{it.name ?? "-"}</td>
                      <td className="num" data-label="수량">
                        {fmtQty(it.quantity)}
                      </td>
                      <td data-label="현재가">
                        <Num value={toNum(it.lastPrice)} digits={2} />
                      </td>
                      <td data-label="평단가">
                        <Num value={toNum(it.averagePurchasePrice)} digits={2} />
                      </td>
                      <td data-label="손익률">
                        <div className="inline-cluster">
                          <PctTick value={rate !== null ? rate * 100 : null} />
                          {badge && <span className={badge.cls}>{badge.label}</span>}
                        </div>
                      </td>
                      <td data-label="액션">
                        <div className="inline-cluster">
                          <button className="btn btn-secondary" onClick={() => onOpenEasy(it.symbol)}>
                            쉬운 모드 보기
                          </button>
                          <button
                            className="btn btn-secondary"
                            onClick={() => onStudy("ma", { symbol: it.symbol, section: "signal" })}
                          >
                            신호 확인
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title">
          <span>절세 참고</span>
          <span className="hint">미실현 손익 기준 · 참고용</span>
        </div>
        {taxSummary.error && <div className="error-box">{taxSummary.error}</div>}
        {!taxSummary.error && (taxSummary.data?.items.length ?? 0) === 0 ? (
          <div className="empty">{taxSummary.loading ? "불러오는 중..." : "보유 종목이 없어요."}</div>
        ) : (
          <>
            <div className="table-wrap mobile-cards">
              <table>
                <thead>
                  <tr>
                    <th>종목</th>
                    <th>종목명</th>
                    <th>통화</th>
                    <th>미실현손익(원화 환산)</th>
                    <th>안내</th>
                  </tr>
                </thead>
                <tbody>
                  {(taxSummary.data?.items ?? []).map((it) => (
                    <tr key={it.symbol}>
                      <td className="mono" data-label="종목">
                        {it.symbol}
                      </td>
                      <td data-label="종목명">{it.name ?? "-"}</td>
                      <td data-label="통화">{it.currency}</td>
                      <td data-label="미실현손익(원화 환산)">
                        {it.unrealized_gain_krw !== null ? (
                          <Num value={it.unrealized_gain_krw} digits={0} />
                        ) : (
                          "—"
                        )}
                        {it.unrealized_gain_krw !== null ? "원" : ""}
                      </td>
                      <td data-label="안내" style={{ maxWidth: 360 }}>
                        {it.tax_hint?.recommendation ?? "환율 조회 실패로 계산할 수 없어요."}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {taxSummary.data?.note && (
              <div className="surface-note" style={{ marginTop: 12 }}>
                <span className="surface-note-dot" />
                <span>{taxSummary.data.note}</span>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
