import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ExportPanel from './components/ExportPanel'
import AccountManagement from './components/AccountManagement'
import AnalyticsDashboard from './components/AnalyticsDashboard'
import LoginGate from './components/LoginGate'
import MetricsBar from './components/MetricsBar'
import ObjectList from './components/ObjectList'
import SourcePanel from './components/SourcePanel'
import StatusBar from './components/StatusBar'
import VideoPanel from './components/VideoPanel'
import { useCameraStreamer } from './hooks/useCameraStreamer'
import { useLiveSession } from './hooks/useLiveSession'
import { api, getToken, setToken } from './lib/api'

const NAV_ITEMS = [
  { label: 'Overview', icon: 'OV' },
  { label: 'Live monitor', icon: 'LI' },
  { label: 'Camera management', icon: 'CA' },
  { label: 'Detection analytics', icon: 'DE' },
  { label: 'Tracking & search', icon: 'TR' },
  { label: 'Heatmaps', icon: 'HM' },
  { label: 'People & vehicles', icon: 'PV' },
  { label: 'Zones & crossing', icon: 'ZO' },
  { label: 'Alerts & events', icon: 'AL' },
  { label: 'Incident investigation', icon: 'IN' },
  { label: 'Re-identification', icon: 'RE' },
  { label: 'AI performance', icon: 'AI' },
  { label: 'System health', icon: 'SY' },
  { label: 'Reports & exports', icon: 'RP' },
  { label: 'Administration', icon: 'AD', adminOnly: true },
]

const ANALYTICS_SECTIONS = {
  Overview: 'Overview',
  'Camera management': 'Cameras',
  'Detection analytics': 'Detections',
  'Tracking & search': 'Tracking',
  Heatmaps: 'Heatmaps',
  'People & vehicles': 'People & vehicles',
  'Zones & crossing': 'Zones & events',
  'Alerts & events': 'Alerts',
  'Incident investigation': 'Investigation',
  'Re-identification': 'Re-identification',
  'AI performance': 'AI performance',
  'System health': 'Health',
  'Reports & exports': 'Reports',
  Administration: 'Admin',
}

