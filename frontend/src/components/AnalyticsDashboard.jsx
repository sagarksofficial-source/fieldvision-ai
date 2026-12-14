import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, downloadReport, fetchRecording } from '../lib/api'

const DATE_FMT = (value) => (value ? new Date(value).toLocaleString() : '—')
const duration = (seconds) => {
  if (seconds == null) return '—'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours ? `${hours}h ${minutes}m` : `${minutes}m`
}

function Metric({ label, value, note }) {
  return <div className="rounded-lg border border-slate-200 bg-white p-3"><p className="text-xs font-medium text-slate-600">{label}</p><p className="mt-1 text-2xl font-semibold text-slate-900">{value ?? '—'}</p>{note && <p className="mt-1 text-[11px] text-slate-500">{note}</p>}</div>
}

function Message({ children, tone = 'info' }) {
  const colors = tone === 'warn' ? 'border-amber-200 bg-amber-50 text-amber-950' : 'border-slate-200 bg-slate-50 text-slate-700'
  return <p className={`rounded-lg border px-3 py-2 text-xs ${colors}`}>{children}</p>
}

function Trend({ rows }) {
  const buckets = useMemo(() => {
    const grouped = new Map()
    for (const row of rows || []) grouped.set(row.bucket, (grouped.get(row.bucket) || 0) + row.count)
    return [...grouped.entries()].slice(-14)
  }, [rows])
  const max = Math.max(1, ...buckets.map(([, count]) => count))
  return buckets.length ? <div className="flex h-36 items-end gap-1 overflow-x-auto border-b border-l border-slate-200 px-2 pt-2">{buckets.map(([bucket, count]) => <div key={bucket} className="flex h-full min-w-7 flex-col items-center justify-end gap-1" title={`${DATE_FMT(bucket)} · ${count}`}><span className="text-[10px] text-slate-500">{count}</span><div className="w-5 rounded-t bg-brand-600" style={{ height: `${Math.max(4, (count / max) * 90)}%` }} /><span className="max-w-12 truncate text-[9px] text-slate-500">{new Date(bucket).toLocaleDateString()}</span></div>)}</div> : <p className="text-sm text-slate-500">No detections in this range.</p>
}

function HeatGrid({ cells }) {
  const lookup = new Map((cells || []).map((cell) => [`${cell.x}:${cell.y}`, cell.count]))
  const max = Math.max(1, ...lookup.values())
  return <div className="grid aspect-square w-full max-w-sm grid-cols-10 overflow-hidden rounded-lg border border-slate-300" aria-label="10 by 10 normalized image coordinate heatmap">{Array.from({ length: 100 }, (_, i) => {
    const x = i % 10
    const y = Math.floor(i / 10)
    const count = lookup.get(`${x}:${y}`) || 0
    return <div key={`${x}-${y}`} title={`x ${x}, y ${y}: ${count} observations`} className="border-[0.5px] border-white/60" style={{ backgroundColor: count ? `rgba(37, 99, 235, ${0.12 + (count / max) * 0.82})` : '#f8fafc' }} />
  })}</div>
}

