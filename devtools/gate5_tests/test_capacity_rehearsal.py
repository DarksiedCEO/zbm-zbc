"""N24: the arithmetic of devtools/capacity_rehearsal.py and its ties to the code it speaks for. The run itself starts the real services and
needs their requirements; it is started by hand (docs/deploy/gate5-cutover.md), not here."""
import ast
import datetime as dt
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'devtools'))
import capacity_rehearsal as c  # noqa: E402

CAPS = {'compliance': 2097152, 'finance': 524288, 'ledger': 2097152, 'legal': 524288, 'seo': 524288}


def event(**more):
    return {'event_id': 'e1', 'department': 'finance_31', 'event_type': 't', 'actor': 'a', 'subject_id': 's', 'payload_sha256': '0' * 64, 'summary': 'x', **more}


def sizes(*rows):
    return [{'bytes': b, 'files': f} for b, f in rows]


class TiedToTheCode(unittest.TestCase):
    def test_the_file_limit_is_the_one_of_the_backup(self):
        tree = ast.parse((ROOT / 'deploy/docker/maintenance/cold/cold_capture.py').read_text())
        said = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)}
        self.assertEqual(said.get('SOURCE_FILES'), 32)
        asked = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Compare) and 'SOURCE_FILES' in ast.unparse(n)]
        self.assertEqual(asked, ['n > SOURCE_FILES'])
        self.assertEqual(c.FILE_LIMIT, 32)

    def test_a_ledger_line_has_the_fields_of_the_rust_record_in_its_order(self):
        source = (ROOT / 'services/ledger-rust/src/lib.rs').read_text()
        fields = re.findall(r'pub (\w+):', source.split('pub struct EventEntry {')[1].split('}')[0])
        self.assertEqual(fields, ['seq', *c.EVENT_FIELDS, 'recorded_at', 'prev_hash', 'hash'])
        self.assertIn('#[serde(tag = "kind", rename_all = "lowercase")]', source)

    def test_the_length_of_a_line_written_out(self):
        line = ('{"kind":"event","seq":7,"event_id":"e1","department":"finance_31","event_type":"t","actor":"a","subject_id":"s",'
                '"payload_sha256":"' + '0' * 64 + '","summary":"caf\u00e9","recorded_at":"2026-12-24T00:00:00.000000000Z","prev_hash":"' + '0' * 64
                + '","hash":"' + '0' * 64 + '"}\n')
        self.assertEqual(c.line_bytes(event(summary='caf\u00e9'), 7), len(line.encode()))


