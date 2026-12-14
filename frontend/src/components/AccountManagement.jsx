import { useEffect, useState } from 'react'
import { api } from '../lib/api'

export default function AccountManagement() {
  const [users, setUsers] = useState([])
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState('user')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function refresh() {
    setUsers(await api.users())
  }

  useEffect(() => { refresh().catch((e) => setError(e.message)) }, [])

  async function create(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api.createUser({ username: username.trim(), password, role })
      setUsername('')
      setPassword('')
      await refresh()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function remove(user) {
    if (!window.confirm(`Delete account ${user.username}?`)) return
    setError('')
    try {
      await api.deleteUser(user.id)
      await refresh()
    } catch (e) { setError(e.message) }
  }

  async function resetPassword(user) {
    const next = window.prompt(`New password for ${user.username} (at least 12 characters):`)
    if (next === null) return
    if (next.length < 12) { setError('Passwords must be at least 12 characters.'); return }
    setError('')
    try { await api.updateUser(user.id, { password: next }) } catch (e) { setError(e.message) }
  }

  return (
    <section className="card space-y-4" aria-labelledby="accounts-title">
      <h2 id="accounts-title" className="text-sm font-semibold text-slate-900">Manage accounts</h2>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
      <ul className="divide-y divide-slate-200">
        {users.map((user) => (
          <li key={user.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span><strong>{user.username}</strong></span>
            <div className="flex items-center gap-2">
              <label className="sr-only" htmlFor={`role-${user.id}`}>Role for {user.username}</label>
              <select id={`role-${user.id}`} className="field w-auto py-1" value={user.role} onChange={async (e) => {
                try { await api.updateUser(user.id, { role: e.target.value }); await refresh() } catch (err) { setError(err.message); await refresh() }
              }}>
                <option value="user">Normal user</option><option value="admin">Admin</option>
              </select>
              <button type="button" className="btn-secondary" onClick={() => resetPassword(user)}>Reset password</button>
              <button type="button" className="btn-danger" onClick={() => remove(user)}>Delete</button>
            </div>
          </li>
        ))}
      </ul>
      <form onSubmit={create} className="grid gap-3 border-t border-slate-200 pt-3 sm:grid-cols-2" aria-label="Create account">
        <div><label htmlFor="new-username" className="label">Username</label><input id="new-username" className="field" autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} minLength={3} maxLength={64} required /></div>
        <div><label htmlFor="new-password" className="label">Temporary password</label><input id="new-password" type="password" className="field" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={12} maxLength={256} required /></div>
        <div><label htmlFor="new-role" className="label">Role</label><select id="new-role" className="field" value={role} onChange={(e) => setRole(e.target.value)}><option value="user">Normal user</option><option value="admin">Admin</option></select></div>
        <div className="flex items-end"><button type="submit" className="btn-primary w-full" disabled={busy || password.length < 12}>{busy ? 'Creating…' : 'Create account'}</button></div>
      </form>
    </section>
  )
}
