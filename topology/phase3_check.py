#!/usr/bin/env python3
"""phase3_check.py - Phase 3 acceptance check: elephant reroute after an ECMP collision (scenario S1, B vs C).

Requires: ONOS running with org.onosproject.fwd DEACTIVATED (refuses otherwise); no Mininet running.
Run:  sudo python3 topology/phase3_check.py

One fabric (static ARP); two runs, each with its own fabric_app (protection OFF in both, to isolate S1):
  B: fabric_app --no-reroute (elephants measured, never moved)     C: reroute ON
Each run: TCP h1->h5 and h2->h6 (both lf1->lf3), 40 s. A NATURAL collision is required: both flows start on random
client ports; after 3 s the spines' per-destination counters (OVS) show which spine each took. If they differ,
the attempt is stopped and retried with new ports (max 8); discarded attempts are recorded.
Measures receiver-side Mbps (0.5 s) per flow before/after the reroute, events, final spines, uplink utilization.
Writes results/phase3/check_<ts>.json, controller logs and raw output under results/phase3/.
"""
import json, os, pwd, random, re, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'app'))
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.log import setLogLevel
import fabric_config as C
from fabric import FabricTopo, fabric_devices, fabric_links, expected_links, wait_for, get
from fabric_app import FabricApp
from phase4_check import server_intervals

RES = os.path.normpath(os.path.join(HERE, '..', 'results', 'phase3'))
TS = time.strftime('%Y%m%d_%H%M%S')
RAW = os.path.join(RES, f'raw_{TS}')
FLOWS = [('h1', 'h5'), ('h2', 'h6')]
DUR = 40


def ovs(cmd):
    return subprocess.run(f'ovs-ofctl -O OpenFlow13 {cmd}', shell=True, capture_output=True, text=True).stdout


def spine_bytes(dst_ip):
    """Bytes of each spine's BASE rule toward dst_ip (priority 41000) plus the class counting rules (41500)."""
    out = {}
    for sp in C.SPINES:
        out[sp] = sum(int(x) for x in re.findall(r'n_bytes=(\d+).*priority=41[05]00', ovs(f'dump-flows {sp} "ip,nw_dst={dst_ip}"')))
    return out


def spines_now(t=3.0):
    b0 = {d: spine_bytes(C.HOSTS[d][0]) for _, d in FLOWS}
    time.sleep(t)
    res = {}
    for s, d in FLOWS:
        b1 = spine_bytes(C.HOSTS[d][0]); delta = {sp: b1[sp] - b0[d][sp] for sp in C.SPINES}
        res[f'{s}->{d}'] = {'spine': max(delta, key=delta.get), 'bytes': delta}
    return res


def mean(iv, a, b):
    v = [m for t, m in iv if a <= t < b]
    return round(sum(v) / len(v), 3) if v else None


