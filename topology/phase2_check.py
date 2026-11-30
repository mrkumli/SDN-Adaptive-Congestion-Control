#!/usr/bin/env python3
"""phase2_check.py - Phase 2 acceptance check: our proactive ECMP forwarding + per-uplink telemetry on the fabric.

Requires: ONOS running with org.onosproject.fwd DEACTIVATED (the script refuses otherwise); no Mininet running.
Run:  sudo python3 topology/phase2_check.py [--trials 5]

Steps (results -> results/phase2/check_<timestamp>.json):
  1. fabric (static ARP), wait for 6 devices + 16 directed links in ONOS
  2. fabric_ctl.install(): 12 SELECT groups + 48 flows, all ADDED
  3. pingall with fwd OFF: 0% loss expected
  4. telemetry accuracy: one iperf3 TCP flow h1->h5 (12 s); telemetry Mbps on the carrying uplink vs the same
     port's OVS tx counter (wire truth) and vs iperf3 goodput. Pass: |telemetry - OVS| <= 10%
  5. ECMP collision trials: h1->h5 and h2->h6 at once (both lf1->lf3), random client ports, 10 s each;
     the spine each flow took is read from the spines' per-destination flow counters (OVS)
  6. fabric_ctl.remove(), net.stop()
"""
import argparse, json, os, pwd, random, re, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'app'))
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.log import setLogLevel
import fabric_config as C
from fabric import FabricTopo, fabric_devices, fabric_links, expected_links, wait_for, get
import fabric_ctl, telemetry

RES = os.path.join(HERE, '..', 'results', 'phase2')


def ovs(cmd):
    return subprocess.run(f'ovs-ofctl -O OpenFlow13 {cmd}', shell=True, capture_output=True, text=True).stdout


def port_tx(sw, port):
    m = re.search(rf'port\s+{port}:.*?tx pkts=\d+, bytes=(\d+)', ovs(f'dump-ports {sw}').replace('\n', ' '))
    return int(m.group(1)) if m else None


def spine_bytes(dst_ip):
    """Bytes matched by each spine's flow toward dst_ip (our priority-41000 rule)."""
    out = {}
    for sp in C.SPINES:
        m = re.search(r'n_bytes=(\d+)', ovs(f'dump-flows {sp} "ip,nw_dst={dst_ip}"'))
        out[sp] = int(m.group(1)) if m else 0
    return out


class Sampler(threading.Thread):
    """Polls telemetry every 0.25 s; keeps (wall time, {uplink: mbps}) for every new ONOS sample."""
    def __init__(self):
        super().__init__(daemon=True); self.t = telemetry.Telemetry(); self.rows = []; self.stop = False
    def run(self):
        while not self.stop:
            try:
                s = self.t.sample(); now = time.time()
                new = {u: v['mbps'] for u, v in s.items() if v['mbps'] is not None}
                if new: self.rows.append((now, new, {u: v['up'] for u, v in s.items()}))
            except Exception as e:
                self.rows.append((time.time(), {'error': repr(e)}, {}))
            time.sleep(0.25)
    def mean(self, uplink, t0, t1):
        v = [r[1][uplink] for r in self.rows if t0 <= r[0] <= t1 and uplink in r[1]]
        return (round(sum(v) / len(v), 3), len(v)) if v else (None, 0)


