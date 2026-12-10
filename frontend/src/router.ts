import { useEffect, useState } from 'react'

// Hash routes (#/movies/123) keep the app a set of static files with no server routing.

function parts(): string[] {
  return location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)
}

/** The current route as path segments: "#/movies/123" -> ["movies", "123"]. */
export function useRoute(): string[] {
  const [route, setRoute] = useState(parts)
  useEffect(() => {
    const update = () => {
      setRoute(parts())
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  return route
}

export function go(path: string) {
  location.hash = path
}
