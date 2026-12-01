import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ReferenceLine, ReferenceArea, ResponsiveContainer, Legend } from 'recharts'
import { Card } from './ui.jsx'
import { FOCUS, fmt } from './fabricData.js'

export function Segmented({ value, onChange, options, label }) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap rounded-lg border border-zinc-800 bg-zinc-900/40 p-0.5">
      {options.map(([k, l]) => (
        <button key={k} onClick={() => onChange(k)} aria-pressed={value === k}
          className={`rounded-md px-3 py-1.5 text-sm ${FOCUS} ${value === k ? 'bg-zinc-800 text-zinc-50' : 'text-zinc-400 hover:text-zinc-100'}`}>{l}</button>
      ))}
    </div>
  )
}

export function SeriesChart({ title, unit, data, lines, marks = [], band, domain, xdomain, xlabel = 's', note, height = 'h-56', scale = 'linear' }) {
  return (
    <Card className="p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-medium text-zinc-200">{title}</h3><span className="text-[11px] text-zinc-500">{unit}</span>
      </div>
      <div className={`mt-2 ${height}`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 14, right: 10, bottom: 0, left: -8 }}>
            <CartesianGrid stroke="#27272a" vertical={false} />
            <XAxis type="number" dataKey="t" domain={xdomain || ['dataMin', 'dataMax']} allowDataOverflow stroke="#3f3f46"
              tick={{ fill: '#71717a', fontSize: 11 }} tickFormatter={(v) => `${Math.round(v)}${xlabel}`} />
            <YAxis scale={scale} domain={domain || [0, 'auto']} allowDataOverflow width={44} stroke="#3f3f46" tick={{ fill: '#71717a', fontSize: 11 }} />
            <Tooltip cursor={{ stroke: '#52525b' }} contentStyle={{ background: '#18181b', border: '1px solid #3f3f46', borderRadius: 6, fontSize: 12 }}
              labelFormatter={(t) => `t = ${fmt(t, 1)} s`} formatter={(v) => fmt(v, 2)} />
            {band && <ReferenceArea x1={band[0]} x2={band[1]} fill="#a1a1aa" fillOpacity={0.07} />}
            {marks.map((m, i) => (
              <ReferenceLine key={i} x={m.t} stroke={m.color || '#a1a1aa'} strokeDasharray="4 3"
                label={m.label ? { value: m.label, position: 'top', fill: m.color || '#a1a1aa', fontSize: 10 } : undefined} />
            ))}
            {lines.map((l) => <Line key={l.key} dataKey={l.key} name={l.name} stroke={l.color} type="linear" dot={false}
              strokeWidth={1.5} isAnimationActive={false} connectNulls={l.connect !== false} />)}
            {lines.length > 1 && <Legend wrapperStyle={{ fontSize: 11, color: '#a1a1aa' }} iconType="plainline" />}
          </LineChart>
        </ResponsiveContainer>
      </div>
      {note && <p className="mt-1 text-[11px] leading-relaxed text-zinc-500">{note}</p>}
    </Card>
  )
}

export function Facts({ items }) {
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
      {items.map(([k, v]) => (
        <div key={k} className="rounded-md border border-zinc-800 bg-zinc-900/40 px-3 py-2">
          <dt className="text-[11px] text-zinc-500">{k}</dt><dd className="mt-0.5 font-mono text-[13px] text-zinc-100">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

export function MetricTable({ head, rows, note }) {
  return (
    <div className="space-y-1">
      <Card className="overflow-x-auto">
        <table className="w-full min-w-[32rem] text-left text-sm">
          <thead className="text-xs text-zinc-500"><tr>{head.map((h, i) => <th key={i} className="px-4 py-2 font-normal">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-zinc-800">
                {r.map((c, j) => <td key={j} className={`px-4 py-2 ${j ? 'font-mono text-[13px] text-zinc-200' : 'text-zinc-300'}`}>{c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {note && <p className="text-[11px] text-zinc-500">{note}</p>}
    </div>
  )
}
