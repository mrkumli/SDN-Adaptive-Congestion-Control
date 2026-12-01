import { useState } from 'react'
import { PageHeader, Card, Badge } from '../components/ui.jsx'
import { useFabric, row, ms, fmt, merge, SER } from '../components/fabricData.js'
import { Segmented, SeriesChart, Facts, MetricTable } from '../components/fabric.jsx'

// Everything here is recorded data from public/data/fabric.json (tools/build_fabric_data.py, read-only on results/fabric/).
const RED = '#f87171', GREEN = '#34d399', GREY = '#a1a1aa'
const TABS = [['s1', 'S1 · Reroute'], ['s2', 'S2 · Link failure'], ['s3', 'S3 · Incast'], ['b7b', 'B7b · ONOS restart'], ['bnd', 'Boundary tests']]

function Section({ title, setup, children }) {
  return (
    <section className="space-y-4">
      <Card className="p-4 text-sm leading-relaxed">
        <p className="font-medium text-zinc-100">{title}</p>
        <p className="mt-1 text-zinc-400">{setup}</p>
      </Card>
      {children}
    </section>
  )
}

function Notes({ items }) {
  return (
    <Card className="p-4">
      <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-zinc-300">{items.map((t, i) => <li key={i}>{t}</li>)}</ul>
    </Card>
  )
}

function RunPicker({ n, value, onChange }) {
  return <Segmented label="Run" value={value} onChange={onChange} options={Array.from({ length: n }, (_, i) => [i, `run ${i + 1}`])} />
}

function S1({ D }) {
  const [i, setI] = useState(0)
  const T = D.table_final
  const B = D.s1.filter((r) => r.mode === 'B'), C = D.s1.filter((r) => r.mode === 'C')
  const chart = (r) => merge(r.flows.map((f, k) => ({ key: `f${k}`, data: f.series })))
  const lines = (r) => r.flows.map((f, k) => ({ key: `f${k}`, name: f.name, color: SER[k] }))
  const c = C[i], b = B[i]
  return (
    <Section title="S1 — elephant reroute after an ECMP collision"
      setup="Two TCP flows from lf1 to lf3 (h1→h5, h2→h6) for 40 s. Each run starts from a natural collision: both flows hashed onto the same spine (attempts where they split are restarted). B = reroute off, C = reroute on.">
      <div className="flex flex-wrap items-center gap-3"><RunPicker n={Math.min(B.length, C.length)} value={i} onChange={setI} /><Badge tone="accent">recorded data</Badge></div>
      <div className="grid gap-3 lg:grid-cols-2">
        <SeriesChart title={`B · no reroute (${b.id})`} unit="receiver Mbps, 1 s mean" data={chart(b)} lines={lines(b)} domain={[0, 12]} xdomain={[0, 40]} />
        <SeriesChart title={`C · reroute (${c.id})`} unit="receiver Mbps, 1 s mean" data={chart(c)} lines={lines(c)} domain={[0, 12]} xdomain={[0, 40]}
          marks={c.reroutes.map((x) => ({ t: x.t, label: `reroute ${x.cls}: ${x.from}→${x.to}`, color: GREEN }))} />
      </div>
      <Facts items={[
        ['Reroute at (this run)', `${fmt(c.t_reroute, 2)} s`], ['Reroute REST call', `${fmt(c.reroutes[0]?.ms, 1)} ms`],
        ['Uplink util at decision', c.reroutes[0]?.util != null ? `${fmt(100 * c.reroutes[0].util, 1)} %` : '–'],
        ['Per-flow after (this run)', c.flows.map((f) => fmt(f.after, 2)).join(' / ') + ' Mbps']]} />
      <MetricTable head={['Metric (n = 3)', 'B · no reroute', 'C · reroute']} rows={[
        ['Per-flow Mbps before', ms(row(T, 'S1', 'B per-flow Mbps before (2 s..10 s)')), ms(row(T, 'S1', 'C per-flow Mbps before reroute'))],
        ['Per-flow Mbps after', ms(row(T, 'S1', 'B per-flow Mbps after (13 s..40 s)')), ms(row(T, 'S1', 'C per-flow Mbps after reroute (+3 s..40 s)'))],
        ['Reroute time after flow start', '—', ms(row(T, 'S1', 'C reroute time after flow start (s)'), 2, ' s')],
        ['Reroute REST action', '—', ms(row(T, 'S1', 'C reroute REST action (ms)'), 1, ' ms')],
      ]} note="Source: results/fabric/final/summary_fabric.csv. B ‘before’ = 2–10 s, ‘after’ = 13–40 s; C ‘after’ = reroute + 3 s to 40 s." />
      <Notes items={[
        'One decision roughly doubles both flows’ throughput: moving one elephant frees the shared uplink, and each flow then has its own spine. Exactly one move per run, no flapping.',
        'About 7.6 s = three telemetry readings at ONOS’s 2 s polling, plus the samples needed to learn each class’s rate.',
        'Hedera-inspired: predefined host-pair classes, no demand estimation, only 2 paths.',
      ]} />
    </Section>
  )
}

