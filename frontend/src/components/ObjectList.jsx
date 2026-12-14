import { colorForId } from '../lib/trails'
import { percent } from '../lib/format'

export default function ObjectList({ objects }) {
  const list = [...(objects || [])].sort((a, b) => a.track_id - b.track_id)
  const counts = {}
  for (const o of list) counts[o.class_name] = (counts[o.class_name] || 0) + 1
  const summary = Object.entries(counts)
    .map(([name, n]) => `${n} ${name}`)
    .join(', ')
  return (
    <section className="card" aria-labelledby="objects-title">
      <h2 id="objects-title" className="mb-1 text-sm font-semibold text-slate-900">
        Tracked objects now
      </h2>
      <p className="mb-3 text-xs text-slate-600" aria-live="polite">
        {list.length ? `${list.length} in view: ${summary}` : 'Nothing tracked at the moment.'}
      </p>
      <div className="max-h-72 overflow-auto">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Objects currently tracked in the selected feed</caption>
          <thead className="sticky top-0 bg-white text-xs uppercase text-slate-500">
            <tr>
              <th scope="col" className="py-1 pr-2">ID</th>
              <th scope="col" className="py-1 pr-2">Class</th>
              <th scope="col" className="py-1 text-right">Confidence</th>
            </tr>
          </thead>
          <tbody>
            {list.map((o) => (
              <tr key={o.track_id} className="border-t border-slate-100">
                <td className="py-1 pr-2 font-mono">
                  <span className="mr-2 inline-block h-2.5 w-2.5 rounded-full" style={{ background: colorForId(o.track_id) }} aria-hidden="true" />#{o.track_id}
                </td>
                <td className="py-1 pr-2">{o.class_name}</td>
                <td className="py-1 text-right tabular-nums">{percent(o.confidence)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
