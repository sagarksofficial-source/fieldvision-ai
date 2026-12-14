import { useEffect, useRef, useState } from 'react'
import { colorForId } from '../lib/trails'
import { percent } from '../lib/format'

// One panel for every kind of feed.
//  - laptop camera: the live <video> is shown, boxes are drawn on top
//  - video file / RTSP: the worker sends a small preview picture with each result
// Boxes arrive as fractions (0..1) of the frame, so they fit at any size.
export default function VideoPanel({ source, latest, trailsRef, videoRef, cameraState, cameraError, status }) {
  const boxRef = useRef(null)
  const canvasRef = useRef(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const [aspect, setAspect] = useState(4 / 3)
  const isCamera = source?.kind === 'browser'
  const showVideo = isCamera && cameraState === 'streaming'

  useEffect(() => {
    if (latest?.width && latest?.height) setAspect(latest.width / latest.height)
  }, [latest?.width, latest?.height])

  useEffect(() => {
    const el = boxRef.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }))
    ro.observe(el)
    setSize({ w: el.clientWidth, h: el.clientHeight })
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !size.w) return
    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.round(size.w * dpr)
    canvas.height = Math.round(size.h * dpr)
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, size.w, size.h)
    if (!latest) return
    ctx.lineJoin = 'round'
    ctx.font = '600 12px system-ui, sans-serif'
    for (const [id, t] of trailsRef.current) {
      if (t.points.length < 2) continue
      ctx.strokeStyle = colorForId(id)
      ctx.globalAlpha = 0.85
      ctx.lineWidth = 2
      ctx.beginPath()
      t.points.forEach(([x, y], i) => (i ? ctx.lineTo(x * size.w, y * size.h) : ctx.moveTo(x * size.w, y * size.h)))
      ctx.stroke()
    }
    ctx.globalAlpha = 1
    for (const o of latest.objects) {
      const [x1, y1, x2, y2] = o.box
      const color = colorForId(o.track_id)
      ctx.strokeStyle = color
      ctx.lineWidth = 2.5
      ctx.strokeRect(x1 * size.w, y1 * size.h, (x2 - x1) * size.w, (y2 - y1) * size.h)
      const label = `#${o.track_id} ${o.class_name} ${percent(o.confidence)}`
      const tw = ctx.measureText(label).width + 8
      const ly = Math.max(0, y1 * size.h - 18)
      ctx.fillStyle = color
      ctx.fillRect(x1 * size.w, ly, tw, 18)
      ctx.fillStyle = '#fff'
      ctx.fillText(label, x1 * size.w + 4, ly + 13)
    }
  }, [latest, size, trailsRef])

  let message = ''
  if (!source) message = 'Add a source on the left, then press Start.'
  else if (cameraError) message = cameraError
  else if (isCamera && cameraState === 'starting') message = 'Starting the camera… allow access if the browser asks.'
  else if (status?.state === 'reconnecting') message = 'Camera connection lost. Trying to reconnect…'
  else if (status?.state === 'failed') message = `Feed stopped: ${status.error || 'unknown problem'}`
  else if (!latest && source?.active_session_id) message = 'Waiting for the first result…'
  else if (!latest && source) message = 'Press Start to begin detecting.'

  return (
    <section className="card p-2 sm:p-3" aria-labelledby="video-title">
      <div className="mb-2 flex items-center justify-between px-1">
        <h2 id="video-title" className="text-sm font-semibold text-slate-900">
          {source ? source.name : 'Live video'}
        </h2>
        {status?.state === 'ended' && <span className="text-xs text-slate-600">Feed finished</span>}
      </div>
      <div
        ref={boxRef}
        className="relative w-full overflow-hidden rounded-lg bg-slate-900"
        style={{ aspectRatio: aspect }}
        role="img"
        aria-label={source ? `Live view of ${source.name} with detected objects outlined` : 'Live video area'}
      >
        {/* This <video> stays mounted so the camera keeps streaming even while another source is being viewed. */}
        <video
          ref={videoRef}
          muted
          playsInline
          className={showVideo ? 'absolute inset-0 h-full w-full object-fill' : 'pointer-events-none absolute h-px w-px opacity-0'}
        />
        {!isCamera && latest?.preview && (
          <img
            alt=""
            src={`data:image/jpeg;base64,${latest.preview}`}
            className="absolute inset-0 h-full w-full object-fill"
          />
        )}
        <canvas ref={canvasRef} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true" />
        {message && (
          <div className="absolute inset-0 flex items-center justify-center p-6 text-center text-sm text-slate-100" role="status">
            {message}
          </div>
        )}
      </div>
    </section>
  )
}
