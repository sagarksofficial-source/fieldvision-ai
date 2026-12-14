import { describe, expect, it } from 'vitest'
import { colorForId, updateTrails } from './trails'
import { consume, markSent, reset } from './latency'
import { localInputToIso, percent, statusLabel } from './format'

const obj = (id, x) => ({ track_id: id, class_name: 'person', box: [x, 0.2, x + 0.2, 0.6] })

describe('trails', () => {
  it('adds centre points per ID and caps the length', () => {
    const trails = new Map()
    for (let i = 0; i < 60; i++) updateTrails(trails, [obj(1, i / 100)], 1000, { maxPoints: 10 })
    expect(trails.get(1).points).toHaveLength(10)
    expect(trails.get(1).points.at(-1)[0]).toBeCloseTo(0.59 + 0.1)
  })
  it('forgets IDs that were not seen for a while', () => {
    const trails = new Map()
    updateTrails(trails, [obj(1, 0.1), obj(2, 0.5)], 0)
    updateTrails(trails, [obj(2, 0.5)], 5000, { ttlMs: 2500 })
    expect([...trails.keys()]).toEqual([2])
  })
  it('gives the same colour to the same ID', () => {
    expect(colorForId(7)).toBe(colorForId(7))
    expect(colorForId(7)).not.toBe(colorForId(8))
  })
})

describe('latency', () => {
  it('measures round trip time and clears older frames', () => {
    reset()
    markSent(1, 100)
    markSent(2, 150)
    expect(consume(2, 400)).toBe(250)
    expect(consume(1, 500)).toBeNull() // already cleared by the newer result
  })
  it('returns null for an unknown frame', () => {
    reset()
    expect(consume(99)).toBeNull()
  })
})

describe('format helpers', () => {
  it('formats values', () => {
    expect(percent(0.876)).toBe('88%')
    expect(percent(null)).toBe('–')
    expect(statusLabel('running')).toBe('Running')
    expect(statusLabel(undefined)).toBe('Idle')
    expect(localInputToIso('')).toBe('')
    expect(localInputToIso('2026-11-21T10:30')).toMatch(/^2026-11-21T\d\d:\d\d:00.000Z$/)
  })
})
