#!/usr/bin/env python3
"""b7b_check.py - Phase 6 boundary test B7b: ONOS stop + start during traffic (INTERACTIVE: you stop/start ONOS).

Requires: ONOS running with org.onosproject.fwd DEACTIVATED; no Mininet running; a second terminal for ONOS.
Run:  sudo python3 topology/b7b_check.py SET [--runs 1]

Per run: fabric_app (protection/reroute OFF) installs forwarding; traffic h1 -> h5: ping every 20 ms + one TCP flow
(receiver-side 0.5 s intervals logged by the server). After 20 s you are asked to STOP ONOS, then to START it.
No Enter presses: the script DETECTS the stop (REST connection refused) and the start (REST answers again).
Measured: forwarding while ONOS is down (OVS secure fail mode keeps our rules); after the restart ONOS purges our
REST flows (Phase 0b T4) - the app's integrity check re-installs them (FLOWS_MISSING -> REINSTALLED); the traffic
outage around that; time from ONOS start to REINSTALLED.
Output: results/fabric/SET/B7b_run<i>/ (result.json, raw ping / iperf3 server log, controller log).
"""
import argparse, json, os, pwd, re, signal, subprocess, sys, threading, time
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


def onos_up():
    """True when ONOS's REST server answers at all (any HTTP status), False when the connection fails."""
    import urllib.request, urllib.error
    try:
        urllib.request.urlopen('http://127.0.0.1:8181/onos/v1/devices', timeout=1); return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def wait_until(cond, timeout, step=0.5):
    """Return the time cond() first became true (raises after timeout)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond(): return time.time()
        time.sleep(step)
    raise RuntimeError(f'timeout {timeout} s waiting for ONOS state change')


def ping_times(path):
    return [float(x) for x in re.findall(r'^\[(\d+\.\d+)\].*icmp_seq=', open(path).read(), re.M)]


def longest_gap(ts, a, b):
    """Longest gap between consecutive replies with the gap starting in [a, b)."""
    g = max(((ts[i + 1] - ts[i], ts[i]) for i in range(len(ts) - 1) if a <= ts[i] < b), default=(0.0, None))
    return round(g[0], 3), g[1]


def tcp_intervals(path, t_launch):
    txt = open(path).read()
    return [(t_launch + float(a), float(r) * UNIT[u]) for a, r, u in
            re.findall(r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s*$', txt, re.M)]


def one_run(net, d):
    os.makedirs(d, exist_ok=True)
    app = FabricApp(log=os.path.join(d, 'fabric_log.csv'), protection=False, reroute=False)
    th = threading.Thread(target=app.run, daemon=True); th.start()
    R = {}
    try:
        R['installed_s'] = wait_for(lambda: any(e == 'INSTALLED' for _, e, _, _ in app.events), 60, 0.25)
        time.sleep(4)
        fp, fs = os.path.join(d, 'ping_h1_h5.txt'), os.path.join(d, 'iperf_server_h5.txt')
        net['h5'].cmd('pkill -f "iperf3 -s"'); time.sleep(0.5)
        net['h5'].cmd(f'iperf3 -s -1 -D -i 0.5 -p 5201 --logfile {fs}'); time.sleep(1)
        pp = net['h1'].popen('ping -D -n -i 0.02 10.0.0.5', stdout=open(fp, 'w'), stderr=subprocess.STDOUT)
        t_launch = time.time()
        pc = net['h1'].popen('iperf3 -c 10.0.0.5 -p 5201 -t 900', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(20)
        # No keyboard input (Enter presses did not reach input() under sudo's pty): ONOS stop/start are DETECTED
        print('\n>>> STOP ONOS now in the other terminal:  ./bin/onos-service stop   (no Enter needed)', flush=True)
        R['t_stop_ack'] = t_stop = wait_until(lambda: not onos_up(), 900)
        print(f'>>> ONOS is down (detected {time.strftime("%H:%M:%S")}). Wait for the next message...', flush=True)
        time.sleep(10)
        R['ovs_lf1_flows_while_down'] = sum('priority=41000' in l for l in subprocess.run(
            'ovs-ofctl -O OpenFlow13 dump-flows lf1', shell=True, capture_output=True, text=True).stdout.splitlines())
        print('\n>>> START ONOS now in the other terminal:  export JAVA_HOME=... ; ./bin/onos-service start   (no Enter needed)', flush=True)
        R['t_start_ack'] = t_start = wait_until(onos_up, 900)
        print(f'>>> ONOS answers again (detected {time.strftime("%H:%M:%S")}); waiting for the controller to re-install...', flush=True)
        R['reinstalled_after_s'] = wait_for(lambda: any(e == 'REINSTALLED' and t > t_start for t, e, _, _ in app.events), 300, 0.5)
        time.sleep(30)
        pc.send_signal(signal.SIGINT); pp.send_signal(signal.SIGINT)        # SIGINT: both flush their output
        pc.wait(); pp.wait(); time.sleep(1)
        t_end = time.time()
        ts = ping_times(fp)
        ev = [(round(t - t_start, 2), e, ms, x) for t, e, ms, x in app.events if e not in ('SAMPLE', 'SAMPLE_FAILED')]
        fm = next((t for t, e, _, _ in app.events if e == 'FLOWS_MISSING' and t > t_start), None)
        ri = next((t for t, e, _, _ in app.events if e == 'REINSTALLED' and t > t_start), None)
        iv = tcp_intervals(fs, t_launch)
        zero_after = [t for t, m in iv if t >= t_start and m < 0.1]
        R.update({
            'events_rel_start': ev,
            'sample_failed_events': sum(e == 'SAMPLE_FAILED' for _, e, _, _ in app.events),
            'ping_replies_while_down': sum(t_stop + 1 < t < t_start for t in ts),
            'ping_expected_while_down': int((t_start - t_stop - 1) / 0.02),
            'longest_ping_gap_while_down_s': longest_gap(ts, t_stop + 1, t_start)[0],
            'longest_ping_gap_after_start_s': longest_gap(ts, t_start, t_end)[0],
            'gap_after_start_begins_rel_s': (lambda g: round(g[1] - t_start, 2) if g[1] else None)(longest_gap(ts, t_start, t_end)),
            'flows_missing_rel_s': round(fm - t_start, 2) if fm else None,
            'reinstalled_rel_s': round(ri - t_start, 2) if ri else None,
            'reinstall_ms': next((ms for t, e, ms, _ in app.events if e == 'REINSTALLED' and t > t_start), None),
            'tcp_mbps_while_down': round(sum(m for t, m in iv if t_stop + 1 < t < t_start) / max(1, sum(t_stop + 1 < t < t_start for t, _ in iv)), 3),
            'tcp_zero_s_after_start': round(0.5 * len(zero_after), 1),
            'tcp_zero_first_rel_s': round(zero_after[0] - t_start, 2) if zero_after else None,
            'tcp_mbps_last_10s': round(sum(m for t, m in iv if t >= t_end - 12) / max(1, sum(t >= t_end - 12 for t, _ in iv)), 3)})
        print('B7b:', {k: v for k, v in R.items() if k != 'events_rel_start'})
    finally:
        app.stop = True; th.join(timeout=8); app.shutdown()
    return R


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('set'); ap.add_argument('--runs', type=int, default=1); a = ap.parse_args()
    SET = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric', a.set))
    apps = [x['name'] for x in get('/applications')['applications'] if x['state'] == 'ACTIVE']
    if 'org.onosproject.fwd' in apps:
        sys.exit('ONOS fwd is ACTIVE: deactivate it first. Nothing was started.')
    existing = [n for n in (os.listdir(SET) if os.path.exists(SET) else []) if re.fullmatch(r'B7b_run\d+', n)]
    if existing: sys.exit(f'{SET} already has {existing}: choose a new SET (results are never overwritten).')
    setLogLevel('warning')
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start(); net.staticArp()
    for h in net.hosts: h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    try:
        wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
        wait_for(lambda: fabric_links() == expected_links(), 45)
        for i in range(1, a.runs + 1):
            d = os.path.join(SET, f'B7b_run{i}')
            try: r = one_run(net, d)
            except Exception:
                import traceback; r = {'error': traceback.format_exc()}; print(r['error'])
            r['valid'] = not r.get('error') and r.get('reinstalled_rel_s') is not None
            os.makedirs(d, exist_ok=True); json.dump(r, open(os.path.join(d, 'result.json'), 'w'), indent=1, default=str)
            print(f'--> B7b_run{i}: {"VALID" if r["valid"] else "INVALID"}')
            if i < a.runs:
                wait_for(lambda: (lambda x: len(x[0]) == 6 and all(x[0].values()))(fabric_devices()), 120); time.sleep(5)
    finally:
        net['h5'].cmd('pkill -f "iperf3 -s"'); net.stop()
        user = os.environ.get('SUDO_USER')
        if user and os.geteuid() == 0:
            pw = pwd.getpwnam(user)
            for base, dirs, files in os.walk(os.path.dirname(SET)):
                for n in [base] + [os.path.join(base, x) for x in dirs + files]: os.chown(n, pw.pw_uid, pw.pw_gid)
        print('written', SET)


if __name__ == '__main__':
    main()
