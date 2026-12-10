import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { api, session } from './api.ts'
import type { Role, User } from './types.ts'
import { AuthContext } from './useAuth.ts'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(Boolean(session.token()))

  useEffect(() => {
    // Restore the session from a previous visit; an expired token is simply dropped.
    if (!session.token()) return
    api<User>('/users/me')
      .then(setUser)
      .catch(() => session.save(null))
      .finally(() => setLoading(false))
  }, [])

  const logIn = useCallback(async (email: string, password: string) => {
    const res = await api<{ access_token: string; user: User }>('/auth/login', {
      method: 'POST',
      body: { email, password },
    })
    session.save(res.access_token)
    setUser(res.user)
  }, [])

  const logOut = useCallback(async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => undefined)
    session.save(null)
    setUser(null)
  }, [])

  const hasRole = useCallback((...roles: Role[]) => user !== null && roles.includes(user.role), [user])

  return <AuthContext.Provider value={{ user, loading, logIn, logOut, hasRole }}>{children}</AuthContext.Provider>
}
