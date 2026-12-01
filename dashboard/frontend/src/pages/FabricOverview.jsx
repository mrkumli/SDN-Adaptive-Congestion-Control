import { useState } from 'react'
import { Shuffle, Radar, Unplug, ShieldCheck, Route, RefreshCw } from 'lucide-react'
import { PageHeader, Card, Badge } from '../components/ui.jsx'
import { useFabric, row, ms, FOCUS } from '../components/fabricData.js'

// Facts below follow app/*.py and docs/RESULTS_PARTS_2_3.md. Numbers in "Headline results" are read from fabric.json.
const FUNCS = [
  { id: 'ecmp', name: 'ECMP forwarding', Icon: Shuffle, file: 'app/fabric_ctl.py',
    what: 'Spreads flows over both spines. Our app owns all forwarding: ONOS reactive forwarding (fwd) is off and hosts use static ARP.',
    how: '12 OpenFlow SELECT groups (one per source leaf / destination leaf pair) and 48 IPv4 rules at priority 41000. OVS hashes each flow onto one bucket, so each flow takes one spine. Groups must reach ADDED before the flows that use them are posted.',
    basis: 'ECMP is the industry baseline. With few large flows it collides: two elephants hash onto one spine while the other sits idle (HPN, Meta, STrack).' },
  { id: 'tele', name: 'Telemetry', Icon: Radar, file: 'app/telemetry.py',
    what: 'Measures the rate on every fabric port, so nothing is hard-coded as in Part 1.',
    how: '24 directed ports: 16 uplinks discovered from ONOS /links plus 8 host ports. Rate = byte difference / (k × 2 s poll), with k taken from the wall-clock gap, because ONOS REST reports durations in whole seconds.',
    basis: 'Checked once on a saturated uplink: 9.798 Mbps, identical to the OVS port counter.' },
  { id: 'fail', name: 'Link-failure repair', Icon: Unplug, file: 'app/fabric_ctl.py · reconcile()',
    what: 'When an uplink fails, traffic must stop being hashed onto it.',
    how: 'On a link change the controller removes (or, after recovery, re-adds) only the affected buckets through the ONOS REST bucket API. It never removes a group’s last bucket; it logs NO_PATH instead. After link-up it waits 5 s (hold-down) and first pins running elephants, so they are not re-hashed.',
    basis: 'SELECT buckets posted through REST carry no watch_port, so the switch cannot skip a dead path by itself (measured in the Phase 0b spike). The controller has to do it.' },
  { id: 'prot', name: 'Meter protection', Icon: ShieldCheck, file: 'app/protect.py',
    what: 'Part 1’s detect → restrict → recover loop, applied per host port to handle incast.',
    how: 'A host port above 80 % for 3 readings is congested. At the source leaf, DSCP EF traffic gets an unmetered rule (priority 43000) and all other traffic to that host goes through a 6 Mbps meter, then the ECMP group (priority 42000). Restore after 5 readings below 50 %, a 15 s cooldown and the offered-load guard.',
    basis: 'Bufferbloat: a deep queue turns congestion into delay. Class-based (DSCP) instead of Part 1’s fixed host IPs.' },
  { id: 'ele', name: 'Elephant reroute', Icon: Route, file: 'app/elephants.py',
    what: 'Fixes an ECMP collision by moving one elephant to the free spine.',
    how: '32 counting rules on the spines measure 16 predefined host-pair TCP classes. Elephant = above 1 Mbps with ≥ 80 % of its bytes on one spine. If an uplink is above 80 % for 3 readings, carries ≥ 2 elephants, and the other path is below 50 %, one class is pinned to the other spine (priority 41800, first fit, 15 s cooldown).',
    basis: 'Hedera-inspired, not Hedera: same 10 %-of-NIC elephant threshold and first-fit idea, but predefined classes (a REST-only app never sees packets), no demand estimation, and only 2 paths.' },
  { id: 'rec', name: 'Restart recovery', Icon: RefreshCw, file: 'app/fabric_app.py',
    what: 'Keeps the fabric working when ONOS itself restarts.',
    how: 'Every 2 s the app compares ONOS’s count and state of our flows and groups with what it installed. Missing, FAILED, or PENDING after 20 s triggers a re-install. If the groups survived, only the flows are re-posted (flows_only).',
    basis: 'While ONOS is down, OVS keeps forwarding with our rules. When the switches reconnect, the restarted ONOS deletes REST-installed flows at once, so the app must put them back.' },
]