function S2({ D }) {
  const [set, setSet] = useState('before')
  const [i, setI] = useState(0)
  const runs = set === 'before' ? D.s2_before : D.s2_after
  const r = runs[Math.min(i, runs.length - 1)]
  const data = merge(r.flows.map((f, k) => ({ key: `f${k}`, data: f.series })))
  const lines = r.flows.map((f, k) => ({ key: `f${k}`, name: `${f.name}${r.spines[f.name] ? ` (${r.spines[f.name]})` : ''}`, color: SER[k] }))
  const marks = [{ t: 0, label: 'link down', color: RED }, { t: r.t_up, label: 'link up', color: GREEN }]
  if (r.repair != null) marks.push({ t: r.repair, color: GREY })
  if (r.readd != null && set === 'after') marks.push({ t: r.t_up + r.readd, label: 're-add', color: GREY })
  const T = D.table_final, T7 = D.table_7b
  const both = (m, d = 2, u = '') => [ms(row(T, 'S2', m), d, u), ms(row(T7, 'S2', m), d, u)]
  return (
    <Section title="S2 — single uplink failure"
      setup="Four TCP flows lf1→lf3 (h1/h2 → h5/h6) plus pings every 20 ms. Link lf1–sp1 goes down at 0 s and comes back 20 s later. Protection and reroute are off, to isolate failover.">
      <div className="flex flex-wrap items-center gap-3">
        <Segmented label="Dataset" value={set} onChange={(v) => { setSet(v); setI(0) }} options={[['before', 'Before fix (final)'], ['after', 'After fix (final7b)']]} />
        <RunPicker n={runs.length} value={Math.min(i, runs.length - 1)} onChange={setI} />
        {r.audit_valid === false && <Badge tone="warn">fails stricter audit: no flow on sp2</Badge>}
      </div>
      <SeriesChart title={`Per-flow throughput · ${r.dir}`} unit="receiver Mbps, 1 s mean; (spine) before link down" data={data} lines={lines}
        domain={[0, 12]} xdomain={[-15, r.t_up + 10]} marks={marks}
        note={set === 'before' ? 'Before the fix, re-adding the bucket at link-up re-hashed running flows; one flow per run stalled for 1–5 s.' : 'After the fix: 5 s hold-down, running elephants frozen on their spine before the bucket is re-added. No stalls, but no rebalancing.'} />
      <Facts items={[
        ['Link-down seen', `${fmt(r.link_down_detected, 2)} s`], ['Repair applied', `${fmt(r.repair, 2)} s`],
        ['Bucket re-added after link-up', `${fmt(r.readd, 2)} s`], ['Longest ping gap', `${fmt(r.ping_gap, 2)} s`]]} />
      <MetricTable head={['Metric (n = 3)', 'Before fix (final)', 'After fix (final7b)']} rows={[
        ['Link-down detected', ...both('link-down detected (s)', 2, ' s')],
        ['Repair applied after link down', ...both('repair applied after link down (s)', 2, ' s')],
        ['Bucket re-added after link up', ...both('bucket re-added after link up (s)', 2, ' s')],
        ['Flows stalled after link up (of 4)', ...both('flows stalled after link up / bucket re-add (of 4)', 0)],
        ['Longest stall after link up', ...both('longest stall after link up (s, 1 s bins)', 1, ' s')],
        ['Longest ping gap', ...both('longest ping gap, 2 pings (s)', 2, ' s')],
        ['Total Mbps of 4 flows, link up +6 to +10 s', '17.5 ± 1.3 (from docs)', ms(row(T7, 'S2', 'total Mbps of the 4 flows, link up +6..+10 s'), 1)],
      ]} note="Sources: results/fabric/final/ and final7b/ summary_fabric.csv; the ‘before’ total comes from docs/RESULTS_PARTS_2_3.md §6a (that metric was added to the analysis after the final set)." />
      <Notes items={[
        'Controller-driven failover takes about a quarter of a second; TCP back-off turns that into at most about 1 s of lost delivery for flows on the failed spine. Flows on sp2 keep going.',
        'Outages are measured at the receiver in 1 s bins: sender-side iperf3 intervals hide outages, and 0.2 s bins alias TCP bursts into false zeros.',
        'final7b/S2_run2 had all four flows on sp1, so the stricter Phase 7 acceptance (one flow on each spine) rejects it; it is shown for completeness.',
      ]} />
    </Section>
  )
}

