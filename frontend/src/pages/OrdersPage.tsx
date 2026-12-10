import QRCode from 'qrcode'
import { useEffect, useState } from 'react'
import { api, messageOf } from '../api.ts'
import { ErrorNote, Loading } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { euro, formatDateTime } from '../format.ts'
import type { Movie, Order, Screening } from '../types.ts'

type Show = { title: string }

export function OrdersPage() {
  const orders = useLoad(() => api<Order[]>('/orders'), [])
  const [shows, setShows] = useState<Record<string, Show>>({})
  const [error, setError] = useState<string | null>(null)

  // Orders know their screening; look up the movie title once per screening.
  useEffect(() => {
    const missing = [...new Set(orders.data?.map((o) => o.screening_id))].filter((id) => !(id in shows))
    if (missing.length === 0) return
    void Promise.all(
      missing.map(async (id) => {
        const screening = await api<Screening>(`/screenings/${id}`)
        const movie = await api<Movie>(`/movies/${screening.movie_id}`)
        return [id, { title: movie.title }] as const
      }),
    )
      .then((found) => setShows((known) => ({ ...known, ...Object.fromEntries(found) })))
      .catch(() => undefined)
  }, [orders.data, shows])

  async function refund(order: Order) {
    if (!confirm('Cancel this order and get a refund? The seats become free for others.')) return
    setError(null)
    try {
      await api(`/orders/${order.id}/refund`, { method: 'POST' })
      await orders.reload()
    } catch (e) {
      setError(messageOf(e))
    }
  }

  return (
    <section>
      <h1>My orders</h1>
      <ErrorNote>{orders.error ?? error}</ErrorNote>
      <Loading when={orders.loading && !orders.data} />
      {orders.data?.length === 0 && (
        <p className="muted">
          No orders yet. Pick a screening on the <a href="#/">schedule</a>.
        </p>
      )}
      {orders.data?.map((order) => {
        const refundable = order.status === 'paid' && new Date(order.refundable_until) > new Date()
        return (
          <article key={order.id} className={`card order order-${order.status}`}>
            <div className="title-row">
              <h2>{shows[order.screening_id]?.title ?? 'Screening'}</h2>
              <span className={`badge ${order.status === 'paid' ? 'badge-hit' : 'badge-miss'}`}>{order.status}</span>
            </div>
            <p className="muted">
              {formatDateTime(order.screening_starts_at)} · {euro(order.total)}
              {order.promo_code && ` · ${order.promo_code} (−${order.discount_percent}%)`}
            </p>
            {order.status === 'paid' && (
              <div className="tickets">
                {order.tickets.map((t) => (
                  <figure key={t.code} className="ticket">
                    <QrImage text={t.code} />
                    <figcaption>
                      <strong>Seat {t.seat}</strong> · {t.seat_type} · {euro(t.price)}
                      <br />
                      <code>{t.code}</code>
                      {t.scanned_at && <span className="muted"> · scanned {formatDateTime(t.scanned_at)}</span>}
                    </figcaption>
                  </figure>
                ))}
              </div>
            )}
            {refundable && (
              <button type="button" className="secondary" onClick={() => refund(order)}>
                Cancel and refund (until {formatDateTime(order.refundable_until)})
              </button>
            )}
          </article>
        )
      })}
    </section>
  )
}

function QrImage({ text }: { text: string }) {
  const [src, setSrc] = useState<string>()
  useEffect(() => {
    QRCode.toDataURL(text, { margin: 1, width: 160 }).then(setSrc, () => setSrc(undefined))
  }, [text])
  return src ? <img src={src} alt={`QR code ${text}`} width={160} height={160} /> : <div className="qr-placeholder" />
}
