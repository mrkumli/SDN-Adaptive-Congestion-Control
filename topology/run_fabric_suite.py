#!/usr/bin/env python3
"""run_fabric_suite.py - Phase 6: repeated, validity-checked fabric experiments (unattended, ~20 min for 3 runs).

Requires: ONOS running with org.onosproject.fwd DEACTIVATED; no Mininet running.
Run:  sudo python3 topology/run_fabric_suite.py SET [--runs 3] [--only S1,S2,S3]

For each repetition i (one Mininet fabric for the whole suite, a fresh fabric_app per run):
  S1  B (no reroute) then C (reroute)        - phase3_check.run; each needs a natural ECMP collision
  S3  B (no protection) then C (protection)  - phase5_check.run, PAIRED: same elephant client ports in B_i and C_i,
                                               so ECMP should place them alike; placement recorded, mismatch flagged
  S2  link lf1-sp1 down/up                   - phase4_check.run_s2 (protection and reroute OFF to isolate failover)
Validity per run (an invalid run is retried up to 2 times; every attempt is kept and marked):
  S1B: collision and 0 reroutes      S1C: collision and exactly 1 reroute
  S3B: 0 restrictions                S3C: exactly 1 restrict and 1 restore
  S2:  phase4_check.s2_pass: repair applied, >= 1 flow on sp1 and >= 1 on sp2 (measured placement), sp2 flows
        undisrupted (no zero 1 s bin in the 3 s after link-down), bucket re-added after link-up
Output: results/fabric/SET/<run>/ (result.json, raw output, controller log) + suite_log.json. Never overwrites a SET.
"""
import argparse, json, os, pwd, random, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'app'))
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.log import setLogLevel
import fabric_config as C
from fabric import FabricTopo, fabric_devices, fabric_links, expected_links, wait_for, get
from fabric_app import FabricApp
import phase3_check as P3, phase4_check as P4, phase5_check as P5

RETRIES = 2


def servers(net, spec):
    """Restart iperf3 servers: spec = {host: [(port, interval_s), ...]}."""
    for h in ('h5', 'h6'): net[h].cmd('pkill -f "iperf3 -s"')
    time.sleep(0.5)
    for h, ports in spec.items():
        for p, i in ports: net[h].cmd(f'iperf3 -s -D -i {i} -p {p}')
    time.sleep(1)


def point(mod, d):
    """Make a check module write into run directory d."""
    os.makedirs(d, exist_ok=True)
    mod.RES = mod.RAW = d


def valid(kind, r):
    if r.get('error'): return False, f"error: {str(r['error'])[:200]}"
    if kind == 'S1B': ok = 'attempt' in r and not r.get('reroutes'); why = f"attempt={r.get('attempt')} reroutes={len(r.get('reroutes', []))}"
    elif kind == 'S1C': ok = 'attempt' in r and len(r.get('reroutes', [])) == 1; why = f"attempt={r.get('attempt')} reroutes={len(r.get('reroutes', []))}"
    elif kind == 'S3B': ok = r['timing']['n_restrict'] == 0; why = f"restricts={r['timing']['n_restrict']}"
    elif kind == 'S3C': ok = r['timing']['n_restrict'] == 1 and r['timing']['n_restore'] == 1; why = f"restricts={r['timing']['n_restrict']} restores={r['timing']['n_restore']}"
    else:
        ok = all(P4.s2_pass(r).values())
        why = (f"repair={r.get('repair_applied_s')} on_sp1={r.get('affected_flows')} on_sp2={r.get('unaffected_flows')} "
               f"sp2_undisrupted={r.get('control_flows_undisrupted')} readd={r.get('readd_applied_s')}")
    return ok, why


