#!/usr/bin/env python3
"""fabric_app.py - controller loop for the Part 2-3 leaf-spine fabric (ONOS fwd must be OFF).

Startup: clean install of our forwarding (fabric_ctl.install, retried until ONOS answers).
Loop (every 0.25 s): telemetry sample (per-uplink rates + the live link set from ONOS /links).
  - link set changed -> LINK_DOWN / LINK_UP events -> fabric_ctl.reconcile() -> REPAIR_APPLIED or NO_PATH.
    A failed repair is logged REPAIR_FAILED and retried next cycle (the change is not marked as handled).
  - each new ONOS sample -> SAMPLE row with every uplink's Mbps (for analysis; Phases 5/3 hook in here).
Ctrl-C: remove our flows and groups.

Log: results/fabric_log.csv, APPENDED (never truncated): t_epoch, event, ms, detail(json).
Run: python3 app/fabric_app.py
"""
import csv, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fabric_ctl, telemetry

LOG = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric_log.csv'))
PERIOD = 0.25


class FabricApp:
    def __init__(self, log=LOG):
        self.log_path, self.stop, self.events = log, False, []
        os.makedirs(os.path.dirname(log), exist_ok=True)
        new = not os.path.exists(log) or os.path.getsize(log) == 0
        self.f = open(log, 'a', newline=''); self.w = csv.writer(self.f)
        if new: self.w.writerow(['t_epoch', 'event', 'ms', 'detail'])

    def log(self, event, ms=None, **detail):
        t = time.time()
        self.w.writerow([f'{t:.3f}', event, '' if ms is None else round(ms, 1), json.dumps(detail, default=str)]); self.f.flush()
        self.events.append((t, event, ms, detail))
        if event != 'SAMPLE': print(f'{time.strftime("%H:%M:%S")} {event} {"" if ms is None else f"{ms:.0f} ms "}{detail}', flush=True)

    def start(self):
        while not self.stop:
            try:
                r = fabric_ctl.install(); self.log('INSTALLED', r['total_s'] * 1000, **r); return
            except Exception as e:
                print(f'waiting for ONOS to accept the fabric install: {e}', flush=True); time.sleep(2)

    def run(self):
        self.start()
        tel, handled = telemetry.Telemetry(), None
        while not self.stop:
            try:
                s = tel.sample()
            except Exception as e:
                self.log('SAMPLE_FAILED', error=repr(e)); time.sleep(1); continue
            t_seen = time.time()
            cur = dict(tel.live)
            if handled is not None and cur != handled:
                down = sorted(set(handled) - set(cur)); up = sorted(set(cur) - set(handled))
                for l in down: self.log('LINK_DOWN', link=f'{l[0]}>{l[1]}')
                for l in up: self.log('LINK_UP', link=f'{l[0]}>{l[1]}')
                try:
                    r = fabric_ctl.reconcile(cur)
                    ms = (time.time() - t_seen) * 1000
                    if r['no_path']: self.log('NO_PATH', ms, pairs=r['no_path'], changes=r['changes'])
                    self.log('REPAIR_APPLIED', ms, **r)
                    handled = cur
                except Exception as e:
                    self.log('REPAIR_FAILED', error=repr(e))           # handled unchanged -> retried next cycle
            elif handled is None:
                handled = cur
            new = {u: v['mbps'] for u, v in s.items() if v['mbps'] is not None}
            if new: self.log('SAMPLE', **new)
            time.sleep(PERIOD)

    def shutdown(self):
        self.stop = True
        try: fabric_ctl.remove(); self.log('REMOVED')
        except Exception as e: self.log('REMOVE_FAILED', error=repr(e)); print('run: python3 app/fabric_ctl.py remove')
        self.f.close()


if __name__ == '__main__':
    app = FabricApp()
    print(f'logging to {app.log_path} (append)')
    try: app.run()
    except KeyboardInterrupt: pass
    finally: app.shutdown()