const SPECS = [
  ['Topology', '2 spines (sp1, sp2), 4 leaves (lf1–lf4), 8 hosts (h1–h8)'],
  ['Rails', 'leaf = (pod, rail): lf1 pod1/rail1, lf2 pod1/rail2, lf3 pod2/rail1, lf4 pod2/rail2'],
  ['Links', '10 Mbps everywhere (1:1 non-blocking); access 1 ms, uplinks 2 ms; 100-packet queues'],
  ['Paths', 'same-rail cross-pod (lf1 ↔ lf3): exactly 2 equal-cost paths, one per spine'],
  ['Controller', 'ONOS 2.7.0, OpenFlow 1.3, statistics every 2 s; fwd OFF'],
  ['Application', 'Python over the ONOS REST API, 0.25 s loop (app/fabric_app.py)'],
  ['Design label', 'rail-optimized (spines kept), not Rail-only'],
]

const DIFF = [
  ['Topology', '3 switches, one 10 Mbps bottleneck', '2-spine / 4-leaf fabric, 2 paths per pair'],
  ['Who forwards', 'ONOS reactive forwarding', 'our app (proactive ECMP), fwd off'],
  ['Congestion action', 'meter two named hosts at 3 Mbps', 'meter non-EF traffic per host port at 6 Mbps; or move an elephant'],
  ['Failures', 'not handled', 'bucket repair, hold-down, restart recovery'],
]

