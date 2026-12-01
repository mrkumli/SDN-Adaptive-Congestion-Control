#!/usr/bin/env python3
"""reanalyze_audit.py - re-check RECORDED fabric runs with the Phase 7 audit criteria (read-only on the raw data).

S2: the stricter acceptance of topology/phase4_check.s2_pass, with each flow's spine taken from the ELEPHANT events
    the controller logged before the link went down (spine counting rules), and zero 1 s RECEIVER bins in the 3 s
    after link-down. Needs no new run: the raw iperf3 receiver output is kept in every run directory.
S3: the observed effect of each restriction on the traffic (phase5_check.enforcement): when the elephants' 1 s
    receiver rate first fell to the meter limit, and when the protected ping RTT recovered, measured from the
    RESTRICT_APPLIED event. The recorded runs have no ONOS-confirmation or OVS-presence time (see the result).

Writes results/fabric/audit_reanalysis.json (a new file; refuses to overwrite). Never modifies the datasets.
Run: python3 app/reanalyze_audit.py
"""
import glob, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'topology'))
import phase4_check as P4
import phase5_check as P5

ROOT = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric'))
OUT = os.path.join(ROOT, 'audit_reanalysis.json')


def s2(d):
    r = json.load(open(os.path.join(d, 'result.json')))
    if 'flows' not in r: return {'error': 'no flows in result.json'}
    sp = {x.get('cls'): x.get('spine') for t, e, ms, x in r.get('events', []) if e == 'ELEPHANT' and t < r['t_down']}
    flows = []
    for f in r['flows']:
        src, rest = f['flow'].split('->'); dst, port = rest.split(':')
        j = json.load(open(os.path.join(d, f'iperf_{src}_{dst}_{port}.json')))
        flows.append({'flow': f['flow'], 'spine_before_down': sp.get(f'{src}->{dst}'),
                      'zero_1s_bins_after_down': P4.zero_bins_1s(j, f['t_launch'], r['t_down']),
                      'old_outage_s_0.2s_bins': f.get('outage_s'), 'old_outage_start_rel_down_s': f.get('outage_start_rel_down_s')})
    on1 = [f for f in flows if f['spine_before_down'] == 'sp1']
    ctl = [f for f in flows if f['spine_before_down'] not in (None, 'sp1')]
    new = {'repair_applied_s': r.get('repair_applied_s'), 'readd_applied_s': r.get('readd_applied_s'),
           'affected_flows': len(on1), 'unaffected_flows': len(ctl),
           'control_flows_undisrupted': bool(ctl) and all(f['zero_1s_bins_after_down'] == [] for f in ctl)}
    chk = P4.s2_pass(new)
    return {'flows': flows, **new, 'old_affected_flows (0.2 s outage rule)': r.get('affected_flows'),
            'pass_new_criteria': chk, 'valid_new_criteria': all(chk.values())}


def s3(d):
    r = json.load(open(os.path.join(d, 'result.json')))
    ra = [e for e in r.get('events', []) if e[1] == 'RESTRICT_APPLIED']
    if not ra: return {'restricted': False}
    ping = glob.glob(os.path.join(d, '*_ping_h2_h5.txt'))[0]
    tcp = [json.load(open(f)) for f in sorted(glob.glob(os.path.join(d, '*_tcp_h1_h5_*.json')))]
    t0 = r['t0']
    out = P5.enforcement(open(ping).read(), tcp, r.get('t_bulk', t0 + 10), t0 + ra[0][0], r['ping']['pre']['avg_ms'])
    out['t_bulk_source'] = 'recorded' if 't_bulk' in r else 't0 + 10 s (scheduled start; not recorded in these runs)'
    out['restrict_rest_ms'] = round(ra[0][2], 1)
    out['onos_confirmation'] = ('RESTRICT_CONFIRMED' if any(e[1] == 'RESTRICT_CONFIRMED' for e in r['events'])
                                else 'not observed within the 4 s wait used then (RESTRICT_UNCONFIRMED)')
    out['ovs_presence'] = 'snapshot only: protect rules + meter present in OVS at t0+30 s' if r.get('ovs_lf1_at_30s', {}).get('meters') else 'no snapshot'
    return out


def main():
    if os.path.exists(OUT): sys.exit(f'{OUT} exists: not overwritten.')
    res = {'note': __doc__.split('\n\n')[0], 'S2': {}, 'S3C': {}}
    for d in sorted(glob.glob(os.path.join(ROOT, 'final*', 'S2_run*'))):
        res['S2'][os.path.relpath(d, ROOT)] = s2(d)
    for d in sorted(glob.glob(os.path.join(ROOT, 'final*', 'S3C_run*'))):
        res['S3C'][os.path.relpath(d, ROOT)] = s3(d)
    json.dump(res, open(OUT, 'w'), indent=1)
    for k, v in res['S2'].items():
        print('S2', k, 'valid(new)=', v.get('valid_new_criteria'), 'on_sp1=', v.get('affected_flows'),
              'on_sp2=', v.get('unaffected_flows'), 'sp2 undisrupted=', v.get('control_flows_undisrupted'))
    for k, v in res['S3C'].items():
        print('S3C', k, {x: v.get(x) for x in ('restrict_rest_ms', 'rate_below_limit_s', 'rtt_recovered_s')})
    print('written', OUT)


if __name__ == '__main__':
    main()
