function Chip({ ok, label, detail }) {
  const color = ok === null ? 'bg-slate-100 text-slate-700' : ok ? 'bg-emerald-50 text-emerald-800' : 'bg-red-50 text-red-800'
  const dot = ok === null ? 'bg-slate-400' : ok ? 'bg-emerald-500' : 'bg-red-500'
  return (
    <li className={`flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium ${color}`}>
      <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden="true" />
      <span>
        {label}: {detail}
      </span>
    </li>
  )
}

export default function StatusBar({ health, workers, connection }) {
  const api = health ? health.status === 'ok' || health.status === 'degraded' : false
  const live = { open: 'connected', connecting: 'connecting…', closed: 'reconnecting…', idle: 'not watching' }[connection] || '–'
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Connection status" aria-live="polite">
      <Chip ok={health ? api : false} label="Server" detail={health ? 'online' : 'offline'} />
      <Chip ok={health ? health.database : null} label="Database" detail={health ? (health.database ? 'ok' : 'down') : '–'} />
      <Chip ok={health ? health.redis : null} label="Queue" detail={health ? (health.redis ? 'ok' : 'down') : '–'} />
      <Chip ok={workers === null ? null : workers > 0} label="Workers" detail={workers === null ? '–' : `${workers} online`} />
      <Chip ok={connection === 'open' ? true : connection === 'idle' ? null : false} label="Live results" detail={live} />
    </ul>
  )
}