function S3({ D }) {
  const [i, setI] = useState(0)
  const T = D.table_final
  const B = D.s3.filter((r) => r.mode === 'B'), C = D.s3.filter((r) => r.mode === 'C')
  const b = B[i], c = C[i]
  const data = merge([{ key: 'b', data: b.ping }, { key: 'c', data: c.ping }])
  const marks = c.events.filter((e) => e.type === 'RESTRICT_APPLIED' || e.type === 'RESTORE_APPLIED')
    .map((e) => ({ t: e.t, label: e.type === 'RESTRICT_APPLIED' ? 'restrict' : 'restore', color: e.type === 'RESTRICT_APPLIED' ? RED : GREEN }))
  const pair = (m, d = 2, u = '') => [ms(row(T, 'S3', `B ${m}`), d, u), ms(row(T, 'S3', `C ${m}`), d, u)]
  return (
    <Section title="S3 — meter protection of latency-sensitive traffic under incast"
      setup="Protected traffic (DSCP EF): h2→h5 ping every 0.2 s plus 1 Mbps UDP for 60 s. Two TCP elephants h1→h5 from 10 s to 40 s converge on the lf3→h5 host port. B = protection off, C = protection on. Steady window 22–40 s.">
      <div className="flex flex-wrap items-center gap-3"><RunPicker n={Math.min(B.length, C.length)} value={i} onChange={setI} /><Badge tone="accent">recorded data</Badge></div>
      <SeriesChart title={`Protected ping h2→h5 · ${b.id} vs ${c.id}`} unit="RTT ms" data={data} band={[10, 40]} marks={marks} xdomain={[0, 62]}
        lines={[{ key: 'b', name: `B · no protection (${b.path})`, color: RED }, { key: 'c', name: `C · protection (${c.path})`, color: GREEN }]}
        note="Shaded: elephants on (10–40 s). Dashed: restrict / restore applied in the C run. In brackets: whether the protected traffic shared lf1’s uplink with the elephants (it decides the unprotected latency)." />
      <Facts items={[
        ['Detected after bulk start', `${fmt(c.timing?.detect_s, 2)} s`], ['Restrict REST call', `${fmt(c.timing?.restrict_action_ms, 1)} ms`],
        ['Restored after bulk stop', `${fmt(c.timing?.recover_s, 2)} s`], ['Steady ping B / C', `${fmt(b.windows.steady.avg_ms, 1)} / ${fmt(c.windows.steady.avg_ms, 2)} ms`]]} />
      <MetricTable head={['Metric (n = 3, steady window)', 'B · no protection', 'C · protection']} rows={[
        ['Protected ping, average', ...pair('ping avg steady (ms)', 2, ' ms')],
        ['Protected ping, p95', ...pair('ping p95 steady (ms)', 1, ' ms')],
        ['Ping loss', ...pair('ping loss steady (%)', 2, ' %')],
        ['UDP loss', ...pair('UDP loss steady (%)', 2, ' %')],
        ['UDP jitter', ...pair('UDP jitter steady (ms)', 2, ' ms')],
        ['lf3→h5 utilization', ...pair('lf3>h5 utilization steady (%)', 1, ' %')],
        ['Elephants, total', ...pair('elephants sum steady (Mbps)', 2, ' Mbps')],
        ['Idle ping (before bulk)', ...pair('ping avg pre (ms)', 1, ' ms')],
      ]} note={`Source: results/fabric/final/summary_fabric.csv. Detection ${ms(row(T, 'S3', 'C detect after bulk start (s)'), 1, ' s')}, restore ${ms(row(T, 'S3', 'C recover after bulk stop (s)'), 1, ' s')} (n = 3).`} />
      <Notes items={[
        'With protection, the protected ping stays within about 0.4 ms of idle and UDP loss is 0 %. The elephants are held near the 6 Mbps meter.',
        'The REST call takes milliseconds, but activation is slower: in a timed audit run the rules were in OVS after 1.99 s and limited the elephants after 2.2 s, while ONOS reported them ADDED only after 8.7 s (RESTRICT_UNCONFIRMED within the 4 s window).',
        'Unprotected latency depends on ECMP placement: about 14–21 ms when the protected traffic shares the elephants’ uplink, 100–200 ms otherwise.',
      ]} />
    </Section>
  )
}

