export function formatNumber(value, digits = 1, unit = '') {
  if (value === null || value === undefined || Number.isNaN(value)) return '–'
  return `${Number(value).toFixed(digits)}${unit}`
}

export function percent(value) {
  if (value === null || value === undefined) return '–'
  return `${Math.round(value * 100)}%`
}

// "datetime-local" gives "2026-11-21T10:30" in the user's time zone; the API wants a full ISO time.
export function localInputToIso(value) {
  if (!value) return ''
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '' : d.toISOString()
}

export function statusLabel(status) {
  const labels = {
    pending: 'Starting…',
    running: 'Running',
    stopping: 'Stopping…',
    stopped: 'Stopped',
    completed: 'Finished',
    failed: 'Failed',
  }
  return labels[status] || 'Idle'
}
