import { useEffect, useState } from 'react'

// Fabric (Parts 2–3) shared helpers. All data comes from public/data/fabric.json (tools/build_fabric_data.py).
export const SER = ['#60a5fa', '#fb923c', '#34d399', '#fbbf24']
export const FOCUS = 'outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60'
export const fmt = (v, d = 1) => (v == null || Number.isNaN(Number(v)) ? '–' : Number(v).toFixed(d))

let cache = null
export function useFabric() {
  const [s, setS] = useState(cache ? { status: 'ok', data: cache } : { status: 'loading', data: null })
  useEffect(() => {
    if (cache) return
    fetch(`${import.meta.env.BASE_URL}data/fabric.json`).then((r) => { if (!r.ok) throw new Error(); return r.json() })
      .then((d) => { cache = d; setS({ status: 'ok', data: d }) }).catch(() => setS({ status: 'missing', data: null }))
  }, [])
  return s
}

// mean ± sd of one summary_fabric.csv row
export const row = (tbl, scen, metric) => (tbl || []).find((r) => r.scenario === scen && r.metric === metric)
export const ms = (r, d = 2, unit = '') => (r && r.mean != null ? `${fmt(r.mean, d)}${r.sd != null && Number(r.n) > 1 ? ` ± ${fmt(r.sd, d)}` : ''}${unit}` : '–')

// Merge several {t, v} series into one array keyed by t, for Recharts.
export function merge(series) {
  const m = new Map()
  series.forEach(({ key, data }) => (data || []).forEach((p) => {
    const k = Number(p.t).toFixed(2)
    if (!m.has(k)) m.set(k, { t: Number(k) })
    m.get(k)[key] = p.v
  }))
  return [...m.values()].sort((a, b) => a.t - b.t)
}