function B7b({ D }) {
  const [i, setI] = useState(0)
  const r = D.b7b_after[i]
  const before = D.b7b_before?.runs || []
  return (
    <Section title="B7b — ONOS stopped and restarted during traffic"
      setup="A ping h1→h5 every 20 ms runs while ONOS is stopped and started again. Before the fix, the restarted ONOS deleted our REST-installed flows when the switches reconnected, and the app re-installed everything (about 18 s). After the fix, it re-posts only the flows when the groups survived, and checks integrity every 2 s.">
      <div className="flex flex-wrap items-center gap-3"><RunPicker n={D.b7b_after.length} value={i} onChange={setI} /><Badge tone="accent">recorded data · after fix</Badge></div>
      <SeriesChart title={`Ping across the ONOS stop/start · ${r.dir}`} unit="RTT ms, 0.5 s bins; gaps = no reply" data={r.series.map((p) => ({ t: p.t, v: p.v }))}
        lines={[{ key: 'v', name: 'ping h1→h5', color: SER[0], connect: false }]} xdomain={[r.series[0].t, r.series[r.series.length - 1].t]}
        marks={[{ t: -r.onos_down_s, label: 'ONOS unreachable', color: RED }, { t: 0, label: 'reachable', color: GREEN },
          ...(r.reinstalled_at != null ? [{ t: r.reinstalled_at, color: GREY }] : [])]}
        note="0 s = ONOS answers REST again. The grey line marks the re-install (flows_only)." />
      <Facts items={[['ONOS unreachable', `${fmt(r.onos_down_s, 1)} s`], ['Longest ping gap while down', `${fmt(r.gap_while_down, 3)} s`],
        ['Outage after ONOS returned', `${fmt(r.outage_after, 2)} s`], ['Re-install', `${r.mode}, ${fmt(r.rest_ms, 0)} ms REST`]]} />
      <MetricTable head={['Run', 'ONOS down', 'Longest gap while down', 'Outage after ONOS returned', 'Re-install']} rows={[
        ...before.map((x) => [`${x.run} (before fix)`, `${fmt(x.onos_down_s, 1)} s`, `${fmt(x.longest_ping_gap_while_down_s, 2)} s`, `${fmt(x.restart_outage_s, 1)} s`, `full, ${x.reinstall_failed_attempts} failed attempts`]),
        ...D.b7b_after.map((x) => [`final7b/${x.id} (after fix)`, `${fmt(x.onos_down_s, 1)} s`, `${fmt(x.gap_while_down, 2)} s`, `${fmt(x.outage_after, 2)} s`, `${x.mode}, ${x.failed} failed`]),
      ]} note="Sources: results/fabric/final/b7b_reanalysis.json (before) and results/fabric/final7b/ raw logs (after)." />
      <Notes items={[
        'While ONOS is down, OVS (secure fail mode) keeps forwarding with our rules: the longest ping gap stayed below 0.1 s in every run.',
        'The outage after ONOS returned fell from 20–61 s to 0.13 / 0.79 s.',
      ]} />
    </Section>
  )
}

