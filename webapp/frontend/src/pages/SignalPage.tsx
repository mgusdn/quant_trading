import { useState } from "react"
import { api } from "../api"
import { Field } from "../components/Field"
import { Num } from "../components/PctTick"
import { PriceChart } from "../components/PriceChart"
import { SymbolPicker } from "../components/SymbolPicker"
import { useAsync } from "../useAsync"

const SIGNAL_LABEL: Record<string, string> = { BUY: "매수 신호", SELL: "매도 신호", HOLD: "관망" }

export function SignalPage() {
  const [symbol, setSymbol] = useState("005930")
  const [short, setShort] = useState(5)
  const [long, setLong] = useState(20)

  const signalCall = useAsync(api.signal)
  const previewCall = useAsync(api.previewOrder)

  const sig = signalCall.data?.signal
  const badgeClass = sig === "BUY" ? "rise" : sig === "SELL" ? "fall" : "accent"

  return (
    <div className="page-enter">
      <div className="page-header">
        <div>
          <span className="eyebrow">Strategy Lab</span>
          <h1>신호 확인</h1>
          <div className="page-sub">
            지금 시점의 MA 크로스 신호만 확인해요 — 주문은 나가지 않아요. 실제 매매는 CLI(<code>trade ... --live</code>)에서만 해요.
          </div>
        </div>
      </div>

      <div className="card">
        <div className="field-grid">
          <Field label="종목 코드" hint="6자리 숫자면 국내(예: 005930), 영문 티커면 미국 종목(예: AAPL)이에요.">
            <SymbolPicker value={symbol} onChange={setSymbol} />
          </Field>
          <Field label="단기 MA" hint="짧은 이동평균 기간(기본 5). 값이 작을수록 신호는 빨라지지만 가짜 신호도 늘어요.">
            <input type="number" value={short} onChange={(e) => setShort(Number(e.target.value))} />
          </Field>
          <Field label="장기 MA" hint="긴 이동평균 기간(기본 20). 값이 클수록 추세 판단은 신중해지지만 신호가 늦게 떠요.">
            <input type="number" value={long} onChange={(e) => setLong(Number(e.target.value))} />
          </Field>
        </div>
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button
            className="btn"
            onClick={() => signalCall.run(symbol, short, long)}
            disabled={signalCall.loading || !symbol}
          >
            {signalCall.loading ? <span className="spinner" /> : "신호 확인"}
          </button>
          {signalCall.error && <span className="error-box">{signalCall.error}</span>}
        </div>
      </div>

      {signalCall.data && (
        <div className="card">
          <div className="card-title">
            <span>
              {signalCall.data.symbol} · MA({signalCall.data.short},{signalCall.data.long})
            </span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
            <span className={`badge ${badgeClass}`} style={{ fontSize: 13, padding: "6px 14px" }}>
              {SIGNAL_LABEL[sig ?? "HOLD"]}
            </span>
            {sig !== "HOLD" && (
              <button
                className="btn btn-secondary"
                onClick={() => previewCall.run(symbol, sig as "BUY" | "SELL")}
                disabled={previewCall.loading}
              >
                {previewCall.loading ? <span className="spinner" /> : `${sig === "BUY" ? "매수" : "매도"} 미리보기`}
              </button>
            )}
          </div>

          <hr className="divider" />
          <PriceChart
            dates={signalCall.data.dates}
            closes={signalCall.data.closes}
            shortMa={signalCall.data.short_ma}
            longMa={signalCall.data.long_ma}
            shortLabel={`MA${signalCall.data.short}`}
            longLabel={`MA${signalCall.data.long}`}
          />

          {previewCall.error && (
            <div className="error-box" style={{ marginTop: 14 }}>
              {previewCall.error}
            </div>
          )}

          {previewCall.data && (
            <div className="stat-grid" style={{ marginTop: 16 }}>
              <div className="stat">
                <div className="stat-label">주문 유형</div>
                <div className="stat-value" style={{ fontSize: 14 }}>
                  {previewCall.data.note}
                </div>
              </div>
              {previewCall.data.quantity !== null && (
                <div className="stat">
                  <div className="stat-label">수량</div>
                  <div className="stat-value">
                    <Num value={previewCall.data.quantity} digits={0} />주
                  </div>
                </div>
              )}
              {previewCall.data.buying_power !== null && (
                <div className="stat">
                  <div className="stat-label">매수가능금액</div>
                  <div className="stat-value">
                    <Num value={previewCall.data.buying_power} digits={0} />{" "}
                    {previewCall.data.buying_power_currency}
                  </div>
                </div>
              )}
              {previewCall.data.estimated_cost !== null && (
                <div className="stat">
                  <div className="stat-label">예상 금액</div>
                  <div className="stat-value">
                    <Num value={previewCall.data.estimated_cost} digits={0} />
                  </div>
                </div>
              )}
            </div>
          )}

          <hr className="divider" />
          <div className="hint">
            💡 이 화면은 미리보기까지만 지원해요. 실제로 주문을 넣으려면 터미널에서{" "}
            <code>python main.py trade {symbol} {sig === "SELL" ? "sell" : "buy"} --live</code> 를 실행하세요.
          </div>
        </div>
      )}
    </div>
  )
}
