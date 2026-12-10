import { useEffect, useState } from 'react'

type Health = {
  status: string
  services: Record<string, string>
}

function App() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    // /health answers 503 with a JSON body when a database is down, so read the body either way.
    fetch('/api/health')
      .then((res) => res.json())
      .then(setHealth)
      .catch(() => setError('Backend is not reachable. Is it running on port 8000?'))
  }, [])

  return (
    <main>
      <h1>Cinema</h1>
      <h2>Backend status</h2>
      {error && <p>{error}</p>}
      {!health && !error && <p>Checking…</p>}
      {health && (
        <ul>
          {Object.entries(health.services).map(([name, state]) => (
            <li key={name}>
              {name}: {state}
            </li>
          ))}
        </ul>
      )}
    </main>
  )
}

export default App
