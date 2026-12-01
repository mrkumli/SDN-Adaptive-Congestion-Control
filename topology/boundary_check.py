#!/usr/bin/env python3
"""boundary_check.py - boundary scenarios B4, B5, B8 and B7a on the leaf-spine fabric (Phase 7 audit).

Requires: ONOS running with org.onosproject.fwd DEACTIVATED (refuses otherwise); no Mininet running; root (Mininet).
Run:  sudo python3 topology/boundary_check.py SET [--only B4,B5,B8,B7a]
Output: results/fabric/boundary/SET/<scenario>/ (result.json, controller log, raw output). Never overwrites a SET.
One fabric (static ARP) for all scenarios; a fresh controller app per scenario.

B4  Three elephants from lf1 (h1->h5, h1->h6, h2->h5; TCP, 40 s), reroute ON, protection OFF.
    NOTE: lf1's two hosts have 10 Mbps NICs, so lf1 cannot offer more than its 20 Mbps of uplink capacity: in this
    1:1 fabric "insufficient capacity" can only arise on ONE uplink (an ECMP collision), never on both. B4 therefore
    tests stability with 3 elephants on 2 uplinks: the anti-flap rules, and NO_HEADROOM when the other uplink is busy.
    Pass: no class is moved more than once; controller alive; all 3 flows deliver data.
    Reported: moves, NO_HEADROOM events, initial placement, per-flow and total receiver Mbps, uplink utilization.
B5  Short incast bursts h1->h5 (2 TCP flows) of 2, 4, 6 and 8 s, 35 s apart, protection ON, reroute OFF; EF ping
    h2->h5 throughout. Detection needs 3 consecutive readings > 80% at 2 s polling (about 6 s).
    Pass: no RESTRICT for the 2 s and 4 s bursts; controller alive. Reported: restrictions for 6 s and 8 s.
B8  Many small flows: 4 host pairs lf1->lf3, each 4 parallel TCP streams at 0.4 Mbps (16 flows, 6.4 Mbps), 40 s,
    reroute ON, protection OFF. Each host pair carries 1.6 Mbps, ABOVE the 1 Mbps class threshold, so the pair is
    announced as an "elephant" although every flow is small (host-pair classes, not 5-tuples).
    Pass (planned criteria): 0 reroutes; uplink imbalance |u1-u2|/(u1+u2) <= 0.2 over 10-40 s.
B7a ONOS REST unreachable while ONOS and OpenFlow keep running (INTERACTIVE: you add and remove a firewall rule
    in another terminal when asked; the script detects both). Protection and reroute OFF. v2: 4 TCP flows h1/h2 ->
    h5/h6 on the client ports of final/S2_run1 (placement measured; >= 1 flow on sp1 and >= 1 on sp2 required) and
    a ping h1->h5. (v1, run as boundary/audit1b, used 4 pings whose paths were unknown: none crossed sp1.)
    5 s after the block is detected the script fails link lf1-sp1, so the case "link failure while the
    controller app cannot reach ONOS" is measured. Expected: forwarding continues; the app makes no decisions while
    blocked (SAMPLE_FAILED); after unblocking it waits LINK_SETTLE (10 s) and then repairs the groups; no re-install,
    because ONOS kept our state. Pass: controller alive; no decisions while blocked; no flow loses a 1 s bin while
    REST is blocked and the links are intact; repair applied after the unblock; sp2 flows undisturbed by the link
    failure. Reported: zero 1 s bins of the sp1 flows from link-down until the (delayed) repair.
"""
import argparse, json, os, pwd, re, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'app'))
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.log import setLogLevel
import fabric_config as C
from fabric import FabricTopo, fabric_devices, fabric_links, expected_links, wait_for, get
from fabric_app import FabricApp
from phase4_check import ping_parse
import phase4_check as P4

ROOT = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric', 'boundary'))
BLOCK = 'sudo iptables -I INPUT -i lo -p tcp --dport 8181 -j REJECT --reject-with tcp-reset'
UNBLOCK = 'sudo iptables -D INPUT -i lo -p tcp --dport 8181 -j REJECT --reject-with tcp-reset'


