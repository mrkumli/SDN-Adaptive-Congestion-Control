#!/usr/bin/env python3
"""elephants.py - Phase 3: Hedera-inspired elephant rerouting on the leaf-spine fabric (REST only, S1 scope).

Not Hedera: no natural-demand estimator, no simulated annealing, 2 paths, and flows are predefined classes.
The app never sees packets, so it cannot learn 5-tuples. An elephant CLASS is a host pair carrying TCP (any port:
all TCP connections of the pair are summed into one class), restricted to our traffic matrix (same rail, other pod:
lf1<->lf3, lf2<->lf4), giving 16 classes. Consequence: many small TCP flows of one pair look like one elephant,
and a pin moves all TCP of that pair.

Counting rules (app org.onosproject.dcnelephant, prio 41500) on BOTH spines, one per class:
  ipv4, src, dst, TCP -> output toward dst's leaf    (same action as the base rule: forwarding unchanged)
  Whichever spine's counter grows is the class's path; the sum over spines is its rate.
Elephant: class rate > ELEPHANT_THRESHOLD_MBPS (10% of NIC) with >= 80% of its bytes on one spine.
Collision on uplink (L, sp): util > 80% for 3 consecutive readings, >= 2 elephants on it, and another spine sp2
  whose path L->sp2->D is live with both hops < 50% utilized.
Placement (first fit): move the lowest-numbered unpinned elephant on that uplink by pinning it at its source leaf:
  prio 41800  ipv4, src, dst, TCP -> output uplink toward sp2
Anti-flapping: 15 s cooldown per uplink; a pinned class is never moved again while its path is healthy; a pin is
removed when the class falls below 0.1 Mbps for 3 readings (flow ended) or when its uplink/spine path fails.
Limitation: Phase 5 protect rules (prio 42000/43000) outrank a pin while that destination is restricted.
"""
import os, sys, time, requests
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'topology'))
import fabric_config as C
import fabric_ctl

ONOS = fabric_ctl.ONOS; AUTH = fabric_ctl.AUTH; TIMEOUT = 3
APP = 'org.onosproject.dcnelephant'
PRIO_COUNT, PRIO_PIN = 41500, 41800
HIGH, N_HIGH, HEADROOM = 0.80, 3, 0.50
SHARE = 0.80                 # fraction of a class's bytes on one spine to call that its path
ENDED_MBPS, N_ENDED = 0.1, 3
COOLDOWN = 15.0


def _req(method, path, **kw):
    r = requests.request(method, f'{ONOS}{path}', auth=AUTH, timeout=TIMEOUT, **kw); r.raise_for_status(); return r


def our_flows():
    r = requests.get(f'{ONOS}/flows/application/{APP}', auth=AUTH, timeout=TIMEOUT)
    if r.status_code == 404: return []
    r.raise_for_status(); return r.json().get('flows', [])


def flow_poll_period():
    try:
        cfg = _req('GET', '/configuration/org.onosproject.provider.of.flow.impl.OpenFlowRuleProvider').json()
        return float(next(iter(cfg.values()))['flowPollFrequency'])
    except Exception:
        return 2.0


def classes():
    """Ordered list of (src_host, dst_host, src_leaf, dst_leaf) for the traffic matrix."""
    out = []
    for L in C.LEAVES:
        for D in C.same_rail_leaves(L):
            for s, (_, _, sl, _, _) in C.HOSTS.items():
                for d, (_, _, dl, _, _) in C.HOSTS.items():
                    if sl == L and dl == D:
                        out.append((s, d, L, D))
    return out


def _ip(f, t):
    return next((c['ip'] for c in f['selector']['criteria'] if c['type'] == t), '')[:-3]


def cleanup():
    if our_flows(): _req('DELETE', f'/flows/application/{APP}')


