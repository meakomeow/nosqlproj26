import { useEffect, useState } from 'react'

/** The current time in milliseconds, updated every `everyMs`, so a page notices a screening starting. */
export function useNow(everyMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), everyMs)
    return () => clearInterval(timer)
  }, [everyMs])
  return now
}
