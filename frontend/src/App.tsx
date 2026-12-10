import type { ReactNode } from 'react'
import { AuthProvider } from './auth.tsx'
import { useAuth } from './useAuth.ts'
import { AccountPage } from './pages/AccountPage.tsx'
import { LoginPage, RegisterPage } from './pages/AuthPages.tsx'
import { MoviePage } from './pages/MoviePage.tsx'
import { OrdersPage } from './pages/OrdersPage.tsx'
import { ReportsPage } from './pages/ReportsPage.tsx'
import { SchedulePage } from './pages/SchedulePage.tsx'
import { SeatsPage } from './pages/SeatsPage.tsx'
import { StaffScanPage } from './pages/StaffScanPage.tsx'
import { useRoute } from './router.ts'
import type { Role } from './types.ts'

function Nav() {
  const { user, hasRole, logOut } = useAuth()
  return (
    <header className="nav">
      <a href="#/" className="brand">
        Cinema
      </a>
      <nav>
        <a href="#/">Schedule</a>
        {user && <a href="#/orders">My orders</a>}
        {hasRole('staff', 'admin') && <a href="#/staff/scan">Scan tickets</a>}
        {hasRole('admin') && <a href="#/admin/reports">Reports</a>}
        {hasRole('admin') && <a href="http://localhost:8000/docs">API docs</a>}
      </nav>
      <div className="account">
        {user ? (
          <>
            <a href="#/account">{user.name}</a>
            <button type="button" className="link" onClick={logOut}>
              Log out
            </button>
          </>
        ) : (
          <a href="#/login">Log in</a>
        )}
      </div>
    </header>
  )
}

/** Pages that need a login (and maybe a role) show a prompt instead of failing. */
function Guard({ roles, children }: { roles?: Role[]; children: ReactNode }) {
  const { user, loading, hasRole } = useAuth()
  if (loading) return <p className="muted">Loading…</p>
  if (!user) {
    return (
      <p>
        Please <a href="#/login">log in</a> first.
      </p>
    )
  }
  if (roles && !hasRole(...roles)) return <p>This page is for {roles.join(' and ')} accounts.</p>
  return children
}

function Page() {
  const [section, id] = useRoute()
  switch (section) {
    case undefined:
      return <SchedulePage />
    case 'movies':
      return id ? <MoviePage movieId={id} /> : <SchedulePage />
    case 'screenings':
      return id ? <SeatsPage screeningId={id} /> : <SchedulePage />
    case 'orders':
      return (
        <Guard>
          <OrdersPage />
        </Guard>
      )
    case 'account':
      return (
        <Guard>
          <AccountPage />
        </Guard>
      )
    case 'staff':
      return (
        <Guard roles={['staff', 'admin']}>
          <StaffScanPage />
        </Guard>
      )
    case 'admin':
      return (
        <Guard roles={['admin']}>
          <ReportsPage />
        </Guard>
      )
    case 'login':
      return <LoginPage />
    case 'register':
      return <RegisterPage />
    default:
      return <p>Page not found. Go to the <a href="#/">schedule</a>.</p>
  }
}

export default function App() {
  return (
    <AuthProvider>
      <Nav />
      <main>
        <Page />
      </main>
    </AuthProvider>
  )
}