export default function App() {
  const [auth, setAuth] = useState('checking') // checking | login | ready
  const [setupRequired, setSetupRequired] = useState(false)
  const [user, setUser] = useState(null)
  const [health, setHealth] = useState(null)
  const [config, setConfig] = useState(null)
  const [workerCount, setWorkerCount] = useState(null)
  const [sources, setSources] = useState([])
  const [sessions, setSessions] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [lastSessions, setLastSessions] = useState({}) // source id -> most recent session id
  const [cameraSourceId, setCameraSourceId] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [record, setRecord] = useState(false)
  const [section, setSection] = useState('Overview')
  const videoRef = useRef(null)

  const fail = useCallback((e) => {
    if (e?.status === 401) {
      setToken('')
      setAuth('login')
    } else {
      setError(e?.message || 'Something went wrong.')
    }
  }, [])

  const boot = useCallback(async () => {
    try {
      const h = await api.health()
      setHealth(h)
      const status = await api.authStatus()
      setSetupRequired(status.setup_required)
      if (!getToken()) {
        setUser(null)
        setAuth('login')
        return
      }
      const currentUser = await api.me()
      setUser(currentUser)
      setConfig(await api.config())
      setAuth('ready')
    } catch (e) {
      if (e.status === 401) {
        setToken('')
        setUser(null)
        setAuth('login')
        api.authStatus().then((s) => setSetupRequired(s.setup_required)).catch(() => {})
      }
      else {
        setError(e.message)
        setAuth(getToken() ? 'ready' : 'login')
      }
    }
  }, [])

  useEffect(() => {
    boot()
  }, [boot])

  const refresh = useCallback(async () => {
    try {
      const [h, s, w] = await Promise.all([api.health(), api.sources(), api.workers().catch(() => null)])
      setHealth(h)
      setSources(s)
      setWorkerCount(w ? w.length : null)
    } catch (e) {
      if (e.status === 0) setHealth(null)
      else fail(e)
    }
  }, [fail])

  const refreshSessions = useCallback(async () => {
    try {
      setSessions(await api.sessions())
    } catch {
      /* the export list is optional; the next refresh will try again */
    }
  }, [])

  useEffect(() => {
    if (auth !== 'ready') return undefined
    refresh()
    refreshSessions()
    const fast = setInterval(refresh, 3000)
    const slow = setInterval(refreshSessions, 15000)
    return () => {
      clearInterval(fast)
      clearInterval(slow)
    }
  }, [auth, refresh, refreshSessions])

  // Keep a valid selection and remember each source's latest session.
  useEffect(() => {
    if (!sources.length) {
      setSelectedId(null)
      return
    }
    if (!sources.some((s) => s.id === selectedId)) setSelectedId(sources[0].id)
    setLastSessions((prev) => {
      let next = prev
      for (const s of sources) {
        if (s.active_session_id && prev[s.id] !== s.active_session_id) next = { ...next, [s.id]: s.active_session_id }
      }
      return next
    })
    const cam = sources.find((s) => s.id === cameraSourceId)
    if (cameraSourceId && (!cam || !cam.active_session_id)) setCameraSourceId(null)
  }, [sources, selectedId, cameraSourceId])

  const selected = useMemo(() => sources.find((s) => s.id === selectedId) || null, [sources, selectedId])
  const viewSessionId = selected ? selected.active_session_id || lastSessions[selected.id] || null : null
  const live = useLiveSession(viewSessionId)

  const cameraSource = sources.find((s) => s.id === cameraSourceId) || null
  const camera = useCameraStreamer({
    sessionId: cameraSource?.active_session_id || null,
    enabled: Boolean(cameraSource?.active_session_id),
    videoRef,
  })
  const viewingCamera = selected && selected.id === cameraSourceId

  async function act(fn) {
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const handlers = {
    record,
    setRecord,
    select: (id) => setSelectedId(id),
    create: (body) =>
      act(async () => {
        const src = await api.createSource(body)
        await refresh()
        setSelectedId(src.id)
      }),
    upload: (file, name) =>
      act(async () => {
        const src = await api.uploadVideo(file, name)
        await refresh()
        setSelectedId(src.id)
      }),
    start: (source) =>
      act(async () => {
        await api.startSession(source.id, record)
        if (source.kind === 'browser') setCameraSourceId(source.id)
        setSelectedId(source.id)
        await refresh()
        await refreshSessions()
      }),
    stop: (source) =>
      act(async () => {
        if (source.active_session_id) await api.stopSession(source.active_session_id)
        if (source.id === cameraSourceId) setCameraSourceId(null)
        await refresh()
        await refreshSessions()
      }),
    resume: (source) => {
      setCameraSourceId(source.id)
      setSelectedId(source.id)
    },
    remove: (source) => {
      if (!window.confirm(`Delete "${source.name}" and all its stored detections?`)) return
      return act(async () => {
        await api.deleteSource(source.id)
        if (source.id === cameraSourceId) setCameraSourceId(null)
        await refresh()
        await refreshSessions()
      })
    },
  }

  async function logout() {
    try { await api.logout() } catch { /* the session may already have expired */ }
    setToken('')
    setUser(null)
    setSources([])
    setSessions([])
    setSection('Overview')
    setAuth('login')
  }

  if (auth === 'checking') {
    return (
      <main className="flex min-h-screen items-center justify-center text-sm text-slate-600" role="status">
        Loading…
      </main>
    )
  }
  if (auth === 'login') {
    return (
      <LoginGate
        setupRequired={setupRequired}
        startupError={error}
        onSuccess={() => {
          setError('')
          boot()
        }}
      />
    )
  }

  return (
    <div className="app-shell min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:rounded focus:bg-white focus:px-3 focus:py-2">
        Skip to main content
      </a>
      <aside className="app-sidebar fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r p-4 md:flex">
        <div className="mb-7 flex items-center gap-3 px-2 pt-1">
          <span className="brand-mark" aria-hidden="true">FV</span>
          <span><strong className="block text-sm tracking-wide text-white">FieldVision AI</strong><small className="text-[10px] text-slate-400">VISION CONTROL</small></span>
        </div>
        <p className="mb-2 px-3 text-[10px] font-bold uppercase tracking-[0.18em] text-slate-500">Workspace</p>
        <nav className="app-nav flex-1 space-y-1 overflow-y-auto" aria-label="Main navigation">
          {NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === 'admin').map((item) => (
            <button key={item.label} type="button" className={`app-nav-link ${section === item.label ? 'active' : ''}`} aria-current={section === item.label ? 'page' : undefined} onClick={() => setSection(item.label)}>
              <span className="app-nav-icon" aria-hidden="true">{item.icon}</span><span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="app-privacy"><span className="status-dot" /> Frames stay in memory by default</div>
      </aside>

      <div className="md:ml-64">
        <header className="app-topbar sticky top-0 z-20 border-b px-4 py-3 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="brand-mark h-9 w-9 text-xs md:hidden" aria-hidden="true">FV</span>
              <div><h1 className="text-base font-semibold text-white sm:text-lg">FieldVision AI</h1><p className="text-[11px] text-slate-400">{section} · Real-time detection and tracking · YOLOv8 + Deep SORT</p></div>
            </div>
            <div className="flex flex-wrap items-center justify-end gap-2 sm:gap-3">
              <span className="rounded-full border border-slate-700 bg-slate-900/70 px-3 py-1.5 text-xs text-slate-300">{user?.username} <span className="text-slate-500">·</span> {user?.role === 'admin' ? 'Admin' : 'Normal User'}</span>
              <button type="button" className="btn-secondary" onClick={logout}>Sign out</button>
              <StatusBar health={health} workers={workerCount} connection={live.connection} />
            </div>
          </div>
          <nav className="mobile-nav mt-3 flex gap-1 overflow-x-auto pb-1 md:hidden" aria-label="Main navigation">
            {NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === 'admin').map((item) => (
              <button key={item.label} type="button" className={`mobile-nav-link ${section === item.label ? 'active' : ''}`} aria-current={section === item.label ? 'page' : undefined} onClick={() => setSection(item.label)}>{item.label}</button>
            ))}
          </nav>
        </header>

        <main id="main" className="mx-auto max-w-[1600px] space-y-5 p-4 sm:p-6">
          {error && <p role="alert" className="flex items-start justify-between gap-3 rounded-xl border border-red-900/70 bg-red-950/60 px-4 py-3 text-sm text-red-200"><span>{error}</span><button type="button" className="font-semibold underline" onClick={() => setError('')}>Dismiss</button></p>}
          {section === 'Overview' && <>
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
              <VideoPanel source={selected} latest={live.latest} trailsRef={live.trailsRef} videoRef={videoRef} cameraState={viewingCamera ? camera.state : 'idle'} cameraError={viewingCamera ? camera.error : ''} status={live.status} />
              <div className="space-y-4"><ObjectList objects={live.latest?.objects} /><section className="card system-summary"><div className="mb-2 flex items-center justify-between"><h2 className="text-sm font-semibold">System snapshot</h2><span className={`status-dot ${health?.status === 'ok' ? '' : health?.status === 'degraded' ? 'status-dot-warn' : 'status-dot-unknown'}`} /></div><p className="text-xs text-slate-400">Live service state from the API</p><div className="mt-4 grid grid-cols-2 gap-2 text-xs"><div className="system-chip"><span>API</span><strong>{health ? health.status === 'degraded' ? 'Degraded' : 'Online' : 'Unavailable'}</strong></div><div className="system-chip"><span>Database</span><strong>{health ? health.database ? 'Connected' : 'Unavailable' : '—'}</strong></div><div className="system-chip"><span>Queue</span><strong>{health ? health.redis ? 'Connected' : 'Unavailable' : '—'}</strong></div><div className="system-chip"><span>Workers</span><strong>{workerCount == null ? '—' : workerCount}</strong></div></div><p className="mt-3 text-[11px] text-slate-500">CPU, memory, disk and GPU measurements are in System health.</p><p className="mt-2 border-t border-slate-700 pt-2 text-[11px] text-slate-400">Camera frames are analyzed in memory and are not saved by default.</p></section></div>
            </div>
            <MetricsBar latest={live.latest} rttMs={live.rttMs} isCamera={selected?.kind === 'browser'} trackCount={live.trackCount} />
            <AnalyticsDashboard activeSection="Overview" sources={sources} sessions={sessions} isAdmin={user?.role === 'admin'} />
          </>}

          {section === 'Live monitor' && <div className="grid gap-4 xl:grid-cols-[minmax(18rem,0.7fr)_minmax(0,1.5fr)_minmax(17rem,0.7fr)]">
            <SourcePanel sources={sources} selectedId={selectedId} config={config} busy={busy} handlers={handlers} cameraSourceId={cameraSourceId} isAdmin={user?.role === 'admin'} />
            <div className="min-w-0 space-y-4"><VideoPanel source={selected} latest={live.latest} trailsRef={live.trailsRef} videoRef={videoRef} cameraState={viewingCamera ? camera.state : 'idle'} cameraError={viewingCamera ? camera.error : ''} status={live.status} /><MetricsBar latest={live.latest} rttMs={live.rttMs} isCamera={selected?.kind === 'browser'} trackCount={live.trackCount} /></div>
            <div className="space-y-4"><ObjectList objects={live.latest?.objects} /><section className="card text-xs text-slate-400" aria-labelledby="privacy-title"><h2 id="privacy-title" className="mb-1 text-sm font-semibold text-slate-100">Privacy</h2><p>Camera pictures are analysed in memory and are <strong className="text-slate-200">not saved</strong>. Only detection metadata is stored{config ? ` for ${config.retention_days > 0 ? `${config.retention_days} days` : 'as long as you keep it'}` : ''}. Recording remains opt-in under your settings.</p></section></div>
          </div>}

          {section === 'Camera management' && <div className="space-y-4"><SourcePanel sources={sources} selectedId={selectedId} config={config} busy={busy} handlers={handlers} cameraSourceId={cameraSourceId} isAdmin={user?.role === 'admin'} /><AnalyticsDashboard activeSection={ANALYTICS_SECTIONS[section]} sources={sources} sessions={sessions} isAdmin={user?.role === 'admin'} /></div>}
          {section === 'Reports & exports' && <div className="space-y-4"><ExportPanel sources={sources} sessions={sessions} /><AnalyticsDashboard activeSection={ANALYTICS_SECTIONS[section]} sources={sources} sessions={sessions} isAdmin={user?.role === 'admin'} /></div>}
          {section === 'Administration' && user?.role === 'admin' && <div className="space-y-4"><AccountManagement /><AnalyticsDashboard activeSection={ANALYTICS_SECTIONS[section]} sources={sources} sessions={sessions} isAdmin /></div>}
          {section !== 'Overview' && section !== 'Live monitor' && section !== 'Camera management' && section !== 'Reports & exports' && section !== 'Administration' && <AnalyticsDashboard activeSection={ANALYTICS_SECTIONS[section]} sources={sources} sessions={sessions} isAdmin={user?.role === 'admin'} />}
        </main>
      </div>
    </div>
  )
}
