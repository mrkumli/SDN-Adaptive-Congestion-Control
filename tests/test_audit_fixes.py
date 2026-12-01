#!/usr/bin/env python3
"""Offline unit tests for the Phase 7 audit fixes (no ONOS, no Mininet, no root).

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
"""
import json, os, sys, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'app')); sys.path.insert(0, os.path.join(HERE, '..', 'topology'))
import meter_registry as MR
import fabric_app, protect, onos_ctl
import phase4_check as P4
import phase5_check as P5


class Resp:
    def __init__(self, data=None, status=200, headers=None):
        self._d, self.status_code, self.headers = data or {}, status, headers or {}
    def json(self): return self._d
    def raise_for_status(self): pass


class Registry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(MR, 'PATH', os.path.join(self.tmp.name, '.state', 'meters.json')); self.p.start()
    def tearDown(self):
        self.p.stop(); self.tmp.cleanup()

    def test_owned_only_referenced_or_recorded_rest_meters(self):
        MR.add('app', 'dev', 7, 6000)
        rec = MR.recorded('app', 'dev')
        rest = lambda i, rate=6000: {'id': str(i), 'appId': 'org.onosproject.rest', 'bands': [{'rate': rate}]}
        self.assertTrue(MR.owned(rest(7), set(), rec))              # recorded, same band
        self.assertFalse(MR.owned(rest(7, 999), set(), rec))        # recorded id, different band: id reused by someone
        self.assertTrue(MR.owned(rest(3), {3}, rec))                # referenced by our flows
        self.assertFalse(MR.owned(rest(4), {3}, rec))               # unrelated REST meter
        self.assertFalse(MR.owned({'id': '3', 'appId': 'org.other', 'bands': []}, {3}, rec))
        MR.remove('app', 'dev', 7)
        self.assertEqual(MR.recorded('app', 'dev'), {})

    def test_referenced(self):
        fl = [{'treatment': {'instructions': [{'type': 'METER', 'meterId': 5}, {'type': 'GROUP', 'groupId': 1}]}},
              {'treatment': {'instructions': [{'type': 'OUTPUT', 'port': '1'}]}}]
        self.assertEqual(MR.referenced(fl), {5})

    def test_protect_cleanup_keeps_foreign_meters(self):
        """protect.cleanup() deletes our rules, our referenced and recorded meters, and nothing else."""
        MR.add(protect.APP, 'of:0000000000000203', 9, 6000)          # recorded on lf3, its rules already purged
        our_rules = [{'treatment': {'instructions': [{'type': 'METER', 'meterId': 2}]}}]
        meters = {'of:0000000000000201': [{'id': '2', 'appId': 'org.onosproject.rest', 'bands': [{'rate': 6000}]},
                                          {'id': '1', 'appId': 'org.onosproject.rest', 'bands': [{'rate': 3000}]}],
                  'of:0000000000000203': [{'id': '9', 'appId': 'org.onosproject.rest', 'bands': [{'rate': 6000}]}]}
        deleted = []
        def req(method, path, **kw):
            if method == 'GET':
                return Resp({'meters': meters.get(path.split('/')[2], [])})
            deleted.append(path); return Resp()
        with mock.patch.object(protect, 'our_flows', return_value=our_rules), mock.patch.object(protect, '_req', side_effect=req):
            protect.cleanup()
        self.assertIn(f'/flows/application/{protect.APP}', deleted)
        self.assertIn('/meters/of:0000000000000201/2', deleted)        # referenced by our rule
        self.assertIn('/meters/of:0000000000000203/9', deleted)        # recorded by us
        self.assertNotIn('/meters/of:0000000000000201/1', deleted)     # someone else's REST meter: untouched
        self.assertEqual(MR.recorded(protect.APP, 'of:0000000000000203'), {})

    def test_part1_restore_keeps_foreign_meters(self):
        meters = [{'id': '1', 'appId': 'org.onosproject.rest', 'bands': [{'rate': 3000}]},
                  {'id': '8', 'appId': 'org.onosproject.rest', 'bands': [{'rate': 123}]}]
        flows = {'flows': [{'treatment': {'instructions': [{'type': 'METER', 'meterId': 1}]}}]}
        deleted = []
        def req(method, path, **kw):
            if method == 'GET': return Resp({'meters': meters})
            deleted.append(path); return Resp()
        with mock.patch.object(onos_ctl.requests, 'get', return_value=Resp(flows)), \
             mock.patch.object(onos_ctl, '_req', side_effect=req), mock.patch.object(onos_ctl.time, 'sleep'):
            onos_ctl.restore()
        self.assertIn(f'/meters/{onos_ctl.S1}/1', deleted)
        self.assertNotIn(f'/meters/{onos_ctl.S1}/8', deleted)


