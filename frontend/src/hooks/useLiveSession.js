import { useEffect, useRef, useState } from 'react'
import { openSocket } from '../lib/api'
import { consume } from '../lib/latency'
import { updateTrails } from '../lib/trails'

// Receives live results for one session. Reconnects by itself if the connection drops.
export function useLiveSession(sessionId) {
  const [connection, setConnection] = useState('idle') // idle | connecting | open | closed
  const [latest, setLatest] = useState(null)
  const [status, setStatus] = useState(null)
  const [rttMs, setRttMs] = useState(null)
  const [trackCount, setTrackCount] = useState(0)
  const trailsRef = useRef(new Map())

  useEffect(() => {
    trailsRef.current = new Map()
    setLatest(null)
    setStatus(null)
    setRttMs(null)
    setTrackCount(0)
    if (!sessionId) {
      setConnection('idle')
      return undefined
    }
    let closed = false
    let ws = null
    let timer = null
    let retry = 0
    const seen = new Set()

    const schedule = () => {
      retry += 1
      timer = setTimeout(connect, Math.min(1000 * 2 ** retry, 8000))
    }

    async function connect() {
      if (closed) return
      setConnection('connecting')
      try {
        ws = await openSocket(`/ws/live/${sessionId}`)
      } catch {
        setConnection('closed')
        schedule()
        return
      }
      ws.onopen = () => {
        retry = 0
        setConnection('open')
      }
      ws.onmessage = (event) => {
        let msg
        try {
          msg = JSON.parse(event.data)
        } catch {
          return
        }
        if (msg.type === 'result') {
          updateTrails(trailsRef.current, msg.objects)
          for (const o of msg.objects) seen.add(o.track_id)
          setTrackCount(seen.size)
          if (msg.frame_id !== null && msg.frame_id !== undefined) {
            const rtt = consume(msg.frame_id)
            if (rtt !== null) setRttMs(rtt)
          }
          setLatest(msg)
        } else if (msg.type === 'status') {
          setStatus(msg)
        }
      }
      ws.onclose = () => {
        if (closed) return
        setConnection('closed')
        schedule()
      }
      ws.onerror = () => ws?.close()
    }

    connect()
    return () => {
      closed = true
      clearTimeout(timer)
      if (ws) ws.close()
    }
  }, [sessionId])

  return { connection, latest, status, rttMs, trackCount, trailsRef }
}
