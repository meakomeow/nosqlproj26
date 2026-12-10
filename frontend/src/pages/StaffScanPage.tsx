import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, apiCached, messageOf } from '../api.ts'
import { ErrorNote, Loading, SuccessNote } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { formatTime, localDate } from '../format.ts'
import type { Schedule } from '../types.ts'

type ScanResult = { seat: string; seat_type: string; order_id: string }

/** Staff at the entrance: choose today's screening, then type or paste each ticket's QR code. */
export function StaffScanPage() {
  const schedule = useLoad(() => apiCached<Schedule>('/schedule', { query: { date: localDate() } }), [])
  const [screeningId, setScreeningId] = useState('')
  const [code, setCode] = useState('')
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const screenings = schedule.data?.data.screenings ?? []

  useEffect(() => input.current?.focus(), [screeningId])

  async function scan(event: FormEvent) {
    event.preventDefault()
    const ticket = code.trim()
    if (!ticket) return
    try {
      const res = await api<ScanResult>(`/staff/screenings/${screeningId}/scan`, {
        method: 'POST',
        body: { code: ticket },
      })
      setResult({ ok: true, text: `Let in: seat ${res.seat} (${res.seat_type})` })
    } catch (e) {
      setResult({ ok: false, text: `Not valid: ${messageOf(e)}` })
    }
    setCode('')
    input.current?.focus()
  }

  return (
    <section className="narrow">
      <h1>Scan tickets</h1>
      <ErrorNote>{schedule.error}</ErrorNote>
      <Loading when={schedule.loading} />
      <label>
        Screening
        <select value={screeningId} onChange={(e) => setScreeningId(e.target.value)}>
          <option value="">Choose today's screening…</option>
          {screenings.map((s) => (
            <option key={s.id} value={s.id}>
              {formatTime(s.starts_at)} {s.movie.title} · {s.cinema.name}, {s.hall.name}
            </option>
          ))}
        </select>
      </label>
      {screeningId && (
        <form onSubmit={scan} className="stack">
          <label>
            Ticket code (type it, paste it, or use a QR scanner that types)
            <input ref={input} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" />
          </label>
          <button type="submit">Scan</button>
        </form>
      )}
      {result && (result.ok ? <SuccessNote>{result.text}</SuccessNote> : <ErrorNote>{result.text}</ErrorNote>)}
    </section>
  )
}