class OvsCheck(unittest.TestCase):
    def test_matches_recorded_ovs_output(self):
        """Strings as recorded by phase5_check in results/fabric/final/S3C_run1 (ovs_lf1_at_30s)."""
        meters = 'OFPST_METER_CONFIG reply (OF1.3):\nmeter=2 kbps burst bands=\ntype=drop rate=6000 burst_size=600\n'
        flows = ('cookie=0xb4, duration=12.282s, table=0, n_packets=4626, priority=42000,ip,nw_dst=10.0.0.5 '
                 'actions=meter:2,group:8194\n')
        out = lambda cmd, **kw: mock.Mock(stdout=meters if 'dump-meters' in cmd else flows)
        with mock.patch.object(protect.subprocess, 'run', side_effect=out):
            self.assertTrue(protect.ovs_has_meter('lf1', 2))
            self.assertFalse(protect.ovs_has_meter('lf1', 21))
            self.assertFalse(protect.ovs_has_meter('lf1', 1))


class Integrity(unittest.TestCase):
    def st(self, flows=48, groups=12, fs=('ADDED',), gs=('ADDED',)):
        return {'flows': flows, 'groups': groups, 'flow_states': list(fs), 'group_states': list(gs), 'links': 16}

    def test_classify(self):
        c = fabric_app.FabricApp.classify
        self.assertEqual(c(self.st(), (48, 12)), 'healthy')
        self.assertEqual(c(self.st(flows=0), (48, 12)), 'missing')
        self.assertEqual(c(self.st(fs=('ADDED', 'PENDING_ADD')), (48, 12)), 'pending')
        self.assertEqual(c(self.st(gs=('PENDING_UPDATE',)), (48, 12)), 'pending')
        self.assertEqual(c(self.st(fs=('ADDED', 'FAILED')), (48, 12)), 'failed')
        self.assertEqual(c(self.st(gs=('PENDING_DELETE',)), (48, 12)), 'failed')

    def app(self):
        tmp = tempfile.mkdtemp()
        a = fabric_app.FabricApp(log=os.path.join(tmp, 'log.csv'), protection=False, reroute=False)
        a.expected = (48, 12)
        return a

    def test_pending_grace_then_repair(self):
        a = self.app()
        with mock.patch.object(fabric_app.fabric_ctl, 'status', return_value=self.st(fs=('PENDING_ADD',))), \
             mock.patch.object(a, 'eleph') as el, mock.patch.object(fabric_app.protect, 'cleanup'), \
             mock.patch.object(fabric_app.elephants, 'cleanup'), mock.patch.object(fabric_app.elephants, 'flow_poll_period', return_value=2), \
             mock.patch.object(fabric_app.fabric_ctl, 'repair_flows', return_value={'mode': 'flows_only', 'flows': 48, 'groups': 12}) as rep:
            el.install.return_value = 32; el.act = False
            self.assertFalse(a.check_integrity(now=100.0))            # first pending: tolerated
            self.assertFalse(a.check_integrity(now=110.0))            # within grace
            self.assertTrue(a.check_integrity(now=100.0 + fabric_app.PENDING_GRACE_S + 1))   # stuck: repaired
            rep.assert_called_once()
        ev = [e for _, e, _, _ in a.events]
        self.assertEqual(ev[:3], ['STATE_PENDING', 'PENDING_TIMEOUT', 'REINSTALLED'])

    def test_failed_state_is_repaired_not_healthy(self):
        a = self.app()
        with mock.patch.object(fabric_app.fabric_ctl, 'status', return_value=self.st(fs=('ADDED', 'FAILED'))), \
             mock.patch.object(a, 'eleph') as el, mock.patch.object(fabric_app.protect, 'cleanup'), \
             mock.patch.object(fabric_app.elephants, 'cleanup'), mock.patch.object(fabric_app.elephants, 'flow_poll_period', return_value=2), \
             mock.patch.object(fabric_app.fabric_ctl, 'repair_flows', side_effect=RuntimeError('ONOS 500')):
            el.act = False
            self.assertFalse(a.check_integrity(now=1.0))
        self.assertEqual([e for _, e, _, _ in a.events], ['STATE_FAILED', 'REINSTALL_FAILED'])

    def test_healthy_after_reinstall_confirms(self):
        a = self.app(); a.t_reinstall = 1.0
        with mock.patch.object(fabric_app.fabric_ctl, 'status', return_value=self.st()):
            self.assertFalse(a.check_integrity(now=2.0))
        self.assertEqual([e for _, e, _, _ in a.events], ['REINSTALL_CONFIRMED'])


