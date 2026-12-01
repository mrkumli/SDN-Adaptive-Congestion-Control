#!/usr/bin/env python3
"""telemetry.py - per-uplink utilization for the leaf-spine fabric from ONOS (REST only).

Each sample() makes 2 calls: GET /links (which directed uplinks exist; a missing one is DOWN) and
GET /statistics/ports (TX byte counters of every port). Uplink ports are discovered from /links; leaf->host
ports and all capacities come from topology/fabric_config.py (ONOS does not learn hosts with fwd off).

Rate = delta(bytesSent) / delta(t). ONOS 2.7 REST gives only an integer durationSec (no durationNano), so
delta(durationSec) is quantized to whole seconds (a 2.0 s interval can read as 1 or 3). ONOS polls ports at a
fixed period P (portStatsPollFrequency), so the true interval between two ONOS samples is k*P; k is taken from
the wall-clock gap between the moments we first saw each sample: k = max(1, round(gap / P)).
As in Part 1's Monitor: the first, stale (same durationSec) and reset (bytes decrease) samples give no rate.

CLI: python3 app/telemetry.py            (prints a row per new ONOS sample)
"""
import os, sys, time, requests
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topology'))
import fabric_config as C

ONOS = 'http://127.0.0.1:8181/onos/v1'; AUTH = ('onos', 'rocks'); TIMEOUT = 2
NAME = {C.dev(n): n for n in list(C.SPINES) + list(C.LEAVES)}
UPLINKS = [(lf, sp) for lf in C.LEAVES for sp in C.SPINES] + [(sp, lf) for lf in C.LEAVES for sp in C.SPINES]
HOSTLINKS = [(lf, h) for lf, h, _ in C.host_links()]    # leaf -> host downlinks (ports from fabric_config)
CAP = {**{u: C.UPLINK_BW for u in UPLINKS}, **{u: C.ACCESS_BW for u in HOSTLINKS}}   # Mbps per monitored port


def _get(path):
    r = requests.get(f'{ONOS}{path}', auth=AUTH, timeout=TIMEOUT); r.raise_for_status(); return r.json()


def onos_poll_period():
    try:
        cfg = _get('/configuration/org.onosproject.provider.of.device.impl.OpenFlowDeviceProvider')
        return float(cfg['org.onosproject.provider.of.device.impl.OpenFlowDeviceProvider']['portStatsPollFrequency'])
    except Exception:
        return 5.0                                         # ONOS default


class Telemetry:
    def __init__(self, period=None):
        self.P = period or onos_poll_period()
        self.prev = {}        # (src, dst) -> (bytes, durationSec, wall time first seen)
        self.port = {(lf, h): p for lf, h, p in C.host_links()}   # (src, dst) -> src port; uplinks remembered while down

    def sample(self):
        """{'lf1>sp1': {'up', 'mbps', 'util', 'dsec', 'k'}} for the 16 directed uplinks and the 8 leaf->host ports
        ('lf3>h5'). mbps None = no new sample. Host ports are always 'up' (not in ONOS /links)."""
        now = time.time()
        live = {}
        for l in _get('/links').get('links', []):
            s, d = l['src']['device'], l['dst']['device']
            if s in NAME and d in NAME and l.get('state', 'ACTIVE') == 'ACTIVE':
                live[(NAME[s], NAME[d])] = int(l['src']['port'])
        self.port.update(live)
        self.live = live                                       # {(src, dst): src_port} of this sample, for the controller
        stats = {(st['device'], p['port']): p for st in _get('/statistics/ports')['statistics'] for p in st['ports']}
        out = {}
        for u in UPLINKS + HOSTLINKS:
            row = {'up': u in live or u in HOSTLINKS, 'mbps': None, 'util': None, 'dsec': None, 'k': None}
            p = stats.get((C.dev(u[0]), self.port.get(u)))
            if p is not None:
                b, ds = p['bytesSent'], p['durationSec']
                prev = self.prev.get(u)
                if prev is None or ds != prev[1]:              # a new ONOS sample (or the first one)
                    self.prev[u] = (b, ds, now)
                    if prev is not None and b >= prev[0] and ds > prev[1]:
                        k = max(1, round((now - prev[2]) / self.P))
                        mbps = (b - prev[0]) * 8 / (k * self.P) / 1e6
                        row.update(mbps=round(mbps, 3), util=round(mbps / CAP[u], 3), dsec=ds - prev[1], k=k)
            out[f'{u[0]}>{u[1]}'] = row
        return out


if __name__ == '__main__':
    t = Telemetry()
    names = [f'{a}>{b}' for a, b in UPLINKS + HOSTLINKS]
    print(f'ONOS port poll period {t.P} s; Mbps per directed uplink (DOWN = missing from ONOS /links)')
    print('time     ' + ' '.join(f'{n:>8}' for n in names))
    while True:
        s = t.sample()
        if any(v['mbps'] is not None for v in s.values()):
            cell = lambda v: '    DOWN' if not v['up'] else ('       .' if v['mbps'] is None else f'{v["mbps"]:8.2f}')
            print(time.strftime('%H:%M:%S ') + ' '.join(cell(s[n]) for n in names), flush=True)
        time.sleep(0.25)
