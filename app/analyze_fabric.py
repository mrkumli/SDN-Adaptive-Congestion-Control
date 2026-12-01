#!/usr/bin/env python3
"""analyze_fabric.py - Phase 6 analysis of a fabric suite: summary table + figures.

Run:  python3 app/analyze_fabric.py SET          (reads results/fabric/SET/, writes into the same directory)
Uses only VALID runs from suite_log.json (the valid attempt of each run; retries are counted, not hidden).
Outputs:
  summary_fabric.csv   scenario, metric, n, mean, sd, values (every run)  - also the table view of the figures
  runs_fabric.csv      one row per valid run with its key numbers
  fig_s1_reroute.png   S1 per-flow receiver Mbps, B and C (run 1), reroute marked
  fig_s2_failover.png  S2 per-flow receiver Mbps around link down/up (run 1)
  fig_s3_protect.png   S3 protected ping RTT, B vs C (run 1), restrict/restore marked
  fig_b7b_onos.png     B7b ping RTT across the ONOS stop/start (if B7b_run1 exists)
"""
import csv, glob, json, os, re, statistics, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'topology'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

SER = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100']          # categorical slots 1-4, fixed order (validated)
SURF, INK, INK2, GRID = '#fcfcfb', '#0b0b0b', '#52514e', '#e4e3df'
UNIT = {'': 1e-6, 'K': 1e-3, 'M': 1.0, 'G': 1e3}
TCP_RE = r'\]\s+([\d.]+)-[\d.]+\s+sec\s+[\d.]+ \w?Bytes\s+([\d.]+) (\w?)bits/sec\s*$'


def style(ax, title, xl, yl):
    ax.set_facecolor(SURF); ax.set_title(title, color=INK, fontsize=10, loc='left')
    ax.set_xlabel(xl, color=INK2, fontsize=9); ax.set_ylabel(yl, color=INK2, fontsize=9)
    ax.grid(True, color=GRID, linewidth=0.6); ax.set_axisbelow(True)
    for s in ('top', 'right'): ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'): ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=8)


def vline(ax, x, label):
    ax.axvline(x, color=INK2, linewidth=1, linestyle='--')
    ax.text(x, ax.get_ylim()[1], f' {label}', color=INK2, fontsize=8, va='top')


def server_iv(j):
    return [(float(a), float(r) * UNIT[u]) for a, r, u in re.findall(TCP_RE, j.get('server_output_text') or '', re.M)]


def smooth(iv, w=2):
    """Rolling mean over w receiver intervals (0.5 s intervals alias TCP's window bursts into a sawtooth)."""
    return [(iv[i][0], sum(m for _, m in iv[max(0, i - w + 1):i + 1]) / len(iv[max(0, i - w + 1):i + 1])) for i in range(len(iv))]