class S2Criteria(unittest.TestCase):
    def test_placement_ok(self):
        self.assertTrue(P4.placement_ok({'a': 'sp1', 'b': 'sp2'}))
        self.assertFalse(P4.placement_ok({'a': 'sp1', 'b': 'sp1'}))     # no control flow
        self.assertFalse(P4.placement_ok({'a': 'sp2', 'b': 'sp2'}))     # nothing crosses the failed uplink
        self.assertFalse(P4.placement_ok({'a': 'sp1', 'b': None}))      # unknown placement

    def test_zero_bins_1s(self):
        # 0.2 s receiver intervals: 5 per second; second 10 (t_launch+10) is all zero, second 11 has one burst
        lines = []
        for i in range(80):                                        # 16 s of data
            a = i * 0.2; rate = 0.0 if 50 <= i < 55 else (0.0 if i in (55, 56, 57, 58) else 9.0)
            lines.append(f'[  5]  {a:.2f}-{a + 0.2:.2f}  sec  100 KBytes  {rate:.2f} Mbits/sec')
        j = {'server_output_text': '\n'.join(lines)}
        self.assertEqual(P4.zero_bins_1s(j, 1000.0, 1010.0), [0])      # bin 11 averages 1.8 Mbps: not zero

    def test_s2_pass_requires_both_sides(self):
        r = {'repair_applied_s': 0.2, 'readd_applied_s': 5.4, 'affected_flows': 4, 'unaffected_flows': 0,
             'control_flows_undisrupted': False}
        self.assertFalse(all(P4.s2_pass(r).values()))
        r.update(affected_flows=2, unaffected_flows=2, control_flows_undisrupted=True)
        self.assertTrue(all(P4.s2_pass(r).values()))


class Enforcement(unittest.TestCase):
    def test_rate_and_rtt(self):
        t_bulk, t_r = 1000.0, 1007.5
        ping = '\n'.join(f'[{1000 + 0.2 * i:.6f}] 64 bytes from 10.0.0.5: icmp_seq={i} ttl=64 time={150.0 if 1000 + 0.2 * i < 1008.4 else 12.5} ms'
                         for i in range(80))
        iv = '\n'.join(f'[  5]   {k}.00-{k + 1}.00   sec  1.0 MBytes  {(5.0 if k < 8 else 3.0):.2f} Mbits/sec' for k in range(20))
        e = P5.enforcement(ping, [{'server_output_text': iv}, {'server_output_text': iv}], t_bulk, t_r, 12.2)
        self.assertEqual(e['rate_below_limit_s'], 0.5)                  # bin 8 (t=1008) is the first at or after t_r: 6.0 Mbps
        self.assertAlmostEqual(e['rtt_recovered_s'], 0.9, places=2)    # first low ping at 1008.4


if __name__ == '__main__':
    unittest.main()
