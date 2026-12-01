#!/usr/bin/env python3
"""verify_fabric_data.py - read-only cross-check of dashboard fabric.json against the recorded fabric results."""
import csv, json, os, re
HERE = os.path.dirname(os.path.abspath(__file__)); PROJ = os.path.normpath(os.path.join(HERE, '..', '..'))
FAB = os.path.join(PROJ, 'results', 'fabric')
D = json.load(open(os.path.join(HERE, '..', 'frontend', 'public', 'data', 'fabric.json')))
ok = True
def check(name, cond, detail=''):
    global ok; ok = ok and bool(cond); print(('OK       ' if cond else 'MISMATCH ') + name + ('' if cond else f'  {detail}'))
num = lambda x: round(float(x), 3) if x not in ('', None) else None

for key, SET in (('table_final', 'final'), ('table_7b', 'final7b')):
    rows = list(csv.DictReader(open(os.path.join(FAB, SET, 'summary_fabric.csv'))))
    check(f'{SET} table row count', len(rows) == len(D[key]), f'{len(rows)} vs {len(D[key])}')
    bad = [r['metric'] for r, j in zip(rows, D[key]) if (r['scenario'], r['metric']) != (j['scenario'], j['metric']) or num(r['mean']) != j['mean'] or num(r['sd']) != j['sd']]
    check(f'{SET} table values', not bad, str(bad))

def res(d): return json.load(open(os.path.join(PROJ, d, 'result.json')))
for r in D['s1']:
    R = res(r['dir'])
    check(f"S1 {r['id']} reroute time / per-flow after", R.get('t_reroute_s') == r['t_reroute'] and all(R['flows'][f['name']]['after_mbps'] == f['after'] for f in r['flows']))
for r in D['s2_before'] + D['s2_after']:
    R = res(r['dir'])
    check(f"S2 {r['dir']} repair / re-add", R.get('repair_applied_s') == r['repair'] and R.get('readd_applied_s') == r['readd'] and len(r['flows']) == len(R['flows']))
for r in D['s3']:
    R = res(r['dir']); f = [x for x in os.listdir(os.path.join(PROJ, r['dir'])) if x.endswith('_ping_h2_h5.txt')][0]
    n = len(re.findall(r'icmp_seq=\d+ .*time=', open(os.path.join(PROJ, r['dir'], f)).read()))
    check(f"S3 {r['id']} ping points / steady avg", n == len(r['ping']) and R['ping']['steady'] == r['windows']['steady'], f'{n} vs {len(r["ping"])}')
row = lambda t, s, m: next((x for x in t if x['scenario'] == s and x['metric'] == m), None)
v = row(D['table_7b'], 'B7b', 'outage after ONOS returned (s, ping gap)')['values']
check('B7b outage per run matches final7b summary', [r['outage_after'] for r in D['b7b_after']] == v, f"{[r['outage_after'] for r in D['b7b_after']]} vs {v}")
check('B7b before = b7b_reanalysis.json', D['b7b_before'] == json.load(open(os.path.join(FAB, 'final', 'b7b_reanalysis.json'))))
check('boundary tests present (B4, B5, B8, B7a)', {'B4', 'B5', 'B8', 'B7a'} <= {b['test'] for b in D['boundary']})
print('\nALL CHECKS PASSED' if ok else '\nSOME CHECKS FAILED')
