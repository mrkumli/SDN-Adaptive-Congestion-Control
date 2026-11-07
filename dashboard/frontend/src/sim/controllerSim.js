// Deterministic model of app/controller_app.py. Every number it produces is SIMULATED.
export const CAP = 10            // CAP_MBPS in monitor.py
export const LIMIT = 3           // per-host limit in Mbps (onos_ctl.RATE_KBPS / 1000)
export const N_HIGH = 3, N_LOW = 5, PINNED = 0.8, COOLDOWN = 15
export const SAMPLE_S = 2        // one reading is about 2 s (spacing seen in controller_log.csv)
export const REAL = { high: 80, low: 50 }
export const BULK_ON = 10        // Mbps each when the user starts bulk traffic

export const PRESETS = [
  { id: 'normal', label: 'Normal traffic', d: { h1: 1, h2: 1, h3: 1 } },
  { id: 'guard', label: 'Guard demo', d: { h1: 9, h2: 0.5, h3: 0 } },
]

export const initial = (demand, high = REAL.high, low = REAL.low) => ({
  t: 0, n: 0, state: 'NORMAL', hi: 0, lo: 0, tState: -Infinity, prevSet: false, off: null,
  rate: null, util: null, phase: 'init', ev: '', chk: null, demand, high, low, rows: [], hist: [],
})

// Per-host traffic crossing the bottleneck. Restricted bulk hosts are capped by their meter;
// if the total still exceeds the link, everyone gets a proportional share (simplification).
export function hostLoads(s) {
  const { h1, h2, h3 } = s.demand, m = s.state === 'RESTRICTED'
  const o = { h1: m ? Math.min(h1, LIMIT) : h1, h2, h3: m ? Math.min(h3, LIMIT) : h3 }
  const tot = o.h1 + o.h2 + o.h3, k = tot > CAP ? CAP / tot : 1
  return { h1: o.h1 * k, h2: o.h2 * k, h3: o.h3 * k, over: tot > CAP }
}

const pc = (x) => `${Math.round(x * 100)}%`

function note(p, c, s) {
  const reset = c.loBefore ? `; lo ${c.loBefore}→0 (reset)` : ''
  switch (p) {
    case 'monitor': return `${pc(c.util)} is not above ${s.high}%${c.hiBefore ? `; hi ${c.hiBefore}→0 (streak broken)` : ''}`
    case 'detect': return `${pc(c.util)} > ${s.high}%, hi ${c.hiBefore}→${c.hi} of ${N_HIGH}`
    case 'cooldown': return `hi = ${c.hi}, but restriction waits ${c.cdLeft} s for the cooldown`
    case 'restrict': return `hi reached ${N_HIGH}: meters and flows applied to h1 and h3`
    case 'baseline': return 'baseline flow sample only; offered load unknown, so counted as pinned'
    case 'hold-util': return `${pc(c.util)} is not below ${s.low}%${c.pinned ? ' and the guard is pinned' : ''}${reset}`
    case 'hold-pinned': return `utilization low, but a bulk host still offers more than ${(PINNED * LIMIT).toFixed(1)} Mbps${reset}`
    case 'hold-cooldown': return `conditions met, but ${c.cdLeft} s of cooldown left, so lo stays 0${reset}`
    case 'recover': return `${pc(c.util)} < ${s.low}%, guard clear, lo ${c.loBefore}→${c.lo} of ${N_LOW}`
    default: return `lo reached ${N_LOW}: restrictions removed`
  }
}

