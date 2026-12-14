import { useState } from 'react'
import { downloadExport } from '../lib/api'
import { localInputToIso } from '../lib/format'

export default function ExportPanel({ sources, sessions }) {
  const [kind, setKind] = useState('detections')
  const [format, setFormat] = useState('csv')
  const [sourceId, setSourceId] = useState('')
  const [sessionId, setSessionId] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState({ type: '', text: '' })

  const visibleSessions = sessions.filter((s) => !sourceId || s.source_id === sourceId)
  const nameOf = (id) => sources.find((s) => s.id === id)?.name || 'removed source'

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setMessage({ type: '', text: '' })
    try {
      await downloadExport({ kind, format, source_id: sourceId, session_id: sessionId, start: localInputToIso(start), end: localInputToIso(end) })
      setMessage({ type: 'ok', text: 'Download started.' })
    } catch (err) {
      setMessage({ type: 'error', text: err.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="export-title">
      <h2 id="export-title" className="mb-3 text-sm font-semibold text-slate-900">
        Export metadata
      </h2>
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="exp-kind" className="label">What</label>
          <select id="exp-kind" className="field" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="detections">Detections (every box)</option>
            <option value="tracks">Tracks (with trajectories)</option>
          </select>
        </div>
        <div>
          <label htmlFor="exp-format" className="label">Format</label>
          <select id="exp-format" className="field" value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="csv">CSV (Excel)</option>
            <option value="json">JSON</option>
          </select>
        </div>
        <div>
          <label htmlFor="exp-source" className="label">Source</label>
          <select id="exp-source" className="field" value={sourceId} onChange={(e) => { setSourceId(e.target.value); setSessionId('') }}>
            <option value="">All sources</option>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="exp-session" className="label">Session</label>
          <select id="exp-session" className="field" value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
            <option value="">All sessions</option>
            {visibleSessions.map((s) => (
              <option key={s.id} value={s.id}>
                {nameOf(s.source_id)} · {new Date(s.created_at).toLocaleString()} · {s.status}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="exp-start" className="label">From</label>
          <input id="exp-start" type="datetime-local" className="field" value={start} onChange={(e) => setStart(e.target.value)} />
        </div>
        <div>
          <label htmlFor="exp-end" className="label">To</label>
          <input id="exp-end" type="datetime-local" className="field" value={end} onChange={(e) => setEnd(e.target.value)} />
        </div>
        <div className="flex items-center gap-3 sm:col-span-2">
          <button type="submit" className="btn-primary" disabled={busy}>
            {busy ? 'Preparing…' : 'Download'}
          </button>
          {message.text && (
            <p role={message.type === 'error' ? 'alert' : 'status'} className={`text-sm ${message.type === 'error' ? 'text-red-700' : 'text-emerald-700'}`}>
              {message.text}
            </p>
          )}
        </div>
      </form>
      <p className="mt-3 text-xs text-slate-600">Only metadata is exported: times, classes, confidence, tracking IDs and box positions. No video is stored.</p>
    </section>
  )
}
