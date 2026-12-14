// Measures real round-trip time in the browser: time from sending a camera frame until its result comes back.
// Uses only the browser's own clock, so it does not depend on the server clock.

const sent = new Map()
let nextId = 1

export function nextFrameId() {
  const id = nextId
  nextId = (nextId + 1) >>> 0 || 1
  return id
}

export function markSent(frameId, now = performance.now()) {
  sent.set(frameId, now)
  if (sent.size > 200) sent.delete(sent.keys().next().value)
}

export function consume(frameId, now = performance.now()) {
  const t = sent.get(frameId)
  if (t === undefined) return null
  // A result for frame N also means every older frame is done (it was processed or dropped).
  for (const id of [...sent.keys()]) if (id <= frameId) sent.delete(id)
  return now - t
}

// Frames still waiting for a result. Entries older than 3 seconds are ignored so a restarted worker cannot block sending.
export function inFlight(now = performance.now()) {
  let n = 0
  for (const t of sent.values()) if (now - t < 3000) n++
  return n
}

export function reset() {
  sent.clear()
}
