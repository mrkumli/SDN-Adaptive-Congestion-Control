#!/usr/bin/env python3
"""build_fabric_data.py - converts the recorded Parts 2-3 fabric runs into one JSON for the dashboard.
READ-ONLY on ~/dcn-project/results/fabric. Writes dashboard/frontend/public/data/fabric.json
Run: python3 ~/dcn-project/dashboard/tools/build_fabric_data.py
Sources: results/fabric/final/ (S1, S2, S3, before the Phase 7b fixes), results/fabric/final7b/ (S2 + B7b after the fixes),
results/fabric/audit_reanalysis.json (stricter S2 acceptance), results/fabric/boundary/*/boundary_log.json (B4, B5, B8, B7a).
Parsing reuses app/analyze_fabric.py (server_iv, smooth, b7b_raw, protected_path), so the numbers match its CSVs and figures."""
import csv, glob, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.normpath(os.path.join(HERE, '..', '..'))
FAB = os.path.join(PROJ, 'results', 'fabric')
OUT = os.path.join(HERE, '..', 'frontend', 'public', 'data')
sys.path.insert(0, os.path.join(PROJ, 'app'))
import analyze_fabric as AF  # noqa: E402  (helpers only; its main() is not run)

r2 = lambda x, d=2: None if x is None else round(float(x), d)


def jload(p):
    with open(p) as f: return json.load(f)


def valid_runs(SET):
    """{base name: attempt dir} for the valid attempts in suite_log.json (same rule as analyze_fabric.py)."""
    L = jload(os.path.join(FAB, SET, 'suite_log.json'))
    return {re.sub(r'_retry\d+$', '', r['run']): r['run'] for r in L['runs'] if r['valid']}


def table(SET):
    rows = []
    for r in csv.DictReader(open(os.path.join(FAB, SET, 'summary_fabric.csv'))):
        try: vals = json.loads(r['values']) if r['values'] else []
        except ValueError: vals = []
        rows.append({'scenario': r['scenario'], 'metric': r['metric'], 'n': r['n'],
                     'mean': r2(r['mean'], 3) if r['mean'] else None, 'sd': r2(r['sd'], 3) if r['sd'] else None, 'values': vals})
    return rows


def s1(SET, valid):
    out = []
    for base in sorted(k for k in valid if k.startswith('S1')):
        d = os.path.join(FAB, SET, valid[base]); r = jload(os.path.join(d, 'result.json'))
        flows = []
        for name, fn in zip(r['flows'], r.get('files', [])):
            iv = AF.smooth(AF.server_iv(jload(os.path.join(d, fn))))
            f = r['flows'][name]
            flows.append({'name': name, 'before': f.get('before_mbps'), 'after': f.get('after_mbps'),
                          'spine': (r.get('final_spines') or {}).get(name, {}).get('spine') if isinstance((r.get('final_spines') or {}).get(name), dict) else (r.get('final_spines') or {}).get(name),
                          'series': [{'t': r2(t), 'v': r2(m, 3)} for t, m in iv]})
        out.append({'id': base, 'dir': f'results/fabric/{SET}/{valid[base]}/', 'mode': 'B' if base.startswith('S1B') else 'C',
                    'attempt': r.get('attempt'), 't_reroute': r.get('t_reroute_s'), 'flows': flows,
                    'reroutes': [{'t': x['t_rel_s'], 'ms': x['ms'], 'cls': x['cls'], 'from': x['frm'], 'to': x['to'],
                                  'util': x.get('uplink_util')} for x in r.get('reroutes', [])]})
    return out


def s2(SET, valid, audit):
    out = []
    for base in sorted(k for k in valid if k.startswith('S2')):
        d = os.path.join(FAB, SET, valid[base]); r = jload(os.path.join(d, 'result.json'))
        flows = []
        for fl in r['flows']:
            src, rest = fl['flow'].split('->'); dst, port = rest.split(':')
            p = os.path.join(d, f'iperf_{src}_{dst}_{port}.json')
            if not os.path.exists(p) or 't_launch' not in fl: continue
            iv = AF.server_iv(jload(p))
            w = 5 if len(iv) > 1 and iv[1][0] - iv[0][0] < 0.5 else 1      # 1 s mean, as in the S2 figure
            flows.append({'name': fl['flow'], 'series': [{'t': r2(fl['t_launch'] + t - r['t_down']), 'v': r2(m, 3)} for t, m in AF.smooth(iv, w)]})
        ev = [{'t': r2(e[0] - r['t_down']), 'type': e[1], 'link': (e[3] or {}).get('link')} for e in r.get('events', [])
              if e[1] in ('LINK_DOWN', 'LINK_UP', 'LINK_UP_SEEN', 'REPAIR_APPLIED', 'FREEZE', 'NO_PATH')]
        a = audit.get(f'{SET}/{valid[base]}', {})
        out.append({'id': base, 'set': SET, 'dir': f'results/fabric/{SET}/{valid[base]}/', 't_up': r2(r['t_up'] - r['t_down']),
                    'link_down_detected': r.get('link_down_detected_s'), 'repair': r.get('repair_applied_s'),
                    'link_up_detected': r.get('link_up_detected_s'), 'readd': r.get('readd_applied_s'),
                    'ping_gap': max((p['max_gap_s'] for p in r.get('pings', [])), default=None),
                    'spines': {f['flow']: f.get('spine_before_down') for f in a.get('flows', [])},
                    'audit_valid': a.get('valid_new_criteria'), 'flows': flows, 'events': ev})
    return out


