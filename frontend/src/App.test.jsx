import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }))

function mockApi({ setupRequired = false, sources = [] } = {}) {
  global.fetch = vi.fn((url) => {
    if (url.startsWith('/api/health')) return json({ status: 'ok', database: true, redis: true, auth_required: true })
    if (url.startsWith('/api/auth/status')) return json({ setup_required: setupRequired })
    if (url.startsWith('/api/auth/me')) return json({ id: 'u1', username: 'viewer', role: 'user' })
    if (url.startsWith('/api/config'))
      return json({ rtsp_enabled: false, local_camera_enabled: false, allow_recording: false, max_upload_mb: 200, allowed_extensions: ['.mp4'], retention_days: 30 })
    if (url.startsWith('/api/workers')) return json([{ worker_id: 'w1' }])
    if (url.startsWith('/api/sources')) return json(sources)
    if (url.startsWith('/api/sessions')) return json([])
    return json({ detail: 'not found' }, 404)
  })
}

describe('App', () => {
  beforeEach(() => sessionStorage.clear())
  afterEach(() => vi.restoreAllMocks())

  it('shows the username and password form', async () => {
    mockApi()
    render(<App />)
    expect(await screen.findByLabelText(/username/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/password/i)).toBeInTheDocument()
  })

  it('shows the dashboard, status chips and a source from the API', async () => {
    mockApi({
      sources: [{ id: 's1', name: 'Gate camera', kind: 'file', uri: null, created_at: '2026-01-01T00:00:00Z', active_session_id: null }],
    })
    sessionStorage.setItem('fieldvision_token', 'test-session')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'FieldVision AI' })).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Monitoring & analytics' })).toBeInTheDocument()
    expect(await screen.findAllByText('Gate camera')).not.toHaveLength(0)
    await waitFor(() => expect(screen.getByText(/Workers: 1 online/)).toBeInTheDocument())
    expect(screen.getByText(/not saved/i)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Live monitor' })[0])
    expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled()
  })

  it('shows a clear message when the server is unreachable', async () => {
    global.fetch = vi.fn(() => Promise.reject(new TypeError('failed')))
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot reach the server/i)
  })
})