def run_s2(net, d):
    app = FabricApp(log=os.path.join(d, 'fabric_log.csv'), protection=False, reroute=False)
    th = threading.Thread(target=app.run, daemon=True); th.start()
    try:
        wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25)
        time.sleep(4)
        r = P4.run_s2(net, app, d)
        r['events'] = [(round(t, 3), e, ms, x) for t, e, ms, x in app.events if e != 'SAMPLE']
        return r
    finally:
        app.stop = True; th.join(timeout=8); app.shutdown()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('set'); ap.add_argument('--runs', type=int, default=3); ap.add_argument('--only', default='S1,S2,S3')
    a = ap.parse_args()
    only = set(a.only.split(','))
    SET = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric', a.set))
    if os.path.exists(SET):
        sys.exit(f'{SET} exists: choose a new SET name (results are never overwritten).')
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first. Nothing was started.')
    os.makedirs(SET)
    setLogLevel('warning')
    L = {'set': a.set, 'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'runs_per_scenario': a.runs, 'only': sorted(only), 'runs': []}
    def save(): json.dump(L, open(os.path.join(SET, 'suite_log.json'), 'w'), indent=1, default=str)
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    t_all = time.time()

    def attempt(kind, base, fn):
        for k in range(RETRIES + 1):
            name = base if k == 0 else f'{base}_retry{k}'
            d = os.path.join(SET, name)
            t0 = time.time()
            try:
                r = fn(d)
            except Exception as e:
                import traceback; r = {'error': traceback.format_exc()}
            ok, why = valid(kind, r)
            os.makedirs(d, exist_ok=True)
            json.dump(r, open(os.path.join(d, 'result.json'), 'w'), indent=1, default=str)
            L['runs'].append({'run': name, 'kind': kind, 'valid': ok, 'why': why, 'secs': round(time.time() - t0, 1)})
            save(); print(f'--> {name}: {"VALID" if ok else "INVALID"} ({why})', flush=True)
            time.sleep(4)
            if ok: return r
        return r

    try:
        R0 = {}
        R0['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        R0['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        L['setup'] = R0
        for i in range(1, a.runs + 1):
            if 'S1' in only:
                for kind, rr in (('S1B', False), ('S1C', True)):
                    def f(d, rr=rr, kind=kind):
                        point(P3, d); servers(net, {'h5': [(5201, 0.5)], 'h6': [(5201, 0.5)]})
                        return P3.run(net, kind[-1], rr)
                    attempt(kind, f'{kind}_run{i}', f)
            if 'S3' in only:
                cp = [random.randint(20000, 60000), random.randint(20000, 60000)]
                pl = {}
                for kind, prot in (('S3B', False), ('S3C', True)):
                    def f(d, prot=prot, kind=kind):
                        point(P5, d); servers(net, {'h5': [(5201, 1), (5202, 1), (5301, 1)]})
                        return P5.run(net, kind[-1], prot, cports=cp)
                    r = attempt(kind, f'{kind}_run{i}', f)
                    pl[kind] = (r.get('placement') or {}).get('placement')
                L.setdefault('s3_pairs', []).append({'run': i, 'cports': cp, 'placement': pl,
                                                     'placement_match': pl.get('S3B') == pl.get('S3C')})
                save()
            if 'S2' in only:
                def f(d):
                    os.makedirs(d, exist_ok=True); servers(net, {})
                    return run_s2(net, d)
                attempt('S2', f'S2_run{i}', f)
        L['finished'] = time.strftime('%Y-%m-%d %H:%M:%S'); L['total_min'] = round((time.time() - t_all) / 60, 1)
        print(f"\nsuite done in {L['total_min']} min; valid runs: "
              f"{sum(r['valid'] for r in L['runs'])}/{len(L['runs'])}")
    finally:
        for h in ('h5', 'h6'): net[h].cmd('pkill -f "iperf3 -s"')
        net.stop(); save()
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for base, dirs, files in os.walk(os.path.dirname(SET)):
                for n in [base] + [os.path.join(base, x) for x in dirs + files]: os.chown(n, pw.pw_uid, pw.pw_gid)
        print('written', SET)


if __name__ == '__main__':
    main()