export default function AnalyticsDashboard({ activeSection = 'Overview', sources, sessions, isAdmin }) {
  const [tab, setTab] = useState(activeSection)
  const [sourceId, setSourceId] = useState('')
  const [from, setFrom] = useState(() => new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 16))
  const [to, setTo] = useState(() => new Date().toISOString().slice(0, 16))
  const [granularity, setGranularity] = useState('day')
  const [overview, setOverview] = useState(null)
  const [cameras, setCameras] = useState([])
  const [detections, setDetections] = useState([])
  const [tracks, setTracks] = useState([])
  const [routes, setRoutes] = useState([])
  const [heatmapType, setHeatmapType] = useState('occupancy')
  const [heatmap, setHeatmap] = useState(null)
  const [zones, setZones] = useState([])
  const [events, setEvents] = useState([])
  const [alerts, setAlerts] = useState([])
  const [system, setSystem] = useState(null)
  const [audit, setAudit] = useState([])
  const [search, setSearch] = useState('')
  const [zoneFilter, setZoneFilter] = useState('')
  const [zoneSource, setZoneSource] = useState('')
  const [zoneForm, setZoneForm] = useState({ name: '', shape: 'line', rule: 'count', direction: 'both', dwell_seconds: 30, points: '[[0.5,0.2],[0.5,0.8]]' })
  const [recordingSession, setRecordingSession] = useState('')
  const [recordingUrl, setRecordingUrl] = useState('')
  const [reportFormat, setReportFormat] = useState('csv')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const params = useMemo(() => {
    const result = { start: new Date(from).toISOString(), end: new Date(to).toISOString() }
    if (sourceId) result.source_id = sourceId
    return result
  }, [from, to, sourceId])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    const requests = [
      api.analyticsOverview({ ...params, granularity }), api.cameraStatus(), api.events(params), api.alerts(), api.systemMetrics(), api.zones(sourceId),
    ]
    if (tab === 'Overview' || tab === 'Detections') requests.push(api.detectionLog({ ...params, limit: tab === 'Overview' ? 8 : 100 }))
    if (tab === 'Tracking') {
      const trackParams = { ...params, q: search, limit: 200 }
      if (zoneFilter) trackParams.zone_id = zoneFilter
      requests.push(api.tracks(trackParams), api.routes(params))
    }
    if (tab === 'Heatmaps') requests.push(api.heatmap({ ...params, type: heatmapType }))
    if (tab === 'Admin' && isAdmin) requests.push(api.auditLog())
    const results = await Promise.allSettled(requests)
    const setters = [setOverview, setCameras, setEvents, setAlerts, setSystem, setZones]
    let firstError = ''
    results.slice(0, setters.length).forEach((result, index) => {
      if (result.status === 'fulfilled') setters[index](result.value)
      else firstError ||= result.reason?.message || 'Some dashboard data could not be loaded.'
    })
    let cursor = setters.length
    if (tab === 'Overview' || tab === 'Detections') {
      const result = results[cursor++]
      if (result.status === 'fulfilled') setDetections(result.value)
      else firstError ||= result.reason?.message || 'Detection log could not be loaded.'
    }
    if (tab === 'Tracking') {
      const trackResult = results[cursor++]
      const routeResult = results[cursor++]
      if (trackResult.status === 'fulfilled') setTracks(trackResult.value.tracks)
      else firstError ||= trackResult.reason?.message || 'Track search could not be loaded.'
      if (routeResult.status === 'fulfilled') setRoutes(routeResult.value.routes)
    }
    if (tab === 'Heatmaps') {
      const result = results[cursor++]
      if (result.status === 'fulfilled') setHeatmap(result.value)
      else firstError ||= result.reason?.message || 'Heatmap could not be loaded.'
    }
    if (tab === 'Admin' && isAdmin) {
      const result = results[cursor]
      if (result?.status === 'fulfilled') setAudit(result.value)
    }
    setError(firstError)
    setLoading(false)
  }, [params, granularity, tab, heatmapType, search, zoneFilter, isAdmin, sourceId])

  useEffect(() => setTab(activeSection), [activeSection])

  useEffect(() => {
    load()
    const timer = setInterval(load, 15000)
    return () => clearInterval(timer)
  }, [load])

  useEffect(() => {
    setRecordingUrl('')
    return () => { if (recordingUrl) URL.revokeObjectURL(recordingUrl) }
  }, [recordingSession])

  const countEvent = (name) => overview?.events?.[name] || 0
  const onChangeZone = (key, value) => setZoneForm((prev) => ({ ...prev, [key]: value }))

  function selectPeriod(days) {
    const end = new Date()
    const start = new Date(end.getTime() - days * 86400000)
    const localInput = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
    setFrom(localInput(start))
    setTo(localInput(end))
  }

  async function createZone(event) {
    event.preventDefault()
    setError('')
    try {
      await api.createZone({ ...zoneForm, source_id: zoneSource, dwell_seconds: Number(zoneForm.dwell_seconds), points: JSON.parse(zoneForm.points) })
      setMessage('Zone saved. Stop and restart that feed to load its updated rules.')
      await load()
    } catch (e) { setError(e.message || 'Zone coordinates must be valid JSON.') }
  }

  async function saveLocation(source) {
    const location = window.prompt('Camera location label', source.location || '')
    if (location === null) return
    const lat = window.prompt('Latitude (optional)', source.latitude ?? '')
    if (lat === null) return
    const lon = window.prompt('Longitude (optional)', source.longitude ?? '')
    if (lon === null) return
    try {
      const latitude = lat.trim() ? Number(lat) : null
      const longitude = lon.trim() ? Number(lon) : null
      if ((latitude === null) !== (longitude === null)) throw new Error('Enter both coordinates or leave both blank.')
      await api.updateSourceSettings(source.id, { location: location.trim() || null, latitude, longitude })
      await load()
    } catch (e) { setError(e.message) }
  }

  async function acknowledge(id) {
    try { await api.acknowledgeEvent(id); await load() } catch (e) { setError(e.message) }
  }

  async function deleteZone(zone) {
    if (!window.confirm(`Delete zone "${zone.name}"?`)) return
    try { await api.deleteZone(zone.id); await load() } catch (e) { setError(e.message) }
  }

  async function openRecording() {
    try {
      setRecordingUrl(await fetchRecording(recordingSession))
    } catch (e) { setError(e.message) }
  }

  async function report() {
    setMessage('')
    try { await downloadReport({ ...params, format: reportFormat }); setMessage('Report download started.') } catch (e) { setError(e.message) }
  }

  return (
    <section className="space-y-4" aria-labelledby="analytics-title">
      <header className="card flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div><h2 id="analytics-title" className="text-lg font-semibold text-slate-900">{tab === 'Overview' ? 'Monitoring & analytics' : tab}</h2><p className="text-xs text-slate-600">Measured from stored detections, track histories, configured zones, and live host counters.</p></div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <label className="text-[11px] text-slate-600">Camera<select className="field mt-1" value={sourceId} onChange={(e) => setSourceId(e.target.value)}><option value="">All cameras</option>{sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          <label className="text-[11px] text-slate-600">From<input className="field mt-1" type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="text-[11px] text-slate-600">To<input className="field mt-1" type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600" aria-label="Quick date ranges">Quick range: {[[1, 'Day'], [7, 'Week'], [30, 'Month']].map(([days, label]) => <button key={label} type="button" className="btn-secondary" onClick={() => selectPeriod(days)}>Last {label.toLowerCase()}</button>)}<label className="ml-auto">Track zone filter <select className="field ml-2 inline-block w-auto" value={zoneFilter} onChange={(e) => setZoneFilter(e.target.value)}><option value="">All zones</option>{zones.map((zone) => <option key={zone.id} value={zone.id}>{zone.name}</option>)}</select></label></div>

      {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
      {message && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{message}</p>}
      {loading && <p className="text-xs text-slate-500" role="status">Refreshing measurements…</p>}

      {tab === 'Overview' && <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Metric label="Detections" value={overview?.detections?.total ?? '—'} note="Stored boxes in selected range" />
          <Metric label="Active tracks" value={overview?.tracking?.active_tracks ?? '—'} note="Seen in a running feed within 15s" />
          <Metric label="Stale tracks" value={overview?.tracking?.stale_tracks ?? '—'} note="No update for 15s in an active feed" />
          <Metric label="Zone entries" value={countEvent('entry')} note="Require configured polygon zones" />
          <Metric label="Zone exits" value={countEvent('exit')} note="Require configured polygon zones" />
          <Metric label="Mean confidence" value={overview?.detections?.mean_confidence == null ? '—' : `${(overview.detections.mean_confidence * 100).toFixed(1)}%`} note="Measured on stored detections" />
          <Metric label="Line crossings" value={countEvent('line_crossing')} note="Configured lines; both directions" />
        </div>
        <div className="grid gap-4 xl:grid-cols-2">
          <section className="card space-y-3"><h3 className="text-sm font-semibold">Detection volume by {granularity}</h3><div className="flex gap-2">{['day', 'week', 'month'].map((g) => <button key={g} type="button" onClick={() => setGranularity(g)} className={`btn-secondary capitalize ${g === granularity ? 'border-brand-600 text-brand-700' : ''}`}>{g}</button>)}</div><Trend rows={overview?.detections?.trend} /></section>
          <section className="card space-y-3"><h3 className="text-sm font-semibold">Class distribution and confidence</h3>{overview?.detections?.class_distribution?.length ? <div className="space-y-2">{overview.detections.class_distribution.map((row) => <div key={row.class_name} className="grid grid-cols-[minmax(5rem,1fr)_3fr_4rem] items-center gap-2 text-xs"><span className="truncate">{row.class_name}</span><div className="h-2 rounded bg-slate-100"><div className="h-2 rounded bg-brand-600" style={{ width: `${Math.max(1, (row.count / overview.detections.total) * 100)}%` }} /></div><span className="text-right text-slate-600">{row.count} · {row.mean_confidence == null ? '—' : `${(row.mean_confidence * 100).toFixed(0)}%`}</span></div>)}</div> : <Message>No detections in this date range. Counts remain zero until real frames are processed.</Message>}</section>
        </div>
        <div className="grid gap-4 xl:grid-cols-3"><section className="card space-y-2"><h3 className="text-sm font-semibold">People analytics</h3><Metric label="Person detections" value={overview?.people?.detections ?? '—'} note={overview?.people?.reason || 'Actual detections; footfall requires configured lines.'} /><Message>Zone occupancy and entry/exit counts become available after an admin configures zones or crossing lines.</Message></section><section className="card space-y-2"><h3 className="text-sm font-semibold">Vehicle analytics</h3>{overview?.vehicles?.available ? Object.entries(overview.vehicles.counts).map(([name, count]) => <Metric key={name} label={name} value={count} />) : <Message>No supported vehicle classes were detected in this date range.</Message>}<Message>Lane utilization, parking occupancy, and congestion need configured lane/parking zones; physical vehicle speed needs calibration.</Message></section><section className="card space-y-2"><h3 className="text-sm font-semibold">Accuracy metrics</h3><Message>{overview?.performance_metrics?.reason || 'Waiting for analytics data.'}</Message><p className="text-xs text-slate-600">Ground truth not configured. MOTA, IDF1, HOTA, precision, recall, mAP, and F1 are not reported as zero or estimated.</p></section></div>
        <section className="card overflow-x-auto"><div className="mb-3 flex items-center justify-between gap-3"><div><h3 className="text-sm font-semibold">Recent detections</h3><p className="text-xs text-slate-500">Latest stored metadata within the selected time range</p></div><span className="rounded-full bg-slate-100 px-2.5 py-1 text-[10px] text-slate-500">{detections.length} rows</span></div><table className="w-full min-w-[620px] text-left text-xs"><thead className="text-slate-500"><tr><th className="p-2">Time</th><th className="p-2">Source</th><th className="p-2">Track</th><th className="p-2">Class</th><th className="p-2 text-right">Confidence</th></tr></thead><tbody>{detections.slice(0, 8).map((row) => <tr className="border-t border-slate-100" key={row.id}><td className="p-2">{DATE_FMT(row.ts)}</td><td className="p-2">{row.source_name}</td><td className="p-2 font-mono">#{row.track_id}</td><td className="p-2">{row.class_name}</td><td className="p-2 text-right">{(row.confidence * 100).toFixed(1)}%</td></tr>)}</tbody></table>{!detections.length && <p className="py-5 text-center text-sm text-slate-500">No stored detections in this range yet.</p>}</section>
      </div>}

      {tab === 'People & vehicles' && <div className="grid gap-4 xl:grid-cols-2"><section className="card space-y-3"><h3 className="text-sm font-semibold">People analytics</h3><Metric label="Person detections" value={overview?.people?.detections ?? '—'} note={overview?.people?.reason || 'Counted from stored model detections.'} /><Metric label="Zone entries" value={countEvent('entry')} note="Recorded zone-entry events" /><Metric label="Zone exits" value={countEvent('exit')} note="Recorded zone-exit events" /><Message>Footfall totals, peak-hour summaries, and floor occupancy need configured counting zones and sufficient stored observations.</Message></section><section className="card space-y-3"><h3 className="text-sm font-semibold">Vehicle analytics</h3>{overview?.vehicles?.available ? <div className="grid grid-cols-2 gap-3">{Object.entries(overview.vehicles.counts).map(([name, count]) => <Metric key={name} label={name} value={count} note="Stored detections in range" />)}</div> : <Message>No supported vehicle classes were detected in this date range.</Message>}<Message>Lane and parking utilization need configured zones. Physical vehicle speed needs camera calibration. Congestion and queue estimates are unavailable until a calibrated, validated measurement method is configured.</Message></section></div>}

      {tab === 'Alerts' && <div className="space-y-4"><section className="card"><div className="mb-3 flex flex-wrap items-center justify-between gap-2"><div><h3 className="text-sm font-semibold">Alert timeline</h3><p className="text-xs text-slate-500">Events reported by active zone rules and source/session failures</p></div><span className="rounded-full border border-slate-700 px-2.5 py-1 text-[10px] text-slate-400">{alerts.length} recorded</span></div>{alerts.length ? alerts.map((alert) => <article key={alert.id} className="alert-row"><div className="flex flex-wrap items-center justify-between gap-2"><strong className="text-sm">{alert.kind.replaceAll('_', ' ')} · {alert.source_name}</strong><span className={`rounded-full px-2 py-1 text-[10px] ${alert.status === 'unacknowledged' ? 'bg-amber-900/50 text-amber-200' : 'bg-slate-800 text-slate-300'}`}>{alert.status}</span></div><p className="mt-1 text-xs text-slate-400">{alert.message}</p><div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500"><span>{DATE_FMT(alert.occurred_at)}{alert.response_seconds == null ? '' : ` · response ${alert.response_seconds.toFixed(1)}s`}</span>{alert.id.startsWith('event-') && alert.status === 'unacknowledged' && <button type="button" className="btn-secondary px-2 py-1" onClick={() => acknowledge(Number(alert.id.slice(6)))}>Acknowledge</button>}</div></article>) : <Message>No supported alerts are recorded in this range. Configure zones or run a source to generate events.</Message>}</section><section className="card"><h3 className="mb-2 text-sm font-semibold">Event log</h3>{events.length ? events.slice(0, 20).map((event) => <p key={event.id} className="border-t border-slate-100 py-2 text-xs">{DATE_FMT(event.occurred_at)} · {event.source_name} · {event.kind.replaceAll('_', ' ')} · {event.details.zone_name || ''}</p>) : <Message>No event records match the selected filters.</Message>}</section></div>}

      {tab === 'Re-identification' && <section className="card space-y-3"><h3 className="text-sm font-semibold">Cross-camera re-identification</h3><Message tone="warn">Unavailable: the current tracker assigns IDs within one session/camera. No cross-camera identity model or matching results are configured.</Message><p className="text-xs text-slate-500">To enable this feature, configure a compatible person re-identification model, camera-group rules, and validation data. Until then, tracks from different feeds must be treated as separate identities.</p></section>}

      {tab === 'AI performance' && <div className="grid gap-4 lg:grid-cols-2"><section className="card space-y-3"><h3 className="text-sm font-semibold">Evaluation metrics</h3><Message tone="warn">No evaluation dataset with ground-truth labels is configured. Precision, recall, mAP, F1, MOTA, IDF1, and HOTA are unavailable.</Message><p className="text-xs text-slate-500">Add labeled data in the supported evaluation format, run inference on that fixed dataset, then compare predictions to labels at a declared IoU threshold. Runtime FPS and latency are available separately from live processed frames.</p></section><section className="card space-y-3"><h3 className="text-sm font-semibold">Model and drift reports</h3><p className="text-xs text-slate-400">Configured model: {system?.model?.name || 'Not reported'} · device setting: {system?.model?.device_setting || 'Not reported'}</p><Message>No drift baseline or repeated labeled evaluation measurements are configured, so no drift score or trend is shown.</Message></section></div>}

      {tab === 'Investigation' && <div className="grid gap-4 lg:grid-cols-2"><section className="card space-y-3"><h3 className="text-sm font-semibold">Recorded video review</h3><label className="text-xs text-slate-500">Recorded session<select className="field mt-1" value={recordingSession} onChange={(e) => setRecordingSession(e.target.value)}><option value="">Select an authorized recording</option>{sessions.filter((session) => session.record_video).map((session) => <option key={session.id} value={session.id}>{sources.find((source) => source.id === session.source_id)?.name || 'Camera'} · {DATE_FMT(session.created_at)} · {session.status}</option>)}</select></label><button className="btn-secondary" type="button" disabled={!recordingSession} onClick={openRecording}>Load recording</button>{recordingUrl && <video controls className="mt-2 max-h-96 w-full rounded-lg bg-black" src={recordingUrl} />}{!sessions.some((session) => session.record_video) && <Message>There are no authorized recordings to review. Raw frames are not retained unless recording was explicitly enabled and allowed before the session started.</Message>}</section><section className="card space-y-2"><h3 className="text-sm font-semibold">Multi-camera incident timeline</h3><p className="text-xs text-slate-500">Stored detections and events can be compared using the camera and date filters above.</p>{events.slice(0, 20).map((event) => <p key={event.id} className="border-t border-slate-100 py-2 text-xs">{DATE_FMT(event.occurred_at)} · {event.source_name} · {event.kind} · {event.details.zone_name || ''}</p>)}{!events.length && <Message>No event timeline records in this date range.</Message>}<Message>Frame-by-frame review requires an explicitly recorded session. No snapshots are created.</Message></section></div>}

      {tab === 'Cameras' && <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{cameras.map((camera) => <article className="card space-y-3" key={camera.id}><div className="flex items-start justify-between gap-2"><div><h3 className="font-semibold">{camera.name}</h3><p className="text-xs capitalize text-slate-600">{camera.kind} · {camera.location || 'Location not configured'}</p></div><span className={`rounded-full px-2 py-1 text-xs font-semibold ${camera.status === 'online' ? 'bg-emerald-100 text-emerald-800' : camera.status === 'failed' || camera.status === 'stalled' ? 'bg-red-100 text-red-800' : 'bg-slate-100 text-slate-700'}`}>{camera.status.replace('_', ' ')}</span></div><dl className="grid grid-cols-2 gap-2 text-xs"><div><dt className="text-slate-500">Resolution</dt><dd className="font-medium">{camera.resolution || 'Not measured yet'}</dd></div><div><dt className="text-slate-500">Uptime, latest run</dt><dd className="font-medium">{duration(camera.uptime_seconds)}</dd></div><div><dt className="text-slate-500">Frames processed</dt><dd className="font-medium">{camera.frames_processed}</dd></div><div><dt className="text-slate-500">Stream bitrate</dt><dd className="font-medium">Not instrumented</dd></div></dl>{camera.last_frame_at && <p className="text-[11px] text-slate-500">Last processed frame: {DATE_FMT(camera.last_frame_at)}</p>}{camera.error && <Message tone="warn">{camera.error}</Message>}{camera.latitude != null && camera.longitude != null && <a className="text-xs text-brand-700 underline" target="_blank" rel="noreferrer" href={`https://www.openstreetmap.org/?mlat=${camera.latitude}&mlon=${camera.longitude}#map=17/${camera.latitude}/${camera.longitude}`}>Open location map</a>}{isAdmin && <button type="button" className="btn-secondary" onClick={() => saveLocation(camera)}>Edit location</button>}</article>)}{!cameras.length && <Message>No camera sources are configured.</Message>}</div>}

      {tab === 'Detections' && <div className="card overflow-x-auto"><h3 className="mb-3 text-sm font-semibold">Detection log</h3><table className="w-full min-w-[720px] text-left text-xs"><thead className="text-slate-500"><tr><th className="p-2">Time</th><th className="p-2">Camera</th><th className="p-2">Session</th><th className="p-2">Frame</th><th className="p-2">Track</th><th className="p-2">Class</th><th className="p-2">Confidence</th></tr></thead><tbody>{detections.map((row) => <tr className="border-t border-slate-100" key={row.id}><td className="p-2">{DATE_FMT(row.ts)}</td><td className="p-2">{row.source_name}</td><td className="p-2 font-mono">{String(row.session_id).slice(0, 8)}</td><td className="p-2">{row.frame_index}</td><td className="p-2">{row.track_id}</td><td className="p-2">{row.class_name}</td><td className="p-2">{(row.confidence * 100).toFixed(1)}%</td></tr>)}</tbody></table>{!detections.length && <p className="py-5 text-center text-sm text-slate-500">No detection rows match this filter.</p>}</div>}

      {tab === 'Tracking' && <div className="space-y-4"><section className="card flex flex-wrap items-end gap-3"><label className="min-w-52 flex-1 text-xs text-slate-600">Search by class or track ID<input className="field mt-1" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="person, car, or 42" /></label><p className="text-xs text-slate-500">Track IDs are scoped to one session/camera.</p></section><div className="card overflow-x-auto"><h3 className="mb-3 text-sm font-semibold">Track history and journeys</h3><table className="w-full min-w-[820px] text-left text-xs"><thead className="text-slate-500"><tr><th className="p-2">Camera / class</th><th className="p-2">Track</th><th className="p-2">First → last</th><th className="p-2">Dwell</th><th className="p-2">Movement</th><th className="p-2">Hits</th><th className="p-2">Session</th></tr></thead><tbody>{tracks.map((track) => <tr key={`${track.session_id}-${track.track_id}`} className="border-t border-slate-100"><td className="p-2">{track.source_name} · {track.class_name}</td><td className="p-2">{track.track_id}</td><td className="p-2">{DATE_FMT(track.first_seen)}<br />{DATE_FMT(track.last_seen)}</td><td className="p-2">{duration(track.dwell_seconds)}</td><td className="p-2">{track.direction || '—'} · {track.normalized_frame_units_per_second == null ? '—' : `${track.normalized_frame_units_per_second.toFixed(3)} frame units/s`}</td><td className="p-2">{track.hits}</td><td className="p-2 capitalize">{track.session_status}</td></tr>)}</tbody></table>{!tracks.length && <p className="py-5 text-center text-sm text-slate-500">No stored tracks match this search.</p>}</div><section className="card"><h3 className="mb-2 text-sm font-semibold">Observed origin → destination routes</h3><p className="mb-2 text-xs text-slate-500">Image-space 10 × 10 cells; values are derived from stored trajectory endpoints.</p><div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">{routes.slice(0, 12).map((r, i) => <p key={i} className="rounded-lg bg-slate-50 p-2 text-xs">{r.class_name}: ({r.origin_x},{r.origin_y}) → ({r.destination_x},{r.destination_y}) · {r.track_count} tracks</p>)}</div>{!routes.length && <p className="text-sm text-slate-500">No trajectory routes were recorded for this range.</p>}</section><Message tone="warn">Physical speed, real-world route distances, and cross-camera re-identification are unavailable without camera calibration and a configured cross-camera identity model.</Message></div>}

      {tab === 'Heatmaps' && <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,20rem)]"><section className="card space-y-3"><div className="flex flex-wrap items-center justify-between gap-2"><div><h3 className="text-sm font-semibold">{heatmapType[0].toUpperCase() + heatmapType.slice(1)} heatmap</h3><p className="text-xs text-slate-500">Filtered by selected camera and date range.</p></div><select className="field w-auto" value={heatmapType} onChange={(e) => setHeatmapType(e.target.value)}><option value="occupancy">Occupancy</option><option value="movement">Movement</option><option value="crowd">People/crowd</option><option value="vehicle">Vehicle density</option></select></div><HeatGrid cells={heatmap?.cells} /><p className="text-xs text-slate-600">{heatmap?.total_observations ?? 0} stored observations · each cell is normalized frame position.</p>{heatmap?.reason && <Message>{heatmap.reason}</Message>}</section><section className="card space-y-2"><h3 className="text-sm font-semibold">Interpretation</h3><Message>Heatmaps show stored detection centers or stored trajectory points, not calibrated floor plans.</Message><Message tone="warn">Ground plane calibration is needed for physical crowd density, real-world occupancy areas, and comparable counts across camera angles.</Message></section></div>}

      {tab === 'Zones & events' && <div className="grid gap-4 xl:grid-cols-2"><section className="card space-y-3"><h3 className="text-sm font-semibold">Virtual zones and crossing lines</h3>{isAdmin ? <form className="grid gap-2 sm:grid-cols-2" onSubmit={createZone}><label className="text-xs text-slate-600">Camera<select className="field mt-1" value={zoneSource} onChange={(e) => setZoneSource(e.target.value)} required><option value="">Select camera</option>{sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label><label className="text-xs text-slate-600">Name<input className="field mt-1" value={zoneForm.name} onChange={(e) => onChangeZone('name', e.target.value)} required /></label><label className="text-xs text-slate-600">Shape<select className="field mt-1" value={zoneForm.shape} onChange={(e) => onChangeZone('shape', e.target.value)}><option value="line">Line</option><option value="polygon">Polygon</option></select></label><label className="text-xs text-slate-600">Rule<select className="field mt-1" value={zoneForm.rule} onChange={(e) => onChangeZone('rule', e.target.value)}><option value="count">Directional count</option>{zoneForm.shape === 'polygon' && <><option value="restricted">Restricted-area intrusion</option><option value="loitering">Loitering duration</option></>}</select></label><label className="text-xs text-slate-600">Direction<select className="field mt-1" value={zoneForm.direction} onChange={(e) => onChangeZone('direction', e.target.value)}><option value="both">Both</option><option value="a_to_b">A to B only</option><option value="b_to_a">B to A only</option></select></label>{zoneForm.rule === 'loitering' && <label className="text-xs text-slate-600">Loiter threshold (seconds)<input className="field mt-1" type="number" min="1" value={zoneForm.dwell_seconds} onChange={(e) => onChangeZone('dwell_seconds', e.target.value)} /></label>}<label className="text-xs text-slate-600 sm:col-span-2">Normalized points JSON<textarea className="field mt-1 min-h-20 font-mono" value={zoneForm.points} onChange={(e) => onChangeZone('points', e.target.value)} /></label><p className="text-[11px] text-slate-500 sm:col-span-2">Coordinates use 0–1 frame fractions. A line uses 2 points; a polygon uses at least 3. For a browser camera, use the video overlay coordinate orientation. Rules load when the next feed starts.</p><button type="submit" className="btn-primary sm:col-span-2" disabled={!zoneSource}>Save zone</button></form> : <Message>Only administrators can configure or delete camera zones.</Message>}{zones.map((zone) => <div key={zone.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-xs"><span><strong>{zone.name}</strong> · {zone.shape} · {zone.rule} · {sources.find((s) => s.id === zone.source_id)?.name || 'camera'}</span>{isAdmin && <button type="button" className="btn-danger" onClick={() => deleteZone(zone)}>Delete</button>}</div>)}{!zones.length && <p className="text-xs text-slate-500">No virtual zones are configured.</p>}</section><section className="card space-y-3"><div className="flex items-center justify-between"><h3 className="text-sm font-semibold">Event timeline and alerts</h3><button type="button" className="btn-secondary" onClick={load}>Refresh</button></div>{alerts.slice(0, 6).map((alert) => <div key={alert.id} className={`rounded-lg border p-2 text-xs ${alert.status === 'unacknowledged' ? 'border-amber-200 bg-amber-50' : 'border-slate-200'}`}><p className="font-semibold">{alert.kind.replace('_', ' ')} · {alert.source_name}</p><p>{alert.message}</p><p className="text-slate-500">{DATE_FMT(alert.occurred_at)} · {alert.response_seconds == null ? alert.status : `response ${alert.response_seconds.toFixed(1)}s`}</p></div>)}{events.slice(0, 20).map((item) => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 py-2 text-xs"><span><strong>{item.kind.replace('_', ' ')}</strong> · {item.details.zone_name || item.source_name} · track {item.track_id ?? '—'}<br /><span className="text-slate-500">{DATE_FMT(item.occurred_at)} · {item.acknowledged ? `acknowledged ${DATE_FMT(item.acknowledged_at)}` : 'open'}</span></span>{!item.acknowledged && <button type="button" className="btn-secondary" onClick={() => acknowledge(item.id)}>Acknowledge</button>}</div>)}{!events.length && !alerts.length && <Message>No stored zone events or failed-session alerts in the selected range.</Message>}</section></div>}

      {tab === 'Health' && <div className="space-y-4"><div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6"><Metric label="CPU" value={system?.cpu ? `${system.cpu.utilization_percent.toFixed(1)}%` : '—'} note={`${system?.cpu?.logical_cores ?? '—'} logical cores`} /><Metric label="Memory" value={system?.memory ? `${system.memory.utilization_percent}%` : '—'} note={system?.memory ? `${(system.memory.used_bytes / 1073741824).toFixed(1)} / ${(system.memory.total_bytes / 1073741824).toFixed(1)} GB` : ''} /><Metric label="Disk" value={system?.disk ? `${system.disk.utilization_percent}%` : '—'} note={system?.disk ? `${(system.disk.used_bytes / 1073741824).toFixed(1)} / ${(system.disk.total_bytes / 1073741824).toFixed(1)} GB` : ''} /><Metric label="GPU" value={system?.gpu?.available ? `${system.gpu.utilization_percent}%` : 'Not detected'} note={system?.gpu?.reason} /><Metric label="Network sent" value={system ? `${(system.network.bytes_sent_total / 1048576).toFixed(1)} MB` : '—'} note="Cumulative host counter" /><Metric label="Network received" value={system ? `${(system.network.bytes_received_total / 1048576).toFixed(1)} MB` : '—'} note="Cumulative host counter" /></div><div className="grid gap-4 lg:grid-cols-2"><section className="card"><h3 className="mb-2 text-sm font-semibold">Configured model</h3><p className="text-sm">{system?.model?.name || '—'} · {system?.model?.device_setting || '—'} · image size {system?.model?.image_size || '—'}</p><p className="mt-2 text-xs text-slate-500">Runtime changes are not applied from this dashboard; update server configuration and restart workers.</p></section><section className="card"><h3 className="mb-2 text-sm font-semibold">Drift monitoring</h3><Message>{system?.drift?.reason || 'No drift baseline configured.'}</Message><p className="mt-2 text-xs text-slate-500">No drift score is shown without a measured baseline and evaluation process.</p></section></div><Message>Network values are host-wide cumulative counters, not throughput. Per-camera bitrate is not measured.</Message></div>}

      {tab === 'Reports' && <div className="grid gap-4 lg:grid-cols-2"><section className="card space-y-3"><h3 className="text-sm font-semibold">Date-range analytics report</h3><label className="text-xs text-slate-600">Format<select className="field mt-1" value={reportFormat} onChange={(e) => setReportFormat(e.target.value)}><option value="csv">CSV</option><option value="json">JSON</option><option value="xlsx">Excel workbook</option><option value="pdf">PDF summary</option></select></label><button className="btn-primary" type="button" onClick={report}>Download report</button><Message>Exports include counts and confidence calculated from stored rows. Evaluation scores remain unavailable without ground-truth labels.</Message></section><section className="card space-y-2"><h3 className="text-sm font-semibold">Incident recording review</h3><label className="text-xs text-slate-600">Recorded session<select className="field mt-1" value={recordingSession} onChange={(e) => setRecordingSession(e.target.value)}><option value="">Select a session</option>{sessions.filter((session) => session.record_video).map((session) => <option key={session.id} value={session.id}>{sources.find((source) => source.id === session.source_id)?.name || 'Camera'} · {DATE_FMT(session.created_at)} · {session.status}</option>)}</select></label><button className="btn-secondary" type="button" disabled={!recordingSession} onClick={openRecording}>Load authorized recording</button>{recordingUrl && <video controls className="mt-2 max-h-96 w-full rounded-lg bg-black" src={recordingUrl} />}{!sessions.some((session) => session.record_video) && <Message>Raw video was not recorded. Review uses only videos explicitly recorded under the existing recording setting; no snapshots are created.</Message>}</section><section className="card space-y-2 lg:col-span-2"><h3 className="text-sm font-semibold">Incident timeline</h3><p className="text-xs text-slate-500">Detection and event timestamps can be filtered above by camera and date. Frames are not saved separately, so frame review requires an authorized recording.</p>{events.slice(0, 20).map((event) => <p key={event.id} className="border-t border-slate-100 py-2 text-xs">{DATE_FMT(event.occurred_at)} · {event.source_name} · {event.kind} · {event.details.zone_name || ''}</p>)}</section></div>}

      {tab === 'Admin' && isAdmin && <div className="grid gap-4 lg:grid-cols-2"><section className="card overflow-x-auto"><h3 className="mb-3 text-sm font-semibold">Audit activity</h3><table className="w-full min-w-[520px] text-left text-xs"><thead className="text-slate-500"><tr><th className="p-2">Time</th><th className="p-2">Account</th><th className="p-2">Action</th><th className="p-2">Object</th><th className="p-2">Details</th></tr></thead><tbody>{audit.map((row) => <tr key={row.id} className="border-t border-slate-100"><td className="p-2">{DATE_FMT(row.created_at)}</td><td className="p-2">{row.username}</td><td className="p-2">{row.action}</td><td className="p-2">{row.entity_type}</td><td className="p-2">{JSON.stringify(row.details)}</td></tr>)}</tbody></table>{!audit.length && <p className="text-sm text-slate-500">No recorded admin or account activity yet.</p>}</section><section className="card space-y-2"><h3 className="text-sm font-semibold">Runtime controls and capabilities</h3><p className="text-xs">Model: {system?.model?.name || '—'}</p><p className="text-xs">Device: {system?.model?.device_setting || '—'}</p><p className="text-xs">Resolution: {system?.model?.image_size || '—'} pixels</p><Message>Camera metadata and zone rules can be managed here. Model weights, GPU selection, RTSP enablement, recording policy, and global runtime settings remain controlled by the local .env file and worker restart; this dashboard does not pretend to hot-reload them.</Message></section></div>}
    </section>
  )
}
