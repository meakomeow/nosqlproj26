import { useState, type FormEvent } from 'react'
import { api, apiCached, ApiError, messageOf } from '../api.ts'
import { useAuth } from '../useAuth.ts'
import { CacheBadge, ErrorNote, Loading, SuccessNote } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { formatDateTime } from '../format.ts'
import type { Movie, MoviePage as Page, Rating, Review } from '../types.ts'

export function MoviePage({ movieId }: { movieId: string }) {
  const { user } = useAuth()
  const page = useLoad(() => apiCached<Page>(`/movies/${movieId}/page`), [movieId])
  const rating = useLoad(() => api<Rating>(`/movies/${movieId}/rating`), [movieId])
  const reviews = useReviews(movieId)
  const watchlist = useLoad(
    () => (user ? api<Movie[]>('/users/me/watchlist') : Promise.resolve([] as Movie[])),
    [user?.id],
  )

  if (page.error) return <ErrorNote>{page.error}</ErrorNote>
  if (!page.data) return <Loading when />
  const { movie, screenings } = page.data.data
  const onWatchlist = watchlist.data?.some((m) => m.id === movie.id) ?? false

  async function toggleWatchlist() {
    await api(`/users/me/watchlist/${movie.id}`, { method: onWatchlist ? 'DELETE' : 'PUT' })
    await watchlist.reload()
  }

  return (
    <section>
      <div className="title-row">
        <h1>{movie.title}</h1>
        <CacheBadge cached={page.data.cached} />
      </div>
      <p className="muted">
        {movie.duration_min} min · {movie.age_rating} · {movie.genres.join(', ')} · released {movie.release_date}
      </p>
      <p className="rating">
        {rating.data?.average != null ? (
          <>
            <strong>{rating.data.average.toFixed(1)}</strong> / 10 from {rating.data.count}{' '}
            {rating.data.count === 1 ? 'review' : 'reviews'}
          </>
        ) : (
          'No reviews yet'
        )}
      </p>
      {user && (
        <button type="button" className="secondary" onClick={toggleWatchlist}>
          {onWatchlist ? '✓ On your watchlist' : '+ Add to watchlist'}
        </button>
      )}
      <p>{movie.description}</p>
      {movie.directors.length > 0 && <p className="muted">Directed by {movie.directors.join(', ')}</p>}
      {movie.cast.length > 0 && (
        <p className="muted">Cast: {movie.cast.map((c) => `${c.name} (${c.character})`).join(', ')}</p>
      )}

      <h2>Upcoming screenings</h2>
      {screenings.length === 0 && <p className="muted">No screenings in the next 14 days.</p>}
      <div className="times">
        {screenings.map((s) => (
          <a key={s.id} className="time" href={`#/screenings/${s.id}`}>
            <strong>{formatDateTime(s.starts_at)}</strong>
            <span>
              {s.format} · {s.language}
            </span>
            <span className="muted">
              {s.cinema.name} · {s.hall.name}
            </span>
          </a>
        ))}
      </div>

      <h2>Reviews</h2>
      {user ? (
        <ReviewForm
          movieId={movie.id}
          onSaved={async () => {
            await Promise.all([reviews.reload(), rating.reload()])
          }}
        />
      ) : (
        <p className="muted">
          <a href="#/login">Log in</a> to review a movie you've seen here.
        </p>
      )}
      <ErrorNote>{reviews.error}</ErrorNote>
      {reviews.shown?.length === 0 && <p className="muted">Be the first to review it.</p>}
      <ul className="reviews">
        {reviews.shown?.map((r) => (
          <li key={r.id}>
            <strong>{r.rating}/10</strong> {r.author} <span className="muted">· {formatDateTime(r.created_at)}</span>
            {r.text && <p>{r.text}</p>}
          </li>
        ))}
      </ul>
      {reviews.hasMore && (
        <button type="button" className="secondary" disabled={reviews.loadingMore} onClick={reviews.loadMore}>
          {reviews.loadingMore ? 'Loading…' : 'Show more reviews'}
        </button>
      )}
    </section>
  )
}

const REVIEWS_PAGE = 10

/** The first page of reviews, plus older pages the visitor asked for with "Show more". */
function useReviews(movieId: string) {
  const first = useLoad(() => api<Review[]>(`/movies/${movieId}/reviews?limit=${REVIEWS_PAGE}`), [movieId])
  const empty = { movieId, items: [] as Review[], done: false }
  const [older, setOlder] = useState(empty)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const extra = older.movieId === movieId ? older : empty // pages of another movie don't count
  const shown = first.data && [...first.data, ...extra.items]
  const hasMore = Boolean(first.data) && (extra.items.length ? !extra.done : first.data?.length === REVIEWS_PAGE)

  async function loadMore() {
    const last = shown?.at(-1)
    if (!last) return
    setLoadingMore(true)
    try {
      const page = await api<Review[]>(`/movies/${movieId}/reviews?limit=${REVIEWS_PAGE}&before=${last.id}`)
      setOlder({ movieId, items: [...extra.items, ...page], done: page.length < REVIEWS_PAGE })
      setError(null)
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setLoadingMore(false)
    }
  }

  async function reload() {
    setOlder({ movieId, items: [], done: false }) // back to the newest page, which has the new review
    await first.reload()
  }

  return { shown, hasMore, loadMore, loadingMore, reload, error: first.error ?? error }
}

function ReviewForm({ movieId, onSaved }: { movieId: string; onSaved: () => Promise<void> }) {
  const [rating, setRating] = useState(8)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    try {
      await api(`/movies/${movieId}/reviews`, { method: 'POST', body: { rating, text } })
      setSaved(true)
      setText('')
      await onSaved()
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === 'not_attended'
          ? 'You can review a movie once your ticket for it has been scanned at the entrance.'
          : messageOf(e),
      )
    }
  }

  if (saved) return <SuccessNote>Thanks for your review!</SuccessNote>
  return (
    <form onSubmit={submit} className="stack review-form">
      <label>
        Rating: {rating}/10
        <input type="range" min={1} max={10} value={rating} onChange={(e) => setRating(Number(e.target.value))} />
      </label>
      <label>
        Review (optional)
        <textarea maxLength={2000} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <ErrorNote>{error}</ErrorNote>
      <button type="submit">Post review</button>
    </form>
  )
}
