#!/usr/bin/env python3
"""run_suite.py - run the full Part 1 experiment set unattended into results/<SET>/.

Usage:  sudo python3 run_suite.py SET [--n-a 3] [--n-bc 5] [--n-g 2] [--gap 20] [--dry-run]

Order: A1..A3 (no bulk, controller off), then B1,C1,B2,C2,... (interleaved), then G1..G2
(bulk from h1 only, controller on: exercises the offered-load guard).

- For C and G runs, this script starts app/controller_app.py before the run and stops it with
  Ctrl-C (SIGINT) afterwards; stopping removes any leftover meters. For A and B runs it is not running.
- Each run's meta.json is checked:
    A/B must have 0 controller log rows;
    C/G must contain RESTRICT_APPLIED and RESTORE_APPLIED.
  Failing runs are kept, but listed as INVALID in results/<SET>/suite_log.json.
- Never overwrites: experiment.py refuses existing run directories.
- Requires ONOS running, no other Mininet and no other controller_app.py running.
"""
import argparse, json, os, pwd, signal, subprocess, sys, time
import urllib.request, base64

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
ONOS = 'http://127.0.0.1:8181/onos/v1/devices'

ap = argparse.ArgumentParser()
ap.add_argument('set'); ap.add_argument('--n-a', type=int, default=3); ap.add_argument('--n-bc', type=int, default=5)
ap.add_argument('--n-g', type=int, default=2); ap.add_argument('--gap', type=int, default=20)
ap.add_argument('--dry-run', action='store_true', help='print the plan and run the pre-flight checks only')
a = ap.parse_args()
SET = os.path.join(RES, a.set)

plan = [('A', i, ['--no-bulk']) for i in range(1, a.n_a + 1)]
for i in range(1, a.n_bc + 1): plan += [('B', i, []), ('C', i, [])]
plan += [('G', i, ['--bulk-hosts', 'h1']) for i in range(1, a.n_g + 1)]
CTRL = {'C', 'G'}                                   # scenarios that need the controller app running

def log(msg): print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)

def running(pattern):
    r = subprocess.run(['pgrep', '-f', pattern], capture_output=True, text=True)
    return [p for p in r.stdout.split() if int(p) != os.getpid()]

def onos_ok():
    try:
        req = urllib.request.Request(ONOS, headers={'Authorization': 'Basic ' + base64.b64encode(b'onos:rocks').decode()})
        return len(json.load(urllib.request.urlopen(req, timeout=3)).get('devices', [])) >= 0
    except Exception: return False

def preflight():
    problems = []
    if os.geteuid() != 0 and not a.dry_run: problems.append('must run with sudo (Mininet needs root)')
    if not onos_ok(): problems.append('ONOS REST (127.0.0.1:8181) not reachable: start ONOS first')
    if running('controller_app.py'): problems.append('controller_app.py is already running: stop it first')
    if running('mininet:'): problems.append('a Mininet network is running: exit it (and run `sudo mn -c` if it crashed)')
    clash = [f'{s}_run{i}' for s, i, _ in plan if os.path.exists(os.path.join(SET, f'{s}_run{i}'))]
    if clash: problems.append(f'results/{a.set} already has {", ".join(clash)}: choose a new SET name')
    return problems

def start_controller(out):
    f = open(out, 'a')
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'app', 'controller_app.py')], cwd=ROOT,
                         stdout=f, stderr=subprocess.STDOUT)
    t_end = time.time() + 30                        # wait for clean start (restore) and the first logging line
    while time.time() < t_end:
        time.sleep(1)
        if p.poll() is not None: raise RuntimeError(f'controller exited early, see {out}')
        if 'logging to' in open(out).read(): break
    time.sleep(3)
    return p, f

def stop_controller(p, f):
    p.send_signal(signal.SIGINT)
    try: p.wait(timeout=20)
    except subprocess.TimeoutExpired: p.kill(); log('WARNING: controller killed; run python3 app/onos_ctl.py off')
    f.close()

def check(scen, meta):
    rows, ev = meta.get('controller_log_rows', 0), meta.get('controller_events', [])
    if scen in CTRL:
        ok = 'RESTRICT_APPLIED' in ev and 'RESTORE_APPLIED' in ev
        return ok, f'{rows} controller rows, events {ev}'
    return rows == 0, f'{rows} controller rows (must be 0)'

def chown_back():
    user = os.environ.get('SUDO_USER')
    if not user or os.geteuid() != 0: return
    pw = pwd.getpwnam(user)
    for base, dirs, files in os.walk(SET):
        for n in [base] + [os.path.join(base, x) for x in dirs + files]: os.chown(n, pw.pw_uid, pw.pw_gid)
    clog = os.path.join(RES, 'controller_log.csv')
    if os.path.exists(clog): os.chown(clog, pw.pw_uid, pw.pw_gid)

def main():
    log(f'plan for results/{a.set}: ' + ' '.join(f'{s}{i}' for s, i, _ in plan)
        + f'  (~{len(plan) * (75 + a.gap) // 60} min)')
    problems = preflight()
    for p in problems: log('PRE-FLIGHT: ' + p)
    if problems or a.dry_run:
        sys.exit(1 if problems else 0)
    os.makedirs(SET, exist_ok=True)
    out_log, summary = os.path.join(SET, 'controller_stdout.log'), []
    try:
        for k, (scen, i, extra) in enumerate(plan):
            name = f'{a.set}/{scen}_run{i}'
            log(f'--- {k + 1}/{len(plan)} {name} ({"controller ON" if scen in CTRL else "controller off"})')
            ctl = start_controller(out_log) if scen in CTRL else None
            try:
                r = subprocess.run([sys.executable, os.path.join(HERE, 'experiment.py'), name] + extra, cwd=HERE)
            finally:
                if ctl: stop_controller(*ctl)
            meta_p = os.path.join(RES, name, 'meta.json')
            meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
            ok, why = check(scen, meta) if r.returncode == 0 and meta else (False, f'experiment.py exit {r.returncode}')
            summary.append({'run': name, 'scenario': scen, 'valid': ok, 'detail': why})
            log(('VALID   ' if ok else 'INVALID ') + f'{name}: {why}')
            json.dump(summary, open(os.path.join(SET, 'suite_log.json'), 'w'), indent=2)
            if k < len(plan) - 1: time.sleep(a.gap)   # > 15 s controller cooldown; lets queues drain
    finally:
        chown_back()
    bad = [s['run'] for s in summary if not s['valid']]
    log(f'done: {len(summary) - len(bad)}/{len(summary)} valid' + (f'; INVALID: {", ".join(bad)}' if bad else ''))
    log(f'next (as your user): python3 app/analyze.py {a.set}')

if __name__ == '__main__': main()