def servers(net, spec):
    for h in ('h5', 'h6'): net[h].cmd('pkill -f "iperf3 -s"')
    time.sleep(0.5)
    for h, ports in spec.items():
        for p in ports: net[h].cmd(f'iperf3 -s -D -i 1 -p {p}')
    time.sleep(1)


def start_app(d, **kw):
    app = FabricApp(log=os.path.join(d, 'fabric_log.csv'), **kw)
    th = threading.Thread(target=app.run, daemon=True); th.start()
    if wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25) is None:
        raise RuntimeError('controller did not install the fabric within 60 s')
    time.sleep(4)
    return app, th


def stop_app(app, th, R):
    alive = th.is_alive()
    app.stop = True; th.join(timeout=8)
    R['events'] = [(round(t, 3), e, ms, x) for t, e, ms, x in app.events if e not in ('SAMPLE', 'GUARD')]
    app.shutdown()
    return alive


def ev(app, name, a=0.0, b=1e18):
    return [(t, ms, d) for t, e, ms, d in app.events if e == name and a <= t < b]


def util_mean(app, port, a, b):
    v = [d[port] for t, e, _, d in app.events if e == 'SAMPLE' and a <= t < b and d.get(port) is not None]
    return round(sum(v) / len(v), 3) if v else None


def received(f):
    try:
        j = json.load(open(f))
        return round(j['end']['sum_received']['bits_per_second'] / 1e6, 3)
    except Exception as e:
        return f'error: {e!r}'


def clients(net, d, specs, extra, dur):
    """Start iperf3 clients (src, dst, port); return [(name, file, popen)]."""
    out = []
    for s, t, p in specs:
        f = os.path.join(d, f'tcp_{s}_{t}_{p}.json')
        out.append((f'{s}->{t}:{p}', f, net[s].popen(f'iperf3 -c {C.HOSTS[t][0]} -p {p} -t {dur} {extra} -J --get-server-output',
                                                     stdout=open(f, 'w'), stderr=subprocess.STDOUT)))
    return out


# ------------------------------------------------------------------ B4
def b4(net, d):
    servers(net, {'h5': [5201, 5202], 'h6': [5201]})
    app, th = start_app(d, protection=False, reroute=True)
    R = {'scenario': 'B4'}
    try:
        specs = [('h1', 'h5', 5201), ('h1', 'h6', 5201), ('h2', 'h5', 5202)]
        t0 = time.time()
        cl = clients(net, d, specs, '', 40)
        for *_, p in cl: p.wait()
        time.sleep(3)
        R['t0'] = t0
        R['initial_placement'] = {x['cls']: x['spine'] for t, _, x in ev(app, 'ELEPHANT', t0)}
        moves = ev(app, 'REROUTE_APPLIED', t0)
        per = {}
        for _, _, x in moves: per[x['cls']] = per.get(x['cls'], 0) + 1
        R['reroutes'] = [(round(t - t0, 2), x['cls'], x['frm'], x['to']) for t, _, x in moves]
        R['moves_per_class'] = per
        R['no_headroom'] = [(round(t - t0, 2), x) for t, _, x in ev(app, 'NO_HEADROOM', t0)]
        R['received_mbps'] = {n: received(f) for n, f, _ in cl}
        R['total_received_mbps'] = round(sum(v for v in R['received_mbps'].values() if isinstance(v, float)), 3)
        R['uplink_mbps_10_40s'] = {u: util_mean(app, u, t0 + 10, t0 + 40) for u in ('lf1>sp1', 'lf1>sp2')}
    finally:
        alive = stop_app(app, th, R)
    R['pass'] = {'max_one_move_per_class': all(v <= 1 for v in R.get('moves_per_class', {}).values()),
                 'controller_alive': alive,
                 'all_flows_delivered': all(isinstance(v, float) and v > 0 for v in R.get('received_mbps', {}).values())}
    return R


