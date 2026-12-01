#!/usr/bin/env python3
"""fabric_ctl.py - proactive forwarding on the Part 2-3 leaf-spine fabric via ONOS REST (ONOS fwd must be OFF).

Leaf:  dst = local host -> its host port;  dst = host on remote leaf D -> SELECT group G(leaf, D)
       whose buckets are the leaf's LIVE uplinks toward spines that also reach D (ECMP, OVS per-flow hash).
Spine: dst = host -> down-port toward that host's leaf.
Up on leaves, down on spines: loop-free by construction. Hosts are placed from fabric_config (with fwd off and
static ARP ONOS does not learn them); inter-switch links and their ports are DISCOVERED from ONOS /links.

install() is idempotent: it removes our flows and groups first (ONOS purges REST flows after a restart but leaves
groups behind - Phase 0b T4), creates groups, waits until they are ADDED (a flow pointing at a missing group is
accepted but stays PENDING_ADD forever - Phase 0b T3b), then installs flows and waits for ADDED.

CLI: python3 app/fabric_ctl.py install | remove | status
"""
import os, sys, time, requests
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topology'))
import fabric_config as C

ONOS = 'http://127.0.0.1:8181/onos/v1'; AUTH = ('onos', 'rocks')
APP, PRIO = 'org.onosproject.dcnfabric', 41000
TIMEOUT = 3                                           # s per REST call
NAME = {C.dev(n): n for n in list(C.SPINES) + list(C.LEAVES)}
LEAF_IDX = {lf: i for i, lf in enumerate(C.LEAVES)}


def _req(method, path, **kw):
    r = requests.request(method, f'{ONOS}{path}', auth=AUTH, timeout=TIMEOUT, **kw); r.raise_for_status()
    return r


def gid(leaf, dst_leaf):
    return C.GROUP_ID_BASE + 16 * LEAF_IDX[leaf] + LEAF_IDX[dst_leaf]


OUR_GIDS = {gid(a, b) for a in C.LEAVES for b in C.LEAVES if a != b}


def discover():
    """Directed fabric links from ONOS: {(src_name, dst_name): src_port}."""
    out = {}
    for l in _req('GET', '/links').json().get('links', []):
        s, d = l['src']['device'], l['dst']['device']
        if s in NAME and d in NAME and l.get('state', 'ACTIVE') == 'ACTIVE':
            out[(NAME[s], NAME[d])] = int(l['src']['port'])
    return out


def plan(links):
    """Groups and flows for the current link set. Returns (groups, flows, no_path list)."""
    groups, flows, no_path = [], [], []
    ipv4 = {'type': 'ETH_TYPE', 'ethType': '0x0800'}
    def flow(sw, ip, instr):
        return {'priority': PRIO, 'timeout': 0, 'isPermanent': True, 'deviceId': C.dev(sw),
                'selector': {'criteria': [ipv4, {'type': 'IPV4_DST', 'ip': ip + '/32'}]},
                'treatment': {'instructions': instr}}
    out = lambda p: [{'type': 'OUTPUT', 'port': str(p)}]
    for lf in C.LEAVES:
        for h, (ip, _, hl, port, _) in C.HOSTS.items():
            if hl == lf:
                flows.append(flow(lf, ip, out(port)))
        for d in C.LEAVES:
            if d == lf: continue
            ports = sorted(links[(lf, sp)] for sp in C.SPINES if (lf, sp) in links and (sp, d) in links)
            if not ports:
                no_path.append((lf, d)); continue
            g = gid(lf, d)
            groups.append({'type': 'SELECT', 'id': g, 'appCookie': hex(g), 'deviceId': C.dev(lf),
                           'buckets': [{'type': 'SELECT', 'weight': 1, 'treatment': {'instructions': out(p)}} for p in ports]})
            for h, (ip, _, hl, _, _) in C.HOSTS.items():
                if hl == d:
                    flows.append(flow(lf, ip, [{'type': 'GROUP', 'groupId': g}]))
    for sp in C.SPINES:
        for h, (ip, _, hl, _, _) in C.HOSTS.items():
            if (sp, hl) in links:
                flows.append(flow(sp, ip, out(links[(sp, hl)])))
    return groups, flows, no_path


def our_groups():
    """{(leaf, gid): state} for our groups currently known to ONOS."""
    res = {}
    for lf in C.LEAVES:
        for g in _req('GET', f'/groups/{C.dev(lf)}').json().get('groups', []):
            if g['id'] in OUR_GIDS:
                res[(lf, g['id'])] = g['state']
    return res


def our_flows():
    r = requests.get(f'{ONOS}/flows/application/{APP}', auth=AUTH, timeout=TIMEOUT)
    if r.status_code == 404: return []                  # app id not registered yet = no flows
    r.raise_for_status()
    return r.json().get('flows', [])


def _wait(cond, timeout, what):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond(): return round(time.time() - t0, 2)
        time.sleep(0.25)
    raise RuntimeError(f'timeout ({timeout} s) waiting for {what}')


