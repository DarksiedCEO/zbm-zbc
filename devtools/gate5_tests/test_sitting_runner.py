"""Offline tests for freeze_plan.py and sitting_runner.py. Synthetic data only."""
import contextlib, copy, datetime as dt, io, json, os, sys, tempfile, unittest, uuid
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/gate5'))
import freeze_plan as fp
import sitting_runner as sr

def synthetic_baseline(captured=None):
    names = fp.EXISTING + fp.NEW  # R12-Q1 (path A): sitting 1 starts from the real 12-service production
    mount = fp.plan_expect()['mount']  # R12-Q1: the plan's mount paths (/volume for coordinator and observer)
    services, volumes = [], []
    for n in names:
        sid = str(uuid.uuid4())
        vol = []
        if n in fp.OWNERS + fp.NEW_VOLUMES:
            vid = str(uuid.uuid4())
            volumes.append({'id': vid, 'name': n + '-data', 'state': 'live', 'region': 'us-west2', 'sizeMB': 5000,
                            'mountedOn': {'serviceId': sid, 'serviceName': n, 'mountPath': mount[n]}, 'stagedChangeCount': 0})
            vol = [{'id': vid, 'mountPath': mount[n]}]
        services.append({'service': {'id': sid, 'name': n, 'state': 'live'}, 'environment': {}, 'staged': False,
                         'config': {'source': {'repo': 'example/repo', 'branch': 'main'}, 'build': {}, 'deploy': {},
                                    'volumeMounts': {v['id']: {'mountPath': v['mountPath']} for v in vol}},
                         'stagedChanges': [], 'variableNames': ['PORT'], 'volumes': vol,
                         'domains': {'serviceDomains': [], 'customDomains': []}, 'tcpProxies': [], 'latestDeployment': None, 'tracing': {}})
        if n == 'client-portal':  # R17-Q1 (D01): the portal is EMPTY in every sitting export (refused at freeze otherwise)
            services[-1]['config']['source'] = None
            services[-1]['variableNames'] = []
    return {'schema': 1, 'captured_at': captured or dt.datetime.now(dt.timezone.utc).isoformat(), 'authority': 'synthetic',
            'environment': {'project': {'id': str(uuid.uuid4()), 'name': 'zbm-zbc', 'workspaceName': 'w'},
                            'environment': {'id': str(uuid.uuid4()), 'name': 'production', 'isEphemeral': False},
                            'staged': False, 'region': 'us-west2', 'volumes': volumes, 'buckets': [], 'sharedVariableNames': [],
                            'services': [{'id': s['service']['id'], 'name': s['service']['name']} for s in services]},  # R12-Q3: the real export lists them
            'services': services, 'limitations': []}