# ------------------------------------------------------------------ B5
def b5(net, d, bursts=(2, 4, 6, 8), gap=35):
    servers(net, {'h5': [5201, 5202]})
    app, th = start_app(d, protection=True, reroute=False)
    R = {'scenario': 'B5', 'bursts': []}
    fp = os.path.join(d, 'ping_h2_h5_ef.txt')
    total = 5 + sum(b + gap for b in bursts) + 5
    pp = net['h2'].popen(f'ping -D -n -Q 0xb8 -i 0.2 -w {total} 10.0.0.5', stdout=open(fp, 'w'), stderr=subprocess.STDOUT)
    try:
        time.sleep(5)
        for b in bursts:
            ts = time.time()
            cl = clients(net, d, [('h1', 'h5', 5201), ('h1', 'h5', 5202)], '', b)
            for *_, p in cl: p.wait()
            te = time.time()
            for n, f, _ in cl: os.replace(f, f.replace('.json', f'_burst{b}s.json'))
            time.sleep(gap)
            u = [x['lf3>h5'] for t, e, _, x in app.events if e == 'SAMPLE' and ts <= t < te + 2 and x.get('lf3>h5') is not None]
            R['bursts'].append({'burst_s': b, 'actual_s': round(te - ts, 2),
                                'restricts': [round(t - ts, 2) for t, _, _ in ev(app, 'RESTRICT_APPLIED', ts, te + 8)],
                                'restores': [round(t - ts, 2) for t, _, _ in ev(app, 'RESTORE_APPLIED', ts, te + gap)],
                                'readings_lf3_h5_mbps': [round(v, 2) for v in u],
                                'readings_above_80pct': sum(v > 0.8 * C.ACCESS_BW for v in u)})
        pp.wait()
        x = ping_parse(open(fp).read(), 0.2); x.pop('times'); R['ping_ef'] = x
    finally:
        if pp.poll() is None: pp.terminate()
        alive = stop_app(app, th, R)
    by = {x['burst_s']: x for x in R['bursts']}
    R['pass'] = {'no_restrict_2s': 2 in by and not by[2]['restricts'],
                 'no_restrict_4s': 4 in by and not by[4]['restricts'],
                 'controller_alive': alive}
    R['reported_not_pass_criteria'] = {f'restricted_{b}s': bool(by[b]['restricts']) for b in (6, 8) if b in by}
    return R


# ------------------------------------------------------------------ B8
def b8(net, d):
    servers(net, {'h5': [5201, 5202], 'h6': [5201, 5202]})
    app, th = start_app(d, protection=False, reroute=True)
    R = {'scenario': 'B8', 'streams_per_pair': 4, 'mbps_per_stream': 0.4}
    try:
        specs = [('h1', 'h5', 5201), ('h1', 'h6', 5201), ('h2', 'h5', 5202), ('h2', 'h6', 5202)]
        t0 = time.time()
        cl = clients(net, d, specs, '-P 4 -b 400K', 40)
        for *_, p in cl: p.wait()
        time.sleep(3)
        u = {x: util_mean(app, x, t0 + 10, t0 + 40) for x in ('lf1>sp1', 'lf1>sp2')}
        R['uplink_mbps_10_40s'] = u
        R['imbalance'] = round(abs(u['lf1>sp1'] - u['lf1>sp2']) / (u['lf1>sp1'] + u['lf1>sp2']), 3) \
            if None not in u.values() and sum(u.values()) > 0 else None
        R['elephant_announcements'] = [(round(t - t0, 2), x['cls'], x['mbps'], x['spine']) for t, _, x in ev(app, 'ELEPHANT', t0)]
        R['reroutes'] = [(round(t - t0, 2), x['cls']) for t, _, x in ev(app, 'REROUTE_APPLIED', t0)]
        R['received_mbps'] = {n: received(f) for n, f, _ in cl}
    finally:
        alive = stop_app(app, th, R)
    R['pass'] = {'zero_reroutes': not R.get('reroutes'),
                 'imbalance_le_0.2': R.get('imbalance') is not None and R['imbalance'] <= 0.2,
                 'controller_alive': alive}
    return R


# ------------------------------------------------------------------ B7a
DECISIONS = {'REPAIR_APPLIED', 'NO_PATH', 'LINK_DOWN', 'LINK_UP', 'FREEZE', 'REINSTALLED', 'FLOWS_MISSING',
             'STATE_FAILED', 'PENDING_TIMEOUT', 'RESTRICT_APPLIED', 'RESTORE_APPLIED', 'REROUTE_APPLIED', 'UNPIN'}
