#!/usr/bin/env python3
"""protect.py - Phase 5: class-based meter protection on the leaf-spine fabric (Part 1's control loop, per port).

Why host ports: with 10 Mbps access + 10 Mbps uplinks the fabric is non-blocking, so persistent congestion that a
meter must fix is incast on a destination host's port (leaf -> host). Uplink overload only comes from ECMP
collisions, which rerouting (Phase 3) fixes. See docs/PARTS_2_3_ANALYSIS.md §5.5.

Per monitored host port (e.g. lf3>h5), the Part 1 state machine, unchanged:
  NORMAL     -> RESTRICTED when util > 80% for 3 consecutive readings and >= 15 s since the last transition
  RESTRICTED -> NORMAL     when util < 50% for 5 consecutive readings, the cooldown has elapsed and the
                           restricted traffic is not 'pinned' (offered > 80% of its limit, or unknown)
Restriction for host h (on leaf D), installed on each same-rail source leaf S (app org.onosproject.dcnprotect):
  meter M: DROP at RESTRICT_FRACTION x capacity (6 Mbps)
  prio 43000  ipv4, dst h, DSCP 46 (EF)  -> GROUP G(S, D)            protected class: never metered
  prio 42000  ipv4, dst h                -> METER M, GROUP G(S, D)   everything else toward h
The 42000 rule counts bytes BEFORE the meter drops, so it gives the offered load for the guard (as in Part 1).
Both rules use the ECMP group, so Phase 4 failover keeps working while restricted.
"""
import os, re, shutil, subprocess, sys, threading, time, requests
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'topology'))
import fabric_config as C
import fabric_ctl
import meter_registry as MR

ONOS = fabric_ctl.ONOS; AUTH = fabric_ctl.AUTH; TIMEOUT = 3
APP = 'org.onosproject.dcnprotect'
PRIO_EF, PRIO_MET = 43000, 42000
HIGH, N_HIGH = 0.80, 3
LOW, N_LOW = 0.50, 5
PINNED = 0.80
COOLDOWN = 15.0
VERIFY_S = 15.0          # s the background verification waits for ONOS ADDED and for the rules in OVS


def _req(method, path, **kw):
    r = requests.request(method, f'{ONOS}{path}', auth=AUTH, timeout=TIMEOUT, **kw); r.raise_for_status(); return r


def our_flows():
    r = requests.get(f'{ONOS}/flows/application/{APP}', auth=AUTH, timeout=TIMEOUT)
    if r.status_code == 404: return []
    r.raise_for_status(); return r.json().get('flows', [])


def ovs_has_meter(leaf, mid):
    """True if OVS bridge `leaf` has meter `mid` and a flow rule that applies it (needs root)."""
    try:
        m = subprocess.run(['ovs-ofctl', '-O', 'OpenFlow13', 'dump-meters', leaf], capture_output=True, text=True, timeout=2).stdout
        f = subprocess.run(['ovs-ofctl', '-O', 'OpenFlow13', 'dump-flows', leaf], capture_output=True, text=True, timeout=2).stdout
    except Exception:
        return False
    return re.search(rf'\bmeter={mid}\b', m) is not None and re.search(rf'\bmeter:{mid}\b', f) is not None


def _dst(f):
    return next((c['ip'] for c in f['selector']['criteria'] if c['type'] == 'IPV4_DST'), '')[:-3]


def cleanup():
    """Remove our protect rules and OUR meters on the fabric leaves (start-up / shutdown / re-install).
    A meter is ours only if one of our protect rules references it or we recorded it at creation with the same band
    (app/meter_registry.py). Other REST-created meters are never touched. Runs at start-up even with --no-protect:
    protect rules left by an earlier crashed run would otherwise keep metering traffic in an unprotected run."""
    fl = our_flows()
    refs = MR.referenced(fl)
    if fl: _req('DELETE', f'/flows/application/{APP}')
    for lf in C.LEAVES:
        dev = C.dev(lf)
        rec = MR.recorded(APP, dev)
        meters = _req('GET', f'/meters/{dev}').json().get('meters', [])
        for m in meters:
            if MR.owned(m, refs, rec):
                _req('DELETE', f"/meters/{dev}/{m['id']}")
                MR.remove(APP, dev, m['id'])
        present = {int(m['id']) for m in meters}
        for mid in rec:                                            # forget records of meters that no longer exist
            if mid not in present: MR.remove(APP, dev, mid)


