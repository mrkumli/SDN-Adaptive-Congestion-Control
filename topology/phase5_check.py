#!/usr/bin/env python3
"""phase5_check.py - Phase 5 acceptance check: class-based meter protection on the fabric (scenario S3, B vs C).

Requires: ONOS running with org.onosproject.fwd DEACTIVATED (refuses otherwise); no Mininet running.
Run:  sudo python3 topology/phase5_check.py

One fabric (static ARP); two 60 s runs, each with its own fabric_app instance (Part 1 timeline):
  protected (DSCP EF): h2 -> h5 ping every 0.2 s (-Q 0xb8) + 1 Mbps UDP (--tos 0xb8, port 5301), t = 0..60 s
  elephants (not EF):  h1 -> h5 TCP 5201 and 5202, t = 10..40 s       (incast on port lf3>h5)
  B: fabric_app --no-protect      C: fabric_app with protection
Windows: pre 0-10, early 10-22, steady 22-40, post 40-60 s. Raw output kept in results/phase5/raw_<ts>/.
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
from phase4_check import UNIT

RES = os.path.normpath(os.path.join(HERE, '..', 'results', 'phase5'))
TS = time.strftime('%Y%m%d_%H%M%S')
RAW = os.path.join(RES, f'raw_{TS}')
WIN = {'pre': (0, 10), 'early': (10, 22), 'steady': (22, 40), 'post': (40, 60)}
PORT = 'lf3>h5'


def ovs(cmd):
    return subprocess.run(f'ovs-ofctl -O OpenFlow13 {cmd}', shell=True, capture_output=True, text=True).stdout


def ping_windows(txt, t_start, interval=0.2):
    rx = {int(s): (float(ts), float(rtt)) for ts, s, rtt in
          re.findall(r'^\[(\d+\.\d+)\].*icmp_seq=(\d+) .*time=([\d.]+) ms', txt, re.M)}
    out = {}
    for w, (a, b) in WIN.items():
        seqs = [k for k in range(1, 400) if a <= (k - 1) * interval < b]
        r = sorted(rx[k][1] for k in seqs if k in rx)
        out[w] = {'sent': len(seqs), 'recv': len(r), 'loss_pct': round(100 * (1 - len(r) / len(seqs)), 2) if seqs else None,
                  'avg_ms': round(sum(r) / len(r), 2) if r else None,
                  'p95_ms': round(r[min(len(r) - 1, int(0.95 * len(r)))], 2) if r else None,
                  'max_ms': round(r[-1], 2) if r else None}
    return out


def udp_windows(j):
    """Receiver-side 1 s UDP intervals from server text: Mbps, jitter, lost/total."""
    t = j.get('server_output_text') or ''
    iv = [(float(a), float(r) * UNIT[u], float(jit), int(lo), int(tot)) for a, r, u, jit, lo, tot in re.findall(
        r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s+([\d.]+) ms\s+(\d+)/(\d+)', t)]
    out = {}
    for w, (a, b) in WIN.items():
        x = [v for v in iv if a <= v[0] < b]
        lo, tot = sum(v[3] for v in x), sum(v[4] for v in x)
        out[w] = {'mbps': round(sum(v[1] for v in x) / len(x), 3) if x else None,
                  'jitter_ms': round(sum(v[2] for v in x) / len(x), 3) if x else None,
                  'loss_pct': round(100 * lo / tot, 2) if tot else None}
    return out


def tcp_window_mbps(j, offset):
    """Mean receiver Mbps of an elephant inside each window; offset = elephant start relative to t0."""
    t = j.get('server_output_text') or ''
    iv = [(offset + float(a), float(r) * UNIT[u]) for a, r, u in
          re.findall(r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s*$', t, re.M)]
    return {w: (round(sum(m for s, m in iv if a <= s < b) / max(1, sum(a <= s < b for s, _ in iv)), 3)
                if any(a <= s < b for s, _ in iv) else None) for w, (a, b) in WIN.items()}


def placement(app, t0, a=10.5, b=15.0):
    """ECMP placement of the S3 traffic from lf1's uplink telemetry in [a, b) s (before any restriction):
    'split' when both uplinks carry > 2 Mbps, else 'single:<spine>'."""
    m = {u: [d[u] for t, e, _, d in app.events if e == 'SAMPLE' and a <= t - t0 < b and d.get(u) is not None]
         for u in ('lf1>sp1', 'lf1>sp2')}
    mean = {u: round(sum(v) / len(v), 2) if v else None for u, v in m.items()}
    busy = [u for u, v in mean.items() if (v or 0) > 2]
    return {'uplink_mbps': mean, 'placement': 'split' if len(busy) == 2 else (f"single:{busy[0].split('>')[1]}" if busy else 'unknown')}


UNIT = {'': 1e-6, 'K': 1e-3, 'M': 1.0, 'G': 1e3}


def enforcement(ping_text, elephant_jsons, t_bulk, t_restrict, idle_ms, limit_mbps=C.RESTRICT_FRACTION * C.ACCESS_BW):
    """Observed EFFECT of a restriction on the traffic (not the REST time, not ONOS confirmation):
      rate_s: first 1 s receiver bin (elephants summed, bins start at t_bulk) starting at or after t_restrict whose
              rate is <= 1.1 x the meter limit, as seconds after t_restrict (1 s resolution; server -i 1);
      rtt_s:  first protected ping after t_restrict that starts 5 consecutive replies below 2 x idle RTT
              (includes the time the queue needs to drain)."""
    rtts = [(float(t), float(r)) for t, r in re.findall(r'^\[(\d+\.\d+)\].*time=([\d.]+) ms', ping_text, re.M)]
    after = [(t, r) for t, r in rtts if t >= t_restrict]
    rtt_s = next((round(after[i][0] - t_restrict, 2) for i in range(len(after) - 4)
                  if all(r < 2 * idle_ms for _, r in after[i:i + 5])), None)
    bins = {}
    for j in elephant_jsons:
        for a, r, u in re.findall(r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s*$',
                                  j.get('server_output_text') or '', re.M):
            k = int(float(a)); bins[k] = bins.get(k, 0.0) + float(r) * UNIT[u]
    rate_s = next((round(t_bulk + k - t_restrict, 1) for k in sorted(bins)
                   if t_bulk + k >= t_restrict - 0.05 and bins[k] <= 1.1 * limit_mbps), None)
    return {'rate_below_limit_s': rate_s, 'rtt_recovered_s': rtt_s, 'limit_mbps': limit_mbps,
            'idle_rtt_ms': idle_ms, 'resolution': 'rate: 1 s receiver bins; rtt: 0.2 s pings'}


def run(net, name, protection, cports=None):
    """One S3 run. cports: client ports of the two elephants (pass the same pair to B and C for a paired run)."""
    cports = cports or [random.randint(20000, 60000), random.randint(20000, 60000)]
    print(f'\n=== {name}: protection {"ON" if protection else "OFF"}')
    logpath = os.path.join(RES, f'fabric_log_{TS}_{name}.csv')
    app = FabricApp(log=logpath, protection=protection)
    th = threading.Thread(target=app.run, daemon=True); th.start()
    R = {'protection': protection, 'log': os.path.basename(logpath), 'cports': cports}
    try:
        R['installed_s'] = wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25)
        time.sleep(4)
        f_ping, f_udp = os.path.join(RAW, f'{name}_ping_h2_h5.txt'), os.path.join(RAW, f'{name}_udp_h2_h5.json')
        t0 = time.time()
        pp = net['h2'].popen('ping -D -n -Q 0xb8 -i 0.2 -w 61 10.0.0.5', stdout=open(f_ping, 'w'), stderr=subprocess.STDOUT)
        pu = net['h2'].popen('iperf3 -c 10.0.0.5 -p 5301 -u -b 1M --tos 0xb8 -t 60 -J --get-server-output',
                             stdout=open(f_udp, 'w'), stderr=subprocess.STDOUT)
        time.sleep(max(0, t0 + 10 - time.time()))
        t_bulk = time.time()
        pe = [(p, os.path.join(RAW, f'{name}_tcp_h1_h5_{p}.json')) for p in (5201, 5202)]
        pe = [(p, f, net['h1'].popen(f'iperf3 -c 10.0.0.5 -p {p} -t 30 --cport {cp} -J --get-server-output', stdout=open(f, 'w'),
                                     stderr=subprocess.STDOUT)) for (p, f), cp in zip(pe, cports)]
        time.sleep(max(0, t0 + 30 - time.time()))
        R['ovs_lf1_at_30s'] = {'protect_flows': [l.strip() for l in ovs('dump-flows lf1').splitlines() if re.search(r'priority=4[23]000', l)],
                               'meters': [l.strip() for l in ovs('dump-meters lf1').splitlines()[1:]]}
        for _, _, p in pe: p.wait()
        pp.wait(); pu.wait()
        time.sleep(max(0, t0 + 63 - time.time()))
        R['placement'] = placement(app, t0)
        R['t0'] = t0
        R['ping'] = ping_windows(open(f_ping).read(), t0)
        try: R['udp'] = udp_windows(json.load(open(f_udp)))
        except Exception as e: R['udp'] = {'error': repr(e)}
        R['elephants'] = {}
        for p, f, _ in pe:
            try:
                j = json.load(open(f))
                R['elephants'][p] = {'received_mbps': round(j['end']['sum_received']['bits_per_second'] / 1e6, 3),
                                     'windows': tcp_window_mbps(j, t_bulk - t0)}
            except Exception as e:
                R['elephants'][p] = {'error': repr(e)}
        util = {w: [d.get(PORT) for t, e, _, d in app.events if e == 'SAMPLE' and a <= t - t0 < b and d.get(PORT) is not None]
                for w, (a, b) in WIN.items()}
        R['util_lf3_h5_pct'] = {w: round(10 * sum(v) / len(v), 1) if v else None for w, v in util.items()}   # Mbps/10*100
        ev = [(round(t - t0, 3), e, ms, d) for t, e, ms, d in app.events if e not in ('SAMPLE', 'GUARD') and t >= t0 - 1]
        R['events'] = ev
        R['guard_rows'] = [(round(t - t0, 2), d) for t, e, _, d in app.events if e == 'GUARD']
        ra = [x for x in ev if x[1] == 'RESTRICT_APPLIED']; rs = [x for x in ev if x[1] == 'RESTORE_APPLIED']
        rc = [x for x in ev if x[1] == 'RESTRICT_CONFIRMED']
        rd = [x for x in ev if x[1] == 'RESTRICT_DATAPLANE']
        R['t_bulk'] = t_bulk
        if ra:
            try:
                R['enforcement'] = enforcement(open(f_ping).read(), [json.load(open(f)) for _, f, _ in pe], t_bulk,
                                               t0 + ra[0][0], R['ping']['pre']['avg_ms'])
            except Exception as e:
                R['enforcement'] = {'error': repr(e)}
        # three different times (Phase 7 audit): REST calls, ONOS confirmation, presence in OVS; plus the effect above
        R['timing'] = {'detect_s': round(ra[0][0] - 10, 2) if ra else None, 'restrict_action_ms': ra[0][2] if ra else None,
                       'restrict_rest_ms': ra[0][2] if ra else None,
                       'restrict_confirmed_ms': rc[0][2] if rc else None,
                       'restrict_dataplane_ms': rd[0][2] if rd else None,
                       'recover_s': round(rs[0][0] - 40, 2) if rs else None, 'n_restrict': len(ra), 'n_restore': len(rs)}
        print(name, 'timing', R['timing']); print(name, 'ping', R['ping']); print(name, 'udp', R['udp'])
        print(name, 'util', R['util_lf3_h5_pct']); print(name, 'elephants', R['elephants'])
    finally:
        app.stop = True; th.join(timeout=8); app.shutdown()
    return R


def main():
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first (our app must own forwarding). Nothing was started.')
    setLogLevel('warning')
    os.makedirs(RAW, exist_ok=True)
    R = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'windows': WIN, 'port': PORT,
         'restrict_mbps': C.RESTRICT_FRACTION * C.ACCESS_BW}
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    try:
        R['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        R['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        for p in (5201, 5202, 5301): net['h5'].cmd(f'iperf3 -s -D -i 1 -p {p}')
        R['B'] = run(net, 'B', False)
        time.sleep(5)
        R['C'] = run(net, 'C', True)
        B, Cc = R['B'], R['C']
        st = lambda r, k: r['ping']['steady'][k]
        R['pass'] = {
            'B_no_restrictions': B['timing']['n_restrict'] == 0,
            'C_one_restrict_one_restore': Cc['timing']['n_restrict'] == 1 and Cc['timing']['n_restore'] == 1,
            'C_rules_and_meter_on_lf1': len(Cc['ovs_lf1_at_30s']['protect_flows']) == 2 and any(m.startswith('meter=') for m in Cc['ovs_lf1_at_30s']['meters']),
            'C_steady_ping_le_2x_pre': st(Cc, 'avg_ms') is not None and Cc['ping']['pre']['avg_ms'] is not None
                                       and st(Cc, 'avg_ms') <= 2 * Cc['ping']['pre']['avg_ms'],
            'C_steady_ping_loss_le_1pct': st(Cc, 'loss_pct') is not None and st(Cc, 'loss_pct') <= 1,
            'C_steady_udp_loss_le_1pct': (Cc['udp'].get('steady') or {}).get('loss_pct') is not None and Cc['udp']['steady']['loss_pct'] <= 1,
            'B_worse_than_C_steady_ping': st(B, 'avg_ms') is not None and st(Cc, 'avg_ms') is not None and st(B, 'avg_ms') > st(Cc, 'avg_ms')}
        print('\nPASS' if all(R['pass'].values()) else '\nFAIL', R['pass'])
    except BaseException:
        import traceback; R['error'] = traceback.format_exc(); print(R['error']); raise
    finally:
        net['h5'].cmd('pkill iperf3')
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