const BND = {
  B4: ['3 elephants, 2 uplinks', 'No reroute while the other uplink was above 50 % (NO_HEADROOM).'],
  B5: ['Short bursts', '2 s and 4 s bursts did not trigger protection; 6 s and 8 s did (detection boundary about 6 s at 2 s polling).'],
  B8: ['16 small flows', 'No reroutes, but uplink imbalance 0.375 fails the planned 0.2 limit.'],
  B7a: ['ONOS REST blocked', 'No decisions while blocked; forwarding continued. A link that failed during the block was repaired only 10.2 s after REST returned.'],
}
function Boundary({ D }) {
  return (
    <Section title="Boundary tests (n = 1 each)"
      setup="Single runs that probe the edges of the design. Pass/fail comes from each run’s own checks in results/fabric/boundary/*/boundary_log.json; they show behaviour, not statistics.">
      <div className="space-y-3">
        {D.boundary.map((b) => {
          const checks = Object.entries(b.checks || {})
          const ok = checks.every(([, v]) => v) && !b.error
          return (
            <Card key={b.test + b.set} className="space-y-2 p-4 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-medium text-zinc-100">{b.test} · {BND[b.test]?.[0] ?? ''}</p>
                <Badge tone={ok ? 'accent' : 'warn'}>{ok ? 'all checks pass' : 'one check fails'}</Badge>
                <span className="text-[11px] text-zinc-500">{b.source}</span>
              </div>
              {BND[b.test] && <p className="text-zinc-400">{BND[b.test][1]}</p>}
              <div className="flex flex-wrap gap-1.5">
                {checks.map(([k, v]) => <Badge key={k} tone={v ? 'neutral' : 'warn'}>{v ? '✓' : '✗'} {k.replaceAll('_', ' ')}</Badge>)}
              </div>
            </Card>
          )
        })}
      </div>
      <p className="text-[11px] text-zinc-500">B6 (whole leaf partition) ran in the Phase 4 check: NO_PATH logged, no crash, connectivity back 0.06 s after link-up.</p>
    </Section>
  )
}

export default function FabricResults() {
  const [tab, setTab] = useState('s1')
  const { status, data: D } = useFabric()
  if (status === 'loading') return <p className="text-sm text-zinc-500">Loading recorded fabric results…</p>
  if (status === 'missing') return (
    <div className="space-y-6">
      <PageHeader kicker="Fabric · Results" title="Recorded fabric experiments" />
      <Card className="space-y-3 p-5 text-sm text-zinc-300">
        <p>No fabric data file found. Generate it from the saved results (read-only), then reload:</p>
        <pre className="overflow-x-auto rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-[13px]">python3 ~/dcn-project/dashboard/tools/build_fabric_data.py</pre>
      </Card>
    </div>
  )
  const T = D.table_final, T7 = D.table_7b
  const KPI = [
    ['S1 per-flow throughput', `${fmt(row(T, 'S1', 'B per-flow Mbps after (13 s..40 s)')?.mean, 2)} → ${fmt(row(T, 'S1', 'C per-flow Mbps after reroute (+3 s..40 s)')?.mean, 2)}`, 'Mbps'],
    ['S2 repair after link down', fmt(row(T, 'S2', 'repair applied after link down (s)')?.mean, 2), 's'],
    ['S3 protected ping', `${fmt(row(T, 'S3', 'B ping avg steady (ms)')?.mean, 0)} → ${fmt(row(T, 'S3', 'C ping avg steady (ms)')?.mean, 1)}`, 'ms'],
    ['B7b outage after restart', `${(D.b7b_before?.runs || []).map((x) => fmt(x.restart_outage_s, 0)).join('/')} → ${(row(T7, 'B7b', 'outage after ONOS returned (s, ping gap)')?.values || []).join('/')}`, 's'],
  ]
  return (
    <div className="space-y-8">
      <PageHeader kicker="Fabric · Results" title="What the recorded fabric runs show">
        Recorded runs from results/fabric/final/ (S1, S2, S3: 15/15 valid, 0 retries) and results/fabric/final7b/ (S2 and B7b after the Phase 7b fixes). Nothing on this page is simulated.
      </PageHeader>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {KPI.map(([k, v, u]) => (
          <Card key={k} className="p-3"><p className="text-xs text-zinc-500">{k}</p><p className="mt-1.5 font-mono text-sm text-emerald-300">{v} <span className="text-zinc-500">{u}</span></p></Card>
        ))}
      </div>
      <Segmented label="Scenario" value={tab} onChange={setTab} options={TABS} />
      {tab === 's1' && <S1 D={D} />}
      {tab === 's2' && <S2 D={D} />}
      {tab === 's3' && <S3 D={D} />}
      {tab === 'b7b' && <B7b D={D} />}
      {tab === 'bnd' && <Boundary D={D} />}
      <p className="text-[11px] text-zinc-500">Data generated {D.generated}. Re-run tools/build_fabric_data.py after new fabric runs. n = 3 per scenario in a nearly deterministic emulation; the small standard deviations understate real variability.</p>
    </div>
  )
}
