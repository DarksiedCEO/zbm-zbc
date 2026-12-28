"""A recovery for any number of payments (ADR 0062): Finance's books against Stripe's own list of movements. Made-up companies of every size and age, and histories by chance.
The books of the real Finance are judged in test_every_day_of_a_business.py; here its keys are read in its own code."""
import ast
import hashlib
import json
import random
import re
import sys
import unittest
from datetime import datetime, timezone

import _runtime_path  # noqa: F401
import recovery_books as r

DAY = 86400
START = 1790960400


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class Company:
    """Books in Finance's form and the Stripe account beside them. ``book=False``: it happened at Stripe after the backup."""

    def __init__(self, clients=0, days_apart=0):
        self.lines, self.events, self.previous, self.epoch, self.heads, self.n = [], [], '0' * 64, None, {}, 0
        self.txns, self.charges, self.refunds, self.disputes, self.at = {}, {}, {}, {}, START
        self.other_money = 0
        for n in range(clients):
            self.pay(f'c{n}')
            self.at += days_apart * DAY

    # ---- Finance
    def event(self, eid, kind, subject, payload):
        self.events.append({'kind': 'event', 'event_id': eid, 'department': 'finance', 'event_type': kind, 'subject_id': subject, 'payload_sha256': r.digest(payload)})

    def write(self, kind, ops, evidence=()):
        line = {'seq': len(self.lines) + 1, 'kind': kind, 'at': iso(self.at), 'data': {'ops': ops, 'evidence': list(evidence)}, 'prev_line_sha256': self.previous}
        line['record_sha256'] = r.digest(line)
        raw = r.canonical(line)
        self.previous = hashlib.sha256(raw).hexdigest()
        self.epoch = self.epoch or self.previous[:16]
        seq = len(self.lines) + 1
        self.event(f'fin-log-{self.epoch}-{seq}-{self.previous[:40]}', 'local_log_appended', 'fin-log', {'epoch': self.epoch, 'seq': seq, 'line_sha256': self.previous, 'kind': kind})
        self.lines.append(raw)

    def book(self, key, cents, other='1100', memo=None, entity='zbm', reverses=None):
        """Moves ``cents`` on Stripe's balance."""
        self.n += 1
        money = f'{abs(cents) // 100}.{abs(cents) % 100:02d}'
        sides = [('1060', None), (other, 'client:x' if other == '1100' else None)]
        lines = [{'account': a, 'subledger': s, 'debit': money if (cents > 0) == (n == 0) else '0.00', 'credit': '0.00' if (cents > 0) == (n == 0) else money} for n, (a, s) in enumerate(sides)]
        e = {'entry_id': f'je-{self.n}', 'entity': entity, 'lines': lines, 'memo_code': memo or key.split('|')[0], 'source': {'kind': 'receipt', 'id': key, 'on': '2026-10-02'},
             'idempotency_key': key, 'reverses_entry_id': reverses, 'approval_ref': None, 'prev_entry_sha256': self.heads.get(entity), 'ledger_event_id': f'le-{self.n}'}
        e['entry_sha256'] = self.heads[entity] = r.digest(e)
        seq = len(self.lines) + 1
        says = {'entry_id': e['entry_id'], 'entity': entity, 'flow': e['memo_code'], 'total': money, 'content_sha256': r.digest({k: e[k] for k in r.CONTENT}), 'lines': 2,
                'source_kind': 'receipt', 'source_id': key, 'rk': f'rk-{self.n}', 'seq': seq}
        self.event(e['ledger_event_id'], 'journal_entry_posted', e['entry_id'], says)
        self.write('journal', [['journal', e]], [{'event_id': e['ledger_event_id'], 'event_type': 'journal_entry_posted', 'rk': f'rk-{self.n}', 'payload_sha256': r.digest(says)}])
        return e['entry_id']

    def put(self, coll, key, **rec):
        self.write('put', [['put', {'coll': coll, 'id': key, 'rec': rec}]])

    # ---- what happens at Stripe, and in the books if Finance heard of it
    def txn(self, amount, fee, source, kind):
        tid = f'txn_{len(self.txns) + 1}'
        self.txns[tid] = {'id': tid, 'amount': amount, 'fee': fee, 'net': amount - fee, 'currency': 'usd', 'source': source, 'type': kind, 'created': self.at}
        return tid

    def pay(self, name, cents=150000, fee=500, book=True):
        tid = self.txn(cents, fee, 'ch_' + name, 'charge')
        self.charges['ch_' + name] = {'id': 'ch_' + name, 'payment_intent': 'pi_' + name, 'amount': cents, 'status': 'succeeded', 'balance_transaction': tid,
                                      'failure_balance_transaction': None, 'livemode': False, 'created': self.at}
        if book:
            self.put('invoices', 'inv_' + name, legal_ref={'acceptance_id': 'acc_' + name})
            self.put('receipts', 'rct_' + name, invoice_id='inv_' + name)
            self.book('F13|pi_' + name, cents)
            self.book('F13f|pi_' + name, -fee, '5020')

    def refund(self, name, cents, book=True):
        rid = f're_{len(self.refunds) + 1}'
        tid = self.txn(-cents, 0, rid, 'refund')
        self.refunds[rid] = {'id': rid, 'payment_intent': 'pi_' + name, 'balance_transaction': tid, 'failure_balance_transaction': None, 'status': 'succeeded', 'created': self.at}
        if book:
            self.book('F7r|' + tid, -cents)
        return rid

    def dispute(self, name, cents, status='needs_response', book=True):
        did = 'du_' + name
        tid = self.txn(-cents, 1500, did, 'adjustment')
        self.disputes[did] = {'id': did, 'payment_intent': 'pi_' + name, 'status': status, 'balance_transactions': [self.txns[tid]], 'created': self.at}
        if book:
            self.book('F7|' + tid, -cents, '1300')
            self.book('F7f|' + tid, -1500, '5030')
            self.put('stripe_disputes', did, status=status, finalized=False)

    def payout(self, cents, book=True):
        self.txn(-cents, 0, 'po_1', 'payout')
        if book:
            self.book('F13p|po_1', -cents, '1010')

    def answer(self, path, q):
        if path == '/v1/account':
            return {'id': 'acct_x'}
        if path == '/v1/balance':
            net = sum(t['net'] for t in self.txns.values())
            return {'livemode': False, 'available': [{'amount': 0, 'currency': 'usd'}], 'pending': [{'amount': net, 'currency': 'usd'}, {'amount': self.other_money, 'currency': 'eur'}]}
        rows = list(reversed({'/v1/balance_transactions': self.txns, '/v1/charges': self.charges, '/v1/refunds': self.refunds, '/v1/disputes': self.disputes}[path].values()))
        at = next((n + 1 for n, x in enumerate(rows) if x['id'] == q.get('starting_after')), 0)
        return {'object': 'list', 'data': rows[at:at + int(q['limit'])], 'has_more': at + int(q['limit']) < len(rows)}

    def call(self, method, path, query=None):
        assert method == 'GET', method  # nothing is ever changed at Stripe
        return 'ok', 200, self.answer(path, dict(query))

    def books(self):
        return r.Books(b''.join(x + b'\n' for x in self.lines), self.events)

    def stripe(self, live=False, account='acct_x'):
        return r.Stripe(self.call, account, live, sleep=lambda _: None)

    def report(self, accepted=None):
        return r.compare(self.books(), self.stripe(), 'acct_x', False, self.at, accepted)


