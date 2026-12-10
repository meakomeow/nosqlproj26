import { useState, type FormEvent } from 'react'
import { api, messageOf } from '../api.ts'
import { useAuth } from '../useAuth.ts'
import { ErrorNote } from '../components/common.tsx'
import { go } from '../router.ts'

const THIS_YEAR = new Date().getFullYear()

export function LoginPage() {
  const { logIn } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    try {
      await logIn(email, password)
      go('/')
    } catch (e) {
      setError(messageOf(e))
    }
  }

  return (
    <section className="narrow">
      <h1>Log in</h1>
      <form onSubmit={submit} className="stack">
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            autoComplete="current-password"
          />
        </label>
        <ErrorNote>{error}</ErrorNote>
        <button type="submit">Log in</button>
      </form>
      <p className="muted">
        No account? <a href="#/register">Register</a>. Seeded demo accounts: customer@example.com, staff@example.com
        (password demo12345), admin@example.com (admin12345).
      </p>
    </section>
  )
}

export function RegisterPage() {
  const { logIn } = useAuth()
  const [form, setForm] = useState({ name: '', surname: '', birth_year: '', email: '', password: '' })
  const [error, setError] = useState<string | null>(null)
  const set = (field: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm({ ...form, [field]: e.target.value })

  async function submit(event: FormEvent) {
    event.preventDefault()
    try {
      await api('/auth/register', { method: 'POST', body: { ...form, birth_year: Number(form.birth_year) } })
      await logIn(form.email, form.password)
      go('/')
    } catch (e) {
      setError(messageOf(e))
    }
  }

  return (
    <section className="narrow">
      <h1>Register</h1>
      <form onSubmit={submit} className="stack">
        <label>
          Name
          <input value={form.name} onChange={set('name')} required />
        </label>
        <label>
          Surname
          <input value={form.surname} onChange={set('surname')} required />
        </label>
        <label>
          Birth year
          <input type="number" min={1900} max={THIS_YEAR} value={form.birth_year} onChange={set('birth_year')} required />
        </label>
        <label>
          Email
          <input type="email" value={form.email} onChange={set('email')} required autoComplete="email" />
        </label>
        <label>
          Password (at least 8 characters)
          <input type="password" minLength={8} value={form.password} onChange={set('password')} required autoComplete="new-password" />
        </label>
        <ErrorNote>{error}</ErrorNote>
        <button type="submit">Create account</button>
      </form>
    </section>
  )
}