def _rule(dev, prio, s, d, port):
    return {'priority': prio, 'timeout': 0, 'isPermanent': True, 'deviceId': C.dev(dev),
            'selector': {'criteria': [{'type': 'ETH_TYPE', 'ethType': '0x0800'},
                                      {'type': 'IPV4_SRC', 'ip': C.HOSTS[s][0] + '/32'},
                                      {'type': 'IPV4_DST', 'ip': C.HOSTS[d][0] + '/32'},
                                      {'type': 'IP_PROTO', 'protocol': 6}]},
            'treatment': {'instructions': [{'type': 'OUTPUT', 'port': str(port)}]}}


class Elephants:
    def __init__(self, log, act=True):
        self.log, self.act = log, act    # act=False: measure and log ELEPHANTs only (baseline runs)
        self.cls = classes()
        self.idx = {(s, d): i for i, (s, d, _, _) in enumerate(self.cls)}
        self.P = None
        self.prev = {}          # (class, spine) -> (bytes, life, wall first seen)
        self.rate = {}          # (class, spine) -> Mbps
        self.hi = {}            # (leaf, spine) -> consecutive HIGH readings
        self.last_move = {}     # (leaf, spine) -> time of last reroute off/onto it
        self.pins = {}          # class -> (target spine, leaf port, time)
        self.low = {}           # pinned class -> consecutive ended readings
        self.announced = set()  # classes already logged as ELEPHANT

    def install(self, links=None):
        """Counting rules on both spines for every class (idempotent: removes ours first)."""
        cleanup()
        links = fabric_ctl.discover() if links is None else links
        fl = []
        for s, d, L, D in self.cls:
            for sp in C.SPINES:
                port = links.get((sp, D), C.SPINE_DOWN_PORT[D])     # discovered; config only if that link is down now
                fl.append(_rule(sp, PRIO_COUNT, s, d, port))
        _req('POST', f'/flows?appId={APP}', json={'flows': fl})
        self.P = flow_poll_period()
        return len(fl)

    # ---------- measurement
    def update_rates(self):
        now = time.time()
        for f in our_flows():
            if f['priority'] != PRIO_COUNT: continue
            c = (self._host(_ip(f, 'IPV4_SRC')), self._host(_ip(f, 'IPV4_DST')))
            sp = fabric_ctl.NAME.get(f['deviceId'])
            key, b, life = (c, sp), f['bytes'], f['life']
            prev = self.prev.get(key)
            if prev is None or life != prev[1]:                     # a new ONOS flow-stats sample
                self.prev[key] = (b, life, now)
                if prev is not None and b >= prev[0] and life > prev[1]:
                    k = max(1, round((now - prev[2]) / self.P))
                    self.rate[key] = (b - prev[0]) * 8 / (k * self.P) / 1e6
                elif prev is not None:
                    self.rate[key] = 0.0

    @staticmethod
    def _host(ip):
        return next(h for h, v in C.HOSTS.items() if v[0] == ip)

    def class_state(self, c):
        """(total Mbps, spine or None)."""
        r = {sp: self.rate.get((c, sp), 0.0) for sp in C.SPINES}
        tot = sum(r.values())
        sp = max(r, key=r.get)
        return tot, (sp if tot > 0 and r[sp] >= SHARE * tot else None)

    # ---------- control
    def on_links(self, live):
        """Called on every link change (after the Phase 4 repair): drop pins whose path is gone."""
        for c, (sp, port, _) in list(self.pins.items()):
            s, d = c; L, D = C.HOSTS[s][2], C.HOSTS[d][2]
            if (L, sp) not in live or (sp, D) not in live:
                self._unpin(c, 'path_down')

    def freeze(self, live, now=None):
        """Phase 7b: before a restored uplink's bucket is re-added (which re-hashes running flows), pin every
        active class to the spine it is using now, so only new/small flows move. Pins are released by step()
        when the flow ends (UNPIN 'ended'). Runs even with act=False: it is part of repair, not of rerouting."""
        now = time.time() if now is None else now
        self.update_rates()
        frozen = []
        for s, d, L, D in self.cls:
            c = (s, d)
            r, sp = self.class_state(c)
            if r <= ENDED_MBPS or sp is None or c in self.pins or (L, sp) not in live: continue
            _req('POST', f'/flows?appId={APP}', json={'flows': [_rule(L, PRIO_PIN, s, d, live[(L, sp)])]})
            self.pins[c] = (sp, live[(L, sp)], now); frozen.append((f'{s}->{d}', sp, round(r, 2)))
        if frozen: self.log('FREEZE', classes=frozen)
        return frozen

    def _unpin(self, c, reason):
        s, d = c
        for f in our_flows():
            if f['priority'] == PRIO_PIN and _ip(f, 'IPV4_SRC') == C.HOSTS[s][0] and _ip(f, 'IPV4_DST') == C.HOSTS[d][0]:
                _req('DELETE', f"/flows/{f['deviceId']}/{f['id']}")
        self.pins.pop(c, None); self.low.pop(c, None)
        self.log('UNPIN', cls=f'{s}->{d}', reason=reason)

    def step(self, sample, live, now=None):
        now = time.time() if now is None else now
        self.update_rates()
        state = {(s, d): self.class_state((s, d)) for s, d, _, _ in self.cls}
        eleph = {c: v for c, v in state.items() if v[0] > C.ELEPHANT_THRESHOLD_MBPS and v[1]}
        for c, (r, sp) in eleph.items():
            if c not in self.announced:
                self.announced.add(c); self.log('ELEPHANT', cls=f'{c[0]}->{c[1]}', mbps=round(r, 2), spine=sp)
        for c in list(self.announced):
            if state[c][0] < ENDED_MBPS: self.announced.discard(c)
        # pins of ended flows
        for c in list(self.pins):
            self.low[c] = self.low.get(c, 0) + 1 if state[c][0] < ENDED_MBPS else 0
            if self.low[c] >= N_ENDED: self._unpin(c, 'ended')
        if not self.act: return
        util = lambda u: (sample.get(u) or {}).get('util')
        for L in C.LEAVES:
            for sp in C.SPINES:
                u = util(f'{L}>{sp}')
                if u is None: continue                               # no new reading for this uplink
                self.hi[(L, sp)] = self.hi.get((L, sp), 0) + 1 if u > HIGH else 0
                if self.hi[(L, sp)] < N_HIGH or now - self.last_move.get((L, sp), -1e9) < COOLDOWN: continue
                on = sorted((c for c, (r, s_) in eleph.items() if s_ == sp and C.HOSTS[c[0]][2] == L), key=self.idx.get)
                if len(on) < 2: continue
                for c in on:
                    if c in self.pins: continue                       # never move a pinned class again
                    D = C.HOSTS[c[1]][2]
                    alt = next((s2 for s2 in C.SPINES if s2 != sp and (L, s2) in live and (s2, D) in live
                                and (util(f'{L}>{s2}') if util(f'{L}>{s2}') is not None else 1) < HEADROOM
                                and (util(f'{s2}>{D}') if util(f'{s2}>{D}') is not None else 1) < HEADROOM), None)
                    if alt is None:
                        self.log('NO_HEADROOM', uplink=f'{L}>{sp}', elephants=[f'{a}->{b}' for a, b in on]); break
                    t0 = time.time()
                    try:
                        _req('POST', f'/flows?appId={APP}', json={'flows': [_rule(L, PRIO_PIN, c[0], c[1], live[(L, alt)])]})
                    except Exception as e:
                        self.log('REROUTE_FAILED', cls=f'{c[0]}->{c[1]}', error=repr(e)); break
                    self.pins[c] = (alt, live[(L, alt)], now)
                    self.last_move[(L, sp)] = self.last_move[(L, alt)] = now
                    self.hi[(L, sp)] = 0
                    self.log('REROUTE_APPLIED', (time.time() - t0) * 1000, cls=f'{c[0]}->{c[1]}', frm=sp, to=alt,
                             uplink_util=round(u, 3), elephants_on_uplink=[f'{a}->{b}' for a, b in on],
                             mbps={f'{a}->{b}': round(state[(a, b)][0], 2) for a, b in on})
                    break                                             # one move per uplink per decision
