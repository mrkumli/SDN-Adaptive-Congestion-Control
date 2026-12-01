import { useState } from 'react'
import { PageHeader, Card, Badge } from '../components/ui.jsx'
import { useFabric, row, ms } from '../components/fabricData.js'
import { Segmented } from '../components/fabric.jsx'

// Layout and port numbers follow topology/fabric_config.py (leaf p1,p2 -> hosts, p3 -> sp1, p4 -> sp2; spine port i -> lf<i>).
const N = {
  sp1: { x: 240, y: 50, kind: 'spine', dpid: '0000000000000101' }, sp2: { x: 480, y: 50, kind: 'spine', dpid: '0000000000000102' },
  lf1: { x: 90, y: 185, kind: 'leaf', dpid: '0000000000000201', pod: 1, rail: 1 }, lf2: { x: 270, y: 185, kind: 'leaf', dpid: '0000000000000202', pod: 1, rail: 2 },
  lf3: { x: 450, y: 185, kind: 'leaf', dpid: '0000000000000203', pod: 2, rail: 1 }, lf4: { x: 630, y: 185, kind: 'leaf', dpid: '0000000000000204', pod: 2, rail: 2 },
}
const HOSTS = { h1: 'lf1', h2: 'lf1', h3: 'lf2', h4: 'lf2', h5: 'lf3', h6: 'lf3', h7: 'lf4', h8: 'lf4' }
Object.entries(HOSTS).forEach(([h, lf], i) => { N[h] = { x: N[lf].x + (i % 2 ? 32 : -32), y: 300, kind: 'host', leaf: lf, port: (i % 2) + 1, ip: `10.0.0.${i + 1}` } })
const LEAVES = ['lf1', 'lf2', 'lf3', 'lf4'], SPINES = ['sp1', 'sp2']

const COL = { a: '#60a5fa', b: '#fb923c', ef: '#34d399', hot: '#f87171', idle: '#3f3f46', link: '#52525b' }
const path = (src, sp, dst) => [src, HOSTS[src], sp, HOSTS[dst], dst].map((k) => `${N[k].x},${N[k].y}`).join(' ')

// Each scenario: flows drawn, uplinks/ports highlighted, and which recorded rows to quote.
const SCEN = {
  ecmp: {
    label: 'ECMP spread',
    flows: [{ src: 'h1', dst: 'h5', sp: 'sp1', c: COL.a, name: 'h1→h5' }, { src: 'h2', dst: 'h6', sp: 'sp2', c: COL.b, name: 'h2→h6' }],
    hot: [], down: [],
    text: 'Each lf1→lf3 flow is hashed by its SELECT group onto one spine. When the hash spreads two flows over both spines, each gets close to the full 10 Mbps.',
  },
  collide: {
    label: 'S1 · collision',
    flows: [{ src: 'h1', dst: 'h5', sp: 'sp1', c: COL.a, name: 'h1→h5' }, { src: 'h2', dst: 'h6', sp: 'sp1', c: COL.b, name: 'h2→h6', off: 6 }],
    hot: ['lf1-sp1', 'sp1-lf3'], down: [],
    text: 'Both elephants hashed onto sp1. The lf1→sp1 uplink is saturated while sp2 sits idle, so each flow gets about half the link.',
  },
  reroute: {
    label: 'S1 · after reroute',
    flows: [{ src: 'h1', dst: 'h5', sp: 'sp2', c: COL.a, name: 'h1→h5 (pinned)' }, { src: 'h2', dst: 'h6', sp: 'sp1', c: COL.b, name: 'h2→h6' }],
    hot: [], down: [], pin: 'lf1',
    text: 'The controller sees the uplink above 80 % for 3 readings with 2 elephants on it and the other path below 50 %. It pins one class to sp2 at the source leaf (priority 41800); both flows then run near line rate.',
  },
  fail: {
    label: 'S2 · uplink failure',
    flows: [{ src: 'h1', dst: 'h5', sp: 'sp2', c: COL.a, name: 'h1→h5' }, { src: 'h2', dst: 'h6', sp: 'sp2', c: COL.b, name: 'h2→h6', off: 6 }],
    hot: ['lf1-sp2'], down: ['lf1-sp1'],
    text: 'Link lf1–sp1 goes down. ONOS reports it, and the controller removes the sp1 bucket from the affected SELECT groups; everything from lf1 now crosses sp2. When the link returns, it waits 5 s and freezes running elephants before re-adding the bucket.',
  },
  incast: {
    label: 'S3 · incast',
    flows: [{ src: 'h1', dst: 'h5', sp: 'sp1', c: COL.a, name: 'elephant 1 (h1→h5)' }, { src: 'h1', dst: 'h5', sp: 'sp2', c: COL.b, name: 'elephant 2 (h1→h5)' },
      { src: 'h2', dst: 'h5', sp: 'sp2', c: COL.ef, name: 'protected EF (h2→h5)', off: 6 }],
    hot: ['lf3-h5'], down: [], meter: 'lf1',
    text: 'Two elephants and the protected EF traffic all converge on lf3→h5. Once that host port is above 80 % for 3 readings, non-EF traffic toward h5 is metered at 6 Mbps at lf1; EF traffic is exempt.',
  },
}

