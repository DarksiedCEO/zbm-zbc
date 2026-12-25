"""N24: the daily look at the five stores, its alerts, and that it never touches a backup or a client. Synthetic numbers and senders only."""
import _runtime_path  # noqa: F401
import ast
import json
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import capacity_watch as c
from observer_control import Control
from owner_wire import MEMBERS, Refused
from resend_receipts import ResendTransportProfile

DAY = 86400
START = 1_800_000_000
EMPTY = {'ledger': (39384, 3), 'legal': (64527, 6), 'compliance': (238212, 2), 'finance': (92882, 2), 'seo': (1977, 2)}
PROFILE = ResendTransportProfile('zbm-backup-alert', '1', 'ZBM <alerts@zbestmedia.com>')


class Owner:
    def __init__(self, member, size, files):
        self.member, self.size, self.files, self.free, self.up, self.asked = member, size, files, 4 * 2 ** 30, True, []

    def call(self, path, body):
        self.asked.append((path, body))
        if not self.up:
            raise Refused('control outcome unavailable')
        return {'member': self.member, 'capacity': {'source_bytes': self.size, 'source_files': self.files, 'available_bytes': self.free, 'available_inodes': 9}}


class Base(unittest.TestCase):
    def setUp(self):
        quick = patch('os.fsync')  # no test here is about a crash of the machine
        quick.start()
        self.addCleanup(quick.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now, self.sent, self.outcome = START, [], 'accepted'
        self.owners = {m: Owner(m, *EMPTY[m]) for m in MEMBERS}
        self.watch = self.start()

    def start(self):
        return c.Watch(self.tmp.name, 'a' * 64, PROFILE, self.send, clients=self.owners, clock=lambda: self.now)

    def send(self, request, now):
        body = json.loads(request.body)
        self.sent.append((body['to'][0], re.search(r'phase: (.*)', body['text'])[1], body['subject'], self.now))
        return {'outcome': self.outcome, 'provider_message_id': 'm1'} if self.outcome == 'accepted' else {'outcome': self.outcome}

    def go(self, seconds, step=600, each=lambda: None):
        for _ in range(seconds // step):
            self.now += step
            each()
            self.watch.tick()

    def phases(self, to='andre@zbestmedia.com'):
        return [p for t, p, _, _ in self.sent if t == to]


class Measuring(Base):
    def test_once_a_day_each_owner_read_only(self):
        self.go(3 * DAY)
        for o in self.owners.values():
            self.assertEqual(o.asked, [('/status', {'member': o.member, 'boot': 'discover', 'inspect': 'capacity'})] * 3)
        self.assertEqual(self.sent, [])  # an empty company that does not grow is no news

    def test_an_owner_that_does_not_answer_is_asked_again_every_ten_minutes(self):
        self.owners['seo'].up = False
        self.go(3600, 60)
        self.assertEqual((len(self.owners['seo'].asked), len(self.owners['legal'].asked)), (6, 1))

    def test_the_history_is_bounded_and_survives_a_restart(self):
        self.go(100 * DAY, DAY)
        self.watch = self.start()
        self.assertEqual([len(r) for r in self.watch.state['rows'].values()], [60] * 5)

    def test_a_state_that_cannot_be_read_is_put_aside_not_fatal(self):
        self.go(DAY, DAY)
        for raw in ('{"version": 1', '{}', '[]'):
            Path(self.tmp.name, 'capacity-watch.json').write_text(raw)
            self.assertEqual(self.start().state['rows']['legal'], [])
        self.assertTrue(Path(self.tmp.name, 'capacity-watch.unreadable').exists())

    def test_a_clock_that_went_back_does_not_stop_the_measuring(self):
        self.go(DAY, DAY)
        self.now -= 30 * DAY
        self.go(DAY, DAY)
        self.assertEqual([r['at'] for r in self.watch.state['rows']['seo']], [self.now])


class Alerts(Base):
    def test_no_measurement_for_36_hours_is_an_alert_of_its_own_and_ends_by_itself(self):
        self.owners['seo'].up = False
        self.go(36 * 3600 - 600)
        self.assertEqual(self.phases(), [])
        self.go(1200)
        self.assertEqual(self.phases(), ['measurement.URGENT.seo.not-measured-for-36-hours'])
        self.assertEqual({t for t, *_ in self.sent}, {'andre@zbestmedia.com', 'hello@zbestmedia.com'})
        self.owners['seo'].up = True
        self.go(DAY)
        self.assertEqual((self.phases()[1:], self.watch.state['alerts']), ([], {}))

    def test_half_is_early_eighty_percent_is_urgent_above_the_limit_is_full(self):
        for files, level in ((15, 'NONE'), (16, 'EARLY'), (25, 'EARLY'), (26, 'URGENT'), (32, 'URGENT'), (33, 'FULL')):
            x = c.nearest(c.judged('legal', [{'at': START, 'source_bytes': 1, 'source_files': files, 'available_bytes': 2 ** 32}]))
            self.assertEqual((x['level'], x['days_left']), (level, None), files)

    def test_the_pace_alone_warns_six_weeks_and_two_weeks_before(self):
        def days(left):  # after ten days at 10,000 bytes a day, so much is left
            used = 2097152 - left * 10000
            rows = [{'at': START + d * DAY, 'source_bytes': used - (10 - d) * 10000, 'source_files': 3, 'available_bytes': 2 ** 32} for d in (0, 10)]
            return next(x for x in c.judged('ledger', rows) if x['what'] == 'bytes')
        self.assertEqual([(d, days(d)['days_left'], days(d)['level'] == 'URGENT') for d in (15, 14)], [(15, 15, True), (14, 14, True)])  # above 80 % too
        early = [{'at': START + d * DAY, 'source_bytes': 1000 + d * 48000, 'source_files': 3, 'available_bytes': 2 ** 32} for d in (0, 1)]
        self.assertEqual([(x['days_left'], x['level']) for x in c.judged('ledger', early)][0], (42, 'EARLY'))
        early[1]['source_bytes'] = 1000 + 47000
        self.assertEqual([(x['days_left'], x['level']) for x in c.judged('ledger', early)][0], (43, 'NONE'))
        early[1]['source_bytes'] = 1000 + 139000
        self.assertEqual([(x['days_left'], x['level']) for x in c.judged('ledger', early)][0], (14, 'URGENT'))

    def test_a_jump_of_the_last_week_counts_not_the_calm_average(self):
        rows = [{'at': START + d * DAY, 'source_bytes': 1000 + max(0, d - 50) * 90000, 'source_files': 3, 'available_bytes': 2 ** 32} for d in range(58)]
        self.assertEqual(c.judged('ledger', rows)[0]['days_left'], 16)

    def test_free_space_below_one_backup_is_full_and_falling_space_warns(self):
        need = 12582912
        row = {'at': START, 'source_bytes': 1, 'source_files': 1}
        self.assertEqual(c.nearest(c.judged('ledger', [{**row, 'available_bytes': need - 1}]))['level'], 'FULL')
        self.assertEqual(c.nearest(c.judged('ledger', [{**row, 'available_bytes': need}]))['level'], 'NONE')
        falling = [{**row, 'available_bytes': need + 11 * 2 ** 20}, {**row, 'at': START + DAY, 'available_bytes': need + 10 * 2 ** 20}]
        self.assertEqual((c.judged('ledger', falling)[2]['days_left'], c.judged('ledger', falling)[2]['level']), (10, 'URGENT'))

    def test_early_repeats_weekly_urgent_daily_until_seen_and_worse_is_told_again(self):
        legal = self.owners['legal']
        legal.files = 16
        self.go(DAY + 3600)
        self.assertEqual(self.phases(), ['storage.EARLY.legal.files-16-of-32.days-left-not-known'])
        self.go(6 * DAY - 7200)
        self.assertEqual(len(self.phases()), 1)
        self.go(DAY)
        self.assertEqual(len(self.phases()), 2)
        self.assertEqual(self.watch.seen(), {'seen': ['storage:legal']})
        self.go(30 * DAY, 3600)
        self.assertEqual(len(self.phases()), 2)
        legal.files = 27
        self.go(3 * DAY + 3600)
        self.assertEqual([p.split('.')[1] for p in self.phases()[2:]], ['URGENT'] * len(self.phases()[2:]))
        self.assertIn(len(self.phases()[2:]), (3, 4))
        self.watch.seen()
        n = len(self.sent)
        self.go(5 * DAY, 3600)
        self.assertEqual(len(self.sent), n)
        legal.files = 33
        self.go(DAY + 3600)
        self.assertEqual(self.phases()[-1].split('.')[1], 'FULL')

    def test_worse_is_told_at_once_not_at_the_next_repeat(self):
        self.owners['legal'].files = 16
        self.go(DAY)
        self.owners['legal'].files = 27
        self.go(1200)
        self.assertEqual([p.split('.')[1] for p in self.phases()], ['EARLY', 'URGENT'])

    def test_seen_covers_what_is_less_bad_and_not_a_new_rise(self):
        for files, mails in ((27, 1), (20, 1), (27, 2)):
            self.owners['legal'].files = files
            self.go(DAY)
            self.assertEqual(len(self.phases()), mails, files)
            self.watch.seen()

    def test_a_newer_word_replaces_one_that_waits(self):
        self.owners['legal'].files = 33
        self.watch.dispatch = lambda now: None
        self.go(5 * DAY, 3600)
        self.assertEqual([m['key'] for m in self.watch.state['mails']], ['storage:legal'])
        self.assertGreater(self.watch.state['alerts']['storage:legal']['due'], self.now)

    def test_over_and_back_again_is_told_again(self):
        legal = self.owners['legal']
        legal.files = 16
        self.go(DAY)
        self.watch.seen()
        legal.files = 6
        self.go(2 * DAY)
        self.assertEqual(self.watch.state['alerts'], {})
        legal.files = 16
        self.go(2 * DAY)
        self.assertGreaterEqual(len(self.phases()), 2)

    def test_a_mail_nobody_took_is_tried_three_times_and_written_again_an_hour_later(self):
        self.owners['legal'].files, self.outcome = 33, 'failed'
        self.go(3000)
        self.assertEqual(len(self.phases()), 3)
        self.outcome = 'accepted'
        self.go(7200)
        self.assertEqual(len(self.phases()), 4)

    def test_a_restart_does_not_send_a_mail_twice(self):
        self.owners['legal'].files = 33
        self.go(1200)
        n = len(self.sent)
        self.watch = self.start()
        self.go(3600)
        self.assertEqual((n, len(self.sent)), (2, 2))

    def test_the_outbox_stays_small_when_no_mail_goes_out_for_weeks(self):
        def everything():
            for o in self.owners.values():
                o.files = 40
        self.outcome = 'failed'
        self.go(25 * DAY, DAY // 2, everything)
        self.assertLessEqual(len(self.watch.state['mails']), 10)
        self.assertLessEqual(len(list(Path(self.tmp.name, 'capacity-outbox').iterdir())), 10)
        self.assertLess(sum(p.stat().st_size for p in Path(self.tmp.name).rglob('*') if p.is_file()), 2 ** 20)


class Reading(Base):
    def test_what_the_operator_reads(self):
        self.go(2 * DAY, DAY, lambda: setattr(self.owners['seo'], 'size', self.owners['seo'].size + 32000))
        s = self.watch.status(4)['stores']['seo']
        self.assertEqual((s['source_bytes'], s['growth_since_last'], s['growth'], s['growth_per_client'], s['first_limit'], s['days_left'], s['level']),
                         (65977, 32000, 32000, 8000, 'bytes', 14, 'URGENT'))
        self.assertEqual(self.watch.status()['stores']['seo']['growth_per_client'], 'NOT_KNOWN')
        self.assertEqual(self.watch.status()['stores']['legal']['days_left'], 'NOT_KNOWN')
        self.assertLess(len(json.dumps(self.watch.status(4))), 32768)

    def test_before_the_first_measurement(self):
        self.assertEqual(self.watch.status()['stores'], dict.fromkeys(MEMBERS, 'NOT_MEASURED_YET'))

    def test_only_through_the_observer_and_only_two_requests(self):
        control = Control(Path(self.tmp.name, 'monitor.sqlite'), 'a' * 64, first_due=2000000000, cadence=DAY, grace=900)
        self.addCleanup(control.close)
        for path, body in (('/status', {'kind': 'capacity_status', 'clients': None}), ('/submit', {'action': 'capacity-seen'})):
            with self.assertRaises(Refused):
                control.dispatch(path, body)
        control.capacity = self.watch
        self.assertEqual(set(control.dispatch('/status', {'kind': 'capacity_status', 'clients': 3})), {'stores', 'alerts'})
        self.assertEqual(control.dispatch('/submit', {'action': 'capacity-seen'}), {'seen': []})
        for path, body in (('/submit', {'kind': 'capacity_status', 'clients': None}), ('/status', {'action': 'capacity-seen'}),
                           ('/status', {'kind': 'capacity_status'}), ('/status', {'kind': 'capacity_status', 'clients': 0}), ('/submit', {'action': 'capacity-seen', 'x': 1})):
            with self.assertRaises(Refused):
                control.dispatch(path, body)
        with self.assertRaises(Refused):
            self.watch.answer('/status', {'kind': 'monitor_status', 'clients': None})
        self.assertEqual(control.dispatch('/status', {'kind': 'monitor_status'})['current'], None)


class NeverInTheWay(Base):
    def test_its_alerts_never_enter_the_table_that_can_stop_a_backup(self):
        control = Control(Path(self.tmp.name, 'monitor.sqlite'), 'a' * 64, first_due=2000000000, cadence=DAY, grace=900)
        self.addCleanup(control.close)
        control.capacity = self.watch
        self.owners['legal'].files = 40
        self.go(70 * DAY, DAY // 2)
        self.assertGreater(len(self.sent), 64)
        with control.store() as s:
            self.assertEqual(s.pending(include_terminal=True), [])

    def test_an_error_nobody_expected_does_not_end_the_thread(self):
        class Stop:
            waits = []

            def wait(self, seconds):
                self.waits.append(seconds)
                return len(self.waits) > 5
        self.watch.tick = lambda: 1 / 0
        with tempfile.TemporaryFile('w+') as out:
            real, sys.stdout = sys.stdout, out
            try:
                self.watch.run(Stop())
            finally:
                sys.stdout = real
            out.seek(0)
            self.assertEqual(out.read(), 'CAPACITY_WATCH_FAILED ZeroDivisionError\n' * 3)

    def test_a_watch_that_cannot_start_leaves_the_observer_alone(self):
        import admin_entrypoint
        for env in ({'BACKUP_CAPACITY_POLICY': 'nonsense'}, {}):
            sender = type('S', (), {'profile': PROFILE})()
            root = Path(self.tmp.name) if env else Path(self.tmp.name, 'gone')
            stop = threading.Event()
            stop.set()
            got = admin_entrypoint.capacity_watch(env, root, 'short' if not env else 'a' * 64, sender, stop)
            self.assertIsNone(got)

    def test_the_operators_command(self):
        from admin_entrypoint import Refused as No, configuration
        env = {'BACKUP_LAUNCH_ENABLED': '1', 'BACKUP_COORD_TOKEN': 'a' * 64}
        self.assertEqual([configuration(env, a)['capacity'] for a in (['capacity', 'status'], ['capacity', 'status', '12'], ['capacity', 'seen'])],
                         [['status'], ['status', '12'], ['seen']])
        for a in (['capacity'], ['capacity', 'status', '0'], ['capacity', 'status', 'x'], ['capacity', 'seen', '1'], ['capacity', 'status', '1', '2'], ['observer', 'x']):
            with self.assertRaises(No):
                configuration(env, a)

    def test_the_file_limit_and_the_reserve_are_the_backups(self):
        cold = _runtime_path.RUNTIME
        limits = [n.comparators[0].value for n in ast.walk(ast.parse((cold / 'cold_capture.py').read_text())) if isinstance(n, ast.Compare) and ast.unparse(n.left) == 'len(files)']
        self.assertEqual((limits, c.SOURCE_FILES), ([32], 32))
        approved = json.loads((_runtime_path.REPOSITORY / 'deploy/gate5/capacity_profile.json').read_text())
        self.assertEqual(c.APPROVED, approved['policy']['sources'])
        self.assertEqual({m: c.limits_of(m) for m in MEMBERS}, approved['capture_limits'])
        import quota_capture
        self.assertEqual(c.BACKUP_RESERVE, quota_capture.RESERVE)


if __name__ == '__main__':
    unittest.main()
