import { useState } from 'react'
import { api, download, messageOf } from '../api.ts'
import { useAuth } from '../useAuth.ts'
import { ErrorNote, Loading } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import type { Movie } from '../types.ts'

export function AccountPage() {
  const { user } = useAuth()
  const watchlist = useLoad(() => api<Movie[]>('/users/me/watchlist'), [])
  const [error, setError] = useState<string | null>(null)

  async function remove(movie: Movie) {
    await api(`/users/me/watchlist/${movie.id}`, { method: 'DELETE' })
    await watchlist.reload()
  }

  async function exportData() {
    setError(null)
    try {
      await download('/users/me/export', 'cinema-data.json')
    } catch (e) {
      setError(messageOf(e))
    }
  }

  return (
    <section>
      <h1>
        {user?.name} {user?.surname}
      </h1>
      <p className="muted">
        {user?.email} · {user?.role}
      </p>

      <h2>Watchlist</h2>
      <ErrorNote>{watchlist.error}</ErrorNote>
      <Loading when={watchlist.loading && !watchlist.data} />
      {watchlist.data?.length === 0 && <p className="muted">Add movies from their pages to keep track of them.</p>}
      <ul className="plain-list">
        {watchlist.data?.map((movie) => (
          <li key={movie.id}>
            <a href={`#/movies/${movie.id}`}>{movie.title}</a>{' '}
            <button type="button" className="link" onClick={() => remove(movie)}>
              Remove
            </button>
          </li>
        ))}
      </ul>

      <h2>Your data</h2>
      <p>Download everything we keep about you: profile, orders with tickets, reviews and watchlist.</p>
      <button type="button" className="secondary" onClick={exportData}>
        Download my data (JSON)
      </button>
      <ErrorNote>{error}</ErrorNote>
    </section>
  )
}
