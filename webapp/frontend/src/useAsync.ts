import { useCallback, useState } from "react"
import { ApiError } from "./api"

interface AsyncState<T> {
  data: T | null
  error: string | null
  loading: boolean
}

/** 버튼 클릭 등으로 수동 트리거하는 비동기 호출을 위한 작은 상태 훅. */
export function useAsync<T, A extends unknown[]>(fn: (...args: A) => Promise<T>) {
  const [state, setState] = useState<AsyncState<T>>({ data: null, error: null, loading: false })

  const run = useCallback(
    async (...args: A) => {
      setState((s) => ({ ...s, loading: true, error: null }))
      try {
        const data = await fn(...args)
        setState({ data, error: null, loading: false })
        return data
      } catch (e) {
        const message = e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e)
        setState((s) => ({ ...s, error: message, loading: false }))
        return null
      }
    },
    [fn],
  )

  return { ...state, run }
}
