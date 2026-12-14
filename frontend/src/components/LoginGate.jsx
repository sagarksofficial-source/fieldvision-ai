import { useState } from 'react'
import { ApiError, api, setToken } from '../lib/api'

export default function LoginGate({ setupRequired, onSuccess, startupError = '' }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = setupRequired ? await api.bootstrap(username.trim(), password) : await api.login(username.trim(), password)
      setToken(result.token)
      onSuccess()
    } catch (e) {
      setToken('')
      setError(e instanceof ApiError && e.status === 401 ? 'Incorrect username or password.' : e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4">
      <form onSubmit={submit} className="card space-y-4" aria-labelledby="login-title">
        <h1 id="login-title" className="text-xl font-semibold text-slate-900">FieldVision AI</h1>
        <p className="text-sm text-slate-600">
          {setupRequired ? 'Create the first administrator account to secure this server.' : 'Sign in with your FieldVision account.'}
        </p>
        {startupError && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">{startupError}</p>}
        <div>
          <label htmlFor="username" className="label">Username</label>
          <input id="username" className="field" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} minLength={3} maxLength={64} required />
        </div>
        <div>
          <label htmlFor="password" className="label">Password</label>
          <input id="password" type="password" className="field" autoComplete={setupRequired ? 'new-password' : 'current-password'} value={password} onChange={(e) => setPassword(e.target.value)} minLength={12} maxLength={256} required />
          {setupRequired && <p className="mt-1 text-xs text-slate-600">Use at least 12 characters.</p>}
        </div>
        {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
        <button type="submit" className="btn-primary w-full" disabled={busy || !username.trim() || password.length < 12}>
          {busy ? 'Working…' : setupRequired ? 'Create administrator' : 'Sign in'}
        </button>
      </form>
    </main>
  )
}
