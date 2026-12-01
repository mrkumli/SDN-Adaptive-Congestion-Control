#!/usr/bin/env python3
"""phase4_check.py - Phase 4 acceptance check: controller-driven link-failure recovery on the fabric.

Requires: ONOS running with org.onosproject.fwd DEACTIVATED (refuses otherwise); no Mininet running.
Run:  sudo python3 topology/phase4_check.py [--cports a,b,c,d]

Starts the fabric (static ARP) and app/fabric_app.py's loop in a thread, then:
  S2  4 TCP flows lf1->lf3 (h1/h2 -> h5/h6, one per host pair, iperf3 -i 0.2) + 20 ms pings h1->h5, h2->h6.
      Placement precondition (reproducible): each flow's spine is read from the controller's per-host-pair spine
      counting rules before the failure. The flows are restarted on new client ports (all attempts recorded)
      until at least one flow crosses sp1 (will be affected) and at least one crosses sp2 (control flow).
      t=15 s after the accepted start: link lf1-sp1 DOWN; t=35 s: UP; traffic ends t=45 s.
      Measures: ONOS+controller detection (LINK_DOWN - t_down), repair (REPAIR_APPLIED), per-flow outage
      (longest run of ~0 Mbps 0.2 s intervals after t_down; ping reply gaps), zero 1 s receiver bins in the
      3 s after t_down, behaviour after link-up.
      Acceptance: repair applied; >= 1 flow on sp1 and >= 1 on sp2; no sp2 flow has a zero 1 s bin in the 3 s
      after link-down (the surviving path is not disrupted); bucket re-added after link-up.
  B6  ping h1->h5 every 50 ms; both lf1 uplinks DOWN for 10 s, then UP.
      Pass: NO_PATH logged, controller still running, replies resume <= 5 s after link-up.
The controller runs with protection and reroute OFF, as in the Phase 6 suite, to isolate failover.
Writes results/phase4/check_<ts>.json and the controller log results/phase4/fabric_log_<ts>.csv.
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

RES = os.path.normpath(os.path.join(HERE, '..', 'results', 'phase4'))
TS = time.strftime('%Y%m%d_%H%M%S')
ZERO = 0.1     # Mbps: an iperf3 0.2 s interval below this counts as "no data"
CPORTS = None  # e.g. [53290, 32483, 54778, 35123] to start from a recorded placement (final/S2_run1)


def ping_parse(o, interval):
    """Reply wall times from `ping -D`; longest gap between consecutive replies (minus one interval)."""
    ts = [float(x) for x in re.findall(r'^\[(\d+\.\d+)\].*icmp_seq=', o, re.M)]
    gaps = [(ts[i + 1] - ts[i], ts[i]) for i in range(len(ts) - 1)]
    g = max(gaps, default=(0, None))
    return {'replies': len(ts), 'max_gap_s': round(g[0] - interval, 3), 'gap_start': g[1], 'times': ts}


UNIT = {'': 1e-6, 'K': 1e-3, 'M': 1.0, 'G': 1e3}


def server_intervals(j, t_launch):
    """Receiver-side (server) intervals from iperf3 --get-server-output; the server sends TEXT
    ('[  5]   0.00-0.20   sec  ...  4.19 Mbits/sec') unless it was started with -J."""
    t = j.get('server_output_text') or ''
    return [(t_launch + float(a), float(r) * UNIT[u]) for a, r, u in
            re.findall(r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s*$', t, re.M)]


def flow_outage(j, t_launch, t_down, t_up):
    """Longest run of ~zero 0.2 s RECEIVER intervals starting in [t_down, t_up); and min rate around link-up.
    Receiver side (iperf3 --get-server-output): sender-side intervals count bytes written into the socket buffer,
    which stalls for seconds while the network is still delivering (first Phase 4 run, 2026-11-30)."""
    iv = server_intervals(j, t_launch)
    if not iv:
        iv = [(t_launch + x['sum']['start'], x['sum']['bits_per_second'] / 1e6) for x in j.get('intervals', [])]
    step = round(iv[1][0] - iv[0][0], 2) if len(iv) > 1 else 0.2
    run = best = 0.0; start = None; best_start = None
    for t, m in iv:
        if t_down - 0.2 <= t < t_up and m < ZERO:
            if run == 0: start = t
            run += step
            if run > best: best, best_start = run, start
        else:
            run = 0
    before = [m for t, m in iv if t_down - 5 <= t < t_down]
    after_up = [m for t, m in iv if t_up <= t < t_up + 8]
    return {'outage_s': round(best, 1), 'outage_start_rel_down_s': round(best_start - t_down, 2) if best_start else None,
            'mbps_before_down': round(sum(before) / len(before), 2) if before else None,
            'min_mbps_after_up': round(min(after_up), 2) if after_up else None,
            'zero_intervals_after_up': sum(m < ZERO for m in after_up),
            'received_mbps': round(j['end']['sum_received']['bits_per_second'] / 1e6, 2) if 'end' in j else None,
            'intervals_side': 'receiver' if server_intervals(j, t_launch) else 'sender', 'interval_s': step}


def first_event(app, name, after):
    return next(((t, ms, d) for t, e, ms, d in app.events if e == name and t >= after), None)


def zero_bins_1s(j, t_launch, t_from, n=3):
    """Offsets (s, relative to t_from's bin) of 1 s RECEIVER bins below ZERO among the n bins from t_from.
    1 s bins (aligned to t_launch) avoid the 0.2 s aliasing of TCP delivery bursts (Phase 4 lesson). A bin with no
    receiver data at all counts as zero (nothing was delivered)."""
    iv = server_intervals(j, t_launch)
    if not iv: return None
    bins = {}
    for t, m in iv: bins.setdefault(int((t - t_launch) // 1), []).append(m)
    k0 = int((t_from - t_launch) // 1)
    return [k - k0 for k in range(k0, k0 + n) if sum(bins.get(k, [0])) / len(bins.get(k, [0])) < ZERO]


def placement(app, specs):
    """{flow: spine or None} from the controller's spine counting rules (one host-pair class per flow)."""
    out = {}
    for src, dst, port in specs:
        _, sp = app.eleph.class_state((src, dst))
        out[f'{src}->{dst}:{port}'] = sp
    return out


def placement_ok(pl, failed='sp1'):
    sps = list(pl.values())
    return None not in sps and failed in sps and any(s != failed for s in sps)


def run_s2(net, app, RAW, cports=None, max_attempts=6):
    """Scenario S2 on a running fabric + controller: 4 TCP flows lf1->lf3, lf1-sp1 down at 15 s, up at 35 s.
    cports: client ports for the first attempt (reproduce a recorded placement); later attempts use random ports.
    Raw ping / iperf3 output goes to RAW. Returns the S2 result dict (with 'error' if no usable placement)."""
    # ---------------- S2: single uplink failure
    for h in ('h5', 'h6'):
        for p in (5201, 5202): net[h].cmd(f'iperf3 -s -D -i 0.2 -p {p}')   # -i: 0.2 s receiver intervals
    time.sleep(1)
    specs = [('h1', 'h5', 5201), ('h1', 'h6', 5201), ('h2', 'h5', 5202), ('h2', 'h6', 5202)]
    discarded = []
    for attempt in range(1, max_attempts + 1):
        cps = list(cports) if (attempt == 1 and cports) else [random.randint(20000, 60000) for _ in specs]
        t0 = time.time()
        procs = []
        for (src, dst, port), cp in zip(specs, cps):
            procs.append((src, dst, port, cp, time.time(), net[src].popen(
                f'iperf3 -c {net[dst].IP()} -p {port} -t 45 -i 0.2 --cport {cp} -J --get-server-output', stdout=subprocess.PIPE, text=True)))
        # each class needs 2 ONOS flow-stat samples (2 s polling) before its spine is known
        wait_for(lambda: None not in placement(app, specs).values(), 10, 0.5)
        pl = placement(app, specs)
        if placement_ok(pl):
            break
        for *_, p in procs: p.terminate()
        for *_, p in procs: p.communicate()
        discarded.append({'attempt': attempt, 'cports': cps, 'placement': pl})
        print(f'S2 attempt {attempt}: placement {pl} has no flow on sp1 or none on sp2; retrying', flush=True)
        time.sleep(4)
    else:
        return {'error': f'no placement with flows on both spines in {max_attempts} attempts', 'discarded_attempts': discarded}
    # ping output goes to a FILE: a never-read pipe fills (~64 KB) and blocks ping (first Phase 4 run)
    pings = [(s, d, os.path.join(RAW, f'ping_{s}_{d}.txt')) for s, d in (('h1', 'h5'), ('h2', 'h6'))]
    pings = [(s, d, f, net[s].popen(f'ping -D -n -i 0.02 -w 46 {net[d].IP()}', stdout=open(f, 'w'), stderr=subprocess.STDOUT))
             for s, d, f in pings]
    time.sleep(max(0, t0 + 15 - time.time()))
    t_down = time.time(); net.configLinkStatus('lf1', 'sp1', 'down')
    time.sleep(max(0, t0 + 35 - time.time()))
    t_up = time.time(); net.configLinkStatus('lf1', 'sp1', 'up')
    flows = []
    for src, dst, port, cp, tl, p in procs:
        o = p.communicate()[0]
        open(os.path.join(RAW, f'iperf_{src}_{dst}_{port}.json'), 'w').write(o)
        try: j = json.loads(o)
        except Exception: j = {'error': 'no json'}
        f = {'flow': f'{src}->{dst}:{port}', 'cport': cp, 'error': j.get('error'), 't_launch': tl,
             'spine_before_down': pl[f'{src}->{dst}:{port}']}
        if 'intervals' in j:
            f.update(flow_outage(j, tl, t_down, t_up))
            f['zero_1s_bins_after_down'] = zero_bins_1s(j, tl, t_down)
        flows.append(f); print(f)
    pr = []
    for s, d, f, p in pings:
        p.wait(); x = ping_parse(open(f).read(), 0.02); x.pop('times')
        x['gap_start_rel_down_s'] = round(x['gap_start'] - t_down, 2) if x['gap_start'] else None
        pr.append({'ping': f'{s}->{d}', **x}); print(pr[-1])
    ld, rp = first_event(app, 'LINK_DOWN', t_down), first_event(app, 'REPAIR_APPLIED', t_down)
    lu, ru = first_event(app, 'LINK_UP', t_up), first_event(app, 'REPAIR_APPLIED', t_up)
    # failover-affected = outage that starts within 1.5 s of t_down (a later zero run is a congestion stall:
    # all flows share the one surviving uplink)
    # Phase 7 audit: 'affected' used to be inferred from 0.2 s outages, which also counted flows on the surviving
    # spine (aliasing). Kept for comparison as outage_flows; acceptance now uses the measured placement.
    outage = [f for f in flows if f.get('outage_s', 0) > 0 and (f.get('outage_start_rel_down_s') or 99) <= 1.5]
    on_failed = [f for f in flows if f['spine_before_down'] == 'sp1']
    control = [f for f in flows if f['spine_before_down'] not in (None, 'sp1')]
    control_ok = bool(control) and all(f.get('zero_1s_bins_after_down') == [] for f in control)
    return {'flows': flows, 'pings': pr, 'attempt': attempt, 'discarded_attempts': discarded,
               'cports': [f['cport'] for f in flows], 'placement': pl,
               'link_down_detected_s': round(ld[0] - t_down, 3) if ld else None,
               'repair_applied_s': round(rp[0] - t_down, 3) if rp else None,
               'repair': rp[2] if rp else None,
               'link_up_detected_s': round(lu[0] - t_up, 3) if lu else None,
               'link_up_seen_s': (lambda x: round(x[0] - t_up, 3) if x else None)(first_event(app, 'LINK_UP_SEEN', t_up)),
               'freeze': (lambda x: x[2] if x else None)(first_event(app, 'FREEZE', t_up)),
               'readd_applied_s': round(ru[0] - t_up, 3) if ru else None,
               'readd': ru[2] if ru else None, 't_down': t_down, 't_up': t_up,
               'affected_flows': len(on_failed), 'unaffected_flows': len(control),
               'control_flows_undisrupted': control_ok,
               'outage_flows': len(outage),
               'max_flow_outage_s': max((f.get('outage_s', 0.0) for f in on_failed), default=0.0)}


def s2_pass(r):
    """Acceptance for one S2 result (used by this check and by run_fabric_suite)."""
    return {'S2_detect_and_repair': r.get('repair_applied_s') is not None,
            'S2_some_flow_crossed_sp1': r.get('affected_flows', 0) > 0,
            'S2_some_flow_unaffected': r.get('unaffected_flows', 0) > 0,
            'S2_control_flows_undisrupted': bool(r.get('control_flows_undisrupted')),
            'S2_readd_after_up': r.get('readd_applied_s') is not None}


def main():
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first (our app must own forwarding). Nothing was started.')
    setLogLevel('warning')
    os.makedirs(RES, exist_ok=True)
    RAW = os.path.join(RES, f'raw_{TS}'); os.makedirs(RAW, exist_ok=True)   # raw ping / iperf3 output kept as evidence
    R = {'time': time.strftime('%Y-%m-%d %H:%M:%S')}
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    app = th = None
    logpath = os.path.join(RES, f'fabric_log_{TS}.csv')
    try:
        R['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        R['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        app = FabricApp(log=logpath, protection=False, reroute=False)   # isolate failover (as in the suite)
        th = threading.Thread(target=app.run, daemon=True); th.start()
        R['installed_s'] = wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25)
        time.sleep(3)
        R['pingall_loss_pct'] = net.pingAll(timeout=2)

        R['S2'] = run_s2(net, app, RAW, cports=CPORTS)
        print('S2:', {k: v for k, v in R['S2'].items() if k not in ('flows', 'pings')})
        if R['S2'].get('error'): raise RuntimeError(R['S2']['error'])
        for h in ('h5', 'h6'): net[h].cmd('pkill iperf3')
        time.sleep(5)

        # ---------------- B6: partition of lf1 (both uplinks)
        fb = os.path.join(RAW, 'ping_B6_h1_h5.txt')
        p = net['h1'].popen('ping -D -n -i 0.05 -w 25 10.0.0.5', stdout=open(fb, 'w'), stderr=subprocess.STDOUT)
        time.sleep(3)
        tb_down = time.time(); net.configLinkStatus('lf1', 'sp1', 'down'); net.configLinkStatus('lf1', 'sp2', 'down')
        time.sleep(10)
        tb_up = time.time(); net.configLinkStatus('lf1', 'sp1', 'up'); net.configLinkStatus('lf1', 'sp2', 'up')
        p.wait(); o = open(fb).read()
        ts = [float(x) for x in re.findall(r'^\[(\d+\.\d+)\].*icmp_seq=', o, re.M)]
        first_after = next((t for t in ts if t > tb_up), None)
        np_ = first_event(app, 'NO_PATH', tb_down)
        R['B6'] = {'no_path_logged': np_ is not None, 'no_path_after_s': round(np_[0] - tb_down, 3) if np_ else None,
                   'no_path_pairs': np_[2].get('pairs') if np_ else None,
                   'replies_during_partition': sum(tb_down + 1 < t < tb_up for t in ts),
                   'recovery_after_up_s': round(first_after - tb_up, 2) if first_after else None,
                   'controller_alive': th.is_alive(),
                   'repair_failed_events': sum(e == 'REPAIR_FAILED' for _, e, _, _ in app.events)}
        print('B6:', R['B6'])

        R['pass'] = {**s2_pass(R['S2']),
                     'B6_no_path_logged': R['B6']['no_path_logged'],
                     'B6_alive_and_recovered_5s': R['B6']['controller_alive'] and R['B6']['recovery_after_up_s'] is not None
                                                  and R['B6']['recovery_after_up_s'] <= 5}
        print('PASS' if all(R['pass'].values()) else 'FAIL', R['pass'])
    except BaseException:
        import traceback; R['error'] = traceback.format_exc(); print(R['error']); raise
    finally:
        if app:
            app.stop = True
            if th: th.join(timeout=5)
            R['events'] = [(round(t, 3), e, ms, d) for t, e, ms, d in app.events if e != 'SAMPLE']
            R['samples_logged'] = sum(e == 'SAMPLE' for _, e, _, _ in app.events)
            app.shutdown()
        for h in ('h5', 'h6'): net[h].cmd('pkill iperf3')
        net.stop()
        path = os.path.join(RES, f'check_{TS}.json')
        json.dump(R, open(path, 'w'), indent=1, default=str)
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for x in [RES, path, logpath, RAW] + [os.path.join(RAW, n) for n in os.listdir(RAW)]:
                if os.path.exists(x): os.chown(x, pw.pw_uid, pw.pw_gid)
        print('written', path)


if __name__ == '__main__':
    if '--cports' in sys.argv:                 # --cports a,b,c,d : first-attempt client ports (reproducible start)
        CPORTS = [int(x) for x in sys.argv[sys.argv.index('--cports') + 1].split(',')]
    main()