def iperf_json(o):
    try:
        j = json.loads(o)
        return round(j['end']['sum_received']['bits_per_second'] / 1e6, 3) if 'error' not in j else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--trials', type=int, default=5); a = ap.parse_args()
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first (our app must own forwarding). Nothing was started.')
    setLogLevel('warning')
    R = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd_active': False, 'trials_requested': a.trials}
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    S = None
    try:
        R['devices_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        R['links_s'] = wait_for(lambda: fabric_links() == expected_links(), 45)
        print(f'devices after {R["devices_s"]} s, 16 links after {R["links_s"]} s')

        R['install'] = fabric_ctl.install(); print('install:', R['install'])
        R['status'] = fabric_ctl.status()

        R['pingall_loss_pct'] = net.pingAll(timeout=2)

        S = Sampler(); S.start(); R['telemetry_period_s'] = S.t.P
        for h in ('h5', 'h6'): net[h].cmd('iperf3 -s -D')
        time.sleep(3)

        # --- telemetry accuracy: one flow h1 -> h5
        b_sp = spine_bytes('10.0.0.5')
        p = net['h1'].popen('iperf3 -c 10.0.0.5 -t 12 -J', stdout=subprocess.PIPE, text=True)
        time.sleep(3)
        up_port = {sp: fabric_ctl.discover()[('lf1', sp)] for sp in C.SPINES}
        ta, ova = time.time(), {sp: port_tx('lf1', up_port[sp]) for sp in C.SPINES}
        time.sleep(8)
        tb, ovb = time.time(), {sp: port_tx('lf1', up_port[sp]) for sp in C.SPINES}
        ip_mbps = iperf_json(p.communicate()[0])
        d_sp = {sp: v - b_sp[sp] for sp, v in spine_bytes('10.0.0.5').items()}
        sp = max(d_sp, key=d_sp.get)
        ovs_mbps = round((ovb[sp] - ova[sp]) * 8 / (tb - ta) / 1e6, 3)
        tel_mbps, n = S.mean(f'lf1>{sp}', ta + S.t.P, tb)
        err = round(abs(tel_mbps - ovs_mbps) / ovs_mbps * 100, 1) if tel_mbps and ovs_mbps else None
        R['accuracy'] = {'spine': sp, 'iperf_goodput_mbps': ip_mbps, 'ovs_wire_mbps': ovs_mbps, 'telemetry_mbps': tel_mbps,
                         'telemetry_samples': n, 'err_vs_ovs_pct': err,
                         'err_vs_iperf_pct': round(abs(tel_mbps - ip_mbps) / ip_mbps * 100, 1) if tel_mbps and ip_mbps else None,
                         'other_uplink_telemetry_mbps': S.mean(f'lf1>{[s for s in C.SPINES if s != sp][0]}', ta + S.t.P, tb)[0],
                         'spine_bytes': d_sp}
        print('accuracy:', R['accuracy'])
        time.sleep(3)

        # --- ECMP collision trials
        trials = []
        for i in range(a.trials):
            c1, c2 = random.randint(20000, 60000), random.randint(20000, 60000)
            b5, b6 = spine_bytes('10.0.0.5'), spine_bytes('10.0.0.6')
            t0 = time.time()
            p1 = net['h1'].popen(f'iperf3 -c 10.0.0.5 -t 10 --cport {c1} -J', stdout=subprocess.PIPE, text=True)
            p2 = net['h2'].popen(f'iperf3 -c 10.0.0.6 -t 10 --cport {c2} -J', stdout=subprocess.PIPE, text=True)
            m1, m2 = iperf_json(p1.communicate()[0]), iperf_json(p2.communicate()[0])
            t1 = time.time()
            d5 = {s: v - b5[s] for s, v in spine_bytes('10.0.0.5').items()}
            d6 = {s: v - b6[s] for s, v in spine_bytes('10.0.0.6').items()}
            s1, s2 = max(d5, key=d5.get), max(d6, key=d6.get)
            tr = {'cports': [c1, c2], 'h1_h5': {'spine': s1, 'mbps': m1}, 'h2_h6': {'spine': s2, 'mbps': m2},
                  'collided': s1 == s2,
                  'telemetry_mbps': {f'lf1>{s}': S.mean(f'lf1>{s}', t0 + 3, t1)[0] for s in C.SPINES}}
            trials.append(tr); print(f'trial {i + 1}:', tr)
            time.sleep(3)
        R['trials'] = trials
        R['collisions'] = sum(t['collided'] for t in trials)

        R['pass'] = {'groups_12_flows_48_added': R['install']['groups'] == 12 and R['install']['flows'] == 48,
                     'pingall_0_loss_fwd_off': R['pingall_loss_pct'] == 0,
                     'telemetry_within_10pct_of_ovs': err is not None and err <= 10}
        print('PASS' if all(R['pass'].values()) else 'FAIL', R['pass'], f'| collisions {R["collisions"]}/{len(trials)}')
    except BaseException as e:
        import traceback; R['error'] = traceback.format_exc(); print(R['error']); raise
    finally:
        if S: S.stop = True; R['telemetry_rows'] = len(S.rows); R['telemetry_errors'] = [r for r in S.rows if 'error' in r[1]][:5]
        try: R['remove'] = fabric_ctl.remove()
        except Exception as e: R['remove'] = repr(e)
        for h in ('h5', 'h6'): net[h].cmd('pkill iperf3')
        net.stop()
        os.makedirs(RES, exist_ok=True)
        path = os.path.join(RES, f"check_{time.strftime('%Y%m%d_%H%M%S')}.json")
        json.dump(R, open(path, 'w'), indent=1, default=str)
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for x in (RES, path): os.chown(x, pw.pw_uid, pw.pw_gid)
        print('written', os.path.normpath(path))


if __name__ == '__main__':
    main()
