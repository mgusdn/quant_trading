import { useEffect } from "react"
import { api } from "../api"
import { AccountHistoryChart } from "../components/AccountHistoryChart"
import { Num, PctTick } from "../components/PctTick"
import { useAsync } from "../useAsync"
import type { CurrencyAmount } from "../types"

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

export function AccountPage() {
  const holdings = useAsync(api.holdings)
  const buyingPower = useAsync(api.buyingPower)
  const history = useAsync(api.accountHistory)

  const refresh = () => {
    holdings.run(undefined)
    buyingPower.run()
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

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Account Desk</span>
          <h1>계좌 현황</h1>
          <div className="page-sub">.env 의 TOSS_ACCOUNT_SEQ 계좌 기준 실시간 조회예요.</div>
        </div>
        <button className="btn btn-secondary" onClick={refresh} disabled={anyLoading}>
          {anyLoading ? <span className="spinner" /> : "새로고침"}
        </button>
      </div>

      {anyError && <div className="error-box">{anyError}</div>}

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
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>종목</th>
                  <th>종목명</th>
                  <th>수량</th>
                  <th>현재가</th>
                  <th>평단가</th>
                  <th>손익률</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => {
                  const rate = toNum(it.profitLoss?.rate)
                  return (
                    <tr key={it.symbol}>
                      <td className="mono">{it.symbol}</td>
                      <td>{it.name ?? "-"}</td>
                      <td className="num">{fmtQty(it.quantity)}</td>
                      <td>
                        <Num value={toNum(it.lastPrice)} digits={2} />
                      </td>
                      <td>
                        <Num value={toNum(it.averagePurchasePrice)} digits={2} />
                      </td>
                      <td>
                        <PctTick value={rate !== null ? rate * 100 : null} />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