S2_SPECS = [('h1', 'h5', 5201), ('h1', 'h6', 5201), ('h2', 'h5', 5202), ('h2', 'h6', 5202)]
S2_CPORTS = [53290, 32483, 54778, 35123]   # final/S2_run1: 2 flows on sp1, 2 on sp2 (reproduced 3 times live)


def b7a(net, d):
    """v2 (Phase 7 audit, after the first live run audit1b): TCP flows with MEASURED placement (>= 1 on sp1 and
    >= 1 on sp2) instead of pings whose path was unknown; decisions counted from a fixed event list (LINK_SETTLE
    marks the unblock itself and is not a decision)."""
    servers(net, {'h5': [5201, 5202], 'h6': [5201, 5202]})
    app, th = start_app(d, protection=False, reroute=False)
    R = {'scenario': 'B7a', 'version': 2, 'block_cmd': BLOCK, 'unblock_cmd': UNBLOCK}
    link_down = False
    cl = []
    fp = os.path.join(d, 'ping_h1_h5.txt')
    pp = net['h1'].popen(f'ping -D -n -i 0.1 -w 170 {C.HOSTS["h5"][0]}', stdout=open(fp, 'w'), stderr=subprocess.STDOUT)
    try:
        t_launch = time.time()                          # fixed client ports: reproducible placement
        for (s_, t_, p_), cp in zip(S2_SPECS, S2_CPORTS):
            f = os.path.join(d, f'tcp_{s_}_{t_}_{p_}.json')
            cl.append((f'{s_}->{t_}:{p_}', f, net[s_].popen(
                f'iperf3 -c {C.HOSTS[t_][0]} -p {p_} -t 150 --cport {cp} -J --get-server-output',
                stdout=open(f, 'w'), stderr=subprocess.STDOUT)))
        wait_for(lambda: None not in P4.placement(app, S2_SPECS).values(), 12, 0.5)
        pl = P4.placement(app, S2_SPECS); R['placement'] = pl; R['cports'] = S2_CPORTS
        if not P4.placement_ok(pl):
            raise RuntimeError(f'placement {pl} has no flow on sp1 or none on sp2: rerun (the case cannot be shown)')
        print(f'\n>>> placement {pl}\n>>> In another terminal, BLOCK the ONOS REST port now (within 60 s):\n    {BLOCK}\n', flush=True)
        t_req = time.time()
        if wait_for(lambda: ev(app, 'SAMPLE_FAILED', t_req), 60, 0.2) is None:
            raise RuntimeError('REST block not detected within 60 s')
        t_block = ev(app, 'SAMPLE_FAILED', t_req)[0][0]
        print('blocked: detected', flush=True)
        time.sleep(15)                                  # REST blocked, links intact: forwarding must continue
        t_ld = time.time(); net.configLinkStatus('lf1', 'sp1', 'down'); link_down = True
        print(f'\n>>> link lf1-sp1 is DOWN. Wait about 10 s, then UNBLOCK (within 40 s):\n    {UNBLOCK}\n', flush=True)
        if wait_for(lambda: ev(app, 'LINK_SETTLE', t_ld), 60, 0.2) is None:
            raise RuntimeError('REST unblock not detected within 60 s')
        t_unblock = ev(app, 'LINK_SETTLE', t_ld)[0][0]
        print('unblocked: detected', flush=True)
        wait_for(lambda: ev(app, 'REPAIR_APPLIED', t_unblock), 40, 0.2)
        rep = ev(app, 'REPAIR_APPLIED', t_unblock)
        time.sleep(5)
        t_lu = time.time(); net.configLinkStatus('lf1', 'sp1', 'up'); link_down = False
        for *_, pr in cl: pr.wait()
        pp.wait()
        t_rep = rep[0][0] if rep else None
        R.update({'t_block': t_block, 't_link_down': t_ld, 't_unblock': t_unblock, 't_link_up': t_lu, 't_launch': t_launch,
                  'blocked_s': round(t_unblock - t_block, 2),
                  'decisions_while_blocked': [(round(t - t_block, 2), e) for t, e, _, _ in app.events
                                              if t_block < t < t_unblock and e in DECISIONS],
                  'repair_after_unblock_s': round(t_rep - t_unblock, 2) if rep else None,
                  'repair_after_link_down_s': round(t_rep - t_ld, 2) if rep else None,
                  'repair': rep[0][2] if rep else None,
                  'reinstalled': bool(ev(app, 'REINSTALLED', t_block)), 'flows_missing': bool(ev(app, 'FLOWS_MISSING', t_block))})
        R['flows'] = {}
        for (name, f, _), (s_, t_, p_) in zip(cl, S2_SPECS):
            try: j = json.load(open(f))
            except Exception as e: R['flows'][name] = {'error': repr(e)}; continue
            n_blk = int(t_ld - t_block)
            R['flows'][name] = {'spine': pl[name],
                                'zero_1s_bins_blocked_links_up': P4.zero_bins_1s(j, t_launch, t_block + 1, max(1, n_blk - 1)),
                                'zero_1s_bins_link_down_to_repair_plus2': P4.zero_bins_1s(j, t_launch, t_ld, int((t_rep or t_lu) - t_ld) + 2),
                                'received_mbps': received(f)}
        x = ping_parse(open(fp).read(), 0.1); x.pop('times'); R['ping_h1_h5'] = x
    finally:
        if link_down: net.configLinkStatus('lf1', 'sp1', 'up')
        for *_, pr in cl:
            if pr.poll() is None: pr.terminate()
        if pp.poll() is None: pp.terminate()
        alive = stop_app(app, th, R)
    fl = R.get('flows', {})
    on1 = [v for v in fl.values() if v.get('spine') == 'sp1']; on2 = [v for v in fl.values() if v.get('spine') == 'sp2']
    R['pass'] = {'controller_alive': alive,
                 'no_decisions_while_blocked': R.get('decisions_while_blocked') == [],
                 'forwarding_while_blocked': bool(fl) and all(v.get('zero_1s_bins_blocked_links_up') == [] for v in fl.values()),
                 'repair_after_unblock': R.get('repair_after_unblock_s') is not None,
                 'sp2_flows_undisturbed_by_link_down': bool(on2) and all(v.get('zero_1s_bins_link_down_to_repair_plus2') == [] for v in on2)}
    R['reported_not_pass_criteria'] = {
        'sp1_flows_zero_1s_bins_until_repair': {k: len(v.get('zero_1s_bins_link_down_to_repair_plus2') or []) for k, v in fl.items()
                                                if v.get('spine') == 'sp1'}}
    return R


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('set'); ap.add_argument('--only', default='B4,B5,B8,B7a')
    a = ap.parse_args()
    only = [x for x in ('B4', 'B5', 'B8', 'B7a') if x in a.only.split(',')]
    SET = os.path.join(ROOT, a.set)
    if os.path.exists(SET): sys.exit(f'{SET} exists: choose a new SET name (results are never overwritten).')
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps: sys.exit('ONOS fwd is ACTIVE: deactivate it first. Nothing was started.')
    os.makedirs(SET)
    setLogLevel('warning')
    L = {'set': a.set, 'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'only': only, 'results': {}}
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    try:
        L['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        L['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        for name in only:
            d = os.path.join(SET, name); os.makedirs(d)
            print(f'\n=== {name}', flush=True)
            try:
                r = {'B4': b4, 'B5': b5, 'B8': b8, 'B7a': b7a}[name](net, d)
            except Exception:
                import traceback; r = {'error': traceback.format_exc()}; print(r['error'])
            json.dump(r, open(os.path.join(d, 'result.json'), 'w'), indent=1, default=str)
            L['results'][name] = {'pass': r.get('pass'), 'error': r.get('error', '')[:300] if r.get('error') else None}
            print(f'--> {name}:', 'PASS' if r.get('pass') and all(r['pass'].values()) else 'FAIL / ERROR', r.get('pass'), flush=True)
            time.sleep(4)
    finally:
        for h in ('h5', 'h6'): net[h].cmd('pkill -f "iperf3 -s"')
        net.stop()
        L['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
        json.dump(L, open(os.path.join(SET, 'boundary_log.json'), 'w'), indent=1, default=str)
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for base, dirs, files in os.walk(ROOT):
                for n in [base] + [os.path.join(base, x) for x in dirs + files]: os.chown(n, pw.pw_uid, pw.pw_gid)
        print('written', SET)


if __name__ == '__main__':
    main()
