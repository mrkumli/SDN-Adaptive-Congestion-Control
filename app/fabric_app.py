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
Integrity (every 2 s), on the counts AND the ONOS states of our forwarding flows and groups:
  healthy  = expected counts, every flow and group ADDED.
  missing  = counts differ (e.g. after an ONOS restart, which purges REST flows - Phase 0b T4) -> FLOWS_MISSING, repair.
  failed   = counts match but some state is neither ADDED nor pending (FAILED, REMOVED, PENDING_REMOVE,
             PENDING_DELETE) -> STATE_FAILED, repair.
  pending  = counts match, only pending states (PENDING_ADD, ...) -> STATE_PENDING logged once and tolerated for
             PENDING_GRACE_S; still pending after that -> PENDING_TIMEOUT, repair.
  Repair -> REINSTALLED (REINSTALL_FAILED is logged and retried at the next check). Phase 7b: if our groups survived,
  re-post only the flows (mode flows_only, no wait); else full install. REINSTALL_CONFIRMED is logged when ONOS reports
  every flow and group ADDED again. Not covered: the elephant counting rules and protect rules (they are re-created by
  their own modules after a repair).
Phase 7b link handling: a link-down is acted on at once; a restored link only after it stayed up HOLD_S (LINK_UP_SEEN
-> LINK_UP), and running elephants are frozen on their spine first (FREEZE), so re-adding the bucket does not move
them. After ONOS was unreachable or a re-install, link changes are ignored for SETTLE_S (ONOS /links is incomplete
while it rediscovers), then one reconcile aligns the groups with the actual links.
Ctrl-C: remove protect rules + meters, then our flows and groups.
Run: python3 app/fabric_app.py [--no-protect] [--no-reroute]   (--no-reroute still measures and logs ELEPHANTs)