def remove():
    """Delete our flows first (they reference groups), then our groups; wait until ONOS no longer lists them."""
    if our_flows():
        _req('DELETE', f'/flows/application/{APP}')
    for (lf, g) in our_groups():
        _req('DELETE', f'/groups/{C.dev(lf)}/{hex(g)}')
    return {'flows_gone_s': _wait(lambda: not our_flows(), 10, 'flows removed'),
            'groups_gone_s': _wait(lambda: not our_groups(), 10, 'groups removed')}


def install():
    """Clean install of the whole fabric's forwarding state. Raises on any failure (state is then partial)."""
    t0 = time.time()
    rm = remove()
    links = discover()
    groups, flows, no_path = plan(links)
    for g in groups:
        _req('POST', f"/groups/{g['deviceId']}", json=g)
    g_s = _wait(lambda: (lambda s: len(s) == len(groups) and all(v == 'ADDED' for v in s.values()))(our_groups()),
                10, 'groups ADDED')
    _req('POST', f'/flows?appId={APP}', json={'flows': flows})
    f_s = _wait(lambda: (lambda f: len(f) == len(flows) and all(x['state'] == 'ADDED' for x in f))(our_flows()),
                15, 'flows ADDED')
    return {'links': len(links), 'groups': len(groups), 'flows': len(flows), 'no_path': no_path,
            'removed': rm, 'groups_added_s': g_s, 'flows_added_s': f_s, 'total_s': round(time.time() - t0, 2)}


def repair_flows(links=None):
    """Phase 7b fast path after an ONOS restart: ONOS purges our REST flows but our groups survive (Phase 0b T4,
    B7b). If all our groups are present and ADDED, re-post only the flows, without waiting for ONOS to confirm them
    (traffic resumes when the rules reach the switches). Returns None if the groups are not intact (caller then
    does a full install()). Flow ports: discovered links, with fabric_config as fallback for links ONOS has not
    re-discovered yet (right after a restart /links is incomplete)."""
    t0 = time.time()
    gr = our_groups()
    if len(gr) != len(OUR_GIDS) or any(v != 'ADDED' for v in gr.values()):
        return None
    full = {}
    for lf, lport, sp, sport in C.switch_links():
        full[(lf, sp)] = lport; full[(sp, lf)] = sport
    full.update(discover() if links is None else links)
    _, flows, _ = plan(full)
    if our_flows(): _req('DELETE', f'/flows/application/{APP}')
    _req('POST', f'/flows?appId={APP}', json={'flows': flows})
    return {'mode': 'flows_only', 'groups': len(gr), 'flows': len(flows), 'rest_s': round(time.time() - t0, 3),
            'total_s': round(time.time() - t0, 3)}


def group_ports():
    """{(leaf, dst_leaf): {out_port: bucketId}} for our installed groups (from ONOS)."""
    rev = {gid(a, b): (a, b) for a in C.LEAVES for b in C.LEAVES if a != b}
    res = {}
    for lf in C.LEAVES:
        for g in _req('GET', f'/groups/{C.dev(lf)}').json().get('groups', []):
            if g['id'] in rev:
                res[rev[g['id']]] = {int(b['treatment']['instructions'][0]['port']): b['bucketId'] for b in g['buckets']}
    return res


def reconcile(links=None):
    """Bring every leaf group's buckets in line with the live links (Phase 4 link-failure handling).
    Adds missing buckets BEFORE removing dead ones, and never removes a group's last bucket: when a leaf pair
    has no live path the pair is reported in no_path (its traffic is lost either way) and the dead bucket stays
    until a path returns. Flows and spine rules are not touched: spines only send down, so once no leaf bucket
    points at a dead uplink, nothing is sent into it. Returns what changed."""
    t0 = time.time()
    links = discover() if links is None else links
    have = group_ports()
    out = lambda p: {'type': 'SELECT', 'weight': 1, 'treatment': {'instructions': [{'type': 'OUTPUT', 'port': str(p)}]}}
    changes, no_path = [], []
    for lf in C.LEAVES:
        for d in C.LEAVES:
            if d == lf or (lf, d) not in have: continue
            want = {links[(lf, sp)] for sp in C.SPINES if (lf, sp) in links and (sp, d) in links}
            cur = have[(lf, d)]
            g = hex(gid(lf, d))
            add = sorted(want - set(cur))
            if add:
                _req('POST', f'/groups/{C.dev(lf)}/{g}/buckets', json={'buckets': [out(p) for p in add]})
                changes.append((lf, d, 'add', add))
            if not want:
                no_path.append((lf, d)); continue
            rm = sorted(set(cur) - want)
            if rm:
                _req('DELETE', f"/groups/{C.dev(lf)}/{g}/buckets/{','.join(str(cur[p]) for p in rm)}")
                changes.append((lf, d, 'remove', rm))
    return {'changes': changes, 'no_path': no_path, 'rest_s': round(time.time() - t0, 3)}


def status():
    fl = our_flows(); gr = our_groups()
    return {'flows': len(fl), 'flow_states': sorted({f['state'] for f in fl}),
            'groups': len(gr), 'group_states': sorted(set(gr.values())), 'links': len(discover())}


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if cmd == 'install': print(install())
    elif cmd == 'remove': print(remove())
    print(status())