class Any(unittest.TestCase):
    def refuses(self, why, act):
        with self.assertRaisesRegex(r.Refused, why) as caught:
            act()
        return caught.exception


class ManyPayments(Any):
    def test_one_two_and_fifty_clients_of_every_age(self):
        for clients in (1, 2, 50, 130):  # 130: more movements than one page
            for days in (0, 30, 90):
                with self.subTest(clients=clients, days=days):
                    x = Company(clients, days_apart=days / clients)
                    x.refund('c0', 20000)
                    x.dispute(f'c{clients - 1}', 30000)
                    x.payout(1000)
                    got = x.report()
                    self.assertEqual((got['missing'], got['disagree'], got['stands']['open_disputes']), ([], [], [f'du_c{clients - 1}']))
                    self.assertEqual(got['stripe_balance_cents'], clients * 149500 - 20000 - 31500 - 1000)
                    self.assertEqual(got['booked_balance_cents'], got['stripe_balance_cents'])
                    x.at += 5 * 3600  # the backup was made; then:
                    x.pay('late', book=False)
                    x.refund('c0', 10000, book=False)
                    got = x.report()
                    self.assertEqual([(m['type'], m['cents'], m['payment']) for m in got['missing']],
                                     [('charge', 150000, 'pi_late'), ('fee of charge', -500, 'pi_late'), ('refund', -10000, 'pi_c0')])
                    self.assertEqual(got['stripe_balance_cents'] - got['booked_balance_cents'], 139500)

    def test_an_empty_business(self):
        x = Company()
        x.write('lease', [])
        got = x.report()
        self.assertEqual((got['missing'], got['disagree'], got['stripe_lines'], got['stripe_balance_cents']), ([], [], 0, 0))

    def test_the_order_of_booking_does_not_matter(self):
        x = Company(2)
        x.pay('late', book=False)
        rid = x.refund('late', 5000, book=False)
        x.book('F7r|' + x.refunds[rid]['balance_transaction'], -5000)
        self.assertEqual([m['type'] for m in x.report()['missing']], ['charge', 'fee of charge'])
        x.book('F13f|pi_late', -500, '5020')
        x.book('F13|pi_late', 150000)
        self.assertEqual(x.report()['missing'], [])

    def test_a_refund_that_came_back_a_failed_debit_and_a_won_dispute(self):
        x = Company(3)
        rid = x.refund('c0', 5000)
        x.refunds[rid]['failure_balance_transaction'] = x.txn(5000, 0, rid, 'refund_failure')
        x.charges['ch_c1'].update(status='failed', failure_balance_transaction=x.txn(-150000, 400, 'ch_c1', 'payment_failure_refund'))
        x.dispute('c2', 30000)
        self.assertEqual([m['cents'] for m in x.report()['missing']], [5000, -150000, -400])
        x.book('F7r|' + x.refunds[rid]['failure_balance_transaction'], 5000)
        failed = x.charges['ch_c1']['failure_balance_transaction']
        x.book('F13x|pi_c1', -150000)
        x.book('F13xf|pi_c1', -400, '5020')
        self.assertEqual(x.report()['missing'], [])
        x.disputes['du_c2']['balance_transactions'].append(x.txn(30000, -1500, 'du_c2', 'adjustment'))
        x.disputes['du_c2']['status'] = 'won'
        self.assertEqual([m['cents'] for m in x.report()['missing']], [30000, 1500])

    def test_a_dispute_whose_state_moved_without_money_is_missing_too(self):
        x = Company(1)
        x.dispute('c0', 30000)
        x.disputes['du_c0']['status'] = 'lost'
        self.assertEqual([(m['type'], m['id'], m['state']) for m in x.report()['missing']], [('dispute', 'du_c0', 'lost')])

    def test_a_new_dispute_before_any_money_moved(self):
        x = Company(1)
        x.disputes['du_n'] = {'id': 'du_n', 'payment_intent': 'pi_c0', 'status': 'warning_needs_response', 'balance_transactions': [], 'created': x.at}
        self.assertEqual([m['id'] for m in x.report()['missing']], ['du_n'])

    def test_a_bank_debit_on_its_way_is_told_and_is_not_missing(self):
        x = Company(1)
        x.charges['ch_w'] = {**x.charges['ch_c0'], 'id': 'ch_w', 'payment_intent': 'pi_w', 'status': 'pending', 'balance_transaction': None}
        got = x.report()
        self.assertEqual((got['missing'], [w['payment'] for w in got['on_its_way']]), ([], ['pi_w']))

    def test_a_payout_taken_back(self):
        x = Company(1)
        x.payout(1000)
        x.txn(1000, 0, 'po_1', 'payout_failure')
        self.assertEqual([(m['type'], m['cents']) for m in x.report()['missing']], [('payout_failure', 1000)])
        x.book('F13q|po_1', 1000, '1010')
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_a_fee_of_no_payment_that_andre_booked(self):
        x = Company(1)
        x.txn(-200, 0, None, 'stripe_fee')
        self.assertEqual([(m['type'], m['cents']) for m in x.report()['missing']], [('stripe_fee', -200)])
        x.book('corr|1', -200, '5020', memo='correction')
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_what_stands_is_counted(self):
        x = Company(2)
        x.put('invoices', 'inv_c0', held_compliance={'why': 'x'}, legal_ref=None)
        x.put('receipts', 'rct_h', held_compliance={'why': 'x'})
        x.put('breaks', 'b1', status='open')
        x.put('breaks', 'b2', status='resolved')
        x.put('stripe_events', 'evt_1', status='unread')
        stands = x.report()['stands']
        self.assertEqual(stands, {'held_invoices': ['inv_c0'], 'held_receipts': ['rct_h'], 'open_disputes': [], 'open_breaks': 1, 'unread_events': ['evt_1'], 'begun_and_never_booked': 0})
        self.assertEqual(x.books().acceptances(), {'inv_c1': {'acceptance_id': 'acc_c1'}})

    def test_the_gap_begins_with_the_last_line_before_the_start(self):
        x = Company(1)
        said = iso(x.at)
        x.at += 80 * DAY
        x.write('lease', [['lease', {}]])
        x.write('reconcile', [['reconcile', {}]])
        self.assertEqual(x.books().until, said)


    def test_more_than_a_report_holds(self):
        x = Company(1)
        for n in range(r.LISTED // 2 + 1):
            x.pay(f'l{n}', book=False)
        self.refuses('more is missing', x.report)


class AsFinanceDoesIt:
    """Finance of today: refunds by their running total, in the order in which it hears of them, each total booked once and never again (R40-REV-1)."""

    def __init__(self, x, name):
        self.x, self.name, self.total, self.keys = x, name, 0, set()

    def hears(self):
        """It reads how much of the charge is given back at this moment."""
        at = sum(-self.x.txns[t]['amount'] for f in self.x.refunds.values() if f['payment_intent'] == 'pi_' + self.name for t in (f['balance_transaction'], f['failure_balance_transaction']) if t)
        if at != self.total:
            key = f"F7r{'r' if at < self.total else ''}|pi_{self.name}|{at // 100}.{at % 100:02d}"
            if key not in self.keys:
                self.keys.add(key)
                self.x.book(key, self.total - at)
            self.total = at


class RunningTotals(Any):
    def fails(self, x, rid):
        f = x.refunds[rid]
        f['failure_balance_transaction'] = x.txn(-x.txns[f['balance_transaction']]['amount'], 0, rid, 'refund_failure')

    def test_a_refund_that_failed_and_was_made_again(self):
        """R40-REV-1. Finance never books the second one: its key is there. It is missing, no contradiction, and an entry by hand ends it."""
        x = Company(1)
        fin = AsFinanceDoesIt(x, 'c0')
        rid = x.refund('c0', 40000, book=False)
        fin.hears()
        self.fails(x, rid)
        fin.hears()
        x.refund('c0', 40000, book=False)
        fin.hears()
        got = x.report()
        self.assertEqual([(m['type'], m['cents'], m['payment']) for m in got['missing']], [('refund', -40000, 'pi_c0')])
        self.assertIn('correction, credit 1060 400.00', got['missing'][0]['do'])
        x.refund('c0', 10000, book=False)
        fin.hears()  # and it goes on with the next one
        self.assertEqual([m['cents'] for m in x.report()['missing']], [-40000])
        x.book('corr|1', -40000, '4110', memo='correction')
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_any_history(self):
        """Refunds that go and fail, heard of late or never; what is missing is always the difference, and nothing sound is a contradiction. (After R40 Revenant, s3.py.)"""
        for seed in range(400):
            chance = random.Random(seed)
            x = Company(1)
            fin = AsFinanceDoesIt(x, 'c0')
            with self.subTest(seed):
                for _ in range(chance.randrange(1, 9)):
                    alive = [i for i, f in x.refunds.items() if not f['failure_balance_transaction']]
                    if alive and chance.random() < .4:
                        self.fails(x, chance.choice(alive))
                    elif sum(-x.txns[x.refunds[i]['balance_transaction']]['amount'] for i in alive) <= 100000:
                        x.refund('c0', chance.choice((10000, 20000, 40000)), book=False)
                    if chance.random() < .6:
                        fin.hears()
                got = x.report()
                self.assertEqual(got['stripe_balance_cents'] - got['booked_balance_cents'], sum(m['cents'] for m in got['missing']))
                fin.hears()  # whatever came late, came at last
                again = x.report()['missing']
                for m in again:  # what Finance has lost for good, by hand
                    x.book(f"corr|{m['id']}", m['cents'], '4110', memo='correction')
                self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_a_refund_that_stripe_has_not_paid_yet(self):
        """The balance does not cover it: it is given back for the client, and no line moves yet."""
        x = Company(1)
        x.refund('c0', 1000)
        x.refunds['re_w'] = {'id': 're_w', 'payment_intent': 'pi_c0', 'balance_transaction': None, 'failure_balance_transaction': None, 'status': 'pending', 'amount': 5000, 'created': x.at}
        self.assertEqual((x.report()['missing'], x.report()['booked_before_stripe']), ([], []))  # Finance has not heard of it
        x.book('F7r|pi_c0|60.00', -5000)
        self.assertEqual((x.report()['missing'], x.report()['booked_before_stripe']), ([], [{'payment': 'pi_c0', 'cents': -5000}]))

    def test_the_keys_of_finance(self):
        """Every booking of Finance on the Stripe balance, in its own code: its key begins as KEYS has it, and then stands the payment, Stripe's line or the payout. All others are Andre's entries by hand."""
        src, found = _runtime_path.REPOSITORY / 'services/finance-py/src', {}
        for path in sorted(src.glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == '_post' and len(node.args) > 5 and "'1060'" in ast.unparse(node.args[2]):
                    key = ast.unparse(node.args[5])
                    prefix, whose = re.fullmatch(r"""f['"]+(F[0-9a-zA-Z]+)\|\{([^}]+)\}.*""", key).groups()
                    found.setdefault(prefix, set()).add(whose.replace('"', "'"))
        wanted = {r.PAID: {'p.payment_intent'}, r.GIVEN_BACK: {'p.payment_intent'}, r.FAILED: {'p.payment_intent'}, r.DISPUTED: {"t['txn_id']"}, r.PAID_OUT: {'po.payout_id', "p['payout_id']"}}
        self.assertEqual(set(found), set(r.KEYS))
        for prefix, whose in found.items():
            with self.subTest(prefix):
                self.assertLessEqual(whose, wanted[r.KEYS[prefix][0]])
        # and nowhere else is that account touched
        others = [p.name for p in src.glob('*.py') if re.search(r'J\.[dc]r\("1060"', p.read_text()) and p.name != 'svc_stripe.py']
        self.assertEqual(others, [])


class TheOtherWay(Any):
    """A posting that the ledger has and the journal lacks (R39-BLA-3, R40-REV-3, BLA-2)."""

    def ghost(self, x, rk):
        sha = r.digest({'n': len(x.events)})
        x.events.append({'kind': 'event', 'event_id': r.evidence_id(rk, 'journal_entry_posted', sha), 'department': 'finance', 'event_type': 'journal_entry_posted', 'subject_id': 'je-x', 'payload_sha256': sha})
        return x.events[-1]['event_id']

    def test_done_again_under_a_new_name(self):
        x = Company(1)
        self.ghost(x, 'rk-1')
        self.assertEqual(x.report()['stands']['begun_and_never_booked'], 1)
        self.ghost(x, 'rk-9')
        self.refuses('the ledger knows a booking', x.books)

    def test_declared_void(self):
        for spoil in (None, 'the ledger does not know it', 'another payload'):
            with self.subTest(spoil):
                x = Company(1)
                payload = {'void_event_ids': [self.ghost(x, 'rk-9')], 'void_lines': []}
                if spoil != 'the ledger does not know it':
                    x.event('fin-rec-1', 'reconcile', 'fin-log', payload if spoil is None else {})
                x.write('reconcile', [['reconcile', {'payload': payload, 'reconcile_event_id': 'fin-rec-1'}]])
                if spoil:
                    self.refuses('the ledger knows a booking', x.books)
                else:
                    self.assertEqual((x.report()['missing'], x.report()['stands']['begun_and_never_booked']), ([], 1))

    def test_while_finance_works_the_ledger_may_know_more(self):
        x = Company(1)
        raw = b''.join(line + b'\n' for line in x.lines)
        x.pay('now')  # booked after the log was read and before the ledger was
        self.refuses('the ledger knows a booking', lambda: r.Books(raw, x.events))
        self.assertEqual(len(r.Books(raw, x.events, works=True).journal), 2)

    def test_the_name_of_an_evidence(self):
        sys.path.insert(0, str(_runtime_path.REPOSITORY / 'services/finance-py/src'))
        try:
            from intelligences.i10_evidence_audit import evidence_id
        finally:
            sys.path.pop(0)
        for rk in ('fin-je-abc', 'fin-X-abc', 'x', 'fin-je'):
            self.assertEqual(r.evidence_id(rk, 'journal_entry_posted', 'a' * 64), evidence_id(rk, 'journal_entry_posted', 'a' * 64))


class AnEarlierBusiness(Any):
    """The Stripe account is older than Finance."""

    def company(self, payouts):
        x = Company()
        x.at -= 400 * DAY
        for n in range(30):
            x.pay(f'old{n}', 10000 + n, 300 + n, book=False)
            x.at += DAY
        x.refund('old3', 5000, book=False)
        x.dispute('old4', 10004, status='lost', book=False)
        for n, c in enumerate(payouts):
            x.txn(-c, 0, f'po_old{n}', 'payout')
        x.at = START
        x.pay('new')
        return x

    def test_one_entry_by_hand(self):
        x = self.company([100000, 50000])
        got = x.report()
        left = sum(t['net'] for t in x.txns.values() if t['created'] < START)
        self.assertEqual([(m['type'], m['cents']) for m in got['missing']], [('older than Finance', left)])
        self.assertIn(f'one entry by hand for all of them: a correction, debit 1060 {left // 100}.{left % 100:02d}', got['missing'][0]['do'])
        self.assertEqual((got['older_than_finance']['lines'], got['older_than_finance']['what'], got['disagree']), (30 * 2 + 1 + 2 + 2, 'these lines are older than the first line of the log of Finance', []))
        x.book('corr|1', left, '3000', memo='correction')
        got = x.report()
        self.assertEqual((got['missing'], got['disagree'], [h['cents'] for h in got['by_hand']]), ([], [], [left]))
        x.pay('later', book=False)  # and life goes on
        self.assertEqual([m['payment'] for m in x.report()['missing']], ['pi_later', 'pi_later'])

    def test_all_of_it_was_paid_out(self):
        """Nothing can be booked for nothing, and nothing is missing."""
        x = self.company([])
        x.txn(-sum(t['net'] for t in x.txns.values() if t['created'] < START), 0, 'po_all', 'payout')
        x.txns[f'txn_{len(x.txns)}']['created'] = START - 5
        self.assertEqual((x.report()['missing'], x.report()['disagree'], x.report()['older_than_finance']['cents']), ([], [], 0))

    def test_thousands_of_lines_are_still_one(self):
        x = Company()
        x.at -= 400 * DAY
        for n in range(r.LISTED * 5):
            x.txn(100, 0, None, 'charge')
        x.at = START
        x.pay('new')
        self.assertEqual([(m['type'], m['cents']) for m in x.report()['missing']], [('older than Finance', r.LISTED * 500)])

    def test_it_sold_in_another_currency(self):
        x = self.company([])
        for c in (500, -500):
            x.txns[x.txn(c, 0, None, 'charge')].update(currency='eur', created=START - 9)
        self.assertEqual(x.report()['disagree'], [])
        x.other_money = 5
        self.refuses('another currency', x.stripe)


class ByHand(Any):
    def test_several_lines_in_one_entry_and_several_entries_for_one_line(self):
        for entries, moved in (([-2000], [-1000, -1000]), ([-1500, -500], [-2000]), ([-1000, 1000, -1000], [-1000]), ([-3010, -5], [-1000, -2000, -15])):
            with self.subTest(entries):
                x = Company(2)
                for c in moved:
                    x.txn(c, 0, None, 'stripe_fee')
                for n, c in enumerate(entries):
                    x.book(f'corr|{n}', c, '5020', memo='correction')
                self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_what_is_for_nothing(self):
        x = Company(1)
        x.txn(-1000, 0, None, 'stripe_fee')
        x.book('corr|1', -900, '5020', memo='correction')
        got = self.refuses('disagree', x.report).report
        self.assertEqual(([m['cents'] for m in got['missing']], [d['booked_cents'] for d in got['disagree']]), ([-1000], [-900]))


class WhatToDo(Any):
    def test_young_and_old(self):
        x = Company(1)
        x.pay('late', book=False)
        for days, begins in ((0, 'have Stripe send payment_intent.succeeded of pi_late again'), (30, 'no event brings it any more: book it by a correction, debit 1060 1500.00')):
            x.at += days * DAY
            self.assertTrue(x.report()['missing'][0]['do'].startswith(begins))

    def test_a_payout_below_zero_is_booked_by_nobody(self):
        x = Company(1)
        x.txn(40000, 0, 'po_minus', 'payout')
        self.assertTrue(x.report()['missing'][0]['do'].startswith('no event brings it'))

    def test_the_state_of_a_dispute_never_holds_for_ever(self):
        x = Company(1)
        x.dispute('c0', 30000)
        x.disputes['du_c0']['status'] = 'lost'
        x.at += 30 * DAY
        self.assertEqual((x.report()['missing'], [d['whose'] for d in x.report()['states']]), ([], ['du_c0']))

    def test_a_yes_names_the_same_as_long_as_it_is_the_same(self):
        x = Company(1)
        x.pay('late', book=False)
        one = r.yes_to(x.report())
        x.at += 5
        self.assertEqual(one, r.yes_to(x.report()))
        x.refund('late', 1, book=False)
        self.assertNotEqual(one, r.yes_to(x.report()))


class Disagreements(Any):
    def test_a_booking_that_stripe_does_not_know(self):
        x = Company(2)
        x.book('F13|pi_nobody', 100)
        why = self.refuses('disagree', x.report)
        self.assertEqual(why.report['disagree'], [{'why': 'NOT_AT_STRIPE', 'what': 'payment', 'whose': 'pi_nobody', 'fee': False, 'cents': 0, 'booked_cents': 100}])
        got = x.report(why.accept)  # Andre named exactly this one
        self.assertEqual(got['disagree'], why.report['disagree'])
        x.book('F13|pi_another', 100)
        self.refuses('disagree', lambda: x.report(why.accept))
        self.assertEqual(len(x.report(r.SHOW)['disagree']), 2)

    def test_another_sum_and_another_fee(self):
        for amount, fee, at in ((149999, 500, False), (150000, 501, True)):
            x = Company(1)
            x.txns['txn_1'].update(amount=amount, fee=fee, net=amount - fee)
            self.assertEqual([(d['why'], d['fee']) for d in self.refuses('disagree', x.report).report['disagree']], [('OTHER_SUM', at)])

    def test_a_dispute_only_in_the_books(self):
        x = Company(1)
        x.put('stripe_disputes', 'du_gone', status='won', finalized=True)
        self.assertEqual(self.refuses('disagree', x.report).report['disagree'][0]['whose'], 'du_gone')

    def test_a_correction_for_nothing_at_stripe(self):
        x = Company(1)
        x.book('corr|1', -200, '5020', memo='correction')
        self.assertEqual(self.refuses('disagree', x.report).report['disagree'][0]['what'], 'by hand')

    def test_a_payment_that_andre_booked_by_hand(self):
        """No event brings it any more. If one comes nevertheless and Finance books it, it is there twice, and that is seen."""
        x = Company(1)
        x.pay('late', book=False)
        x.book('corr|1', 150000, '5020', memo='correction')
        x.book('corr|2', -500, '5020', memo='correction')
        got = x.report()
        self.assertEqual((got['missing'], [h['for'] for h in got['by_hand']]), ([], [['txn_2'], ['txn_2']]))
        x.book('F13|pi_late', 150000)
        self.assertEqual([(d['what'], d['booked_cents']) for d in self.refuses('disagree', x.report).report['disagree']], [('by hand', 150000)])

    def test_a_reversed_booking_is_missing_again_and_twice_reversed_is_there(self):
        x = Company(1)
        first = x.book('F13|pi_r', 700)
        x.txns['txn_r'] = {**x.txns['txn_1'], 'id': 'txn_r', 'amount': 700, 'fee': 0, 'net': 700, 'source': 'ch_r'}
        x.charges['ch_r'] = {**x.charges['ch_c0'], 'id': 'ch_r', 'payment_intent': 'pi_r', 'balance_transaction': 'txn_r'}
        self.assertEqual(x.report()['missing'], [])
        back = x.book('corr|2', -700, memo='correction', reverses=first)
        self.assertEqual([m['payment'] for m in x.report()['missing']], ['pi_r'])
        x.book('corr|3', 700, memo='correction', reverses=back)
        self.assertEqual(x.report()['missing'], [])


class NothingUnproven(Any):
    def test_booked_twice(self):
        for keys in (('F13|pi_a', 'F13u|pi_a'), ('F7r|txn_9', 'F7rr|txn_9'), ('F13|pi_a', 'F13|pi_a')):
            x = Company(1)
            for k in keys:
                x.book(k, 100)
            self.refuses('booked twice', x.report)
        x = Company(1)
        for _ in range(2):  # no money of this account, and still twice
            x.book('F1|dep_1', 100, entity='zbc')
        self.refuses('booked twice', x.books)

    def test_the_other_companys_books_are_not_on_this_account(self):
        x = Company(1)
        x.book('F13|pi_zbc', 100, entity='zbc')
        self.assertEqual(x.report()['disagree'], [])

    def test_every_line_of_finance_is_proven(self):
        def cut(x):
            x.lines[-1] = x.lines[-1][:-1] + b' }'

        def swapped(x):
            x.lines[2], x.lines[3] = x.lines[3], x.lines[2]

        def lost(x):
            del x.lines[4]

        def anchor(x):
            x.events = [e for e in x.events if not e['event_id'].startswith('fin-log-' + x.epoch + '-3-')]

        def other_anchor(x):
            next(e for e in x.events if e['event_id'].startswith('fin-log-'))['payload_sha256'] = '0' * 64

        def unknown(x):
            x.event('le-ghost', 'journal_entry_posted', 'je-ghost', {})

        def posting(x):
            x.events = [e for e in x.events if e['event_id'] != 'le-1']

        def other_posting(x):
            next(e for e in x.events if e['event_id'] == 'le-2')['subject_id'] = 'je-9'
        for harm, why in ((cut, 'not in the ledger'), (swapped, 'chain of the log'), (lost, 'chain of the log'), (anchor, 'not in the ledger'), (other_anchor, 'not in the ledger'), (posting, 'not in the ledger'), (unknown, 'the ledger knows a booking'), (other_posting, 'not in the ledger')):
            x = Company(3)
            harm(x)
            with self.subTest(harm.__name__):
                self.refuses(why, x.books)
        x = Company(1)
        self.refuses('is cut', lambda: r.Books(b''.join(x.lines), x.events))
        x.events.append(x.events[0])
        self.refuses('twice', x.books)

    def test_a_line_that_was_anchored_and_never_kept_is_not_taken_for_the_kept_one(self):
        x = Company(1)
        kept, previous = list(x.lines), x.previous
        x.write('put', [])  # its anchor was written and the disk refused the line
        never = x.lines.pop()
        x.previous = previous
        x.write('put', [['put', {'coll': 'breaks', 'id': 'b', 'rec': {'status': 'open'}}]])
        x.write('put', [])
        self.assertEqual(x.report()['stands']['open_breaks'], 1)
        x.lines[len(kept)] = never
        self.refuses('chain of the log', x.books)

    def test_a_journal_that_was_written_again_is_noticed(self):
        """Log and anchors are made anew by whoever changes it; the journal's own chain, balance and evidence still speak."""
        def rewritten(change):
            x = Company(2)
            entries = [v for line in x.lines for k, v in json.loads(line)['data']['ops'] if k == 'journal']
            y = Company()
            y.events = [e for e in x.events if e['event_type'] == 'journal_entry_posted']
            named = {e['event_id']: e for line in x.lines for e in json.loads(line)['data']['evidence']}
            change(entries)
            for e in entries:
                y.write('journal', [['journal', e]], [named[e['ledger_event_id']]])
            return y
        def money(entries):
            entries[0]['lines'][0]['debit'] = '1.00'

        def chain(entries):
            entries.reverse()

        def both_sides(entries):
            e = entries[0]
            e['lines'][0]['debit'] = e['lines'][1]['credit'] = '1.00'
            e['entry_sha256'] = r.digest({k: v for k, v in e.items() if k != 'entry_sha256'})

        def one_side(entries):
            e = entries[0]
            e['lines'][0]['debit'] = '1.00'
            e['entry_sha256'] = r.digest({k: v for k, v in e.items() if k != 'entry_sha256'})
        for change, why in ((money, 'chain of the journal'), (chain, 'chain of the journal'), (both_sides, 'not in the ledger'), (one_side, 'not balanced')):
            with self.subTest(change.__name__):
                self.refuses(why, rewritten(change).books)

    def test_money_in_another_form(self):
        for text in ('1', '1.0', '-1.00', '01.00', 1, None, '1.00\n'):
            self.refuses('another form', lambda: r.cents(text))

    def test_stripe_is_read_whole_or_not_at_all(self):
        def answers(change, why, clients=60, **more):
            x = Company(clients)
            x.refund('c0', 100)
            x.dispute('c0', 100)
            real = x.answer
            x.answer = lambda path, q: change(x, path, q, real(path, q))
            with self.subTest(why):
                self.refuses(why, lambda: x.stripe(**more))
        def only(path, f):
            return lambda x, p, q, a: f(a, q) if p == path else a
        answers(only('/v1/account', lambda a, q: {'id': 'acct_y'}), 'account of the request')
        answers(lambda x, p, q, a: a, 'mode of the request', live=True)
        answers(only('/v1/balance_transactions', lambda a, q: {**a, 'has_more': False}), '(not whole|not add up)', clients=130)
        answers(only('/v1/balance_transactions', lambda a, q: {**a, 'data': a['data'][1:]}), '(not whole|not add up)')
        answers(only('/v1/balance_transactions', lambda a, q: {**a, 'data': a['data'] * 2}), '(not whole|not add up)')
        answers(only('/v1/balance_transactions', lambda a, q: {**a, 'has_more': True, 'data': []}), '(not whole|not add up)')
        answers(only('/v1/balance_transactions', lambda a, q: {**a, 'object': 'x'}), '(not whole|not add up)')
        answers(only('/v1/charges', lambda a, q: {**a, 'data': [{**a['data'][0], 'livemode': True}]}), '(not whole|not add up)')
        answers(only('/v1/charges', lambda a, q: {**a, 'data': [{**a['data'][0], 'balance_transaction': 'txn_none'}]}), '(not whole|not add up)')
        answers(only('/v1/disputes', lambda a, q: {**a, 'data': [{**a['data'][0], 'balance_transactions': ['txn_none']}]}), '(not whole|not add up)')
        answers(only('/v1/refunds', lambda a, q: {'object': 'list', 'has_more': True, 'data': [{'id': 're_' + str(q.get('starting_after'))}]}), 'longer than')
        answers(only('/v1/refunds', lambda a, q: {**a, 'data': [{**a['data'][0], 'failure_balance_transaction': 'txn_none'}]}), '(not whole|not add up)')
        x = Company(1)
        x.payout(1000)
        real = x.answer
        x.answer = lambda path, q: only('/v1/balance_transactions', lambda a, q: {**a, 'data': [t for t in a['data'] if t['type'] != 'payout']})(x, path, q, real(path, q))
        self.refuses('(not whole|not add up)', x.stripe)  # a line that no other list names: only the sum shows it
        x = Company(1)
        x.other_money = 5
        self.refuses('another currency', x.stripe)
        for change, why in (({'currency': 'eur'}, 'not add up'), ({'net': 0, 'amount': 5, 'fee': 0}, 'another form')):
            x = Company(1)
            x.txns['txn_1'].update(change)
            self.refuses(why, x.stripe)

    def test_a_refused_read_says_which(self):
        x = Company(1)
        x.call = lambda method, path, query=None: ('http', 403, None) if path == '/v1/disputes' else Company.call(x, method, path, query)
        self.refuses('does not let this key read', x.stripe)

    def test_money_that_moves_while_it_is_read_is_read_again(self):
        x = Company(1)
        real, asked = x.answer, []

        def answer(path, q):
            asked.append(path)
            if asked.count('/v1/refunds') == 1 and path == '/v1/refunds':
                x.pay('now', book=False)
            return real(path, q)
        x.answer = answer
        self.assertEqual((len(x.stripe().charges), asked.count('/v1/refunds')), (2, 2))

    def test_the_account_is_asked_first_and_last(self):
        x = Company(1)
        real, asked = x.answer, []
        x.answer = lambda path, q: asked.append(path) or ({'id': 'acct_y'} if asked.count('/v1/account') == 2 else real(path, q))
        self.refuses('account of the request', x.stripe)


if __name__ == '__main__':
    unittest.main()
