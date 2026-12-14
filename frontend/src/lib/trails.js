// Trajectory trails: remember the recent centre points of every tracked ID in the browser.

export const MAX_POINTS = 40
export const TRAIL_TTL_MS = 2500

export function updateTrails(trails, objects, now = Date.now(), { maxPoints = MAX_POINTS, ttlMs = TRAIL_TTL_MS } = {}) {
  for (const o of objects) {
    const cx = (o.box[0] + o.box[2]) / 2
    const cy = (o.box[1] + o.box[3]) / 2
    let t = trails.get(o.track_id)
    if (!t) {
      t = { points: [], seen: now, className: o.class_name }
      trails.set(o.track_id, t)
    }
    t.points.push([cx, cy])
    if (t.points.length > maxPoints) t.points.splice(0, t.points.length - maxPoints)
    t.seen = now
    t.className = o.class_name
  }
  for (const [id, t] of trails) {
    if (now - t.seen > ttlMs) trails.delete(id)
  }
  return trails
}

// A stable colour for each tracking ID so the same object keeps the same colour.
export function colorForId(id) {
  return `hsl(${(id * 47) % 360} 80% 42%)`
}
