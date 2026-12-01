#!/usr/bin/env python3
"""fabric_app.py - controller loop for the Part 2-3 leaf-spine fabric (ONOS fwd must be OFF).

Startup: clean install of our forwarding (fabric_ctl.install, retried until ONOS answers).
Loop (every 0.25 s): telemetry sample (per-uplink rates + the live link set from ONOS /links).
  - link set changed -> LINK_DOWN / LINK_UP events -> fabric_ctl.reconcile() -> REPAIR_APPLIED or NO_PATH.
    A failed repair is logged REPAIR_FAILED and retried next cycle (the change is not marked as handled).
  - each new ONOS sample -> SAMPLE row with every monitored port's Mbps; then protect.step() (Phase 5 meter
    protection per leaf->host port: RESTRICT_APPLIED / RESTRICT_CONFIRMED / GUARD / RESTORE_APPLIED / *_FAILED)
    and elephants.step() (Phase 3 reroute: ELEPHANT / REROUTE_APPLIED / UNPIN / NO_HEADROOM / REROUTE_FAILED).
    On a link change, after the repair, elephants.on_links() drops pins whose path is gone.
Integrity (every 5 s): if ONOS lists fewer of our flows/groups than installed (e.g. after an ONOS restart, which
purges REST flows - Phase 0b T4), log FLOWS_MISSING and re-install everything -> REINSTALLED (retried on failure).
Ctrl-C: remove protect rules + meters, then our flows and groups.
Run: python3 app/fabric_app.py [--no-protect] [--no-reroute]   (--no-reroute still measures and logs ELEPHANTs)

Log: results/fabric_log.csv, APPENDED (never truncated): t_epoch, event, ms, detail(json).
"""
import csv, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fabric_ctl, telemetry, protect, elephants

LOG = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric_log.csv'))
PERIOD = 0.25
CHECK_PERIOD = 5.0       # s between integrity checks of our forwarding state in ONOS


class FabricApp:
    def __init__(self, log=LOG, protection=True, reroute=True):
        self.log_path, self.stop, self.events = log, False, []
        self.prot = protect.Protect(self.log) if protection else None
        self.eleph = elephants.Elephants(self.log, act=reroute)
        self.expected = (None, None)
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
                protect.cleanup()          # protect rules reference our groups: remove them before re-installing
                elephants.cleanup()
                r = fabric_ctl.install()
                r['counting_rules'] = self.eleph.install()
                self.expected = (r['flows'], r['groups'])
                self.log('INSTALLED', r['total_s'] * 1000, protection=self.prot is not None, reroute=self.eleph.act, **r); return
            except Exception as e:
                print(f'waiting for ONOS to accept the fabric install: {e}', flush=True); time.sleep(2)

    def check_integrity(self):
        """Re-install when ONOS has lost our state. Returns True if a re-install happened."""
        try:
            st = fabric_ctl.status()
        except Exception:
            return False                                       # ONOS not answering: nothing to compare yet
        if (st['flows'], st['groups']) == self.expected and st['flow_states'] == ['ADDED']:
            return False
        if st['flows'] == self.expected[0] and st['groups'] == self.expected[1]:
            return False                                       # only states pending: wait for ONOS to confirm
        self.log('FLOWS_MISSING', flows=st['flows'], groups=st['groups'], expected=self.expected, states=st['flow_states'])
        t0 = time.time()
        try:
            protect.cleanup(); elephants.cleanup()
            r = fabric_ctl.install(); r['counting_rules'] = self.eleph.install()
            self.expected = (r['flows'], r['groups'])
            # rule state was lost with the flows: start the controllers' state machines afresh
            if self.prot: self.prot = protect.Protect(self.log)
            self.eleph = elephants.Elephants(self.log, act=self.eleph.act); self.eleph.P = elephants.flow_poll_period()
            self.log('REINSTALLED', (time.time() - t0) * 1000, **r)
            return True
        except Exception as e:
            self.log('REINSTALL_FAILED', error=repr(e)); return False

    def run(self):
        self.start()
        tel, handled = telemetry.Telemetry(), None
        t_check = time.time()
        while not self.stop:
            if time.time() - t_check >= CHECK_PERIOD:
                t_check = time.time()
                if self.check_integrity(): tel, handled = telemetry.Telemetry(), None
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
                    try: self.eleph.on_links(cur)
                    except Exception as e: self.log('REROUTE_ERROR', error=repr(e))
                except Exception as e:
                    self.log('REPAIR_FAILED', error=repr(e))           # handled unchanged -> retried next cycle
            elif handled is None:
                handled = cur
            new = {u: v['mbps'] for u, v in s.items() if v['mbps'] is not None}
            if new:
                self.log('SAMPLE', **new)
                if self.prot:
                    try: self.prot.step(s, t_seen)
                    except Exception as e: self.log('PROTECT_ERROR', error=repr(e))   # never kill the loop
                try: self.eleph.step(s, cur, t_seen)
                except Exception as e: self.log('REROUTE_ERROR', error=repr(e))
            time.sleep(PERIOD)

    def shutdown(self):
        self.stop = True
        try: protect.cleanup(); elephants.cleanup(); fabric_ctl.remove(); self.log('REMOVED')
        except Exception as e: self.log('REMOVE_FAILED', error=repr(e)); print('run: python3 app/fabric_ctl.py remove')
        self.f.close()


if __name__ == '__main__':
    app = FabricApp(protection='--no-protect' not in sys.argv, reroute='--no-reroute' not in sys.argv)
    print(f'logging to {app.log_path} (append)')
    try: app.run()
    except KeyboardInterrupt: pass
    finally: app.shutdown()