def run(net, name, reroute):
    print(f'\n=== {name}: reroute {"ON" if reroute else "OFF"}')
    logpath = os.path.join(RES, f'fabric_log_{TS}_{name}.csv')
    app = FabricApp(log=logpath, protection=False, reroute=reroute)
    th = threading.Thread(target=app.run, daemon=True); th.start()
    R = {'reroute': reroute, 'log': os.path.basename(logpath), 'discarded_attempts': []}
    try:
        R['installed_s'] = wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25)
        time.sleep(4)
        for attempt in range(1, 9):
            cps = [random.randint(20000, 60000) for _ in FLOWS]
            files = [os.path.join(RAW, f'{name}_try{attempt}_{s}_{d}.json') for s, d in FLOWS]
            t_start = time.time()
            procs = [net[s].popen(f'iperf3 -c {C.HOSTS[d][0]} -p 5201 -t {DUR} --cport {cp} -J --get-server-output',
                                  stdout=open(f, 'w'), stderr=subprocess.STDOUT)
                     for (s, d), cp, f in zip(FLOWS, cps, files)]
            sp = spines_now(3.0)
            if len({v['spine'] for v in sp.values()}) == 1:
                R['attempt'], R['cports'], R['initial_spines'], R['t_start'] = attempt, cps, sp, t_start
                R['files'] = [os.path.basename(f) for f in files]
                print(f'collision on attempt {attempt}: {sp}')
                break
            for p in procs: p.terminate()
            for p in procs: p.wait()
            R['discarded_attempts'].append({'cports': cps, 'spines': sp})
            print(f'attempt {attempt}: no collision {sp}; retrying')
            time.sleep(3)
        else:
            R['error'] = 'no collision in 8 attempts'; return R
        time.sleep(max(0, t_start + 28 - time.time()))
        R['final_spines'] = spines_now(8.0)                            # t = 28..36 s
        for p in procs: p.wait()
        time.sleep(2)
        rr = [(t - t_start, d, ms) for t, e, ms, d in app.events if e == 'REROUTE_APPLIED' and t >= t_start]
        t_rr = rr[0][0] if rr else None
        a_end = (t_rr if t_rr is not None else 10.0)
        flows = {}
        for (s, d), f in zip(FLOWS, files):
            try:
                j = json.load(open(f)); iv = server_intervals(j, 0.0)
                flows[f'{s}->{d}'] = {'received_mbps': round(j['end']['sum_received']['bits_per_second'] / 1e6, 3),
                                      'before_mbps': mean(iv, 2, a_end), 'after_mbps': mean(iv, a_end + 3, DUR),
                                      'interval_s': round(iv[1][0] - iv[0][0], 2) if len(iv) > 1 else None}
            except Exception as e:
                flows[f'{s}->{d}'] = {'error': repr(e)}
        R['flows'] = flows
        R['reroutes'] = [{'t_rel_s': round(t, 2), 'ms': round(ms, 1), **d} for t, d, ms in rr]
        R['t_reroute_s'] = round(t_rr, 2) if t_rr is not None else None
        R['events'] = [(round(t - t_start, 2), e, ms, d) for t, e, ms, d in app.events
                       if e not in ('SAMPLE',) and t >= t_start - 1]
        ut = lambda u, a, b: mean([(t - t_start, d.get(u)) for t, e, _, d in app.events if e == 'SAMPLE' and d.get(u) is not None], a, b)
        R['uplink_mbps'] = {w: {u: ut(u, a, b) for u in ('lf1>sp1', 'lf1>sp2')} for w, (a, b) in
                            {'before': (2, a_end), 'after': (a_end + 3, DUR)}.items()}
        print(name, 'reroutes', R['reroutes']); print(name, 'flows', flows); print(name, 'final', R['final_spines'])
    finally:
        app.stop = True; th.join(timeout=8); app.shutdown()
    return R


def main():
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first (our app must own forwarding). Nothing was started.')
    setLogLevel('warning')
    os.makedirs(RAW, exist_ok=True)
    R = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'flows': FLOWS, 'duration_s': DUR}
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    try:
        R['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        R['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        for h in ('h5', 'h6'): net[h].cmd('iperf3 -s -D -i 0.5 -p 5201')
        R['B'] = run(net, 'B', False)
        time.sleep(5)
        R['C'] = run(net, 'C', True)
        B, Cc = R['B'], R['C']
        fs = Cc.get('final_spines', {})
        R['pass'] = {
            'B_collided_no_reroute': 'attempt' in B and not B.get('reroutes'),
            'C_collided_exactly_one_reroute': 'attempt' in Cc and len(Cc.get('reroutes', [])) == 1,
            'C_flows_on_different_spines_after': len({v['spine'] for v in fs.values()}) == 2,
            'C_each_flow_ge_8_after': all((f.get('after_mbps') or 0) >= 8 for f in Cc.get('flows', {}).values()) and bool(Cc.get('flows')),
            'C_no_class_moved_twice': len({r['cls'] for r in Cc.get('reroutes', [])}) == len(Cc.get('reroutes', []))}
        print('\nPASS' if all(R['pass'].values()) else '\nFAIL', R['pass'])
    except BaseException:
        import traceback; R['error'] = traceback.format_exc(); print(R['error']); raise
    finally:
        for h in ('h5', 'h6'): net[h].cmd('pkill iperf3')
        net.stop()
        path = os.path.join(RES, f'check_{TS}.json')
        json.dump(R, open(path, 'w'), indent=1, default=str)
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for base, dirs, files in os.walk(RES):
                for n in [base] + [os.path.join(base, x) for x in files]: os.chown(n, pw.pw_uid, pw.pw_gid)
        print('written', path)


if __name__ == '__main__':
    main()