class Guard:
    """State of one leaf->host port."""
    def __init__(self, leaf, host):
        self.leaf, self.host, self.ip = leaf, host, C.HOSTS[host][0]
        self.name = f'{leaf}>{host}'
        self.cap = C.ACCESS_BW
        self.limit = C.RESTRICT_FRACTION * self.cap               # Mbps for all non-EF traffic toward host
        self.state, self.hi, self.lo, self.t_state = 'NORMAL', 0, 0, -1e9
        self.meters = {}                                           # source leaf -> meter id
        self.prev_off, self.last_off = None, None                  # (bytes, life) of the metered rules; last Mbps

    def sources(self):
        return C.same_rail_leaves(self.leaf)

    def restrict(self):
        """All-or-nothing: on failure, undo (best effort) and re-raise."""
        try:
            for s in self.sources():
                r = _req('POST', f'/meters/{C.dev(s)}', json={'deviceId': C.dev(s), 'unit': 'KB_PER_SEC', 'burst': True,
                         'bands': [{'type': 'DROP', 'rate': int(self.limit * 1000), 'burstSize': int(self.limit * 100)}]})
                self.meters[s] = int(r.headers['Location'].rstrip('/').split('/')[-1])
                MR.add(APP, C.dev(s), self.meters[s], int(self.limit * 1000))
            flows = []
            for s, mid in self.meters.items():
                g = fabric_ctl.gid(s, self.leaf)
                base = [{'type': 'ETH_TYPE', 'ethType': '0x0800'}, {'type': 'IPV4_DST', 'ip': self.ip + '/32'}]
                mk = lambda prio, crit, instr: {'priority': prio, 'timeout': 0, 'isPermanent': True, 'deviceId': C.dev(s),
                                                'selector': {'criteria': crit}, 'treatment': {'instructions': instr}}
                flows.append(mk(PRIO_EF, base + [{'type': 'IP_DSCP', 'ipDscp': C.PROTECTED_DSCP}], [{'type': 'GROUP', 'groupId': g}]))
                flows.append(mk(PRIO_MET, base, [{'type': 'METER', 'meterId': mid}, {'type': 'GROUP', 'groupId': g}]))
            _req('POST', f'/flows?appId={APP}', json={'flows': flows})
            self.prev_off, self.last_off = None, None
        except Exception:
            try: self.restore()
            except Exception: pass
            raise

    def restore(self):
        """Remove this host's protect rules first, then its meters. Raises if any step fails."""
        for f in our_flows():
            if _dst(f) == self.ip:
                _req('DELETE', f"/flows/{f['deviceId']}/{f['id']}")
        time.sleep(0.5)                                            # flows that use a meter must be gone before it
        for s, mid in list(self.meters.items()):
            _req('DELETE', f'/meters/{C.dev(s)}/{mid}'); MR.remove(APP, C.dev(s), mid); del self.meters[s]

    def confirmed(self):
        """True when ONOS reports all of this host's protect rules and meters ADDED."""
        fl = [f for f in our_flows() if _dst(f) == self.ip]
        ms = [m for s in self.meters for m in _req('GET', f'/meters/{C.dev(s)}').json().get('meters', [])
              if int(m['id']) == self.meters[s]]
        return len(fl) == 2 * len(self.meters) and all(f['state'] == 'ADDED' for f in fl) \
            and len(ms) == len(self.meters) and all(m['state'] == 'ADDED' for m in ms)

    def offered(self):
        """Mbps offered by the metered (non-EF) traffic, from new ONOS flow samples only; None if unknown."""
        fl = [f for f in our_flows() if _dst(f) == self.ip and f['priority'] == PRIO_MET]
        if not fl: return None
        b, life = sum(f['bytes'] for f in fl), max(f['life'] for f in fl)
        prev = self.prev_off
        if prev is None or life > prev[1]:                         # a new ONOS flow-stats sample
            self.prev_off = (b, life)
            self.last_off = (b - prev[0]) * 8 / (life - prev[1]) / 1e6 if prev is not None and b >= prev[0] else None
        return self.last_off