function tick(s) {
  const t = s.t + SAMPLE_S
  const L = hostLoads(s), rate = L.h1 + L.h2 + L.h3, util = rate / CAP
  let { state, hi, lo, tState, prevSet, off } = s
  const cdOk = t - tState >= COOLDOWN, cdLeft = Math.max(0, Math.ceil(COOLDOWN - (t - tState)))
  const hiBefore = hi, loBefore = lo
  let ev = '', phase, chk
  if (state === 'NORMAL') {
    const high = util > s.high / 100
    hi = high ? hi + 1 : 0                                         // consecutive over-threshold readings
    chk = { kind: 'detect', util, high, hiBefore, hi, cdOk, cdLeft }
    if (hi >= N_HIGH && cdOk) {                                    // DETECT -> ACT
      state = 'RESTRICTED'; tState = t; hi = 0; lo = 0; prevSet = false; off = null
      ev = 'RESTRICT_APPLIED'; phase = 'restrict'
    } else phase = hi === 0 ? 'monitor' : hi >= N_HIGH ? 'cooldown' : 'detect'
  } else {
    if (!prevSet) prevSet = true                                   // first flow-stats sample is only a baseline
    else off = { h1: s.demand.h1, h3: s.demand.h3 }                // offered load, counted before the meter drops
    const pinned = off === null || Math.max(off.h1, off.h3) > PINNED * LIMIT
    const low = util < s.low / 100
    lo = low && !pinned && cdOk ? lo + 1 : 0
    chk = { kind: 'recover', util, low, pinned, cdOk, cdLeft, loBefore, lo, off }
    if (lo >= N_LOW) {                                             // RECOVER
      state = 'NORMAL'; tState = t; hi = 0; lo = 0; prevSet = false; off = null
      ev = 'RESTORE_APPLIED'; phase = 'restore'
    } else phase = off === null ? 'baseline' : !low ? 'hold-util' : pinned ? 'hold-pinned' : !cdOk ? 'hold-cooldown' : 'recover'
  }
  const row = { t, rate, util: util * 100, state, hi, lo, h1: off ? off.h1 : '', h3: off ? off.h3 : '', ev, why: note(phase, chk, s) }
  return {
    ...s, t, n: s.n + 1, state, hi, lo, tState, prevSet, off, rate, util, phase, ev, chk,
    rows: [...s.rows, row].slice(-30), hist: [...s.hist, { u: util * 100, ev }].slice(-40),
  }
}

export function reducer(s, a) {
  switch (a.type) {
    case 'tick': return tick(s)
    case 'reset': return initial({ ...PRESETS[0].d })
    case 'demand': return { ...s, demand: { ...s.demand, [a.host]: a.value } }
    case 'bulk': return { ...s, demand: { ...s.demand, h1: a.value, h3: a.value } }
    case 'preset': return { ...s, demand: { ...a.d } }
    case 'params': return { ...s, [a.key]: a.value }
    default: return s
  }
}

// ---- What / Why / How text, tied to the real code ----
const f1 = (x) => x.toFixed(1)
const MON = ['Monitor.sample()', 'GET /onos/v1/statistics/ports/of:0000000000000001', 'Port statistics of s1 port 4 (the link to s2): the bytesSent counter']
const CM = ['hi = hi + 1 if util > HIGH else 0', 'if hi >= N_HIGH and now - t_state >= COOLDOWN:', '    onos_ctl.restrict()']
const CR = ['pinned = off is None or max(off.values()) > PINNED * LIMIT',
  'lo = lo + 1 if (util < LOW and not pinned and now - t_state >= COOLDOWN) else 0', 'if lo >= N_LOW:', '    onos_ctl.restore()']
const RF = ['for _ in BULK: POST /meters/S1   # DROP band, rate 3000, burstSize 300',
  'POST /flows?appId=org.onosproject.dcnproject   # 4 flows, priority 50000', '    treatment: METER <id>, then OUTPUT port 4']
const RS = ['DELETE /flows/application/org.onosproject.dcnproject', 'time.sleep(0.5)   # flows go first, then their meters',
  'for m in meters: if m["appId"] == "org.onosproject.rest": DELETE /meters/S1/<id>']
const FB = ['onos_ctl.flow_bytes()', 'GET /onos/v1/flows/application/org.onosproject.dcnproject', 'Flow byte counters count traffic before the meter drops it, so they show what each host wants to send.']

