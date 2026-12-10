import { useCallback, useEffect, useRef, useState } from 'react'
import { messageOf } from './api.ts'

type Loaded<T> = {
  data: T | undefined
  error: string | null
  /** True until the data for the current `deps` has arrived. Earlier data stays meanwhile. */
  loading: boolean
  reload: () => Promise<void>
}

type State<T> = { key: string | null; data?: T; error: string | null }

/** Load data on mount and whenever `deps` change. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]): Loaded<T> {
  const key = JSON.stringify(deps)
  const [state, setState] = useState<State<T>>({ key: null, error: null })
  const latest = useRef(0)
  const loader = useRef(load)
  const currentKey = useRef(key)

  // Always call the newest `load` (it closes over the current props). Declared before the
  // effect below, so it has run by the time that one loads.
  useEffect(() => {
    loader.current = load
    currentKey.current = key
  })

  const run = useCallback(async () => {
    const call = ++latest.current // answers to requests that were superseded are ignored
    const forKey = currentKey.current
    try {
      const data = await loader.current()
      if (call === latest.current) setState({ key: forKey, data, error: null })
    } catch (e) {
      if (call === latest.current) setState((s) => ({ key: forKey, data: s.data, error: messageOf(e) }))
    }
  }, [])

  useEffect(() => {
    void run()
  }, [run, key])

  return { data: state.data, error: state.error, loading: state.key !== key, reload: run }
}
