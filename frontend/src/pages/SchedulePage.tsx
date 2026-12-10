import { useState } from 'react'
import { api, apiCached } from '../api.ts'
import { CacheBadge, ErrorNote, Loading } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { useNow } from '../useNow.ts'
import { formatTime, localDate } from '../format.ts'
import type { Cinema, Schedule, ScheduleItem } from '../types.ts'

/** Screenings of one movie on the chosen day, grouped so the page reads like a cinema listing. */
function byMovie(screenings: ScheduleItem[]): [ScheduleItem['movie'], ScheduleItem[]][] {
  const groups = new Map<string, [ScheduleItem['movie'], ScheduleItem[]]>()
  for (const s of screenings) {
    const group = groups.get(s.movie.id) ?? [s.movie, []]
    group[1].push(s)
    groups.set(s.movie.id, group)
  }
  return [...groups.values()].sort((a, b) => a[0].title.localeCompare(b[0].title))
}

export function SchedulePage() {
  const now = useNow()
  const [date, setDate] = useState(localDate())
  const [cinemaId, setCinemaId] = useState('')
  const cinemas = useLoad(() => api<Cinema[]>('/cinemas'), [])
  const schedule = useLoad(
    () => apiCached<Schedule>('/schedule', { query: { date, cinema_id: cinemaId } }),
    [date, cinemaId],
  )
  const groups = byMovie(schedule.data?.data.screenings ?? [])

  return (
    <section>
      <h1>Schedule</h1>
      <div className="filters">
        <label>
          Day
          <input type="date" value={date} min={localDate()} onChange={(e) => setDate(e.target.value || localDate())} />
        </label>
        <div className="chips" role="group" aria-label="Quick days">
          {[0, 1, 2].map((days) => (
            <button
              key={days}
              type="button"
              className={date === localDate(days) ? 'chip chip-on' : 'chip'}
              onClick={() => setDate(localDate(days))}
            >
              {['Today', 'Tomorrow', 'In 2 days'][days]}
            </button>
          ))}
        </div>
        <label>
          Cinema
          <select value={cinemaId} onChange={(e) => setCinemaId(e.target.value)}>
            <option value="">All cinemas</option>
            {cinemas.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}, {c.city}
              </option>
            ))}
          </select>
        </label>
        <CacheBadge cached={schedule.data?.cached} />
      </div>

      <ErrorNote>{schedule.error}</ErrorNote>
      <Loading when={schedule.loading && !schedule.data} />
      {schedule.data && groups.length === 0 && <p className="muted">No screenings on this day.</p>}

      <div className={schedule.loading ? 'list refreshing' : 'list'}>
        {groups.map(([movie, screenings]) => (
          <article key={movie.id} className="card">
            <h2>
              <a href={`#/movies/${movie.id}`}>{movie.title}</a>
            </h2>
            <p className="muted">
              {movie.duration_min} min · {movie.age_rating} · {movie.genres.join(', ')}
            </p>
            <div className="times">
              {screenings.map((s) => {
                const details = (
                  <>
                    <strong>{formatTime(s.starts_at)}</strong>
                    <span>
                      {s.format} · {s.language}
                      {s.subtitles ? ` (${s.subtitles} subs)` : ''}
                    </span>
                    <span className="muted">
                      {s.cinema.name} · {s.hall.name}
                    </span>
                  </>
                )
                // Tickets are sold until the screening starts; after that the time is only shown.
                return Date.parse(s.starts_at) <= now ? (
                  <span key={s.id} className="time time-started" title="Already started">
                    {details}
                  </span>
                ) : (
                  <a key={s.id} className="time" href={`#/screenings/${s.id}`} title={`${s.cinema.name}, ${s.hall.name}`}>
                    {details}
                  </a>
                )
              })}
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}