class WhenALimitIsReached(unittest.TestCase):
    def test_measured_when_the_run_got_there(self):
        self.assertEqual(c.first_at(sizes((10, 1), (20, 1), (30, 1), (40, 1)), 30, 'bytes'), (2, 'measured'))

    def test_projected_from_the_largest_following_client_not_from_the_first(self):
        # the first client adds 100, the next 10 and 20: from 130 by 20 each, 200 is passed by the 4th client after the third
        self.assertEqual(c.first_at(sizes((0, 1), (100, 1), (110, 1), (130, 1)), 200, 'bytes'), (7, 'projected'))

    def test_a_number_that_does_not_grow_never_gets_there(self):
        self.assertEqual(c.first_at(sizes((0, 2), (5, 2), (9, 2)), 32, 'files'), (None, 'does not grow'))

    def summary(self, legal):
        flat = sizes((100, 2), (100, 2), (100, 2), (100, 2))
        return c.summary({**dict.fromkeys(c.STORES, flat), 'legal': legal}, dict.fromkeys(c.STORES, 'measured'),
                         sizes((1000, 2), (2000, 2)), sizes((1000, 3), (3000, 3)), CAPS)

    def test_the_limit_is_the_client_before_half_of_the_nearest_limit(self):
        r = self.summary(sizes((100, 6), (100, 11), (100, 16), (100, 21)))
        self.assertEqual(r['limit'], {'carried_with_margin': 1, 'act_store': 'legal', 'act_reason': 'files',
                                      'backup_refuses_at_client': 6, 'refuses_store': 'legal', 'refuses_reason': 'files'})

    def test_of_two_growing_stores_the_nearer_one_is_named(self):
        grows = {**dict.fromkeys(c.STORES, sizes(*[(100, 2)] * 4)), 'legal': sizes((100, 6), (100, 7), (100, 8), (100, 9)),
                 'seo': sizes((0, 2), (100000, 2), (200000, 2), (300000, 2))}
        r = c.summary(grows, dict.fromkeys(c.STORES, 'measured'), sizes((1000, 2), (2000, 2)), sizes((1000, 3), (3000, 3)), CAPS)
        self.assertEqual((r['limit']['act_store'], r['limit']['carried_with_margin'], r['limit']['refuses_store']), ('seo', 2, 'seo'))

    def test_thirty_two_files_are_carried_and_thirty_three_are_not(self):
        r = self.summary(sizes((1, 30), (1, 31), (1, 32), (1, 33)))
        self.assertEqual(r['stores']['legal']['reach']['files']['backup_refuses_at_client'], 3)

    def test_the_rehearsal_and_the_sitting_say_the_same_of_every_number(self):
        now = dt.datetime.now(dt.timezone.utc)
        for store, cap in (('ledger', CAPS['ledger']), ('legal', CAPS['legal'])):
            for key, limit, field in (('bytes', cap, 'source_bytes'), ('files', c.FILE_LIMIT, 'source_files')):
                for n in (limit // 2 - 1, limit // 2, limit // 2 + 1, limit, limit + 1):
                    stores = {m: {'source_bytes': 1, 'source_files': 1, 'available_bytes': 2 ** 32} for m in c.STORES}
                    stores[store][field] = n
                    sitting = c.report.sitting_report({'measured_at': now.isoformat(), 'stores': stores}, now)['refusal']
                    row = [{'bytes': 1, 'files': 1}, {'bytes': 1, 'files': 1, key: n}, {'bytes': 1, 'files': 1, key: n}]
                    rehearsal = c.summary({**dict.fromkeys(c.STORES, sizes((1, 1), (2, 2), (3, 3))), store: row}, dict.fromkeys(c.STORES, 'measured'),
                                          sizes((1, 1), (2, 2)), sizes((1, 1), (2, 2)), CAPS)['stores'][store]['reach'][key]
                    with self.subTest(store=store, key=key, n=n):
                        self.assertEqual(rehearsal['act_at_client'] == 1, sitting is not None)
                        self.assertEqual(rehearsal['backup_refuses_at_client'] == 1, n > limit)

    def test_it_never_claims_production(self):
        r = self.summary(sizes((100, 6), (100, 11), (100, 16), (100, 21)))
        self.assertEqual((r['kind'], r['production_measured']), ('REHEARSAL', False))
        text = c.shown(r)
        self.assertTrue(text.startswith('REHEARSAL with made-up clients'))
        self.assertIn('switched off in the first sitting (D16)', text)

    def test_the_scheduler_alone_by_the_year(self):
        # one run writes 1000 bytes in Compliance and 2000 in the ledger; four runs a day
        r = self.summary(sizes((100, 6), (100, 11), (100, 16), (100, 21)))['scheduler_alone']
        self.assertEqual((r['compliance_store_bytes_per_year'], r['ledger_bytes_per_year']), (1460000, 2920000))
        self.assertEqual(r['days_until_backup_refuses'], {'compliance': 524, 'ledger': 262})


PROGRAM = '''#!%s -B
import http.server, json, os
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, body):
        raw = json.dumps(body).encode()
        self.send_response(200 if self.headers["Authorization"] == "Bearer " + os.environ["LEDGER_SERVICE_TOKEN"] else 401)
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_POST(self):
        with open(os.environ["LEDGER_LOG_PATH"], "ab") as f: f.write(self.rfile.read(int(self.headers["Content-Length"])) + b"\\n")
        self.answer({})
    def do_GET(self): self.answer({"valid": VALID, "path": self.path})
s = http.server.HTTPServer((os.environ["LEDGER_BIND_ADDR"], int(os.environ["LEDGER_PORT"])), H)
open(os.environ["LEDGER_PORT_FILE"], "w").write(str(s.server_port)); s.serve_forever()
'''


class WithALedgerProgram(unittest.TestCase):
    """How LEDGER_BIN is driven, with a stand-in program; the real one is not built on every machine."""
    def drive(self, valid):
        with tempfile.TemporaryDirectory() as d:
            program = Path(d, 'server')
            program.write_text((PROGRAM % sys.executable).replace('VALID', valid))
            program.chmod(0o700)
            return c.real_ledger([[event()], [], [event(event_id='e2'), event(event_id='e3')]], Path(d), str(program))

    def test_the_size_after_every_stage_is_the_programs_own_file(self):
        one = len(json.dumps(event())) + 1
        self.assertEqual(self.drive('True'), [{'bytes': one, 'files': 1}, {'bytes': one, 'files': 1}, {'bytes': 3 * one, 'files': 1}])

    def test_a_ledger_that_does_not_verify_gives_no_numbers(self):
        with self.assertRaisesRegex(RuntimeError, 'does not verify'):
            self.drive('False')


class Budget(unittest.TestCase):
    def result(self, day=0, over=()):
        stores = {s: {'following_client_bytes': {'most': b['bytes']}, 'following_client_files': b['files'], 'first_client_bytes': b['bytes'],
                      'first_client_files': b['files'], 'before_any_client': dict(c.EMPTY_BUDGET[s])} for s, b in c.CLIENT_BUDGET.items()}
        for (s, field), more in dict(over).items():
            *way, last = field.split('.')
            row = stores[s][way[0]] if way else stores[s]
            row[last] += more
        return {'stores': stores, 'scheduler_alone': {k + '_per_year': (c.DAY_BUDGET[s] + day) * 365 for s, k in (
            ('ledger', 'ledger_bytes'), ('compliance', 'compliance_store_bytes'))}}

    def test_exactly_the_budget_is_in_it(self):
        self.assertEqual(c.over_budget(self.result()), [])

    def test_one_byte_or_one_file_more_is_named_with_its_store(self):
        for s in ('ledger', 'legal', 'compliance', 'finance', 'seo'):
            for field, words in (('following_client_bytes.most', 'one more client'), ('following_client_files', 'one more client'), ('first_client_bytes', 'the first client'),
                                 ('first_client_files', 'the first client'), ('before_any_client.bytes', 'without a client'), ('before_any_client.files', 'without a client')):
                with self.subTest(store=s, field=field):
                    (said,) = c.over_budget(self.result(over={(s, field): 1}))
                    self.assertTrue(said.startswith(s + ': ') and words in said and ('files' in said) == ('files' in field), said)

    def test_one_byte_more_a_day_without_clients(self):
        self.assertEqual([x.split(':')[0] for x in c.over_budget(self.result(day=1))], ['ledger', 'compliance'])


class ALifeWithTheAuditDesk(unittest.TestCase):
    def life(self, quiet, cap=10 ** 9):
        line = c.weight([event()])
        asks = {'stages': {'draft': {'times': 1, 'events': [event()]}, 'ask: page open, not paid': {'times': 2, 'events': []},
                           'ask: paid': {'times': 2, 'events': [event()] * 6}}}
        beat = event(summary='beat #1')
        desk = {'idle_days': 2, 'idle_events': [beat, beat], 'days': [{'events': [beat, event()]}, {'events': [beat]}], 'asked': {'0': {'PAYMENT': 5, 'AUDIT': 1}, '1': {'DELIVERED': 10}}}
        return line, c.life(asks, desk, 100.0, 50, 1000, cap, quiet)

    def test_questions_cost_by_state_and_only_while_they_write(self):
        line, loud = self.life(False)
        _, still = self.life(True)
        self.assertEqual((loud['of_which_questions'], still['of_which_questions']), (3 * line + 30 * line, 0))
        self.assertEqual(loud['one_client_bytes_in_all'] - still['one_client_bytes_in_all'], 33 * line)
        self.assertEqual(still['one_client_bytes_in_all'], 2 * line + 50)  # the job, the invoice, the other departments' part

    def test_the_company_writes_without_any_client(self):
        _, r = self.life(True, cap=1000 + 10 * (100 + c.weight([event(summary='beat #1')])))
        self.assertEqual(r['days_until_backup_refuses']['0'], 11)  # after ten days it is exactly the limit, and that is still carried
        self.assertLess(r['days_until_backup_refuses']['50'], 10)


if __name__ == '__main__':
    unittest.main()