def bins_1s(iv, t0):
    """Mean Mbps per whole second relative to t0 (iv: absolute times)."""
    b = {}
    for t, m in iv: b.setdefault(int((t - t0) // 1), []).append(m)
    return {k: sum(v) / len(v) for k, v in b.items()}


def zero_run(b, a, z):
    """Longest run of consecutive zero (< 0.1 Mbps) 1 s bins that STARTS in [a, z)."""
    best = 0
    for k in range(a, z):
        n = 0
        while (k + n) in b and b[k + n] < 0.1: n += 1
        best = max(best, n)
    return best


def s2_bins(SET, name, r):
    """Per-flow 1 s outage numbers for one S2 run (0.2 s receiver intervals alias TCP bursts into false zeros)."""
    out = []
    for fl in r.get('flows', []):
        src, rest = fl['flow'].split('->'); dst, port = rest.split(':')
        p = os.path.join(SET, name, f'iperf_{src}_{dst}_{port}.json')
        if not os.path.exists(p) or 't_launch' not in fl: continue
        b = bins_1s([(fl['t_launch'] + t, m) for t, m in server_iv(json.load(open(p)))], r['t_down'])
        up = int(round(r['t_up'] - r['t_down']))
        out.append({'flow': fl['flow'], 'down_zero_s': zero_run(b, 0, 2), 'up_zero_s': zero_run(b, up, up + 8)})
    return out


def protected_path(pl):
    """S3: does the protected 1 Mbps UDP share lf1's uplink with the elephants (~8 Mbps)? From uplink telemetry."""
    u = [v for v in (pl or {}).get('uplink_mbps', {}).values() if v is not None]
    if len(u) < 2: return 'unknown'
    lo = min(u)
    return 'shared' if lo < 0.5 else ('separate' if lo < 2 else 'elephants split')


def ms(v):
    v = [x for x in v if x is not None]
    if not v: return None, None
    return round(statistics.mean(v), 3), (round(statistics.stdev(v), 3) if len(v) > 1 else 0.0)


def main():
    SET = sys.argv[1] if os.path.isabs(sys.argv[1]) else os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric', sys.argv[1]))
    L = json.load(open(os.path.join(SET, 'suite_log.json')))
    valid = {}
    for r in L['runs']:
        if r['valid']: valid[re.sub(r'_retry\d+$', '', r['run'])] = r['run']
    load = lambda name: json.load(open(os.path.join(SET, name, 'result.json')))
    runs = {base: load(name) for base, name in valid.items()}
    retries = sum('_retry' in r['run'] for r in L['runs'])
    rows, per_run = [], []
    def add(scen, metric, vals):
        m, s = ms(vals); rows.append([scen, metric, len([v for v in vals if v is not None]), m, s, json.dumps(vals)])

    S1B = [v for k, v in sorted(runs.items()) if k.startswith('S1B_')]; S1C = [v for k, v in sorted(runs.items()) if k.startswith('S1C_')]
    flows_mean = lambda r, key: ms([f.get(key) for f in r.get('flows', {}).values()])[0]
    add('S1', 'B per-flow Mbps before (2 s..10 s)', [flows_mean(r, 'before_mbps') for r in S1B])
    add('S1', 'B per-flow Mbps after (13 s..40 s)', [flows_mean(r, 'after_mbps') for r in S1B])
    add('S1', 'C per-flow Mbps before reroute', [flows_mean(r, 'before_mbps') for r in S1C])
    add('S1', 'C per-flow Mbps after reroute (+3 s..40 s)', [flows_mean(r, 'after_mbps') for r in S1C])
    add('S1', 'C reroute time after flow start (s)', [r.get('t_reroute_s') for r in S1C])
    add('S1', 'C reroute REST action (ms)', [r['reroutes'][0]['ms'] if r.get('reroutes') else None for r in S1C])
    add('S1', 'collision attempts needed (B and C)', [r.get('attempt') for r in S1B + S1C])

    S2 = [v for k, v in sorted(runs.items()) if k.startswith('S2_')]
    for key, lab in (('link_down_detected_s', 'link-down detected (s)'), ('repair_applied_s', 'repair applied after link down (s)'),
                     ('link_up_detected_s', 'link-up detected (s)'), ('readd_applied_s', 'bucket re-added after link up (s)'),
                     ('max_flow_outage_s', 'max outage of affected flows at 0.2 s res. (aliasing-prone)'), ('affected_flows', 'flows that crossed sp1 at 0.2 s res. (of 4)')):
        add('S2', lab, [r.get(key) for r in S2])
    add('S2', 'longest ping gap, 2 pings (s)', [max((p['max_gap_s'] for p in r.get('pings', [])), default=None) for r in S2])
    s2b = {k: s2_bins(SET, valid[k], v) for k, v in sorted(runs.items()) if k.startswith('S2_')}
    add('S2', 'flows with a zero 1 s bin right after link down (of 4)', [sum(f['down_zero_s'] > 0 for f in v) for v in s2b.values()])
    add('S2', 'longest zero run after link down (s, 1 s bins)', [max((f['down_zero_s'] for f in v), default=None) for v in s2b.values()])
    add('S2', 'flows stalled after link up / bucket re-add (of 4)', [sum(f['up_zero_s'] > 0 for f in v) for v in s2b.values()])
    add('S2', 'longest stall after link up (s, 1 s bins)', [max((f['up_zero_s'] for f in v), default=None) for v in s2b.values()])

    S3B = [v for k, v in sorted(runs.items()) if k.startswith('S3B_')]; S3C = [v for k, v in sorted(runs.items()) if k.startswith('S3C_')]
    for nm, rs in (('B', S3B), ('C', S3C)):
        for w in ('pre', 'early', 'steady', 'post'):
            add('S3', f'{nm} ping avg {w} (ms)', [r['ping'][w]['avg_ms'] for r in rs])
        add('S3', f'{nm} ping p95 steady (ms)', [r['ping']['steady']['p95_ms'] for r in rs])
        add('S3', f'{nm} ping p95 early (ms)', [r['ping']['early']['p95_ms'] for r in rs])
        add('S3', f'{nm} ping loss steady (%)', [r['ping']['steady']['loss_pct'] for r in rs])
        add('S3', f'{nm} UDP loss steady (%)', [(r.get('udp', {}).get('steady') or {}).get('loss_pct') for r in rs])
        add('S3', f'{nm} UDP jitter steady (ms)', [(r.get('udp', {}).get('steady') or {}).get('jitter_ms') for r in rs])
        add('S3', f'{nm} lf3>h5 utilization steady (%)', [r['util_lf3_h5_pct']['steady'] for r in rs])
        add('S3', f'{nm} elephants sum steady (Mbps)', [sum((e.get('windows') or {}).get('steady') or 0 for e in r['elephants'].values()) for r in rs])
    for nm, rs in (('B', S3B), ('C', S3C)):
        for kind in ('shared', 'separate', 'elephants split'):
            sel = [r for r in rs if protected_path(r.get('placement')) == kind]
            if sel:
                add('S3', f'{nm} ping avg early (ms) | protected path {kind}', [r['ping']['early']['avg_ms'] for r in sel])
                if nm == 'B': add('S3', f'B ping avg steady (ms) | protected path {kind}', [r['ping']['steady']['avg_ms'] for r in sel])
    add('S3', 'C detect after bulk start (s)', [r['timing']['detect_s'] for r in S3C])
    add('S3', 'C restrict REST action (ms)', [r['timing']['restrict_action_ms'] for r in S3C])
    add('S3', 'C recover after bulk stop (s)', [r['timing']['recover_s'] for r in S3C])
    pairs = L.get('s3_pairs', [])

    B7 = [json.load(open(f)) for f in sorted(glob.glob(os.path.join(SET, 'B7b_run*', 'result.json')))]
    B7 = [r for r in B7 if r.get('valid')]
    for key, lab in (('ping_replies_while_down', 'ping replies while ONOS down'), ('ping_expected_while_down', 'pings sent while ONOS down'),
                     ('longest_ping_gap_while_down_s', 'longest ping gap while down (s)'), ('tcp_mbps_while_down', 'TCP Mbps while down'),
                     ('flows_missing_rel_s', 'FLOWS_MISSING after ONOS start (s)'), ('reinstalled_rel_s', 'REINSTALLED after ONOS start (s)'),
                     ('reinstall_ms', 're-install duration (ms)'), ('longest_ping_gap_after_start_s', 'longest ping gap after ONOS start (s)'),
                     ('tcp_zero_s_after_start', 'TCP zero time after ONOS start (s, 0.5 s res.)'), ('tcp_mbps_last_10s', 'TCP Mbps at the end')):
        add('B7b', lab, [r.get(key) for r in B7])

    with open(os.path.join(SET, 'summary_fabric.csv'), 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['scenario', 'metric', 'n', 'mean', 'sd', 'values'])
        w.writerows(rows)
        w.writerow(['suite', 'retried attempts', retries, '', '', ''])
        w.writerow(['S3', 'paired B/C runs with matching ECMP placement', sum(p['placement_match'] for p in pairs), '', '',
                    json.dumps([p['placement'] for p in pairs])])
    with open(os.path.join(SET, 'runs_fabric.csv'), 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['run', 'attempt_dir', 'key numbers'])
        for base, name in sorted(valid.items()):
            r = runs[base]
            if base.startswith('S1'): k = {'t_reroute_s': r.get('t_reroute_s'), 'flows': r.get('flows'), 'final_spines': {a: b['spine'] for a, b in (r.get('final_spines') or {}).items()}}
            elif base.startswith('S3'): k = {'protected_path': protected_path(r.get('placement')), 'placement': r.get('placement'), 'timing': r.get('timing'), 'ping_steady': r['ping']['steady'], 'ping_early': r['ping']['early']}
            else: k = {**{x: r.get(x) for x in ('repair_applied_s', 'readd_applied_s')}, 'flows_1s': s2b.get(base)}
            w.writerow([base, name, json.dumps(k, default=str)])

    # ---------------- figures (run 1 of each scenario)
    plt.rcParams.update({'figure.facecolor': SURF, 'font.size': 9})
    if 'S1B_run1' in valid and 'S1C_run1' in valid:
        fig, axs = plt.subplots(2, 1, figsize=(8, 5.2), sharex=True, sharey=True)
        for ax, base, lab in ((axs[0], 'S1B_run1', 'B: no reroute'), (axs[1], 'S1C_run1', 'C: reroute')):
            r = runs[base]; d = os.path.join(SET, valid[base])
            for i, fn in enumerate(r.get('files', [])):
                iv = smooth(server_iv(json.load(open(os.path.join(d, fn)))))
                ax.plot([t for t, _ in iv], [m for _, m in iv], color=SER[i], linewidth=2, label=list(r['flows'])[i])
            style(ax, f'S1 {lab} (receiver Mbps, 1 s mean)', '', 'receiver Mbps'); ax.set_ylim(0, 12)
            if r.get('t_reroute_s'): vline(ax, r['t_reroute_s'], 'reroute')
        axs[1].set_xlabel('seconds since flow start', color=INK2, fontsize=9)
        axs[0].legend(frameon=False, fontsize=8, loc='upper left', ncol=2)
        fig.tight_layout(); fig.savefig(os.path.join(SET, 'fig_s1_reroute.png'), dpi=150); plt.close(fig)
    if 'S2_run1' in valid:
        r = runs['S2_run1']; d = os.path.join(SET, valid['S2_run1'])
        fig, ax = plt.subplots(figsize=(8, 3.4))
        for i, fl in enumerate(r['flows']):
            src, rest = fl['flow'].split('->'); dst, port = rest.split(':')
            p = os.path.join(d, f'iperf_{src}_{dst}_{port}.json')
            if not os.path.exists(p): continue
            iv = smooth(server_iv(json.load(open(p))), 5 if len(iv := server_iv(json.load(open(p)))) > 1 and iv[1][0] - iv[0][0] < 0.5 else 1)
            ax.plot([fl['t_launch'] + t - r['t_down'] for t, _ in iv], [m for _, m in iv], color=SER[i], linewidth=2, label=fl['flow'])
        style(ax, 'S2 per-flow throughput (receiver, 1 s mean): lf1-sp1 down at 0 s, up at 20 s', 'seconds since link down', 'receiver Mbps')
        ax.set_ylim(0, 13); vline(ax, 0, 'link down'); vline(ax, r['t_up'] - r['t_down'], 'link up')
        ax.legend(frameon=False, fontsize=8, ncol=4, loc='upper right', bbox_to_anchor=(1, 0.93))
        fig.tight_layout(); fig.savefig(os.path.join(SET, 'fig_s2_failover.png'), dpi=150); plt.close(fig)
    if 'S3B_run1' in valid and 'S3C_run1' in valid:
        fig, ax = plt.subplots(figsize=(8, 3.4))
        for i, (base, lab) in enumerate((('S3B_run1', 'B: no protection'), ('S3C_run1', 'C: protection'))):
            d = os.path.join(SET, valid[base]); f = glob.glob(os.path.join(d, '*_ping_h2_h5.txt'))
            if not f: continue
            rx = [(0.2 * (int(s) - 1), float(t)) for s, t in re.findall(r'icmp_seq=(\d+) .*time=([\d.]+) ms', open(f[0]).read())]
            ax.plot([a for a, _ in rx], [b for _, b in rx], color=SER[i], linewidth=1.5, label=lab)
        style(ax, 'S3 protected (EF) ping h2->h5; elephants h1->h5 from 10 s to 40 s', 'seconds', 'RTT (ms)')
        rc = runs['S3C_run1']['events']
        for t, e, _, _ in rc:
            if e in ('RESTRICT_APPLIED', 'RESTORE_APPLIED'): vline(ax, t, e.split('_')[0].lower())
        ax.legend(frameon=False, fontsize=8, loc='upper right')
        fig.tight_layout(); fig.savefig(os.path.join(SET, 'fig_s3_protect.png'), dpi=150); plt.close(fig)
    if B7:
        r = B7[0]; d = os.path.join(SET, 'B7b_run1')
        rx = [(float(ts), float(t)) for ts, t in re.findall(r'^\[(\d+\.\d+)\].*time=([\d.]+) ms', open(os.path.join(d, 'ping_h1_h5.txt')).read(), re.M)]
        t0 = r['t_start_ack']
        fig, ax = plt.subplots(figsize=(8, 3.2))
        ax.plot([a - t0 for a, _ in rx], [b for _, b in rx], '.', color=SER[0], markersize=2, label='ping h1->h5 (gaps = no reply)')
        style(ax, 'B7b ping across an ONOS stop/start (0 s = ONOS start)', 'seconds since ONOS start', 'RTT (ms)')
        vline(ax, r['t_stop_ack'] - t0, 'ONOS stopped'); vline(ax, 0, 'ONOS start')
        if r.get('reinstalled_rel_s') is not None: vline(ax, r['reinstalled_rel_s'], 'reinstalled')
        ax.legend(frameon=False, fontsize=8, loc='upper right')
        fig.tight_layout(); fig.savefig(os.path.join(SET, 'fig_b7b_onos.png'), dpi=150); plt.close(fig)
    print(f'{len(valid)} valid runs, {retries} retried attempts; wrote summary_fabric.csv, runs_fabric.csv and figures to {SET}')
    for r in rows: print(f'{r[0]:4} {r[1]:55} n={r[2]} mean={r[3]} sd={r[4]}')


if __name__ == '__main__':
    main()
