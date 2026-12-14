import { useEffect, useState } from 'react'
import { openSocket } from '../lib/api'
import { inFlight, markSent, nextFrameId, reset } from '../lib/latency'

const MAX_IN_FLIGHT = 4 // do not send more pictures than the server can answer (adaptive backpressure)
const MAX_BUFFERED = 512 * 1024
const MAX_WIDTH = 640

export function cameraMessage(error) {
  const map = {
    NotAllowedError: 'Camera permission was denied. Allow the camera in the browser address bar, then try again.',
    NotFoundError: 'No camera was found on this device.',
    NotReadableError: 'The camera is being used by another program. Close it and try again.',
    OverconstrainedError: 'This camera cannot provide the requested video size.',
  }
  return map[error?.name] || error?.message || 'Could not start the camera.'
}

// Opens the laptop camera with getUserMedia and sends small JPEG pictures to the server.
export function useCameraStreamer({ sessionId, enabled, fps = 8, videoRef }) {
  const [state, setState] = useState('idle') // idle | starting | streaming | error
  const [error, setError] = useState('')

  useEffect(() => {
    if (!enabled || !sessionId) {
      setState('idle')
      return undefined
    }
    let stopped = false
    let stream = null
    let ws = null
    let timer = null
    const canvas = document.createElement('canvas')

    const sendFrame = () => {
      const video = videoRef.current
      if (!video || video.readyState < 2 || !ws || ws.readyState !== WebSocket.OPEN) return
      if (ws.bufferedAmount > MAX_BUFFERED || inFlight() >= MAX_IN_FLIGHT) return
      const scale = Math.min(1, MAX_WIDTH / (video.videoWidth || MAX_WIDTH))
      canvas.width = Math.round(video.videoWidth * scale)
      canvas.height = Math.round(video.videoHeight * scale)
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height)
      canvas.toBlob(
        async (blob) => {
          if (!blob || !ws || ws.readyState !== WebSocket.OPEN) return
          const jpeg = new Uint8Array(await blob.arrayBuffer())
          const id = nextFrameId()
          const out = new Uint8Array(4 + jpeg.length)
          new DataView(out.buffer).setUint32(0, id) // 4-byte frame number, then the JPEG
          out.set(jpeg, 4)
          markSent(id)
          ws.send(out)
        },
        'image/jpeg',
        0.7,
      )
    }

    async function start() {
      setState('starting')
      setError('')
      if (!navigator.mediaDevices?.getUserMedia) {
        setError('The camera only works on https:// pages or on http://localhost. Open the secure address and try again.')
        setState('error')
        return
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
          audio: false,
        })
      } catch (e) {
        setError(cameraMessage(e))
        setState('error')
        return
      }
      if (stopped) {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      const video = videoRef.current
      if (video) {
        video.srcObject = stream
        await video.play().catch(() => {})
      }
      try {
        ws = await openSocket(`/ws/ingest/${sessionId}`)
      } catch (e) {
        setError(e.message || 'Could not connect to the server.')
        setState('error')
        return
      }
      ws.onopen = () => {
        if (stopped) return
        setState('streaming')
        timer = setInterval(sendFrame, 1000 / fps)
      }
      ws.onclose = () => {
        if (stopped) return
        clearInterval(timer)
        setError('The connection to the server closed. Stop and start the camera again.')
        setState('error')
      }
    }

    start()
    return () => {
      stopped = true
      clearInterval(timer)
      if (ws) ws.close()
      if (stream) stream.getTracks().forEach((t) => t.stop())
      if (videoRef.current) videoRef.current.srcObject = null
      reset()
    }
  }, [enabled, sessionId, fps, videoRef])

  return { state, error }
}