export function explain(s) {
  const u = Math.round((s.util ?? 0) * 100), r = f1(s.rate ?? 0), c = s.chk
  const E = (title, what, why, fn, rest, of, code, hl) => ({ title, what, why, fn, rest, of, code, hl })
  switch (s.phase) {
    case 'monitor':
      return E('Monitor: link healthy', `Measured ${r} Mbps (${u}%), not above ${s.high}%. hi stays 0${c.hiBefore ? ` (a streak of ${c.hiBefore} was broken)` : ''}. Nothing is restricted.`,
        'Congestion must persist across several readings, so one calm reading cancels an earlier burst.', ...MON, CM, [0])
    case 'detect':
      return E('Detect: qualifying reading', `Utilization ${u}% is above ${s.high}%, so this reading qualifies: hi ${c.hiBefore} → ${s.hi} of ${N_HIGH}. Nothing is restricted yet.`,
        'Requiring 3 consecutive readings (about 6 s here) avoids restricting traffic because of a momentary spike.', ...MON, CM, [0, 1])
    case 'cooldown':
      return E('Detect: waiting for cooldown', `hi has reached ${N_HIGH}, but the last state change was only ${f1(s.t - s.tState)} s ago. The controller waits ${c.cdLeft} s more.`,
        'The cooldown prevents rapid RESTRICT/RESTORE flapping.', ...MON, CM, [1])
    case 'restrict':
      return E('Restrict: meters applied', `Third consecutive high reading. One DROP meter is created for each bulk host (h1, h3), then 4 metered flows are installed on s1. State is now RESTRICTED. The next reading shows the effect.`,
        'Capping h1 and h3 at 3 Mbps each leaves at least 4 Mbps of the 10 Mbps link for h2, which is never metered.',
        'onos_ctl.restrict()', 'POST /onos/v1/meters/of:0000000000000001 (twice), then POST /onos/v1/flows?appId=org.onosproject.dcnproject',
        'Meter-mod (DROP band, rate 3000, burst 300), then flow-mods: match IPv4 src/dst, instructions METER id + OUTPUT port 4, priority 50000. Real runs took about 0.5 s.', RF, [0, 1, 2])
    case 'baseline':
      return E('Maintain control: collecting a baseline', 'RESTRICTED stays active. ONOS flow counters are cumulative, so the first sample after restricting is only a baseline and the offered load is unknown. Unknown counts as pinned, so lo cannot advance.',
        'Offered load is the difference between two samples. Treating unknown as pinned is the safe choice.', ...FB, CR, [0])
    case 'hold-util': {
      const m = s.off ? ` Bulk hosts still offer up to ${f1(Math.max(s.off.h1, s.off.h3))} Mbps, so the meters keep holding them at 3 Mbps.` : ''
      return E('Maintain control: bulk demand persists', `RESTRICTED stays active. Utilization ${u}% is not below ${s.low}%.${m} lo stays 0. No recovery is happening.`,
        'Recovery needs the link to be quiet. The meters only cap the bulk hosts; they do not make the demand go away.', ...MON, CR, [1])
    }
    case 'hold-pinned': {
      const m = Math.max(s.off.h1, s.off.h3)
      return E('Maintain control: recovery guard blocks', `Utilization is low (${u}%), but a bulk host still offers ${f1(m)} Mbps, above ${f1(PINNED * LIMIT)} Mbps (80% of its 3 Mbps limit). lo stays 0.`,
        'Utilization is low only because of the meters. Restoring now would let that host flood the link again, and the controller would flap.', ...FB, CR, [0, 1])
    }
    case 'hold-cooldown':
      return E('Recovery check: waiting for cooldown', `Utilization is low and no host is pinned, but ${c.cdLeft} s of cooldown remain, so lo stays 0. Nothing has been restored yet.`,
        'Recovery cannot start counting until the controller has been in this state for 15 s.', ...MON, CR, [1])
    case 'recover':
      return E('Recovery check: qualifying reading', `Utilization ${u}% is below ${s.low}%, no host is pinned and the cooldown has elapsed: lo ${c.loBefore} → ${s.lo} of ${N_LOW}. Restrictions stay until lo reaches ${N_LOW}.`,
        'Five consecutive quiet readings (about 10 s here) confirm that congestion is really over.', ...MON, CR, [1, 2])
    case 'restore':
      return E('Restore: normal forwarding returned', 'lo reached 5. The controller deletes its metered flows first, then its meters. State is NORMAL again; the next reading shows the unrestricted load.',
        'Flows are removed before meters so no flow references a missing meter.',
        'onos_ctl.restore()', 'DELETE /onos/v1/flows/application/org.onosproject.dcnproject, then DELETE /onos/v1/meters/of:0000000000000001/{id}',
        'Flow-mod deletes remove our priority-50000 flows; meter-mod deletes remove the meters. Default forwarding applies again.', RS, [0, 1, 2])
    default:
      return E('Ready: NORMAL, monitoring', 'Nothing has run yet. The simulated controller starts in NORMAL with low traffic (30% utilization) and no restrictions. Press Start or Step to take readings.',
        'The real app calls onos_ctl.restore() at startup so it always begins from a clean state.',
        'main() calls onos_ctl.restore()', 'DELETE /onos/v1/flows/application/org.onosproject.dcnproject', 'Our metered flows and meters are removed.', CM, [])
  }
}