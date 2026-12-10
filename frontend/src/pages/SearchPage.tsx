import { useEffect, useState } from 'react'
import { api } from '../api.ts'
import { ErrorNote } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import type { Movie } from '../types.ts'

const EXAMPLES = ['harbor', 'brokn rivr', 'glass hor', 'savickas drama']

/** Movie search in Elasticsearch (FR13): results update while typing, typos are fine. */
export function SearchPage({ initial }: { initial: string }) {
  const [text, setText] = useState(initial)
  const [query, setQuery] = useState(initial.trim())

  // Search once typing pauses, and keep the query in the address so the page can be shared.
  useEffect(() => {
    const timer = setTimeout(() => {
      const q = text.trim()
      setQuery(q)
      history.replaceState(null, '', q ? `#/search/${encodeURIComponent(q)}` : '#/search')
    }, 250)
    return () => clearTimeout(timer)
  }, [text])

  const results = useLoad(
    () => (query ? api<Movie[]>('/movies/search', { query: { q: query, limit: 20 } }) : Promise.resolve([])),
    [query],
  )

  return (
    <section>
      <h1>Search movies</h1>
      <input
        type="search"
        className="search-box"
        value={text}
        maxLength={100}
        autoFocus
        placeholder="Title, actor, director, genre or a word from the description"
        aria-label="Search movies"
        onChange={(e) => setText(e.target.value)}
      />
      <p className="muted">
        Typos and unfinished words are fine. Try{' '}
        {EXAMPLES.map((example, i) => (
          <span key={example}>
            {i > 0 && ', '}
            <button type="button" className="link" onClick={() => setText(example)}>
              {example}
            </button>
          </span>
        ))}
        .
      </p>

      <ErrorNote>{results.error}</ErrorNote>
      {query && results.data && !results.loading && results.data.length === 0 && (
        <p className="muted">No movies match “{query}”.</p>
      )}

      <div className={results.loading ? 'list refreshing' : 'list'}>
        {results.data?.map((movie) => (
          <article key={movie.id} className="card">
            <h2>
              <a href={`#/movies/${movie.id}`}>{movie.title}</a>
            </h2>
            <p className="muted">
              {movie.duration_min} min · {movie.age_rating} · {movie.genres.join(', ')}
              {movie.directors.length > 0 && ` · directed by ${movie.directors.join(', ')}`}
            </p>
            <p>{movie.description}</p>
          </article>
        ))}
      </div>
    </section>
  )
}