def s3(SET, valid):
    out = []
    for base in sorted(k for k in valid if k.startswith('S3')):
        d = os.path.join(FAB, SET, valid[base]); r = jload(os.path.join(d, 'result.json'))
        f = glob.glob(os.path.join(d, '*_ping_h2_h5.txt'))
        ping = [{'t': r2(0.2 * (int(s) - 1)), 'v': float(t)} for s, t in re.findall(r'icmp_seq=(\d+) .*time=([\d.]+) ms', open(f[0]).read())] if f else []
        out.append({'id': base, 'dir': f'results/fabric/{SET}/{valid[base]}/', 'mode': 'B' if base.startswith('S3B') else 'C',
                    'path': AF.protected_path(r.get('placement')), 'ping': ping,
                    'windows': {w: r['ping'][w] for w in ('pre', 'early', 'steady', 'post')},
                    'udp_steady': (r.get('udp', {}) or {}).get('steady'), 'util_steady': r['util_lf3_h5_pct']['steady'],
                    'timing': r.get('timing'),
                    'events': [{'t': r2(e[0]), 'type': e[1], 'ms': r2(e[2], 1)} for e in r.get('events', [])
                               if e[1] in ('RESTRICT_APPLIED', 'RESTRICT_UNCONFIRMED', 'RESTRICT_CONFIRMED', 'RESTORE_APPLIED', 'GUARD')]})
    return out


def b7b(SET):
    out = []
    for d in sorted(glob.glob(os.path.join(FAB, SET, 'B7b_run*'))):
        if d.endswith('_incomplete'): continue
        x = AF.b7b_raw(d)
        if not x: continue
        t0 = x['t_reachable']
        rx = [(float(a) - t0, float(b)) for a, b in re.findall(r'^\[(\d+\.\d+)\].*time=([\d.]+) ms', open(os.path.join(d, 'ping_h1_h5.txt')).read(), re.M)]
        lo, hi = -x['onos_down_s'] - 15, max(40, (x['t_reinstalled'] - t0 + 20) if x.get('t_reinstalled') else 40)
        bins = {}
        for t, v in rx:
            if lo <= t <= hi: bins.setdefault(int((t - lo) // 0.5), []).append(v)
        n = int((hi - lo) // 0.5) + 1      # 0.5 s bins; null = no reply in that bin (a visible gap)
        series = [{'t': r2(lo + k * 0.5), 'v': r2(sum(bins[k]) / len(bins[k]), 1) if k in bins else None} for k in range(n)]
        out.append({'id': x['run'], 'dir': f'results/fabric/{SET}/{x["run"]}/', 'onos_down_s': x['onos_down_s'],
                    'gap_while_down': x['longest_ping_gap_while_down_s'], 'outage_after': x['restart_outage_s'],
                    'reinstalled_at': r2(x['t_reinstalled'] - t0) if x.get('t_reinstalled') else None,
                    'mode': x['reinstall_mode'], 'rest_ms': r2(x['reinstall_rest_ms'], 1), 'failed': x['reinstall_failed_attempts'],
                    'series': series})
    return out


def boundary():
    out = []
    for p in sorted(glob.glob(os.path.join(FAB, 'boundary', '*', 'boundary_log.json'))):
        L = jload(p)
        for k, v in L.get('results', {}).items():
            out.append({'test': k, 'set': L.get('set'), 'checks': v.get('pass', {}), 'error': v.get('error'),
                        'source': os.path.relpath(p, PROJ)})
    return out


def main():
    vf, v7 = valid_runs('final'), valid_runs('final7b')
    audit = jload(os.path.join(FAB, 'audit_reanalysis.json')).get('S2', {})
    b7_old = jload(os.path.join(FAB, 'final', 'b7b_reanalysis.json'))
    D = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
         'sources': ['results/fabric/final/', 'results/fabric/final7b/', 'results/fabric/audit_reanalysis.json',
                     'results/fabric/final/b7b_reanalysis.json', 'results/fabric/boundary/'],
         'table_final': table('final'), 'table_7b': table('final7b'),
         's1': s1('final', vf), 's2_before': s2('final', vf, audit), 's2_after': s2('final7b', v7, audit),
         's3': s3('final', vf), 'b7b_after': b7b('final7b'), 'b7b_before': b7_old, 'boundary': boundary()}
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'fabric.json'), 'w') as f: json.dump(D, f, separators=(',', ':'))
    print(f"wrote {os.path.normpath(os.path.join(OUT, 'fabric.json'))}: S1 {len(D['s1'])}, S2 {len(D['s2_before'])}+{len(D['s2_after'])}, "
          f"S3 {len(D['s3'])}, B7b {len(D['b7b_after'])}, boundary {len(D['boundary'])}, table rows {len(D['table_final'])}+{len(D['table_7b'])}")
    for r in D['s1']: print(' ', r['id'], 'reroute', r['t_reroute'], [(f['name'], f['before'], f['after']) for f in r['flows']])
    for r in D['s2_before'] + D['s2_after']: print(' ', r['set'], r['id'], 'repair', r['repair'], 'audit_valid', r['audit_valid'], len(r['flows']), 'flows')
    for r in D['s3']: print(' ', r['id'], r['path'], 'steady', r['windows']['steady'].get('avg_ms'), [(e['type'], e['t']) for e in r['events']])
    for r in D['b7b_after']: print(' ', r['id'], 'down', r['onos_down_s'], 'outage', r['outage_after'], r['mode'])


if __name__ == '__main__':
    main()
