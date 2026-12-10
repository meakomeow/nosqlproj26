import type { ReactNode } from 'react'

export function ErrorNote({ children }: { children: ReactNode }) {
  return children ? (
    <p className="note note-error" role="alert">
      {children}
    </p>
  ) : null
}

export function SuccessNote({ children }: { children: ReactNode }) {
  return children ? (
    <p className="note note-success" role="status">
      {children}
    </p>
  ) : null
}

/** Shows whether a response came from the Redis cache: handy for the demo. */
export function CacheBadge({ cached }: { cached: boolean | undefined }) {
  if (cached === undefined) return null
  return (
    <span className={`badge ${cached ? 'badge-hit' : 'badge-miss'}`} title="X-Cache header of the response">
      {cached ? 'Redis cache: hit' : 'Redis cache: miss'}
    </span>
  )
}

export function Loading({ when }: { when: boolean }) {
  return when ? <p className="muted">Loading…</p> : null
}