class Freeze(unittest.TestCase):
    def test_fills_existing_ids_only(self):
        b = synthetic_baseline(); plan = fp.freeze(json.dumps(b))
        text = json.dumps(plan['phases'])
        for s in b['services']:
            self.assertNotIn(f"<service-id:{s['service']['name']}>", text)
        # R12-Q1 (path A): sitting 1 creates nothing, so no service or volume id is left open.
        self.assertEqual(set(plan['remaining_slots']), {'<approved-first-due-unix-seconds>', '<approved-public-portal-digest>', '<Railway-returned-portal-domain>'})
        self.assertTrue(all(p['schedule_observation'] == 'UNKNOWN_NOT_EMPTY' for p in plan['preserve'].values()))
        self.assertTrue(plan['open_decisions'])

    def test_refusals(self):
        cases = []
        b = synthetic_baseline(); b['services'][0]['stagedChanges'] = [{'x': 1}]; cases.append(b)
        b = synthetic_baseline(); b['environment']['volumes'][0]['region'] = 'us-east4'; cases.append(b)
        b = synthetic_baseline(); b['environment']['project']['name'] = 'zbestmedia-backend'; cases.append(b)
        b = synthetic_baseline(); b['services'].pop(); cases.append(b)
        for b in cases:
            with self.assertRaises(fp.Refused):
                fp.freeze(json.dumps(b))

    def test_output_must_be_private_and_new(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / 'b.json'; base.write_text(json.dumps(synthetic_baseline()))
            with self.assertRaises(fp.Refused):
                fp.main([str(base), str(Path(d) / 'out.json')])

class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        # Round 3 fixture (no assertion changed): the runner refuses without a key store on non-macOS, so the tests
        # inject the in-memory one, as the approved design says (see the questions file, R3-Q1).
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runner2_support import MemoryKeyStore
        self.patches = [patch.object(sr, 'PRIVATE_ROOT', root), patch.object(sr, 'confirm', lambda phrase: None),
                        patch.object(sr, 'KEYSTORE', MemoryKeyStore())]
        for p in self.patches: p.start(); self.addCleanup(p.stop)  # round 19b: after the test's own, which start later
        self.run = root / 'run'; self.run.mkdir(mode=0o700)
        self.baseline = synthetic_baseline()
        self.plan = root / 'plan.json'
        self.plan.write_text(json.dumps(fp.freeze(json.dumps(self.baseline), 'ab' * 20)))  # R8-Q1: pinned
        self.out = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, *argv):
        with contextlib.redirect_stdout(self.out):
            return sr.main(list(argv))

    def evidence(self, obj):
        f = Path(self.tmp.name) / ('ev-%s.json' % uuid.uuid4().hex[:8]); f.write_text(json.dumps(obj)); return str(f)

    def test_default_is_dormant(self):
        with patch.object(sr.subprocess, 'run', side_effect=AssertionError('subprocess')):
            self.assertEqual(sr.main([]), 0)

    def test_run_dir_must_be_private_0700(self):
        os.chmod(self.run, 0o755)
        with self.assertRaises(sr.Refused): self.call('status', '--run', str(self.run))

    def test_open_and_recommended_decisions_block_begin(self):
        f = Path(self.tmp.name) / 'decisions.json'
        for status in ('OPEN', 'RECOMMENDED'):
            f.write_text(json.dumps({'decisions': [{'id': 'DX', 'status': status, 'blocks': ['baseline']}]}))
            with patch.object(sr, 'DECISIONS', f), self.assertRaisesRegex(sr.Refused, 'OPEN_DECISIONS:DX'):
                self.call('begin', 'baseline', '--run', str(self.run), '--plan', str(self.plan))
        self.assertIsNone(sr.record(self.run, 'baseline'))

    def test_deferred_blocks_only_its_steps(self):
        f = Path(self.tmp.name) / 'decisions.json'
        f.write_text(json.dumps({'decisions': [{'id': 'DX', 'status': 'DEFERRED', 'blocks': ['admission']}]}))
        with patch.object(sr, 'DECISIONS', f):
            self.assertEqual(sr.open_blockers('decisions'), [])
            self.assertEqual(sr.open_blockers('admission'), ['DX'])

    def test_live_decisions_state(self):
        self.assertEqual(sr.open_blockers('decisions'), [])
        self.assertEqual(sr.open_blockers('owner-activation:ledger'), [])
        self.assertEqual(sr.open_blockers('admission'), ['D14-audit-price', 'D16-seo-robots-fix'])
        self.assertEqual(sr.open_blockers('secret-provision'), [])

    def test_seo_activation_requires_kill_switch(self):
        self.assertEqual(sr.BY_NAME['owner-activation:seo']['evidence'], 'seo_activation')
        self.assertEqual(sr.BY_NAME['owner-activation:ledger']['evidence'], 'staged')
        frozen = json.loads(self.plan.read_text())
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runner2_support import chain_pass, chain_begin  # R10-Q2: the readback is captured after the step's begin
        chain_pass(self.run, self.plan); chain_begin(self.run, self.plan, 'owner-activation:seo')
        base = {'staged_services': ['seo'], 'unrelated_staged_changes': 0, 'readback_matches_frozen_plan': True,
                'native_health': 'healthy', 'control_authentication': 'PASS',  # R3-Q2 (Andre, 2026-12-20)
                'captured_at': dt.datetime.now(dt.timezone.utc).isoformat()}  # R10-Q2
        good = {**base, 'seo_capabilities_by_env': ['audit', 'fetch', 'render', 'ai_probe']}
        self.assertTrue(sr.verify('seo_activation', good, self.run, frozen))
        for bad, code in (({**base, 'seo_capabilities_by_env': ['audit', 'fetch', 'render']}, 'SEO_KILL_SWITCH_NOT_ENGAGED'),
                          ({**base, 'seo_capabilities_by_env': 'audit,fetch,render,ai_probe'}, 'SEO_KILL_SWITCH_NOT_ENGAGED'),
                          (base, 'STAGED_SCHEMA'),
                          ({**good, 'unrelated_staged_changes': 1}, 'STAGED_MISMATCH')):
            with self.assertRaisesRegex(sr.Refused, code):
                sr.verify('seo_activation', bad, self.run, frozen)

    def test_commission_refuses_deployment_status_as_proof(self):
        ev = {'state': 'COMMISSIONED_CLOSED', 'seed_sha256': sr.SEED_SHA256, 'seed_approved': False,
              'listener_started': False, 'scheduler_started': False, 'deployment_status': 'SUCCESS'}
        with self.assertRaisesRegex(sr.Refused, 'NOT_PROOF'):
            sr.verify('commission', ev, self.run, json.loads(self.plan.read_text()))

    def test_once_only_evidence_required_and_stop_on_fail(self):
        with patch.object(sr, 'open_blockers', lambda name: []):
            self.call('begin', 'baseline', '--run', str(self.run), '--plan', str(self.plan))
            self.assertEqual(sr.record(self.run, 'baseline')['status'], 'UNKNOWN')
            with self.assertRaisesRegex(sr.Refused, 'NO_RETRY'):
                self.call('begin', 'baseline', '--run', str(self.run), '--plan', str(self.plan))
            with self.assertRaisesRegex(sr.Refused, 'EVIDENCE_REQUIRED'):
                self.call('close', 'baseline', '--run', str(self.run), '--plan', str(self.plan), '--result', 'PASS')
            leaky = self.evidence({'token': 'a' * 64})
            with self.assertRaisesRegex(sr.Refused, 'SECRET'):
                self.call('close', 'baseline', '--run', str(self.run), '--plan', str(self.plan), '--result', 'PASS', '--evidence', leaky)
            self.assertEqual(self.call('close', 'baseline', '--run', str(self.run), '--plan', str(self.plan), '--result', 'FAIL'), 2)
            self.assertTrue((self.run / 'STOP').exists())
            with self.assertRaisesRegex(sr.Refused, 'RUN_STOPPED'):
                self.call('begin', 'capacity', '--run', str(self.run), '--plan', str(self.plan))

    def test_order_enforced(self):
        with patch.object(sr, 'open_blockers', lambda name: []):
            with self.assertRaisesRegex(sr.Refused, 'PREVIOUS_STEP_NOT_PASS'):
                self.call('begin', 'capacity', '--run', str(self.run), '--plan', str(self.plan))

    def test_capacity_gates_only_admission(self):
        needs = {s['name']: s['needs'] for s in sr.STEPS}
        self.assertEqual(needs['decisions'], ('baseline',))
        self.assertEqual(needs['capacity'], ('portal',))
        self.assertEqual(needs['admission'], ('capacity',))
        self.assertEqual([n for n, v in needs.items() if 'capacity' in v], ['admission'])
        names = [s['name'] for s in sr.STEPS]
        self.assertEqual(names[-2:], ['capacity', 'admission'])

    def test_baseline_pass_prints_no_ids(self):
        with patch.object(sr, 'open_blockers', lambda name: []):
            self.call('begin', 'baseline', '--run', str(self.run), '--plan', str(self.plan))
            fresh = {**self.baseline, 'captured_at': dt.datetime.now(dt.timezone.utc).isoformat()}  # R10-Q1: after begin
            self.call('close', 'baseline', '--run', str(self.run), '--plan', str(self.plan), '--result', 'PASS', '--evidence', self.evidence(fresh))
        self.assertEqual(sr.record(self.run, 'baseline')['status'], 'PASS')
        ids = [s['service']['id'] for s in self.baseline['services']] + [self.baseline['environment']['project']['id']]
        self.assertFalse(any(i in self.out.getvalue() for i in ids))

    def test_baseline_drift_and_staleness_refuse(self):
        stale = copy.deepcopy(self.baseline); stale['captured_at'] = '2026-01-01T00:00:00+00:00'
        drift = copy.deepcopy(self.baseline); drift['services'][0]['variableNames'].append('NEW_NAME')
        for ev, code in ((stale, 'NOT_FRESH'), (drift, 'BASELINE_DRIFT')):
            with self.subTest(code), self.assertRaisesRegex(sr.Refused, code):
                sr.verify('baseline', ev, self.run, json.loads(self.plan.read_text()))

    def test_writer_step_argv_and_proof(self):
        # Replaced 2026-12-20 (runner v2, Andre approved Q1): earlier steps are recorded through the run's bound hash
        # chain; bare <step>.json PASS files are refused as forged; a writer that exits 0 without a COMPLETE_HOLD
        # writer-state.json closes the step FAIL and writes STOP.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runner2_support import chain_pass, authorized, binding_for, inventory_export
        prior = ['baseline', 'decisions', 'production-branch-repoint', 'merge', 'new-resources', 'closed-configuration']
        # R4-Q1 (Andre, 2026-12-21): the plan is frozen from a baseline on the writer's AUTHORIZED_TARGET and the
        # binding is a valid synthetic binding for that target (the runner checks both before begin).
        wbase = authorized(synthetic_baseline())
        self.plan = Path(self.tmp.name) / 'plan-writer.json'; self.plan.write_text(json.dumps(fp.freeze(json.dumps(wbase), 'ab' * 20)))  # R8-Q1: pinned
        binding = Path(self.tmp.name) / 'binding.json'; binding.write_text(json.dumps(binding_for(wbase)))
        seen = []
        # R14-Q1 (Andre, pending): the runner records UNKNOWN and takes the one-time latch only when the writer's
        # preflight reports READY (on_ready); a writer that never does has begun nothing.
        def fake(args, timeout, on_ready=None):
            seen.append(args); on_ready(0); return type('R', (), {'returncode': 0})()
        def begin(run):
            ev = Path(self.tmp.name) / ('zero-%s.json' % run.name)  # evidence is single-use: distinct bytes per run
            # R14-Q1: the pre-evidence is the inventory export the binding was built from (fresh, nothing staged).
            ev.write_text(json.dumps(inventory_export(json.loads(self.plan.read_text()), json.loads(binding.read_text())))
                          + ' ' * len(run.name))
            return self.call('begin', 'secret-provision', '--run', str(run), '--plan', str(self.plan), '--binding',
                             str(binding), '--evidence', str(ev))
        forged = Path(self.tmp.name) / 'forged'; forged.mkdir(mode=0o700)
        for n in prior:
            sr.write_new(forged / (n + '.json'), {'step': n, 'status': 'PASS'})
        with patch.object(sr, 'open_blockers', lambda name: []), patch.object(sr, 'run_writer_process', side_effect=fake):
            with self.assertRaisesRegex(sr.Refused, 'RUN_DIR_UNEXPECTED_ENTRY'):
                begin(forged)
            self.assertEqual(seen, [])  # forged history never launches the writer
            chain_pass(self.run, self.plan, *prior)
            self.assertEqual(begin(self.run), 2)  # rc 0 without state is not PASS
        self.assertEqual(sr.record(self.run, 'secret-provision')['status'], 'FAIL')
        self.assertTrue((self.run / 'STOP').exists())
        args = seen[0]
        self.assertIn('--apply', args); self.assertEqual(sum(a.startswith('--confirm-') for a in args), 4)
        self.assertIn('--confirm-production-branch-pinned', args)
        self.assertEqual(args[args.index('--state') + 1], str(self.run / 'writer-state.json'))
        # With a COMPLETE_HOLD writer-state the same launch closes PASS. Round 3: evidence single use is keyed by the
        # canonical JSON across runs, so this second sitting uses its own private root (its own evidence registry).
        root2 = Path(self.tmp.name) / 'root2'; root2.mkdir(mode=0o700)
        p2 = patch.object(sr, 'PRIVATE_ROOT', root2); p2.start(); self.addCleanup(p2.stop)
        from runner2_support import MemoryKeyStore
        p3 = patch.object(sr, 'KEYSTORE', MemoryKeyStore()); p3.start(); self.addCleanup(p3.stop)  # R6-Q1: one-time latch
        binding = root2 / 'binding.json'; binding.write_text(json.dumps(binding_for(wbase)))  # R4-Q1 (Andre, 2026-12-21)
        run2 = root2 / 'run2'; run2.mkdir(mode=0o700)
        chain_pass(run2, self.plan, *prior)
        def writer(args, timeout, on_ready=None):
            on_ready(1)
            (run2 / 'writer-state.json').write_text(json.dumps(
                {'status': 'COMPLETE_HOLD', 'completed_names': ['ledger.LEDGER_CALLERS'], 'attempted_name': None}))
            return type('R', (), {'returncode': 0})()
        # R14-Q1: a writer that stops in its preflight (never READY) leaves nothing begun and the latch free.
        def never_ready(args, timeout, on_ready=None):
            return type('R', (), {'returncode': 2})()
        with patch.object(sr, 'open_blockers', lambda name: []), patch.object(sr, 'run_writer_process', side_effect=never_ready):
            with self.assertRaisesRegex(sr.Refused, 'WRITER_PREFLIGHT_NOTHING_BEGUN:2'):
                begin(run2)
        self.assertIsNone(sr.record(run2, 'secret-provision'))
        run = sr.open_run(run2, self.plan)[0]
        self.assertIsNone(run.ks.get_onetime(sr.onetime_id(run, 'secret-provision')))
        with patch.object(sr, 'open_blockers', lambda name: []), patch.object(sr, 'run_writer_process', side_effect=writer):
            self.assertEqual(begin(run2), 0)
        self.assertEqual(sr.record(run2, 'secret-provision')['status'], 'PASS')

    def test_evidence_verifiers(self):
        frozen = json.loads(self.plan.read_text()); now = dt.datetime.now(dt.timezone.utc)
        # Round 3: the exact compliance_commission.py output (both passes, same proposal id) plus the D11 readback.
        passes = [{'existing_store': False, 'proposal_id': 'prop-synthetic-1', 'log_records': 3},
                  {'existing_store': True, 'proposal_id': 'prop-synthetic-1', 'log_records': 4}]
        good_commission = {'state': 'COMMISSIONED_CLOSED', 'seed_sha256': sr.SEED_SHA256, 'log_sha256': 'b' * 64,
                           'seed_approved': False, 'listener_started': False, 'scheduler_started': False,
                           'passes': passes, 'start_command_readback': None}
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runner2_support import chain_begin, chain_pass
        chain_pass(self.run, self.plan)
        chain_begin(self.run, self.plan, 'compliance-commission')  # round 19: the start command is read back after the step's begin
        good_commission['start_command_captured_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
        self.assertTrue(sr.verify('commission', good_commission, self.run, frozen))
        self.assertFalse(sr.SECRETISH.search(sr.DIGEST.sub('', json.dumps(good_commission))))
        for bad in ({**good_commission, 'seed_approved': True}, {**good_commission, 'state': 'DRY_RUN'}, {**good_commission, 'seed_sha256': 'c' * 64}):
            with self.assertRaises(sr.Refused): sr.verify('commission', bad, self.run, frozen)
        tomorrow = dt.datetime.fromtimestamp(sr.first_due_for(now), dt.timezone.utc)  # D12: day after the LA date
        ok = {'cron': '0 11 * * *', 'trigger_launch_enabled': '1', 'first_due_utc_seconds': int(tomorrow.timestamp())}
        # Round 3 (D12): schedule-activation compares to the value recorded at closed-configuration.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runner2_support import chain_pass, chain_begin
        chain_pass(self.run, self.plan, 'closed-configuration',
                   facts={'closed-configuration': {'first_due_utc_seconds': int(tomorrow.timestamp())}})
        chain_begin(self.run, self.plan, 'schedule-activation')  # R17-Q2: the readback is captured after the step's begin
        ok['captured_at'] = dt.datetime.now(dt.timezone.utc).isoformat()  # R17-Q2
        self.assertTrue(sr.verify('schedule', ok, self.run, frozen))
        for bad in ({**ok, 'first_due_utc_seconds': int(tomorrow.timestamp()) - 2 * 86400}, {**ok, 'first_due_utc_seconds': int(tomorrow.timestamp()) + 60}, {**ok, 'cron': '0 2 * * *'}):
            with self.assertRaises(sr.Refused): sr.verify('schedule', bad, self.run, frozen)
        hold = {'measured_at': now.isoformat(), 'stores': {m: {'source_bytes': 10**9, 'one_client_growth_bytes': 1} for m in sr.capacity_report.MEMBERS}}
        with self.assertRaisesRegex(sr.Refused, 'CAPACITY_HOLD'): sr.verify('capacity', hold, self.run, frozen)
        with self.assertRaises(sr.Refused): sr.verify('staged', {'staged_services': ['ledger'], 'unrelated_staged_changes': 1, 'readback_matches_frozen_plan': True}, self.run, frozen)
        with self.assertRaises(sr.Refused): sr.verify('crash', {'deployment_status': 'CRASHED', 'matching_email_received': False}, self.run, frozen)
        with self.assertRaises(sr.Refused): sr.verify('attest', {'result': 'PASS', 'checked': []}, self.run, frozen)

    def test_decisions_step_detects_input_drift(self):
        frozen = json.loads(self.plan.read_text()); frozen['input_sha256']['provision_operator.py'] = '0' * 64
        with patch.object(sr, 'open_blockers', lambda name: []), self.assertRaisesRegex(sr.Refused, 'INPUT_DRIFT'):
            sr.verify('decisions', None, self.run, frozen)

if __name__ == '__main__':
    unittest.main()