class Protect:
    def __init__(self, log):
        self.log = log
        self.guards = {f'{lf}>{h}': Guard(lf, h) for lf, h, _ in C.host_links()}

    def step(self, sample, now=None):
        """Feed one telemetry sample (only ports with a NEW reading are evaluated)."""
        now = time.time() if now is None else now
        for name, g in self.guards.items():
            v = sample.get(name)
            if not v or v['mbps'] is None: continue
            u = v['mbps'] / g.cap
            if g.state == 'NORMAL':
                g.hi = g.hi + 1 if u > HIGH else 0
                if g.hi >= N_HIGH and now - g.t_state >= COOLDOWN:
                    t0 = time.time()
                    try:
                        g.restrict()
                    except Exception as e:
                        self.log('RESTRICT_FAILED', port=name, error=repr(e)); continue
                    ms = (time.time() - t0) * 1000
                    g.state, g.t_state, g.hi, g.lo = 'RESTRICTED', now, 0, 0
                    # RESTRICT_APPLIED ms = duration of the REST calls only (meters + rules POSTed), NOT activation
                    self.log('RESTRICT_APPLIED', ms, port=name, util=round(u, 3), limit_mbps=g.limit, meters=dict(g.meters),
                             timing='rest_calls_only')
                    threading.Thread(target=self.verify, args=(g, t0), daemon=True).start()
            else:
                try: off = g.offered()
                except Exception: off = None
                pinned = off is None or off > PINNED * g.limit
                ok = u < LOW and not pinned and now - g.t_state >= COOLDOWN
                g.lo = g.lo + 1 if ok else 0
                self.log('GUARD', port=name, util=round(u, 3), offered=None if off is None else round(off, 3),
                         pinned=pinned, lo=g.lo)
                if g.lo >= N_LOW:
                    t0 = time.time()
                    try:
                        g.restore()
                    except Exception as e:
                        self.log('RESTORE_FAILED', port=name, error=repr(e)); continue
                    g.state, g.t_state, g.hi, g.lo = 'NORMAL', now, 0, 0
                    self.log('RESTORE_APPLIED', (time.time() - t0) * 1000, port=name)

    def verify(self, g, t0):
        """Timestamped verification of a restriction, in the background (the control loop is not blocked).
        Separately from the REST call time (RESTRICT_APPLIED):
          RESTRICT_CONFIRMED  ms from the start of the REST calls until ONOS reports every meter and rule ADDED
                              (RESTRICT_UNCONFIRMED if not within VERIFY_S);
          RESTRICT_DATAPLANE  ms until the meters AND the metered rules are present in OVS on every source leaf
                              (ovs-ofctl; needs root, as in the suites; RESTRICT_DATAPLANE_UNVERIFIED otherwise).
        Presence in OVS is when enforcement can start; the effect on traffic is measured from the traffic itself
        (phase5_check.enforcement)."""
        name, onos_ms, ovs_ms = g.name, None, None
        can_ovs = os.geteuid() == 0 and shutil.which('ovs-ofctl') is not None
        meters = dict(g.meters)
        while time.time() - t0 < VERIFY_S and g.state == 'RESTRICTED' and (onos_ms is None or (can_ovs and ovs_ms is None)):
            try:
                if onos_ms is None and g.confirmed(): onos_ms = (time.time() - t0) * 1000
            except Exception:
                pass
            if can_ovs and ovs_ms is None and all(ovs_has_meter(s, mid) for s, mid in meters.items()):
                ovs_ms = (time.time() - t0) * 1000
                self.log('RESTRICT_DATAPLANE', ovs_ms, port=name, source='ovs-ofctl dump-meters/dump-flows')
            time.sleep(0.1)
        if onos_ms is not None: self.log('RESTRICT_CONFIRMED', onos_ms, port=name)
        else: self.log('RESTRICT_UNCONFIRMED', port=name, waited_s=VERIFY_S)
        if ovs_ms is None:
            self.log('RESTRICT_DATAPLANE_UNVERIFIED', port=name,
                     reason='not found in OVS within VERIFY_S' if can_ovs else 'needs root and ovs-ofctl')

    def restricted(self):
        return [n for n, g in self.guards.items() if g.state == 'RESTRICTED']