export default function FabricOverview() {
  const [sel, setSel] = useState('ecmp')
  const F = FUNCS.find((f) => f.id === sel)
  const { data } = useFabric()
  const T = data?.table_final, T7 = data?.table_7b
  const HEAD = [
    ['S1 · reroute', 'per-flow throughput', `${ms(row(T, 'S1', 'B per-flow Mbps after (13 s..40 s)'), 2)} → ${ms(row(T, 'S1', 'C per-flow Mbps after reroute (+3 s..40 s)'), 2)}`, 'Mbps'],
    ['S2 · link failure', 'repair applied after link down', ms(row(T, 'S2', 'repair applied after link down (s)'), 2), 's'],
    ['S3 · incast', 'protected ping, steady window', `${ms(row(T, 'S3', 'B ping avg steady (ms)'), 1)} → ${ms(row(T, 'S3', 'C ping avg steady (ms)'), 2)}`, 'ms'],
    ['B7b · ONOS restart', 'outage after ONOS returned (after fix)',
      (row(T7, 'B7b', 'outage after ONOS returned (s, ping gap)')?.values || []).join(' / ') || '–', 's'],
  ]

  return (
    <div className="space-y-10">
      <PageHeader kicker="Fabric · Parts 2–3" title="SDN control on a rail-optimized leaf-spine fabric">
        The final project carries Part 1’s closed loop onto a multipath fabric. Here the controller can also choose paths, repair failures and survive its own restart.
      </PageHeader>

      <section aria-labelledby="funcs" className="space-y-4">
        <h2 id="funcs" className="text-sm font-medium text-zinc-300">What the controller does <span className="font-normal text-zinc-500">· select a function</span></h2>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {FUNCS.map(({ id, name, Icon }) => (
            <button key={id} onClick={() => setSel(id)} aria-pressed={sel === id}
              className={`rounded-lg border p-3 text-left transition-colors ${FOCUS} ${sel === id ? 'border-emerald-400/50 bg-emerald-400/5' : 'border-zinc-800 bg-zinc-900/40 hover:border-zinc-700'}`}>
              <Icon size={18} aria-hidden="true" className={sel === id ? 'text-emerald-300' : 'text-zinc-500'} />
              <p className="mt-2 text-sm font-medium text-zinc-100">{name}</p>
            </button>
          ))}
        </div>
        <Card className="space-y-3 p-5 text-sm leading-relaxed" >
          <div className="flex flex-wrap items-center gap-2" aria-live="polite">
            <p className="font-medium text-zinc-50">{F.name}</p><Badge>{F.file}</Badge>
          </div>
          <p className="text-zinc-300">{F.what}</p>
          <div><p className="text-xs font-medium uppercase tracking-wider text-zinc-500">How</p><p className="mt-1 text-zinc-300">{F.how}</p></div>
          <div><p className="text-xs font-medium uppercase tracking-wider text-zinc-500">Why / basis</p><p className="mt-1 text-zinc-400">{F.basis}</p></div>
        </Card>
      </section>

      <section aria-labelledby="loop" className="space-y-4">
        <h2 id="loop" className="text-sm font-medium text-zinc-300">One controller loop (every 0.25 s)</h2>
        <Card>
          <ol className="grid divide-y divide-zinc-800 sm:grid-cols-4 sm:divide-x sm:divide-y-0">
            {[['Measure', 'Telemetry on 24 ports and counters for 16 TCP classes, from ONOS every 2 s.'],
              ['Check', 'Link changes, integrity of our flows and groups (every 2 s), congested host ports, colliding elephants.'],
              ['Act', 'Repair buckets, re-install, meter non-EF traffic, or pin one elephant to the free spine.'],
              ['Log', 'Every decision goes to results/fabric_log.csv with its REST time.']].map(([n, t], i) => (
              <li key={n} className="p-4">
                <p className="font-mono text-[11px] text-emerald-400/80">0{i + 1}</p>
                <p className="mt-1 text-sm font-medium text-zinc-100">{n}</p>
                <p className="mt-1.5 text-xs leading-relaxed text-zinc-500">{t}</p>
              </li>
            ))}
          </ol>
        </Card>
      </section>

      <section aria-labelledby="head" className="space-y-3">
        <div className="flex items-center gap-2"><h2 id="head" className="text-sm font-medium text-zinc-300">Headline results</h2><Badge>recorded data</Badge></div>
        {!data ? <p className="text-sm text-zinc-500">Run tools/build_fabric_data.py to show recorded values here.</p> : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {HEAD.map(([k, sub, v, u]) => (
              <Card key={k} className="p-3">
                <p className="text-xs text-zinc-400">{k}</p><p className="text-[11px] text-zinc-500">{sub}</p>
                <p className="mt-1.5 font-mono text-sm text-emerald-300">{v} <span className="text-zinc-500">{u}</span></p>
              </Card>
            ))}
          </div>
        )}
        <p className="text-[11px] text-zinc-500">Mean ± sd over n = 3 runs (results/fabric/final/summary_fabric.csv); B7b after the Phase 7b fix (results/fabric/final7b/, n = 2). Details on the Fabric Results page.</p>
      </section>

      <section aria-labelledby="specs" className="space-y-3">
        <h2 id="specs" className="text-sm font-medium text-zinc-300">Key specifications</h2>
        <Card>
          <dl className="divide-y divide-zinc-800">
            {SPECS.map(([k, v]) => (
              <div key={k} className="grid gap-1 px-4 py-2.5 text-sm sm:grid-cols-[9rem_1fr]"><dt className="text-zinc-500">{k}</dt><dd className="text-zinc-200">{v}</dd></div>
            ))}
          </dl>
        </Card>
      </section>

      <section aria-labelledby="diff" className="space-y-3">
        <h2 id="diff" className="text-sm font-medium text-zinc-300">What changed from Part 1</h2>
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[32rem] text-left text-sm">
            <thead className="text-xs text-zinc-500"><tr><th className="px-4 py-2 font-normal" /><th className="px-4 py-2 font-normal">Part 1 · baseline</th><th className="px-4 py-2 font-normal">Fabric · Parts 2–3</th></tr></thead>
            <tbody>{DIFF.map(([a, b, c]) => <tr key={a} className="border-t border-zinc-800"><td className="px-4 py-2 text-zinc-500">{a}</td><td className="px-4 py-2 text-zinc-400">{b}</td><td className="px-4 py-2 text-zinc-200">{c}</td></tr>)}</tbody>
          </table>
        </Card>
      </section>

      <section aria-labelledby="lim" className="space-y-3">
        <h2 id="lim" className="text-sm font-medium text-zinc-300">Limits to keep in mind</h2>
        <Card className="p-5">
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-zinc-400">
            <li>Emulation: 10 Mbps links, OVS software hashing over 2 paths, iperf3 TCP. No RoCE, PFC, ECN or NVLink.</li>
            <li>n = 3 runs per scenario in a nearly deterministic emulation; boundary tests are single runs.</li>
            <li>Elephants are predefined host-pair classes; the reroute is Hedera-inspired, not Hedera.</li>
            <li>After link-up, existing flows stay where they are (the price of the no-stall fix).</li>
            <li>The dashboard replays recorded runs. It does not connect to ONOS or control the network.</li>
          </ul>
        </Card>
      </section>
    </div>
  )
}
