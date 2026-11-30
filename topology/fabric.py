#!/usr/bin/env python3
"""fabric.py - Part 2-3 rail-optimized leaf-spine fabric (2 spines, 4 leaves, 8 hosts), Mininet + ONOS OF1.3.

All parameters come from topology/fabric_config.py.

Run:
  sudo python3 topology/fabric.py                # interactive Mininet CLI
  sudo python3 topology/fabric.py --check        # Phase 1 acceptance check, then exit
  add --static-arp to pre-load ARP tables (Phase 2 mode; no ARP flooding)

--check (with ONOS fwd active) verifies: the 6 fabric switches are available in ONOS, ONOS sees exactly the
16 expected directed leaf<->spine links, pingall has 0% loss, every ordered host pair answers 3/3 pings
(and counts DUP! replies, a known fwd-on-loops symptom from the Phase 0b spike), and ONOS has learned
all 8 hosts at the right leaf/port. Writes results/phase1/check_<timestamp>.json.
"""
import argparse, base64, json, os, pwd, re, sys, time, urllib.request
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.topo import Topo
from mininet.cli import CLI
from mininet.log import setLogLevel

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fabric_config as C

ONOS = 'http://127.0.0.1:8181/onos/v1'
AUTH = {'Authorization': 'Basic ' + base64.b64encode(b'onos:rocks').decode()}  # no Content-Type on GETs (ONOS 2.7 answers 415)
RES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'results', 'phase1')


class FabricTopo(Topo):
    def build(self):
        for sp, dpid in C.SPINES.items():
            self.addSwitch(sp, dpid=dpid, protocols='OpenFlow13')
        for lf, (dpid, _, _) in C.LEAVES.items():
            self.addSwitch(lf, dpid=dpid, protocols='OpenFlow13')
        for h, (ip, mac, lf, port, _) in C.HOSTS.items():
            self.addHost(h, ip=f'{ip}/{C.PREFIX_LEN}', mac=mac)
            self.addLink(h, lf, port2=port, bw=C.ACCESS_BW, delay=C.ACCESS_DELAY, max_queue_size=C.QUEUE_PKTS)
        for lf, lport, sp, sport in C.switch_links():
            self.addLink(lf, sp, port1=lport, port2=sport, bw=C.UPLINK_BW, delay=C.UPLINK_DELAY, max_queue_size=C.QUEUE_PKTS)


def get(path):
    req = urllib.request.Request(ONOS + path, headers=AUTH)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def fabric_devices():
    ids = {C.dev(s) for s in list(C.SPINES) + list(C.LEAVES)}
    return {d['id']: d['available'] for d in get('/devices')['devices'] if d['id'] in ids}, ids


def fabric_links():
    """ONOS directed links between fabric switches, as (src_dev, src_port, dst_dev, dst_port)."""
    _, ids = fabric_devices()
    return {(l['src']['device'], l['src']['port'], l['dst']['device'], l['dst']['port'])
            for l in get('/links')['links'] if l['src']['device'] in ids and l['dst']['device'] in ids}


def expected_links():
    e = set()
    for lf, lport, sp, sport in C.switch_links():
        e.add((C.dev(lf), str(lport), C.dev(sp), str(sport)))
        e.add((C.dev(sp), str(sport), C.dev(lf), str(lport)))
    return e


def wait_for(cond, timeout, step=1):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if cond(): return round(time.time() - t0, 1)
        except Exception:
            pass
        time.sleep(step)
    return None


