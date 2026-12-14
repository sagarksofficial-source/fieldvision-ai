// Small wrapper around fetch. The short-lived account session lives in this browser tab (sessionStorage).

const TOKEN_KEY = 'fieldvision_token'

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

export function getToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function setToken(token) {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token)
    else sessionStorage.removeItem(TOKEN_KEY)
  } catch {
    /* private mode: keep going without saving */
  }
}

function headers(extra = {}) {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}`, ...extra } : { ...extra }
}

async function errorFrom(res) {
  let detail = ''
  try {
    const data = await res.json()
    detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
  } catch {
    /* not JSON */
  }
  const friendly = {
    401: 'Your session expired. Sign in again.',
    413: 'That file is too large.',
    429: 'Too many requests. Please wait a moment.',
  }
  return new ApiError(detail || friendly[res.status] || `Server error (${res.status})`, res.status)
}

async function request(path, { method = 'GET', json, form } = {}) {
  let res
  try {
    res = await fetch(path, {
      method,
      headers: headers(json ? { 'Content-Type': 'application/json' } : {}),
      body: json ? JSON.stringify(json) : form,
    })
  } catch {
    throw new ApiError('Cannot reach the server. Is the API running?', 0)
  }
  if (!res.ok) throw await errorFrom(res)
  return res.status === 204 ? null : res.json()
}

export const api = {
  health: () => request('/api/health'),
  authStatus: () => request('/api/auth/status'),
  login: (username, password) => request('/api/auth/login', { method: 'POST', json: { username, password } }),
  bootstrap: (username, password) => request('/api/auth/bootstrap', { method: 'POST', json: { username, password } }),
  me: () => request('/api/auth/me'),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  users: () => request('/api/admin/users'),
  createUser: (body) => request('/api/admin/users', { method: 'POST', json: body }),
  updateUser: (id, body) => request(`/api/admin/users/${id}`, { method: 'PATCH', json: body }),
  deleteUser: (id) => request(`/api/admin/users/${id}`, { method: 'DELETE' }),
  config: () => request('/api/config'),
  workers: () => request('/api/workers'),
  sources: () => request('/api/sources'),
  createSource: (body) => request('/api/sources', { method: 'POST', json: body }),
  uploadVideo: (file, name) => {
    const form = new FormData()
    form.append('file', file)
    if (name) form.append('name', name)
    return request('/api/sources/upload', { method: 'POST', form })
  },
  deleteSource: (id) => request(`/api/sources/${id}`, { method: 'DELETE' }),
  updateSourceSettings: (id, body) => request(`/api/sources/${id}/settings`, { method: 'PATCH', json: body }),
  startSession: (sourceId, recordVideo = false) =>
    request('/api/sessions', { method: 'POST', json: { source_id: sourceId, record_video: recordVideo } }),
  stopSession: (id) => request(`/api/sessions/${id}/stop`, { method: 'POST' }),
  sessions: (limit = 100) => request(`/api/sessions?limit=${limit}`),
  recordingUrl: (id) => `/api/sessions/${id}/recording`,
  analyticsOverview: (params = {}) => request(`/api/analytics/overview?${new URLSearchParams(params)}`),
  cameraStatus: () => request('/api/analytics/cameras'),
  heatmap: (params = {}) => {
    const query = { ...params }
    if (query.type) {
      query.heatmap_type = query.type
      delete query.type
    }
    return request(`/api/analytics/heatmap?${new URLSearchParams(query)}`)
  },
  tracks: (params = {}) => request(`/api/analytics/tracks?${new URLSearchParams(params)}`),
  routes: (params = {}) => request(`/api/analytics/routes?${new URLSearchParams(params)}`),
  detectionLog: (params = {}) => request(`/api/analytics/detections?${new URLSearchParams(params)}`),
  events: (params = {}) => request(`/api/analytics/events?${new URLSearchParams(params)}`),
  acknowledgeEvent: (id) => request(`/api/analytics/events/${id}/acknowledge`, { method: 'POST' }),
  alerts: () => request('/api/analytics/alerts'),
  zones: (sourceId = '') => request(`/api/analytics/zones${sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : ''}`),
  createZone: (body) => request('/api/analytics/zones', { method: 'POST', json: body }),
  deleteZone: (id) => request(`/api/analytics/zones/${id}`, { method: 'DELETE' }),
  systemMetrics: () => request('/api/analytics/system'),
  auditLog: (limit = 200) => request(`/api/admin/audit?limit=${limit}`),
  wsTicket: () => request('/api/auth/ws-ticket', { method: 'POST' }),
}

export async function openSocket(path) {
  const { ticket } = await api.wsTicket()
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${scheme}://${window.location.host}${path}?ticket=${encodeURIComponent(ticket)}`)
  ws.binaryType = 'arraybuffer'
  return ws
}

// The export needs the token header, so it is fetched and saved as a file instead of a plain link.
export async function downloadExport(params) {
  const query = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v) query.set(k, v)
  let res
  try {
    res = await fetch(`/api/export?${query}`, { headers: headers() })
  } catch {
    throw new ApiError('Cannot reach the server. Is the API running?', 0)
  }
  if (!res.ok) throw await errorFrom(res)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `fieldvision-${params.kind || 'detections'}.${params.format || 'csv'}`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

async function saveAuthenticatedFile(path, filename) {
  let res
  try {
    res = await fetch(path, { headers: headers() })
  } catch {
    throw new ApiError('Cannot reach the server. Is the API running?', 0)
  }
  if (!res.ok) throw await errorFrom(res)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export function downloadReport(params) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) if (value !== '' && value != null) query.set(key, value)
  return saveAuthenticatedFile(`/api/analytics/report?${query}`, `fieldvision-report.${params.format || 'csv'}`)
}

export function fetchRecording(sessionId) {
  return fetch(api.recordingUrl(sessionId), { headers: headers() }).then(async (res) => {
    if (!res.ok) throw await errorFrom(res)
    return URL.createObjectURL(await res.blob())
  })
}
