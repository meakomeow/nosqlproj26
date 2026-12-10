import { createContext, useContext } from 'react'
import type { Role, User } from './types.ts'

export type Auth = {
  user: User | null
  loading: boolean
  logIn: (email: string, password: string) => Promise<void>
  logOut: () => Promise<void>
  hasRole: (...roles: Role[]) => boolean
}

export const AuthContext = createContext<Auth | null>(null)

export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth needs an AuthProvider')
  return auth
}