def check(net, static_arp):
    R = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'static_arp': static_arp,
         'config': {'access_bw': C.ACCESS_BW, 'uplink_bw': C.UPLINK_BW, 'access_delay': C.ACCESS_DELAY,
                    'uplink_delay': C.UPLINK_DELAY, 'queue_pkts': C.QUEUE_PKTS}}
    apps = [a['name'] for a in get('/applications')['applications'] if a['state'] == 'ACTIVE']
    R['fwd_active'] = 'org.onosproject.fwd' in apps
    print(f'ONOS fwd active: {R["fwd_active"]}')

    R['devices_available_s'] = wait_for(lambda: (lambda d: len(d[0]) == 6 and all(d[0].values()))(fabric_devices()), 60)
    R['devices'] = fabric_devices()[0]
    print(f'devices: {sum(R["devices"].values())}/6 available after {R["devices_available_s"]} s')

    exp = expected_links()
    R['links_ok_s'] = wait_for(lambda: fabric_links() == exp, 45)
    got = fabric_links()
    R['links'] = {'expected': len(exp), 'seen': len(got), 'missing': sorted(exp - got), 'unexpected': sorted(got - exp)}
    print(f'links: {len(got)}/16 directed after {R["links_ok_s"]} s; missing {len(exp - got)}, unexpected {len(got - exp)}')

    fwd_flows = lambda: len(get('/flows/application/org.onosproject.fwd').get('flows', [])) if R['fwd_active'] else 0
    R['fwd_flows_before'] = fwd_flows()

    t0 = time.time()
    R['pingall_loss_pct'] = net.pingAll(timeout=2)
    R['pingall_s'] = round(time.time() - t0, 1)

    pairs = []
    for a in net.hosts:
        for b in net.hosts:
            if a is b: continue
            o = a.cmd(f'ping -n -c 3 -i 0.2 -W 1 {b.IP()}')
            m = re.search(r'(\d+) received', o)
            rtt = re.search(r'= [\d.]+/([\d.]+)/', o)
            pairs.append({'src': a.name, 'dst': b.name, 'recv': int(m.group(1)) if m else 0,
                          'dups': o.count('DUP!'), 'avg_rtt_ms': float(rtt.group(1)) if rtt else None})
    R['pairs'] = pairs
    R['pairs_full'] = sum(p['recv'] == 3 for p in pairs)
    R['dup_replies'] = sum(p['dups'] for p in pairs)
    R['pairs_with_dups'] = [f"{p['src']}->{p['dst']}" for p in pairs if p['dups']]
    print(f'pairwise ping: {R["pairs_full"]}/56 pairs 3/3; duplicate replies {R["dup_replies"]} on {len(R["pairs_with_dups"])} pairs')
    R['fwd_flows_after'] = fwd_flows()

    def host_ok():
        hs = {h['mac'].lower(): h for h in get('/hosts')['hosts']}
        out = {}
        for name, (ip, mac, lf, port, _) in C.HOSTS.items():
            h = hs.get(mac)
            locs = [(l['elementId'], str(l['port'])) for l in h['locations']] if h else []
            out[name] = {'learned': bool(h), 'at': locs, 'ok': (C.dev(lf), str(port)) in locs,
                         'ips': h.get('ipAddresses') if h else []}
        return out
    R['hosts_ok_s'] = wait_for(lambda: all(v['ok'] for v in host_ok().values()), 20)
    R['hosts'] = host_ok()
    print(f'hosts: {sum(v["ok"] for v in R["hosts"].values())}/8 learned at the right leaf/port')

    R['pass'] = {'devices_6': sum(R['devices'].values()) == 6,
                 'links_16_exact': R['links_ok_s'] is not None,
                 'pingall_0_loss': R['pingall_loss_pct'] == 0,
                 'pairs_56_full': R['pairs_full'] == 56,
                 'hosts_8_located': R['hosts_ok_s'] is not None}
    R['no_dup_replies'] = R['dup_replies'] == 0   # recorded, not a Phase 1 gate (fwd is replaced in Phase 2)
    print('PASS' if all(R['pass'].values()) else 'FAIL', R['pass'], '| no DUP replies:', R['no_dup_replies'])

    os.makedirs(RES, exist_ok=True)
    path = os.path.join(RES, f"check_{time.strftime('%Y%m%d_%H%M%S')}{'_staticarp' if static_arp else ''}.json")
    json.dump(R, open(path, 'w'), indent=1)
    user = os.environ.get('SUDO_USER')
    if user and os.geteuid() == 0:
        pw = pwd.getpwnam(user)
        for p in (RES, path): os.chown(p, pw.pw_uid, pw.pw_gid)
    print('written', path)
    return all(R['pass'].values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true', help='run the Phase 1 acceptance check and exit')
    ap.add_argument('--static-arp', action='store_true', help='pre-load ARP tables on all hosts')
    a = ap.parse_args()
    setLogLevel('warning' if a.check else 'info')
    net = Mininet(topo=FabricTopo(), switch=OVSSwitch, link=TCLink, autoSetMacs=False,
                  controller=lambda n: RemoteController(n, ip=C.CONTROLLER_IP, port=C.CONTROLLER_PORT))
    net.start()
    if a.static_arp: net.staticArp()
    for h in net.hosts:   # no IPv6 chatter (ND/RS) on the fabric
        h.cmd('sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1')
    try:
        if a.check:
            ok = check(net, a.static_arp)
        else:
            CLI(net); ok = True
    finally:
        net.stop()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
