import { formatNumber } from '../lib/format'

function Metric({ label, value, hint }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
      <dt className="text-xs font-medium text-slate-600">{label}</dt>
      <dd className="text-lg font-semibold text-brand-800">{value}</dd>
      {hint && <p className="text-[11px] text-slate-500">{hint}</p>}
    </div>
  )
}

// Every number here comes from the worker or from this browser's own clock. Nothing is estimated.
export default function MetricsBar({ latest, rttMs, isCamera, trackCount }) {
  const m = latest?.metrics
  const latencyValue = isCamera ? rttMs : m?.server_latency_ms
  return (
    <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6" aria-label="Live measurements">
      <Metric label="Processing FPS" value={formatNumber(m?.fps, 1)} hint="frames the worker finishes per second" />
      <Metric label="Detect time" value={formatNumber(m?.infer_ms, 0, ' ms')} hint="YOLOv8 per frame" />
      <Metric label="Track time" value={formatNumber(m?.track_ms, 0, ' ms')} hint="Deep SORT per frame" />
      <Metric
        label="Latency"
        value={formatNumber(latencyValue, 0, ' ms')}
        hint={isCamera ? 'send → result, measured in this browser' : 'frame read → result, measured on the server'}
      />
      <Metric label="Dropped frames" value={m ? m.dropped_frames : '–'} hint="skipped to stay live" />
      <Metric label="IDs seen" value={latest ? trackCount : '–'} hint="unique tracking IDs this view" />
    </dl>
  )
}
