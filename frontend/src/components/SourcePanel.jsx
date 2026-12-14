import { useState } from 'react'
import { statusLabel } from '../lib/format'

const KIND_LABEL = { browser: 'Laptop camera', file: 'Video file', rtsp: 'RTSP / IP camera', local: 'Local camera (OpenCV)' }

function SourceRow({ source, selected, onSelect, onStart, onStop, onDelete, onResume, cameraRunning, cameraBlocked, busy, isAdmin }) {
  const active = Boolean(source.active_session_id)
  return (
    <li className={`rounded-lg border p-3 ${selected ? 'border-brand-600 bg-brand-50' : 'border-slate-200 bg-white'}`}>
      <button
        type="button"
        onClick={() => onSelect(source.id)}
        className="block w-full text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-600"
        aria-pressed={selected}
      >
        <span className="block truncate text-sm font-semibold text-slate-900">{source.name}</span>
        <span className="block text-xs text-slate-600">
          {KIND_LABEL[source.kind]} ·{' '}
          <span className={active ? 'font-semibold text-emerald-700' : ''}>{active ? statusLabel(source.active_session_status) : 'Idle'}</span>
        </span>
        {source.uri && <span className="block truncate font-mono text-[11px] text-slate-500">{source.uri}</span>}
      </button>
      <div className="mt-2 flex flex-wrap gap-2">
        {!active && (
          <button type="button" className="btn-primary" disabled={busy || cameraBlocked} onClick={() => onStart(source)}>
            Start
          </button>
        )}
        {active && (
          <button type="button" className="btn-secondary" disabled={busy} onClick={() => onStop(source)}>
            Stop
          </button>
        )}
        {active && source.kind === 'browser' && !cameraRunning && (
          <button type="button" className="btn-secondary" onClick={() => onResume(source)}>
            Reconnect camera
          </button>
        )}
        {isAdmin && <button type="button" className="btn-danger" disabled={busy} onClick={() => onDelete(source)} aria-label={`Delete ${source.name}`}>Delete</button>}
      </div>
      {cameraBlocked && !active && <p className="mt-1 text-xs text-slate-600">Only one laptop camera can stream at a time.</p>}
    </li>
  )
}

function AddSource({ config, onCreate, onUpload, busy }) {
  const [tab, setTab] = useState('browser')
  const [name, setName] = useState('')
  const [file, setFile] = useState(null)
  const [uri, setUri] = useState('')
  const tabs = [
    ['browser', 'Camera'],
    ['file', 'Video file'],
    ['rtsp', 'RTSP'],
  ]
  if (config?.local_camera_enabled) tabs.push(['local', 'Local'])

  async function submit(e) {
    e.preventDefault()
    if (tab === 'file') {
      if (file) await onUpload(file, name.trim())
    } else {
      await onCreate({ name: name.trim() || KIND_LABEL[tab], kind: tab, uri: uri.trim() || undefined })
    }
    setName('')
    setUri('')
    setFile(null)
    e.target.reset?.()
  }

  return (
    <form onSubmit={submit} className="space-y-3" aria-label="Add a source">
      <div role="tablist" aria-label="Source type" className="flex flex-wrap gap-1">
        {tabs.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={`rounded-md px-2.5 py-1 text-xs font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-600 ${
              tab === id ? 'bg-brand-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <div>
        <label htmlFor="source-name" className="label">
          Name
        </label>
        <input id="source-name" className="field" value={name} onChange={(e) => setName(e.target.value)} placeholder={KIND_LABEL[tab]} maxLength={120} />
      </div>
      {tab === 'file' && (
        <div>
          <label htmlFor="source-file" className="label">
            Video file ({(config?.allowed_extensions || []).join(', ')}; up to {config?.max_upload_mb ?? '?'} MB)
          </label>
          <input
            id="source-file"
            type="file"
            accept={(config?.allowed_extensions || []).join(',') || 'video/*'}
            className="block w-full text-sm text-slate-700 file:mr-3 file:rounded-lg file:border-0 file:bg-brand-50 file:px-3 file:py-2 file:text-sm file:font-medium file:text-brand-700"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            required
          />
        </div>
      )}
      {tab === 'rtsp' && !config?.rtsp_enabled && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
          RTSP is switched off. To use an IP camera, set <code>RTSP_ENABLED=true</code> in <code>.env</code> and restart the API.
        </p>
      )}
      {tab === 'rtsp' && config?.rtsp_enabled && (
        <div>
          <label htmlFor="source-uri" className="label">
            RTSP address
          </label>
          <input id="source-uri" className="field" value={uri} onChange={(e) => setUri(e.target.value)} placeholder="rtsp://user:password@192.168.1.20:554/stream" required />
        </div>
      )}
      {tab === 'local' && (
        <div>
          <label htmlFor="source-device" className="label">
            Camera number
          </label>
          <input id="source-device" className="field" value={uri} onChange={(e) => setUri(e.target.value)} placeholder="0" inputMode="numeric" />
          <p className="mt-1 text-xs text-slate-600">Read by the worker with OpenCV. Works only when the worker runs on the same laptop.</p>
        </div>
      )}
      {tab === 'browser' && <p className="text-xs text-slate-600">Uses the camera of the device you are browsing with. Needs https:// (or localhost).</p>}
      <button type="submit" className="btn-primary w-full" disabled={busy || (tab === 'rtsp' && !config?.rtsp_enabled)}>
        {busy ? 'Working…' : tab === 'file' ? 'Upload video' : 'Add source'}
      </button>
    </form>
  )
}

export default function SourcePanel({ sources, selectedId, config, busy, handlers, cameraSourceId, isAdmin }) {
  const cameraBusy = sources.some((s) => s.kind === 'browser' && s.active_session_id)
  return (
    <section className="card space-y-4" aria-labelledby="sources-title">
      <h2 id="sources-title" className="text-sm font-semibold text-slate-900">
        Sources
      </h2>
      {sources.length === 0 ? (
        <p className="text-sm text-slate-600">No sources yet. Add your laptop camera or upload a video file below.</p>
      ) : (
        <ul className="space-y-2" aria-label="Your sources">
          {sources.map((s) => (
            <SourceRow
              key={s.id}
              source={s}
              selected={s.id === selectedId}
              busy={busy}
              cameraRunning={cameraSourceId === s.id}
              cameraBlocked={s.kind === 'browser' && cameraBusy}
              onSelect={handlers.select}
              onStart={handlers.start}
              onStop={handlers.stop}
              onDelete={handlers.remove}
              onResume={handlers.resume}
              isAdmin={isAdmin}
            />
          ))}
        </ul>
      )}
      {isAdmin && config?.allow_recording && (
        <label className="flex items-start gap-2 text-xs text-slate-700">
          <input type="checkbox" className="mt-0.5" checked={handlers.record} onChange={(e) => handlers.setRecord(e.target.checked)} />
          <span>Also save an annotated video of the next feed I start (off by default).</span>
        </label>
      )}
      {isAdmin ? <><hr className="border-slate-200" /><AddSource config={config} busy={busy} onCreate={handlers.create} onUpload={handlers.upload} /></> : (
        <p className="border-t border-slate-200 pt-3 text-xs text-slate-600">You can use these sources. An administrator manages the source list.</p>
      )}
    </section>
  )
}