Log: results/fabric_log.csv, APPENDED (never truncated): t_epoch, event, ms, detail(json).
"""
import csv, json, os, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fabric_ctl, telemetry, protect, elephants

LOG = os.path.normpath(os.path.join(HERE, '..', 'results', 'fabric_log.csv'))
PERIOD = 0.25
CHECK_PERIOD = 2.0       # s between integrity checks of our forwarding state in ONOS (Phase 7b: was 5)
HOLD_S = 5.0             # s a restored uplink must stay up before its bucket is re-added (Phase 7b)
SETTLE_S = 10.0          # s after ONOS comes back / a re-install during which link changes are ignored (Phase 7b)
PENDING_GRACE_S = 20.0   # s our flows/groups may stay PENDING in ONOS before they count as stuck (groups take 5-10 s)
# ONOS states that are still on their way to ADDED (anything else that is not ADDED counts as failed)
FLOW_PENDING = {'PENDING_ADD'}
GROUP_PENDING = {'PENDING_ADD', 'PENDING_ADD_RETRY', 'PENDING_UPDATE', 'WAITING_AUDIT_COMPLETE'}


class FabricApp:
    def __init__(self, log=LOG, protection=True, reroute=True):
        self.log_path, self.stop, self.events = log, False, []
        self.prot = protect.Protect(self.log) if protection else None
        self.eleph = elephants.Elephants(self.log, act=reroute)
        self.expected = (None, None)
        self.settle_until, self.up_since, self.t_reinstall = 0.0, {}, None
        self.pending_since = None
        self._lock = threading.Lock()                          # protect.py verification threads also log
        os.makedirs(os.path.dirname(log), exist_ok=True)
        new = not os.path.exists(log) or os.path.getsize(log) == 0
        self.f = open(log, 'a', newline=''); self.w = csv.writer(self.f)
        if new: self.w.writerow(['t_epoch', 'event', 'ms', 'detail'])

    def log(self, event, ms=None, **detail):
        t = time.time()
        with self._lock:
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

    @staticmethod
    def classify(st, expected):
        """'healthy' | 'pending' | 'failed' | 'missing' for a fabric_ctl.status() result."""
        if (st['flows'], st['groups']) != tuple(expected):
            return 'missing'
        fs, gs = set(st['flow_states']), set(st['group_states'])
        if fs <= {'ADDED'} and gs <= {'ADDED'}:
            return 'healthy'
        if fs - {'ADDED'} - FLOW_PENDING or gs - {'ADDED'} - GROUP_PENDING:
            return 'failed'
        return 'pending'

    def check_integrity(self, now=None):
        """Re-install when ONOS has lost our state, reports it failed, or leaves it pending too long.
        Returns True if a re-install happened."""
        now = time.time() if now is None else now
        try:
            st = fabric_ctl.status()
        except Exception:
            return False                                       # ONOS not answering: nothing to compare yet
        kind = self.classify(st, self.expected)
        info = dict(flows=st['flows'], groups=st['groups'], expected=self.expected,
                    flow_states=st['flow_states'], group_states=st['group_states'])
        if kind == 'healthy':
            self.pending_since = None
            if self.t_reinstall is not None:
                self.log('REINSTALL_CONFIRMED', (time.time() - self.t_reinstall) * 1000); self.t_reinstall = None
            return False
        if kind == 'pending':
            if self.pending_since is None:
                self.pending_since = now; self.log('STATE_PENDING', grace_s=PENDING_GRACE_S, **info)
            if now - self.pending_since < PENDING_GRACE_S:
                return False                                   # still within the grace period: wait for ONOS
            self.log('PENDING_TIMEOUT', pending_s=round(now - self.pending_since, 1), **info)
        elif kind == 'failed':
            self.log('STATE_FAILED', **info)
        else:
            self.log('FLOWS_MISSING', **info)
        self.pending_since = None
        t0 = time.time()
        try:
            protect.cleanup(); elephants.cleanup()
            r = fabric_ctl.repair_flows()
            if r is None:
                r = fabric_ctl.install(); r['mode'] = 'full'
            r['counting_rules'] = self.eleph.install()
            self.expected = (r['flows'], r['groups'])
            self.t_reinstall, self.settle_until = time.time(), time.time() + SETTLE_S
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
        t_check, onos_lost = time.time(), False
        while not self.stop:
            if time.time() - t_check >= CHECK_PERIOD:
                t_check = time.time()
                if self.check_integrity(): tel, handled = telemetry.Telemetry(), None   # settle_until set by the re-install
            try:
                s = tel.sample()
            except Exception as e:
                self.log('SAMPLE_FAILED', error=repr(e)); onos_lost = True; time.sleep(1); continue
            t_seen = time.time()
            if onos_lost:                                      # ONOS answers again: let it rediscover links first
                onos_lost, handled = False, None
                self.settle_until = max(self.settle_until, t_seen + SETTLE_S); self.log('LINK_SETTLE', secs=SETTLE_S)
            cur = dict(tel.live)
            if handled is None:
                if t_seen >= self.settle_until:
                    handled, self.up_since = dict(cur), {}
                    try:
                        r = fabric_ctl.reconcile(cur)
                        if r['changes'] or r['no_path']: self.log('REPAIR_APPLIED', after_settle=True, **r)
                    except Exception as e:
                        self.log('REPAIR_FAILED', error=repr(e)); handled = None
            else:
                for l in cur:
                    if l not in handled and l not in self.up_since:
                        self.up_since[l] = t_seen; self.log('LINK_UP_SEEN', link=f'{l[0]}>{l[1]}', hold_s=HOLD_S)
                for l in list(self.up_since):
                    if l not in cur: del self.up_since[l]       # flapped down again during the hold-down
                eff = {l: p for l, p in cur.items() if l in handled or t_seen - self.up_since.get(l, t_seen) >= HOLD_S}
                if eff != handled:
                    down = sorted(set(handled) - set(eff)); up = sorted(set(eff) - set(handled))
                    for l in down: self.log('LINK_DOWN', link=f'{l[0]}>{l[1]}')
                    for l in up: self.log('LINK_UP', link=f'{l[0]}>{l[1]}')
                    try:
                        if up:                                 # keep running elephants where they are
                            try: self.eleph.freeze({l: p for l, p in handled.items() if l in eff}, t_seen)
                            except Exception as e: self.log('REROUTE_ERROR', error=repr(e))
                        r = fabric_ctl.reconcile(eff)
                        ms = (time.time() - t_seen) * 1000
                        if r['no_path']: self.log('NO_PATH', ms, pairs=r['no_path'], changes=r['changes'])
                        self.log('REPAIR_APPLIED', ms, **r)
                        handled = eff
                        for l in up: self.up_since.pop(l, None)
                        try: self.eleph.on_links(eff)
                        except Exception as e: self.log('REROUTE_ERROR', error=repr(e))
                    except Exception as e:
                        self.log('REPAIR_FAILED', error=repr(e))       # handled unchanged -> retried next cycle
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
