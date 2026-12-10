import { useEffect, useState, type FormEvent } from 'react'
import { api, messageOf } from '../api.ts'
import { useAuth } from '../useAuth.ts'
import { ErrorNote, Loading } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { useNow } from '../useNow.ts'
import { euro, formatDateTime } from '../format.ts'
import { go } from '../router.ts'
import type { Movie, Order, Screening, SeatMap, SeatState } from '../types.ts'

// Other people's holds and purchases show up within this long.
const REFRESH_MS = 3000

const STATE_LABEL: Record<SeatState, string> = {
  free: 'Free',
  yours: 'Held by you',
  held: 'Held by someone else',
  sold: 'Sold',
}

export function SeatsPage({ screeningId }: { screeningId: string }) {
  const { user } = useAuth()
  const seats = useLoad(() => api<SeatMap>(`/screenings/${screeningId}/seats`), [screeningId, user?.id])
  const info = useLoad(async () => {
    const screening = await api<Screening>(`/screenings/${screeningId}`)
    return { screening, movie: await api<Movie>(`/movies/${screening.movie_id}`) }
  }, [screeningId])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const now = useNow()

  const { reload } = seats
  useEffect(() => {
    const timer = setInterval(() => void reload(), REFRESH_MS)
    return () => clearInterval(timer)
  }, [reload])

  async function toggle(seat: string, state: SeatState) {
    if (!user) return go('/login')
    setError(null)
    setBusy(true)
    try {
      if (state === 'yours') {
        await api(`/screenings/${screeningId}/holds/${seat}`, { method: 'DELETE' })
      } else {
        await api(`/screenings/${screeningId}/holds`, { method: 'POST', body: { seat } })
      }
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setBusy(false)
      await reload()
    }
  }

  if (seats.error && !seats.data) return <ErrorNote>{seats.error}</ErrorNote>
  if (!seats.data) return <Loading when />
  const map = seats.data
  const prices = new Map(map.rows.flatMap((r) => r.seats.map((s) => [s.id, Number(s.price)] as const)))
  const held = map.your_holds.map((h) => h.seat)
  const cancelled = info.data?.screening.status === 'cancelled'
  const started = Date.parse(map.starts_at) <= now
  const closed = cancelled || started

  return (
    <section>
      <h1>{info.data ? <a href={`#/movies/${info.data.movie.id}`}>{info.data.movie.title}</a> : 'Choose seats'}</h1>
      <p className="muted">
        {formatDateTime(map.starts_at)} · {map.hall_name}
        {info.data && ` · ${info.data.screening.format} · ${info.data.screening.language}`}
      </p>
      {cancelled && <ErrorNote>This screening was cancelled.</ErrorNote>}
      {started && !cancelled && <p className="note">This screening has started, so tickets are no longer sold.</p>}
      {!user && (
        <p className="note">
          <a href="#/login">Log in</a> to hold seats and buy tickets.
        </p>
      )}

      <div className="screen" aria-hidden="true">
        Screen
      </div>
      <div className="seat-map" aria-busy={busy}>
        {map.rows.map((row) => (
          <div key={row.row} className="seat-row">
            <span className="row-name">{row.row}</span>
            {row.seats.map((seat) => (
              <button
                key={seat.id}
                type="button"
                className={`seat seat-${seat.state} seat-type-${seat.type}`}
                disabled={busy || closed || seat.state === 'sold' || seat.state === 'held'}
                onClick={() => toggle(seat.id, seat.state)}
                aria-label={`Seat ${seat.id}, ${seat.type}, ${euro(seat.price)}: ${STATE_LABEL[seat.state]}`}
                title={`${seat.id} · ${seat.type} · ${euro(seat.price)} · ${STATE_LABEL[seat.state]}`}
              >
                {seat.number}
              </button>
            ))}
          </div>
        ))}
      </div>
      <ul className="legend">
        {(['free', 'yours', 'held', 'sold'] as SeatState[]).map((state) => (
          <li key={state}>
            <span className={`seat seat-${state} legend-seat`} aria-hidden="true" /> {STATE_LABEL[state]}
          </li>
        ))}
        <li>
          <span className="seat seat-free seat-type-vip legend-seat" aria-hidden="true" /> VIP
        </li>
        <li>
          <span className="seat seat-free seat-type-wheelchair legend-seat" aria-hidden="true" /> Wheelchair
        </li>
      </ul>
      <ErrorNote>{error}</ErrorNote>

      {held.length > 0 && (
        <Checkout
          screeningId={screeningId}
          seats={held}
          subtotal={held.reduce((sum, seat) => sum + (prices.get(seat) ?? 0), 0)}
          expiresIn={Math.min(...map.your_holds.map((h) => h.expires_in))}
        />
      )}
    </section>
  )
}

function Checkout({
  screeningId,
  seats,
  subtotal,
  expiresIn,
}: {
  screeningId: string
  seats: string[]
  subtotal: number
  expiresIn: number
}) {
  const [promoCode, setPromoCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [paying, setPaying] = useState(false)

  async function pay(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setPaying(true)
    try {
      await api<Order>('/orders', {
        method: 'POST',
        body: { screening_id: screeningId, seats, promo_code: promoCode.trim() || undefined },
      })
      go('/orders')
    } catch (e) {
      setError(messageOf(e))
      setPaying(false)
    }
  }

  return (
    <form className="card checkout" onSubmit={pay}>
      <h2>Your seats: {seats.join(', ')}</h2>
      <p>
        {euro(subtotal)} before any discount ·{' '}
        <span className="muted">
          held for {Math.floor(expiresIn / 60)}:{String(expiresIn % 60).padStart(2, '0')} more
        </span>
      </p>
      <label>
        Promo code
        <input value={promoCode} onChange={(e) => setPromoCode(e.target.value)} placeholder="WELCOME10" />
      </label>
      <ErrorNote>{error}</ErrorNote>
      <button type="submit" disabled={paying}>
        {paying ? 'Paying…' : `Buy ${seats.length} ${seats.length === 1 ? 'ticket' : 'tickets'}`}
      </button>
      <p className="muted">Payment is simulated: the order is paid as soon as it's saved.</p>
    </form>
  )
}