const linkKey = (a, b) => `${a}-${b}`
function info(sel) {
  const n = N[sel]
  if (!n) return null
  if (n.kind === 'spine') return [`${sel} · spine`, `DPID ${n.dpid}. Port 1 → lf1, port 2 → lf2, port 3 → lf3, port 4 → lf4. Carries cross-pod traffic; the counting rules on the spines tell the controller which spine each TCP class uses.`]
  if (n.kind === 'leaf') return [`${sel} · leaf (pod ${n.pod}, rail ${n.rail})`, `DPID ${n.dpid}. Ports 1–2 → hosts, port 3 → sp1, port 4 → sp2. Holds 3 SELECT groups (one per other leaf) and the IPv4 rules that point at them; protection meters and reroute pins are installed here, at the source leaf.`]
  return [`${sel} · host`, `${n.ip}, on ${n.leaf} port ${n.port}. One host stands for one GPU/NIC. Same-rail partner across pods: ${{ h1: 'h5', h2: 'h6', h3: 'h7', h4: 'h8', h5: 'h1', h6: 'h2', h7: 'h3', h8: 'h4' }[sel]}.`]
}

export default function FabricTopology() {
  const [scen, setScen] = useState('ecmp')
  const [sel, setSel] = useState('lf1')
  const S = SCEN[scen]
  const { data } = useFabric()
  const T = data?.table_final
  const rec = !T ? null : {
    ecmp: null,
    collide: `Recorded (S1, reroute off): ${ms(row(T, 'S1', 'B per-flow Mbps after (13 s..40 s)'), 2)} Mbps per flow.`,
    reroute: `Recorded (S1, reroute on): reroute ${ms(row(T, 'S1', 'C reroute time after flow start (s)'), 2)} s after flow start, then ${ms(row(T, 'S1', 'C per-flow Mbps after reroute (+3 s..40 s)'), 2)} Mbps per flow.`,
    fail: `Recorded (S2): link-down seen after ${ms(row(T, 'S2', 'link-down detected (s)'), 2)} s, repair applied after ${ms(row(T, 'S2', 'repair applied after link down (s)'), 2)} s.`,
    incast: `Recorded (S3): protected ping ${ms(row(T, 'S3', 'B ping avg steady (ms)'), 1)} ms without protection, ${ms(row(T, 'S3', 'C ping avg steady (ms)'), 2)} ms with it (idle ${ms(row(T, 'S3', 'C ping avg pre (ms)'), 1)} ms).`,
  }[scen]
  const [title, text] = info(sel)

  const upColor = (a, b) => (S.down.includes(linkKey(a, b)) ? COL.hot : S.hot.includes(linkKey(a, b)) || S.hot.includes(linkKey(b, a)) ? COL.hot : COL.link)
  const click = (k) => ({ onClick: () => setSel(k), onKeyDown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSel(k) } }, tabIndex: 0, role: 'button', 'aria-label': k, style: { cursor: 'pointer' } })

  return (
    <div className="space-y-8">
      <PageHeader kicker="Fabric · Topology" title="2 spines, 4 leaves, 8 hosts">
        A rail-optimized leaf-spine fabric: hosts with the same rail sit under leaves of the same rail, and the spines connect the pods. Pick a scenario to see how traffic moves, and select any switch or host.
      </PageHeader>

      <div className="flex flex-wrap items-center gap-3">
        <Segmented label="Scenario" value={scen} onChange={setScen} options={Object.entries(SCEN).map(([k, v]) => [k, v.label])} />
        <Badge tone="warn">illustrative diagram</Badge>
      </div>

      <Card className="p-3">
        <svg viewBox="0 0 720 340" className="w-full" role="img" aria-label={`Leaf-spine fabric, scenario: ${S.label}`}>
          {LEAVES.flatMap((lf) => SPINES.map((sp) => {
            const down = S.down.includes(linkKey(lf, sp))
            return <line key={lf + sp} x1={N[lf].x} y1={N[lf].y} x2={N[sp].x} y2={N[sp].y} stroke={upColor(lf, sp) === COL.link ? upColor(sp, lf) : upColor(lf, sp)}
              strokeWidth={down ? 2 : 1.5} strokeDasharray={down ? '5 5' : undefined} opacity={down ? 0.9 : 0.8} />
          }))}
          {Object.entries(HOSTS).map(([h, lf]) => <line key={h} x1={N[h].x} y1={N[h].y} x2={N[lf].x} y2={N[lf].y} stroke={S.hot.includes(`${lf}-${h}`) ? COL.hot : COL.link} strokeWidth={S.hot.includes(`${lf}-${h}`) ? 2.5 : 1.5} />)}
          {S.down.map((k) => { const [a, b] = k.split('-'); const x = (N[a].x + N[b].x) / 2, y = (N[a].y + N[b].y) / 2
            return <g key={k}><line x1={x - 7} y1={y - 7} x2={x + 7} y2={y + 7} stroke={COL.hot} strokeWidth={2.5} /><line x1={x + 7} y1={y - 7} x2={x - 7} y2={y + 7} stroke={COL.hot} strokeWidth={2.5} /></g> })}

          {S.flows.map((f, i) => (
            <polyline key={scen + i} points={path(f.src, f.sp, f.dst)} fill="none" stroke={f.c} strokeWidth={2.5} strokeLinejoin="round"
              className="fabric-flow" transform={`translate(${f.off || (i ? -6 : 0)},0)`} opacity={0.95} />
          ))}

          {Object.entries(N).map(([k, n]) => {
            const active = sel === k
            if (n.kind === 'host') return (
              <g key={k} {...click(k)}>
                <rect x={n.x - 15} y={n.y - 11} width={30} height={22} rx={4} fill="#18181b" stroke={active ? '#34d399' : '#52525b'} strokeWidth={active ? 2 : 1} />
                <text x={n.x} y={n.y + 4} textAnchor="middle" fontSize={11} fill="#e4e4e7">{k}</text>
              </g>
            )
            const w = n.kind === 'spine' ? 64 : 56
            return (
              <g key={k} {...click(k)}>
                <rect x={n.x - w / 2} y={n.y - 15} width={w} height={30} rx={6} fill={n.kind === 'spine' ? '#1e293b' : '#18181b'} stroke={active ? '#34d399' : '#71717a'} strokeWidth={active ? 2 : 1} />
                <text x={n.x} y={n.y + 4} textAnchor="middle" fontSize={12} fontWeight={600} fill="#fafafa">{k}</text>
                {S.pin === k && <text x={n.x} y={n.y - 22} textAnchor="middle" fontSize={10} fill={COL.a}>pin → sp2</text>}
                {S.meter === k && <text x={n.x} y={n.y - 22} textAnchor="middle" fontSize={10} fill={COL.ef}>6 Mbps meter (non-EF)</text>}
              </g>
            )
          })}
          <text x={360} y={334} textAnchor="middle" fontSize={10} fill="#71717a">pod 1 (lf1, lf2) · pod 2 (lf3, lf4) · rail 1 = lf1, lf3 · rail 2 = lf2, lf4 · all links 10 Mbps</text>
        </svg>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 px-1 text-[11px] text-zinc-400">
          {S.flows.map((f) => <span key={f.name} className="inline-flex items-center gap-1.5"><span className="h-0.5 w-4" style={{ background: f.c }} />{f.name}</span>)}
          <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-4" style={{ background: COL.hot }} />saturated / failed</span>
        </div>
      </Card>

      <div className="grid gap-3 lg:grid-cols-2">
        <Card className="space-y-2 p-4 text-sm leading-relaxed">
          <p className="font-medium text-zinc-100">{S.label}</p>
          <p className="text-zinc-300" aria-live="polite">{S.text}</p>
          {rec && <p className="border-t border-zinc-800 pt-2 text-zinc-400"><Badge tone="accent">recorded</Badge> <span className="ml-1">{rec}</span></p>}
        </Card>
        <Card className="space-y-2 p-4 text-sm leading-relaxed">
          <p className="font-medium text-zinc-100">{title}</p>
          <p className="text-zinc-300">{text}</p>
        </Card>
      </div>
      <p className="text-[11px] text-zinc-500">The diagram is drawn by hand from topology/fabric_config.py; which spine a flow takes in a real run depends on the OVS hash. Recorded numbers come from results/fabric/final/summary_fabric.csv (mean ± sd, n = 3).</p>
    </div>
  )
}
